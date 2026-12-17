"""What the Claude connector can look up and change (see mcp_server.py for
the protocol side and docs/claude-connector.md for the overview).

Reading is open to anyone signed in, like the website. Changing things is
always two steps, so nothing is saved that the person didn't see first:

1. preview_changes takes a list of operations, checks every one against
   the live data and the person's permissions, and returns a plain-English
   summary plus warnings (above all: "this part is also on units X, Y, Z",
   since parts are shared). It saves nothing except the pending change.
2. apply_changes takes the change_id from the preview. It refuses if the
   preview has expired (30 minutes), belongs to someone else, or anything it
   touches was changed since the preview. Otherwise it takes a backup
   snapshot (shown on the Backup page), applies everything in one
   transaction and logs it (Account > Claude connections).
"""
import json
import re
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone

from flask import current_app, g

from . import search
from .db import find_unit_by_number, get_db

PENDING_LIFETIME = timedelta(minutes=30)
MAX_OPERATIONS = 100


class ToolError(Exception):
    """A problem worth telling Claude (and the person) about in words."""


def _norm(value):
    """Part numbers compared the way people type them: case and anything that
    isn't a letter or digit don't matter ("A 000 090 52 51" == "A0000905251",
    "BD103-SS" == "BD103SS"). Same rule as the website's search (app/search.py)."""
    return search.fold(value).upper()


def _near_duplicate_warning(db, number, **exclude):
    """The website's near-duplicate part number heads-up, for previews."""
    matches = search.part_number_matches(db, number, **exclude)
    if not matches:
        return None
    listed = "; ".join(
        f"{m['matched']} ({'main part number' if m['kind'] == 'primary' else 'alternate'} "
        f"of part {m['item_id']}, {m['label']} in {m['category']})"
        for m in matches[:5])
    more = f" and {len(matches) - 5} more" if len(matches) > 5 else ""
    return (f"{number} looks like a part number already in the catalog, ignoring dashes and "
            f"spaces: {listed}{more}. Check this isn't the same part.")


def _clean(value, limit=500):
    if value is None:
        return None
    value = str(value).strip()
    return value[:limit] if value else None


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ToolError(f"'{value}' isn't a number.")


def _require(permission):
    if permission not in g.perms:
        raise ToolError(
            f"Your EsoFleet account ({g.user['username']}) doesn't have the "
            f"'{permission}' permission, so this change can't be made.")


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

UNIT_FIELDS = (
    "unit_number", "common_name", "equipment_type", "year", "make", "model", "serial_number",
    "license_plate", "plate_number", "fuel_type", "meter_type", "meter_reading", "status",
    "assigned_to", "engine_size", "engine_configuration", "engine_serial_number", "factory_gvw",
    "licensed_gvw", "category", "notes",
)


def _unit_or_error(db, unit):
    row = find_unit_by_number(db, str(unit or ""))
    if row is None:
        matches = db.execute("SELECT unit_number FROM equipment WHERE unit_number LIKE ? LIMIT 5",
                             (f"%{str(unit).strip()}%",)).fetchall()
        hint = f" Close matches: {', '.join(m['unit_number'] for m in matches)}." if matches else ""
        raise ToolError(f"There's no single unit numbered '{unit}'.{hint}")
    return row


def _part_or_error(db, part_id):
    try:
        part_id = int(part_id)
    except (TypeError, ValueError):
        raise ToolError(f"'{part_id}' isn't a part id. Use find_parts or get_unit to get one.")
    row = db.execute(
        """SELECT catalog_items.*, catalog_categories.name AS category
           FROM catalog_items JOIN catalog_categories ON catalog_categories.id = catalog_items.category_id
           WHERE catalog_items.id = ?""", (part_id,)).fetchone()
    if row is None:
        raise ToolError(f"There's no part with id {part_id}.")
    return row


def _alternates(db, part_id):
    return [{"part_number": r["value"], "brand": r["notes"]}
            for r in db.execute("SELECT value, notes FROM catalog_item_alternates WHERE catalog_item_id = ? "
                                "ORDER BY sort_order, value", (part_id,))]


def _units_using(db, part_id):
    return [r["unit_number"] for r in db.execute(
        """SELECT equipment.unit_number FROM equipment_catalog_items
           JOIN equipment ON equipment.id = equipment_catalog_items.equipment_id
           WHERE equipment_catalog_items.catalog_item_id = ? ORDER BY equipment.unit_number""", (part_id,))]


def _part_dict(db, row, with_units=True):
    out = {
        "part_id": row["id"],
        "category": row["category"],
        "label": row["label"],
        "part_number": row["value"],
        "notes": row["notes"],
        "location": row["location"],
        "quantity_on_hand": row["quantity_on_hand"],
        "alternates": _alternates(db, row["id"]),
    }
    if with_units:
        out["used_on_units"] = _units_using(db, row["id"])
    return out


def find_units(query, limit=20):
    db = get_db()
    q = str(query or "").strip()
    if not q:
        raise ToolError("Give a unit number, name, make, model, VIN, engine serial or plate to search for.")
    exact = find_unit_by_number(db, q)
    # Matching ignores dashes and spaces, like the website ("930M" finds "930 M").
    clause, params = search.match_any(
        ("unit_number", "common_name", "make", "model", "serial_number", "license_plate",
         "plate_number", "engine_serial_number", "(make || ' ' || model)"), q)
    tag_sql, tag_params = search.match("tag", q)
    rows = db.execute(
        f"""SELECT * FROM equipment
            WHERE {clause}
               OR id IN (SELECT equipment_id FROM equipment_tags WHERE {tag_sql})
            ORDER BY unit_number LIMIT ?""",
        params + tag_params + [max(1, min(int(limit or 20), 100))],
    ).fetchall()
    if exact is not None and all(r["id"] != exact["id"] for r in rows):
        rows = [exact] + list(rows)
    return {"units": [{k: r[k] for k in ("unit_number", "common_name", "year", "make", "model",
                                         "equipment_type", "status")} for r in rows]}


def get_unit(unit):
    db = get_db()
    row = _unit_or_error(db, unit)
    parts = db.execute(
        """SELECT catalog_items.*, catalog_categories.name AS category,
                  equipment_catalog_items.quantity AS link_quantity,
                  equipment_catalog_items.quantity_unit AS link_quantity_unit
           FROM equipment_catalog_items
           JOIN catalog_items ON catalog_items.id = equipment_catalog_items.catalog_item_id
           JOIN catalog_categories ON catalog_categories.id = catalog_items.category_id
           WHERE equipment_catalog_items.equipment_id = ?
           ORDER BY catalog_categories.sort_order, catalog_categories.name, catalog_items.sort_order,
                    catalog_items.label""", (row["id"],)).fetchall()
    part_list = []
    for p in parts:
        d = _part_dict(db, p)
        d["also_used_on_units"] = [u for u in d.pop("used_on_units") if u != row["unit_number"]]
        d["quantity_on_this_unit"] = p["link_quantity"]
        d["quantity_unit"] = p["link_quantity_unit"]
        part_list.append(d)
    info = [{"label": r["label"], "value": r["value"], "quantity": r["quantity"],
             "quantity_unit": r["quantity_unit"]}
            for r in db.execute("SELECT * FROM equipment_info_items WHERE equipment_id = ? "
                                "ORDER BY sort_order, label", (row["id"],))]
    custom = [{"label": r["label"], "value": r["value"]}
              for r in db.execute("SELECT label, value FROM equipment_custom_fields WHERE equipment_id = ? "
                                  "ORDER BY sort_order, label", (row["id"],))]
    dept = None
    if row["department_id"]:
        d = db.execute("SELECT name FROM departments WHERE id = ?", (row["department_id"],)).fetchone()
        dept = d["name"] if d else None
    unit = {k: row[k] for k in UNIT_FIELDS}
    unit["department"] = dept
    return {"unit": unit, "parts": part_list, "maintenance_info": info, "custom_fields": custom}


def find_parts(query, limit=30):
    db = get_db()
    q = _norm(query)
    if not q:
        raise ToolError("Give a part number (or part of one) to search for.")
    hits = {}
    for r in db.execute("SELECT id, value, label FROM catalog_items"):
        if q in _norm(r["value"]) or q in _norm(r["label"]):
            hits.setdefault(r["id"], "part number" if q in _norm(r["value"]) else "label")
    for r in db.execute("SELECT catalog_item_id, value FROM catalog_item_alternates"):
        if q in _norm(r["value"]):
            hits.setdefault(r["catalog_item_id"], f"alternate {r['value']}")
    out = []
    for part_id, matched in list(hits.items())[: max(1, min(int(limit or 30), 100))]:
        d = _part_dict(db, _part_or_error(db, part_id))
        d["matched_on"] = matched
        out.append(d)
    return {"parts": out}


def get_part(part_id):
    db = get_db()
    return {"part": _part_dict(db, _part_or_error(db, part_id))}


def list_categories():
    db = get_db()
    return {"categories": [
        {"name": r["name"], "parts": r["n"]} for r in db.execute(
            """SELECT catalog_categories.name, COUNT(catalog_items.id) AS n FROM catalog_categories
               LEFT JOIN catalog_items ON catalog_items.category_id = catalog_categories.id
               GROUP BY catalog_categories.id ORDER BY catalog_categories.sort_order, catalog_categories.name""")]}


def recent_changes(limit=10):
    db = get_db()
    return {"changes": [
        {"applied_at": r["applied_at"] + " UTC", "by": r["username"], "summary": json.loads(r["summary"]),
         "backup": r["backup_name"]}
        for r in db.execute("SELECT * FROM mcp_change_log ORDER BY id DESC LIMIT ?",
                            (max(1, min(int(limit or 10), 50)),))]}


# ---------------------------------------------------------------------------
# Changing: operations
# ---------------------------------------------------------------------------
#
# Each operation is a dict with "op" plus its fields. A part created earlier
# in the same list can be referred to as {"part_ref": "<ref>"} instead of
# "part_id".

OPS = {
    "create_part": "Make a new part in the shared catalog (category, part_number, optional label, notes, "
                   "alternates [{part_number, brand}], ref).",
    "update_part": "Change a part's part_number, label or notes. Affects every unit that uses the part.",
    "add_alternate": "Add a cross/alternate part number (part_number, brand) to a part.",
    "remove_alternate": "Remove one alternate (by its part_number) from a part.",
    "link_part": "Put a part on a unit (unit, part_id or part_ref, optional quantity, quantity_unit).",
    "unlink_part": "Take a part off one unit. The part stays in the catalog and on other units.",
    "set_maintenance_info": "Add or change a unit's own maintenance info line (unit, label, value, "
                            "quantity, quantity_unit), matched by label.",
    "remove_maintenance_info": "Remove a unit's maintenance info line (unit, label).",
    "set_unit_field": "Set one of a unit's built-in fields (unit, field, value), e.g. engine_serial_number, "
                      "serial_number (VIN), license_plate (registration), plate_number, year, fuel_type, "
                      "engine_size, engine_configuration, factory_gvw, licensed_gvw, assigned_to, notes. "
                      "Turns the field on for that unit if it's off. An empty value clears it.",
}

PERMISSION_FOR = {
    "create_part": "catalog.edit", "update_part": "catalog.edit", "add_alternate": "catalog.edit",
    "remove_alternate": "catalog.edit", "link_part": "equipment.edit", "unlink_part": "equipment.edit",
    "set_maintenance_info": "equipment.edit", "remove_maintenance_info": "equipment.edit",
    "set_unit_field": "equipment.edit",
}


def _unit_field_value(field, value):
    """The value set_unit_field would store, checked the same way the
    website's edit page checks it. Returns None to clear the field."""
    from .routers.equipment import FUEL_TYPES, OPTIONAL_FIELD_LABELS, OPTIONAL_FIELDS
    if field not in OPTIONAL_FIELDS:
        raise ToolError(f"'{field}' isn't a unit field. Use one of: {', '.join(OPTIONAL_FIELDS)}.")
    raw = "" if value is None else str(value).strip()
    if not raw:
        return None
    if field in ("serial_number", "engine_serial_number"):
        return _clean(raw.upper(), 100)
    if field == "fuel_type":
        if raw.lower() not in FUEL_TYPES:
            raise ToolError(f"Fuel type must be one of: {', '.join(FUEL_TYPES)}.")
        return raw.lower()
    if field == "year":
        if not re.fullmatch(r"\d{4}", raw):
            raise ToolError(f"{OPTIONAL_FIELD_LABELS[field]} must be a 4-digit year.")
        return int(raw)
    return _clean(raw, 2000 if field == "notes" else 200)


class _Plan:
    """Works through the operations against the live data without writing,
    collecting the summary, warnings, and the state each touched row must
    still be in when the change is applied."""

    def __init__(self, db):
        self.db = db
        self.summary = []
        self.warnings = []
        self.expect = {"parts": {}, "units": {}}
        self.refs = {}         # part_ref -> description for summaries
        self.new_links = {}    # unit_number -> set of part ids/refs linked in this change
        self.removed_links = {}
        self.alt_changes = {}  # part_id -> current alternates (normalised) after earlier ops

    # -- snapshots used to detect changes between preview and apply --------
    def part_state(self, part_id):
        row = _part_or_error(self.db, part_id)
        return {"part_number": row["value"], "label": row["label"], "notes": row["notes"],
                "alternates": sorted(_norm(a["part_number"]) for a in _alternates(self.db, part_id))}

    def unit_state(self, unit_row):
        links = sorted(r["catalog_item_id"] for r in self.db.execute(
            "SELECT catalog_item_id FROM equipment_catalog_items WHERE equipment_id = ?", (unit_row["id"],)))
        info = sorted([r["label"], r["value"], r["quantity"], r["quantity_unit"]] for r in self.db.execute(
            "SELECT label, value, quantity, quantity_unit FROM equipment_info_items WHERE equipment_id = ?",
            (unit_row["id"],)))
        from .routers.equipment import OPTIONAL_FIELDS
        enabled = sorted(r["field_name"] for r in self.db.execute(
            "SELECT field_name FROM equipment_enabled_fields WHERE equipment_id = ?", (unit_row["id"],)))
        row = self.db.execute("SELECT * FROM equipment WHERE id = ?", (unit_row["id"],)).fetchone()
        fields = {f: row[f] for f in OPTIONAL_FIELDS}
        return {"links": links, "info": info, "enabled": enabled, "fields": fields}

    def touch_part(self, part_id):
        self.expect["parts"].setdefault(str(part_id), self.part_state(part_id))

    def touch_unit(self, unit_row):
        self.expect["units"].setdefault(unit_row["unit_number"], self.unit_state(unit_row))

    def describe_part(self, op):
        if op.get("part_ref"):
            ref = str(op["part_ref"])
            if ref not in self.refs:
                raise ToolError(f"part_ref '{ref}' doesn't match any create_part earlier in this list.")
            return None, self.refs[ref]
        row = _part_or_error(self.db, op.get("part_id"))
        return row, f"{row['category']} {row['value']} (part {row['id']})"

    def shared_warning(self, part_row, verb):
        units = _units_using(self.db, part_row["id"])
        if len(units) > 1:
            self.warnings.append(
                f"{part_row['category']} {part_row['value']} is shared: {verb} it changes it on "
                f"{len(units)} units ({', '.join(units)}).")

    # -- operations -------------------------------------------------------
    def create_part(self, op):
        category = _clean(op.get("category"), 100)
        number = _clean(op.get("part_number"), 100)
        if not category or not number:
            raise ToolError("create_part needs category and part_number.")
        cat = self.db.execute("SELECT id, name FROM catalog_categories WHERE name = ? COLLATE NOCASE",
                              (category,)).fetchone()
        if cat is None:
            if not op.get("create_category"):
                names = ", ".join(r["name"] for r in self.db.execute("SELECT name FROM catalog_categories"))
                raise ToolError(f"There's no category '{category}'. Existing ones: {names}. "
                                "Use one of those, or set create_category: true to add a new one.")
            self.summary.append(f"New category: {category}")
        else:
            category = cat["name"]
            for r in self.db.execute("SELECT id, value FROM catalog_items WHERE category_id = ?", (cat["id"],)):
                if _norm(r["value"]) == _norm(number):
                    raise ToolError(f"{category} {r['value']} is already in the catalog as part {r['id']}. "
                                    "Link that part instead of making a new one.")
        warning = _near_duplicate_warning(self.db, number)
        if warning:
            self.warnings.append(warning)
        ref = str(op.get("ref") or f"new{len(self.refs) + 1}")
        if ref in self.refs:
            raise ToolError(f"ref '{ref}' is used twice.")
        alts = op.get("alternates") or []
        if not isinstance(alts, list):
            raise ToolError("alternates must be a list of {part_number, brand}.")
        alt_text = "; ".join(f"{_clean(a.get('brand')) or 'no brand'} {_clean(a.get('part_number'))}"
                             for a in alts if isinstance(a, dict) and _clean(a.get("part_number")))
        self.refs[ref] = f"new {category} {number}"
        line = f"New part: {category} {number}"
        if _clean(op.get("label")):
            line += f", label '{_clean(op.get('label'))}'"
        if _clean(op.get("notes")):
            line += f", notes '{_clean(op.get('notes'))}'"
        if alt_text:
            line += f", alternates: {alt_text}"
        self.summary.append(line)

    def update_part(self, op):
        row = _part_or_error(self.db, op.get("part_id"))
        self.touch_part(row["id"])
        changes = []
        for field, col in (("part_number", "value"), ("label", "label"), ("notes", "notes")):
            if field in op:
                new = _clean(op[field])
                if field == "part_number" and not new:
                    raise ToolError("A part can't have an empty part number.")
                if (new or "") != (row[col] or ""):
                    changes.append(f"{field.replace('_', ' ')} '{row[col] or ''}' -> '{new or ''}'")
        if not changes:
            raise ToolError(f"update_part on part {row['id']} doesn't change anything.")
        new_number = _clean(op["part_number"]) if "part_number" in op else None
        if new_number and _norm(new_number) != _norm(row["value"]):
            warning = _near_duplicate_warning(self.db, new_number, exclude_item_id=row["id"])
            if warning:
                self.warnings.append(warning)
        self.shared_warning(row, "editing")
        self.summary.append(f"Edit {row['category']} {row['value']} (part {row['id']}): " + "; ".join(changes))

    def _alts_now(self, part_id):
        if part_id not in self.alt_changes:
            self.alt_changes[part_id] = {_norm(a["part_number"]) for a in _alternates(self.db, part_id)}
        return self.alt_changes[part_id]

    def add_alternate(self, op):
        number = _clean(op.get("part_number"), 100)
        if not number:
            raise ToolError("add_alternate needs part_number.")
        brand = _clean(op.get("brand"), 100)
        row, desc = self.describe_part(op)
        if row is not None:
            self.touch_part(row["id"])
            if _norm(number) in self._alts_now(row["id"]):
                raise ToolError(f"{number} is already an alternate of {desc}.")
            self._alts_now(row["id"]).add(_norm(number))
            self.shared_warning(row, "adding an alternate to")
        warning = _near_duplicate_warning(self.db, number)
        if warning:
            self.warnings.append(warning)
        self.summary.append(f"Add alternate to {desc}: {brand or 'no brand'} {number}")

    def remove_alternate(self, op):
        number = _clean(op.get("part_number"), 100)
        row = _part_or_error(self.db, op.get("part_id"))
        self.touch_part(row["id"])
        if _norm(number) not in self._alts_now(row["id"]):
            have = ", ".join(a["part_number"] for a in _alternates(self.db, row["id"])) or "none"
            raise ToolError(f"{number} isn't an alternate of part {row['id']} ({row['value']}). "
                            f"Its alternates: {have}.")
        self._alts_now(row["id"]).discard(_norm(number))
        self.shared_warning(row, "removing an alternate from")
        self.summary.append(f"Remove alternate {number} from {row['category']} {row['value']} (part {row['id']})")

    def link_part(self, op):
        unit = _unit_or_error(self.db, op.get("unit"))
        self.touch_unit(unit)
        row, desc = self.describe_part(op)
        key = row["id"] if row is not None else "ref:" + str(op["part_ref"])
        if row is not None:
            linked = self.db.execute("SELECT 1 FROM equipment_catalog_items WHERE equipment_id = ? AND "
                                     "catalog_item_id = ?", (unit["id"], row["id"])).fetchone()
            if linked and key not in self.removed_links.get(unit["unit_number"], set()):
                raise ToolError(f"{desc} is already on unit {unit['unit_number']}.")
        if key in self.new_links.setdefault(unit["unit_number"], set()):
            raise ToolError(f"{desc} is linked to unit {unit['unit_number']} twice in this list.")
        self.new_links[unit["unit_number"]].add(key)
        qty = ""
        if op.get("quantity") is not None:
            _number(op["quantity"])
            qty = f" (quantity {op['quantity']} {_clean(op.get('quantity_unit')) or ''}".rstrip() + ")"
        self.summary.append(f"Unit {unit['unit_number']}: add {desc}{qty}")

    def unlink_part(self, op):
        unit = _unit_or_error(self.db, op.get("unit"))
        self.touch_unit(unit)
        row = _part_or_error(self.db, op.get("part_id"))
        linked = self.db.execute("SELECT 1 FROM equipment_catalog_items WHERE equipment_id = ? AND "
                                 "catalog_item_id = ?", (unit["id"], row["id"])).fetchone()
        if not linked or row["id"] in self.removed_links.get(unit["unit_number"], set()):
            raise ToolError(f"Part {row['id']} ({row['value']}) isn't on unit {unit['unit_number']}.")
        self.removed_links.setdefault(unit["unit_number"], set()).add(row["id"])
        others = [u for u in _units_using(self.db, row["id"]) if u != unit["unit_number"]]
        note = (f" It stays on {len(others)} other unit(s)." if others
                else " No other unit uses it; it stays in the catalog.")
        self.summary.append(f"Unit {unit['unit_number']}: remove {row['category']} {row['value']} "
                            f"(part {row['id']}).{note}")

    def set_maintenance_info(self, op):
        unit = _unit_or_error(self.db, op.get("unit"))
        self.touch_unit(unit)
        label = _clean(op.get("label"), 100)
        if not label:
            raise ToolError("set_maintenance_info needs a label.")
        if op.get("quantity") is not None:
            _number(op["quantity"])
        existing = self.db.execute("SELECT * FROM equipment_info_items WHERE equipment_id = ? AND "
                                   "label = ? COLLATE NOCASE", (unit["id"], label)).fetchall()
        if len(existing) > 1:
            raise ToolError(f"Unit {unit['unit_number']} has {len(existing)} '{label}' lines; "
                            "change those on the website.")
        new = f"{_clean(op.get('value')) or ''} {op.get('quantity') if op.get('quantity') is not None else ''} " \
              f"{_clean(op.get('quantity_unit')) or ''}".strip()
        if existing:
            e = existing[0]
            old = f"{e['value'] or ''} {e['quantity'] if e['quantity'] is not None else ''} " \
                  f"{e['quantity_unit'] or ''}".strip()
            self.summary.append(f"Unit {unit['unit_number']}: change '{e['label']}' from '{old}' to '{new}'")
        else:
            self.summary.append(f"Unit {unit['unit_number']}: add maintenance info '{label}': {new}")

    def remove_maintenance_info(self, op):
        unit = _unit_or_error(self.db, op.get("unit"))
        self.touch_unit(unit)
        label = _clean(op.get("label"), 100)
        existing = self.db.execute("SELECT * FROM equipment_info_items WHERE equipment_id = ? AND "
                                   "label = ? COLLATE NOCASE", (unit["id"], label or "")).fetchall()
        if len(existing) != 1:
            raise ToolError(f"Unit {unit['unit_number']} has {len(existing)} '{label}' lines; expected one.")
        self.summary.append(f"Unit {unit['unit_number']}: remove maintenance info '{existing[0]['label']}' "
                            f"({existing[0]['value'] or ''})")


    def set_unit_field(self, op):
        from .routers.equipment import OPTIONAL_FIELD_LABELS
        unit = _unit_or_error(self.db, op.get("unit"))
        self.touch_unit(unit)
        field = str(op.get("field") or "").strip()
        new = _unit_field_value(field, op.get("value"))
        label = OPTIONAL_FIELD_LABELS[field]
        if field == "serial_number" and new is not None:
            clash = self.db.execute("SELECT unit_number FROM equipment WHERE serial_number = ? COLLATE NOCASE "
                                    "AND id != ?", (new, unit["id"])).fetchone()
            if clash:
                raise ToolError(f"Unit {clash['unit_number']} already has serial number {new}.")
        old = unit[field]
        enabled = self.db.execute("SELECT 1 FROM equipment_enabled_fields WHERE equipment_id = ? AND "
                                  "field_name = ?", (unit["id"], field)).fetchone() is not None
        if old == new and (enabled or new is None):
            raise ToolError(f"Unit {unit['unit_number']}'s {label.lower()} is already "
                            f"{'empty' if new is None else repr(str(new))}.")
        if new is None:
            self.summary.append(f"Unit {unit['unit_number']}: clear {label} (was '{old}')")
        else:
            was = f"was '{old}'" if old not in (None, "") else "was empty"
            added = "" if enabled else "; adds the field to this unit"
            self.summary.append(f"Unit {unit['unit_number']}: set {label} to '{new}' ({was}{added})")


def _validate_ops(operations):
    if not isinstance(operations, list) or not operations:
        raise ToolError("operations must be a non-empty list.")
    if len(operations) > MAX_OPERATIONS:
        raise ToolError(f"At most {MAX_OPERATIONS} operations per change.")
    for i, op in enumerate(operations, 1):
        if not isinstance(op, dict) or op.get("op") not in OPS:
            raise ToolError(f"Operation {i} needs an 'op' of: {', '.join(OPS)}.")


def preview_changes(operations):
    _validate_ops(operations)
    for p in sorted({PERMISSION_FOR[op["op"]] for op in operations}):
        _require(p)
    db = get_db()
    plan = _Plan(db)
    for i, op in enumerate(operations, 1):
        try:
            getattr(plan, op["op"])(op)
        except ToolError as e:
            raise ToolError(f"Operation {i} ({op['op']}): {e}")
    db.execute("DELETE FROM mcp_pending_changes WHERE expires_at < datetime('now')")
    change_id = "chg_" + secrets.token_urlsafe(9)
    expires = datetime.now(timezone.utc).replace(tzinfo=None) + PENDING_LIFETIME
    db.execute(
        "INSERT INTO mcp_pending_changes (id, user_id, operations, expect, summary, expires_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (change_id, g.user["id"], json.dumps(operations), json.dumps(plan.expect),
         json.dumps(plan.summary), expires.strftime("%Y-%m-%d %H:%M:%S")),
    )
    db.commit()
    return {
        "change_id": change_id,
        "summary": plan.summary,
        "warnings": plan.warnings,
        "expires_in_minutes": int(PENDING_LIFETIME.total_seconds() // 60),
        "next_step": "Nothing is saved yet. Show the person this summary and the warnings, and call "
                     "apply_changes with this change_id only after they say yes to it.",
    }


# ---------------------------------------------------------------------------
# Changing: apply
# ---------------------------------------------------------------------------

def _backup():
    """Snapshot on the Backup page, named like the ones made there."""
    from .routers.backup import _backup_dir, _copy_database, _stamp
    import os
    for _ in range(5):
        name = _stamp() + ".sqlite"
        path = os.path.join(_backup_dir(), name)
        if not os.path.exists(path):
            _copy_database(path)
            return name
        time.sleep(1)
    raise ToolError("Couldn't make a backup snapshot just now, so nothing was changed. Try again.")


def apply_changes(change_id):
    db = get_db()
    row = db.execute("SELECT * FROM mcp_pending_changes WHERE id = ?", (str(change_id or ""),)).fetchone()
    if row is None or row["user_id"] != g.user["id"]:
        raise ToolError("That change_id isn't known (it may have been applied already). Preview it again.")
    if row["expires_at"] < datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S"):
        db.execute("DELETE FROM mcp_pending_changes WHERE id = ?", (row["id"],))
        db.commit()
        raise ToolError("That preview is more than 30 minutes old. Preview it again.")
    operations = json.loads(row["operations"])
    for p in sorted({PERMISSION_FOR[op["op"]] for op in operations}):
        _require(p)

    # Same checks as the preview, against the data as it is now.
    check = _Plan(db)
    try:
        for op in operations:
            getattr(check, op["op"])(op)
    except ToolError as e:
        raise ToolError(f"The data changed after the preview, so nothing was saved ({e}). Preview it again.")
    if check.expect != json.loads(row["expect"]):
        raise ToolError("Something this change touches was edited after the preview. "
                        "Nothing was saved. Preview it again to see the current state.")

    backup_name = _backup()
    try:
        db.execute("BEGIN IMMEDIATE")
        _write(db, operations)
        db.execute(
            "INSERT INTO mcp_change_log (change_id, username, summary, backup_name) VALUES (?, ?, ?, ?)",
            (row["id"], g.user["username"], row["summary"], backup_name))
        db.execute("DELETE FROM mcp_pending_changes WHERE id = ?", (row["id"],))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"applied": True, "summary": json.loads(row["summary"]), "backup_snapshot": backup_name,
            "note": "Saved. The backup snapshot taken just before is on EsoFleet's Backup page."}


def _write(db, operations):
    refs = {}
    touched_units = set()

    def part_id_of(op):
        if op.get("part_ref"):
            return refs[str(op["part_ref"])]
        return int(op["part_id"])

    def next_sort(table, col, value):
        r = db.execute(f"SELECT COALESCE(MAX(sort_order), -1) + 1 AS n FROM {table} WHERE {col} = ?",
                       (value,)).fetchone()
        return r["n"]

    for i, op in enumerate(operations, 1):
        kind = op["op"]
        if kind == "create_part":
            category = _clean(op["category"], 100)
            cat = db.execute("SELECT id FROM catalog_categories WHERE name = ? COLLATE NOCASE",
                             (category,)).fetchone()
            cat_id = cat["id"] if cat else db.execute(
                "INSERT INTO catalog_categories (name) VALUES (?)", (category,)).lastrowid
            from .routers.catalog import _filter_item_label
            label = _clean(op.get("label"), 200) or _filter_item_label(category)
            pid = db.execute(
                "INSERT INTO catalog_items (category_id, label, value, notes, sort_order) VALUES (?, ?, ?, ?, ?)",
                (cat_id, label, _clean(op["part_number"], 100), _clean(op.get("notes")),
                 next_sort("catalog_items", "category_id", cat_id))).lastrowid
            refs[str(op.get("ref") or f"new{len(refs) + 1}")] = pid
            for a in op.get("alternates") or []:
                if isinstance(a, dict) and _clean(a.get("part_number")):
                    db.execute("INSERT INTO catalog_item_alternates (catalog_item_id, value, notes, sort_order) "
                               "VALUES (?, ?, ?, ?)", (pid, _clean(a["part_number"], 100),
                                                       _clean(a.get("brand"), 100),
                                                       next_sort("catalog_item_alternates", "catalog_item_id", pid)))
        elif kind == "update_part":
            sets, vals = [], []
            for field, col in (("part_number", "value"), ("label", "label"), ("notes", "notes")):
                if field in op:
                    sets.append(f"{col} = ?")
                    vals.append(_clean(op[field]))
            db.execute(f"UPDATE catalog_items SET {', '.join(sets)} WHERE id = ?", (*vals, int(op["part_id"])))
        elif kind == "add_alternate":
            pid = part_id_of(op)
            db.execute("INSERT INTO catalog_item_alternates (catalog_item_id, value, notes, sort_order) "
                       "VALUES (?, ?, ?, ?)", (pid, _clean(op["part_number"], 100), _clean(op.get("brand"), 100),
                                               next_sort("catalog_item_alternates", "catalog_item_id", pid)))
        elif kind == "remove_alternate":
            pid = int(op["part_id"])
            for r in db.execute("SELECT id, value FROM catalog_item_alternates WHERE catalog_item_id = ?",
                                (pid,)).fetchall():
                if _norm(r["value"]) == _norm(op["part_number"]):
                    db.execute("DELETE FROM catalog_item_alternates WHERE id = ?", (r["id"],))
                    break
        elif kind == "set_unit_field":
            unit = find_unit_by_number(db, str(op["unit"]))
            field = str(op["field"]).strip()
            value = _unit_field_value(field, op.get("value"))
            if value is not None:
                db.execute("INSERT OR IGNORE INTO equipment_enabled_fields (equipment_id, field_name) "
                           "VALUES (?, ?)", (unit["id"], field))
            # field was checked against OPTIONAL_FIELDS above, so it's safe in the SQL.
            db.execute(f"UPDATE equipment SET {field} = ?, updated_at = datetime('now') WHERE id = ?",
                       (value, unit["id"]))
        elif kind in ("link_part", "unlink_part", "set_maintenance_info", "remove_maintenance_info"):
            unit = find_unit_by_number(db, str(op["unit"]))
            touched_units.add(unit["id"])
            if kind == "link_part":
                qty = op.get("quantity")
                db.execute("INSERT INTO equipment_catalog_items (equipment_id, catalog_item_id, quantity, "
                           "quantity_unit) VALUES (?, ?, ?, ?)",
                           (unit["id"], part_id_of(op), float(qty) if qty is not None else None,
                            _clean(op.get("quantity_unit"), 20)))
            elif kind == "unlink_part":
                db.execute("DELETE FROM equipment_catalog_items WHERE equipment_id = ? AND catalog_item_id = ?",
                           (unit["id"], int(op["part_id"])))
            elif kind == "set_maintenance_info":
                label = _clean(op["label"], 100)
                qty = op.get("quantity")
                vals = (_clean(op.get("value")), float(qty) if qty is not None else None,
                        _clean(op.get("quantity_unit"), 20))
                existing = db.execute("SELECT id FROM equipment_info_items WHERE equipment_id = ? AND "
                                      "label = ? COLLATE NOCASE", (unit["id"], label)).fetchone()
                if existing:
                    db.execute("UPDATE equipment_info_items SET value = ?, quantity = ?, quantity_unit = ? "
                               "WHERE id = ?", (*vals, existing["id"]))
                else:
                    db.execute("INSERT INTO equipment_info_items (equipment_id, label, value, quantity, "
                               "quantity_unit, sort_order) VALUES (?, ?, ?, ?, ?, ?)",
                               (unit["id"], label, *vals,
                                next_sort("equipment_info_items", "equipment_id", unit["id"])))
            else:
                db.execute("DELETE FROM equipment_info_items WHERE equipment_id = ? AND label = ? COLLATE NOCASE",
                           (unit["id"], _clean(op["label"], 100)))
    for unit_id in touched_units:
        db.execute("UPDATE equipment SET updated_at = datetime('now') WHERE id = ?", (unit_id,))
