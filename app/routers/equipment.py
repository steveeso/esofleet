import base64
import csv
import io
import json
import sqlite3
from datetime import date

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from .. import search
from ..db import get_db
from ..vpic import decode_vin, decode_vins_batch, is_valid_vin
from .auth import login_required, permission_required
from .catalog import get_linked_tree
from .comments import comments_for
from .departments import department_tree, descendant_ids

bp = Blueprint("equipment", __name__, url_prefix="/equipment")

# Columns the Equipment list search box looks in (tags are matched too, by
# a subquery). Matching ignores dashes and spaces; see app/search.py.
EQUIPMENT_LIST_SEARCH_COLUMNS = (
    "unit_number", "make", "model", "serial_number", "license_plate", "assigned_to",
    "common_name", "engine_serial_number",
)
# Columns the CSV export's search looks in (as before: no name or tags).
EQUIPMENT_EXPORT_SEARCH_COLUMNS = (
    "unit_number", "make", "model", "serial_number", "license_plate", "assigned_to",
    "engine_serial_number",
)

# Maps a sort key from the query string to a safe ORDER BY expression.
# Whitelisted so the value can be interpolated directly into SQL.
SORT_COLUMNS = {
    "unit": "unit_number",
    "equipment": "make, model, year",
    "serial": "serial_number IS NULL, serial_number",
    "registration": "license_plate IS NULL, license_plate",
    "meter": "meter_reading",
    "assigned": "assigned_to IS NULL, assigned_to",
    "status": "status",
}
DEFAULT_SORT = "unit"

FLEET_STATUSES = ["active", "repair_required", "urgent_repair_required", "out_of_service"]
# Retired units keep their records (and filter links, for reference) but are
# left out of every fleet-wide list -- dashboard, Equipment list and table,
# CSV export, Parts List unit counts -- and shown on the Retired Units page
# instead.
RETIRED = "retired"
STATUSES = FLEET_STATUSES + [RETIRED]
# How much it matters when a unit is down. NULL in the database means
# Standard, so units that predate the field need no backfill.
PRIORITIES = ["Critical", "High", "Standard"]
DEFAULT_PRIORITY = "Standard"
METER_TYPES = ["kilometers", "hours", "miles"]
FUEL_TYPES = ["gasoline", "diesel", "propane", "electric", "other"]
# Not enforced in the database — expected to grow over time.
EQUIPMENT_TYPES = [
    "Automotive Equipment", "Heavy Truck Equipment", "Trailers", "Heavy Equipment",
    "Mobile Machinery", "Generators / Powerpacks / Compressors", "Pump", "Boat",
]

# CSV imports of "Online"/"Offline" style status columns.
IMPORT_STATUS_ALIASES = {"online": "active", "offline": "out_of_service"}

# Door-decal / registration weights and tires, one GAWR and one tire size
# per axle (up to 4 axles). Plain text, e.g. "20,000 lb (9,072 kg)".
MAX_AXLES = 4
WEIGHT_AND_TIRE_FIELDS = [
    f for n in range(1, MAX_AXLES + 1) for f in (f"gawr_axle_{n}", f"tire_size_axle_{n}")
]

# Optional built-in fields — off by default, added/removed per equipment
# item the same way custom fields are. Order here is display order.
OPTIONAL_FIELDS = [
    "year", "serial_number", "license_plate", "plate_number", "fuel_type",
    "engine_size", "engine_configuration", "engine_serial_number", "factory_gvw", "licensed_gvw",
    *WEIGHT_AND_TIRE_FIELDS, "assigned_to", "notes",
]
OPTIONAL_FIELD_LABELS = {
    "year": "Year",
    "serial_number": "Serial number",
    "license_plate": "Registration number",
    "plate_number": "License plate",
    "fuel_type": "Fuel type",
    "engine_size": "Engine size",
    "engine_configuration": "Engine configuration",
    "engine_serial_number": "Engine serial number",
    "factory_gvw": "Factory GVW",
    "licensed_gvw": "Licensed GVW",
    **{f"gawr_axle_{n}": f"GAWR axle {n}" for n in range(1, MAX_AXLES + 1)},
    **{f"tire_size_axle_{n}": f"Tire size axle {n}" for n in range(1, MAX_AXLES + 1)},
    "assigned_to": "Assigned to",
    "notes": "Notes",
}

IMPORT_COLUMNS = [
    "unit_number", "equipment_type", "make", "model", "status",
    "meter_type", "meter_reading", "year", "serial_number",
    "license_plate", "fuel_type", "assigned_to", "notes",
]

# Export dumps every core column (raw stored values, not display labels) so
# it round-trips safely through re-import -- a superset of IMPORT_COLUMNS
# since plate_number didn't exist yet when that list was written.
EXPORT_COLUMNS = [
    "unit_number", "equipment_type", "make", "model", "year",
    "serial_number", "license_plate", "plate_number", "fuel_type",
    "engine_size", "engine_configuration", "engine_serial_number", "factory_gvw", "licensed_gvw",
    *WEIGHT_AND_TIRE_FIELDS,
    "meter_type", "meter_reading", "status", "assigned_to", "notes",
]


# Sort whitelist for the Equipment Table page -- every fixed column, unlike
# SORT_COLUMNS above which only covers what the compact Equipment list
# shows. Custom fields aren't included since they're ad-hoc per unit and
# don't form a consistent column across the whole fleet.
TABLE_SORT_COLUMNS = {
    "unit": "unit_number",
    "type": "equipment_type IS NULL, equipment_type",
    "equipment": "make, model, year",
    "serial": "serial_number IS NULL, serial_number",
    "registration": "license_plate IS NULL, license_plate",
    "plate": "plate_number IS NULL, plate_number",
    "fuel": "fuel_type IS NULL, fuel_type",
    "engine_size": "engine_size IS NULL, engine_size",
    "engine_configuration": "engine_configuration IS NULL, engine_configuration",
    "engine_serial": "engine_serial_number IS NULL, engine_serial_number",
    "factory_gvw": "factory_gvw IS NULL, factory_gvw",
    **{f: f"{f} IS NULL, {f}" for f in ["licensed_gvw", *WEIGHT_AND_TIRE_FIELDS]},
    "meter": "meter_reading",
    "status": "status",
    "assigned": "assigned_to IS NULL, assigned_to",
    "notes": "notes IS NULL, notes",
    "name": "common_name IS NULL OR common_name = '', common_name",
    # Critical, High, then Standard (NULL means Standard).
    "priority": "CASE priority WHEN 'Critical' THEN 0 WHEN 'High' THEN 1 ELSE 2 END",
    "category": "category IS NULL OR category = '', category COLLATE NOCASE",
    # Departments sort by name; nesting isn't reflected in the sort.
    "department": "department_id IS NULL, (SELECT name FROM departments d WHERE d.id = department_id) COLLATE NOCASE",
}
TABLE_DEFAULT_SORT = "unit"
# Units that belong to more than one type keep one main equipment_type and
# list the rest as "Additional type" custom fields; the table's Type filter
# matches either.
ADDITIONAL_TYPE_LABEL = "Additional type"


def _status_filter(query, params, status):
    """An explicit ?status= filter matches exactly (so status=retired still
    works, e.g. to export just the retired units); with no filter, retired
    units are left out like everywhere else in the fleet views."""
    if status:
        return query + " AND status = ?", params + [status]
    return query + " AND status != ?", params + [RETIRED]


@bp.route("/table")
@login_required
def table():
    """A flat, sortable, every-column view of the whole fleet -- same
    search-is-client-side/sort-is-a-server-side-reload split as the Parts
    List page. Custom per-unit fields aren't shown here (see the table's
    comment above); they still live on each unit's own detail page."""
    db = get_db()
    sort = request.args.get("sort", TABLE_DEFAULT_SORT)
    if sort not in TABLE_SORT_COLUMNS:
        sort = TABLE_DEFAULT_SORT
    direction = request.args.get("dir", "asc")
    if direction not in ("asc", "desc"):
        direction = "asc"

    items = db.execute(
        f"SELECT * FROM equipment WHERE status != ? ORDER BY {TABLE_SORT_COLUMNS[sort]} {direction.upper()}",
        (RETIRED,),
    ).fetchall()

    # Column picker and filters run in the browser (choices are saved there
    # too), so the page just needs each unit's groups and the option lists.
    extra_types = {}
    for row in db.execute(
        "SELECT equipment_id, TRIM(value) AS value FROM equipment_custom_fields"
        " WHERE label = ? COLLATE NOCASE AND TRIM(COALESCE(value, '')) != ''"
        " ORDER BY equipment_id, sort_order, id",
        (ADDITIONAL_TYPE_LABEL,),
    ):
        extra_types.setdefault(row["equipment_id"], []).append(row["value"])
    tags = {}
    for row in db.execute("SELECT equipment_id, tag FROM equipment_tags ORDER BY tag COLLATE NOCASE"):
        tags.setdefault(row["equipment_id"], []).append(row["tag"])

    departments = department_tree(db)
    dept_by_id = {d["id"]: d for d in departments}

    def _sorted_options(values, known):
        seen = {v for v in values if v}
        return [v for v in known if v in seen] + sorted(seen - set(known), key=str.lower)

    rows = []
    for item in items:
        dept = dept_by_id.get(item["department_id"])
        rows.append({
            "item": item,
            "types": [item["equipment_type"]] + [
                t for t in extra_types.get(item["id"], []) if t != item["equipment_type"]
            ],
            "extra_types": extra_types.get(item["id"], []),
            "tags": tags.get(item["id"], []),
            "department": dept,
            # The unit's department and every one it sits inside, so a
            # Public Works filter matches a unit in Water.
            "department_ids": (dept["ancestor_ids"] + [dept["id"]]) if dept else [],
        })

    options = {
        "type": _sorted_options([t for r in rows for t in r["types"]], EQUIPMENT_TYPES),
        "category": _sorted_options([i["category"] for i in items], []),
        "tag": sorted({t for r in rows for t in r["tags"]}, key=str.lower),
        "status": _sorted_options([i["status"] for i in items], FLEET_STATUSES),
        "fuel": _sorted_options([i["fuel_type"] for i in items], FUEL_TYPES),
    }
    has_blank = {
        "department": any(not r["department"] for r in rows),
        "category": any(not i["category"] for i in items),
        "fuel": any(not i["fuel_type"] for i in items),
        "tag": any(not r["tags"] for r in rows),
    }

    # Links from a unit's page or the Departments page (?department=3,
    # ?category=Pickup, ?type=Boat) replace the saved filters with just
    # that one; the page then saves it like any other filter change.
    preset = {}
    for key in ("department", "category", "type", "tag", "status", "fuel"):
        value = request.args.get(key, "").strip()
        if value:
            preset[key] = [value]

    return render_template(
        "equipment/table.html",
        rows=rows, items=items, sort=sort, dir=direction, q=request.args.get("q", ""),
        departments=departments, options=options, has_blank=has_blank, preset=preset,
        user_id=g.user["id"],
    )


@bp.route("/")
@login_required
def list_equipment():
    db = get_db()
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "")

    sort = request.args.get("sort", DEFAULT_SORT)
    if sort not in SORT_COLUMNS:
        sort = DEFAULT_SORT
    direction = request.args.get("dir", "asc")
    if direction not in ("asc", "desc"):
        direction = "asc"

    query = "SELECT * FROM equipment WHERE 1=1"
    params = []

    if q:
        clause, clause_params = search.match_any(EQUIPMENT_LIST_SEARCH_COLUMNS, q)
        tag_sql, tag_params = search.match("tag", q)
        query += f" AND ({clause} OR id IN (SELECT equipment_id FROM equipment_tags WHERE {tag_sql}))"
        params += clause_params + tag_params

    query, params = _status_filter(query, params, status)
    query += f" ORDER BY {SORT_COLUMNS[sort]} {direction.upper()}"

    items = db.execute(query, params).fetchall()

    return render_template(
        "equipment/list.html",
        items=items,
        q=q,
        status=status,
        statuses=FLEET_STATUSES,
        sort=sort,
        dir=direction,
    )


@bp.route("/export.csv")
@login_required
def export_csv():
    """Export the current search/status/sort view (same filters as the
    Equipment list page) as a CSV, one row per unit."""
    db = get_db()
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "")

    # Validated against TABLE_SORT_COLUMNS (a strict superset of SORT_COLUMNS)
    # so this link works whether it came from the compact Equipment list or
    # the full-width Equipment Table, regardless of which column was sorted.
    sort = request.args.get("sort", TABLE_DEFAULT_SORT)
    if sort not in TABLE_SORT_COLUMNS:
        sort = TABLE_DEFAULT_SORT
    direction = request.args.get("dir", "asc")
    if direction not in ("asc", "desc"):
        direction = "asc"

    query = "SELECT * FROM equipment WHERE 1=1"
    params = []

    if q:
        clause, clause_params = search.match_any(EQUIPMENT_EXPORT_SEARCH_COLUMNS, q)
        query += " AND " + clause
        params += clause_params

    query, params = _status_filter(query, params, status)
    query += f" ORDER BY {TABLE_SORT_COLUMNS[sort]} {direction.upper()}"
    items = db.execute(query, params).fetchall()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(EXPORT_COLUMNS)
    for item in items:
        writer.writerow([item[col] if item[col] is not None else "" for col in EXPORT_COLUMNS])

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=equipment_export.csv"},
    )


# Fields a VIN decode can ever suggest a value for -- the 3 core columns
# (only ever editable via the main equipment form otherwise) plus 3 of the
# optional fields. Factory GVW is left out on purpose: vPIC only knows the
# generic weight class, not the real rating. Labels reuse OPTIONAL_FIELD_LABELS where it applies.
VIN_DECODE_FIELD_LABELS = {
    "year": "Year", "make": "Make", "model": "Model",
    "engine_size": OPTIONAL_FIELD_LABELS["engine_size"],
    "engine_configuration": OPTIONAL_FIELD_LABELS["engine_configuration"],
    "fuel_type": OPTIONAL_FIELD_LABELS["fuel_type"],
}


def _decode_fields_for_item(item, decoded):
    """Turns one decode_vin()/decode_vins_batch()-shaped result into the
    review screen's per-field rows for a single unit -- skipping any field
    vPIC didn't suggest a value for, or where the suggestion already
    matches what's on file. Every remaining row defaults unchecked unless
    the current value is empty, so nothing overwrites without an explicit
    tick on the review screen."""
    rows = []
    for field, decoded_value in decoded.get("suggestions", {}).items():
        current_value = item[field]
        if field == "fuel_type":
            # Stored/compared lowercase, but should read as a normal word
            # like everywhere else fuel_type is displayed.
            if (current_value or None) == decoded_value:
                continue
            display_current = (current_value or "").capitalize() or None
            display_decoded = (decoded_value or "").capitalize()
        else:
            if current_value == decoded_value:
                continue
            display_current = current_value
            display_decoded = decoded_value
        rows.append({
            "field": field,
            "label": VIN_DECODE_FIELD_LABELS.get(field, field),
            "decoded": decoded_value,
            "display_current": display_current if display_current not in (None, "") else "—",
            "display_decoded": display_decoded,
            "checked_default": not current_value,
        })
    return rows


@bp.route("/<int:equipment_id>/decode-vin")
@permission_required("equipment.edit")
def decode_vin_review(equipment_id):
    item = _equipment_or_404(equipment_id)
    vin = (item["serial_number"] or "").strip()

    if not is_valid_vin(vin):
        flash("This unit's Serial Number isn't a 17-character VIN, so it can't be decoded.", "error")
        return redirect(url_for("equipment.detail", equipment_id=equipment_id))

    decoded = decode_vin(vin)
    if not decoded.get("ok"):
        flash(f"Couldn't reach NHTSA's vPIC service: {decoded.get('network_error')}", "error")
        return redirect(url_for("equipment.detail", equipment_id=equipment_id))

    fields = _decode_fields_for_item(item, decoded)
    if not fields and not decoded["has_error"]:
        flash("vPIC decoded this VIN, but every field it returned already matches what's on file.", "success")
        return redirect(url_for("equipment.detail", equipment_id=equipment_id))

    units = [{
        "equipment_id": equipment_id,
        "unit_number": item["unit_number"],
        "vin": vin,
        "has_error": decoded["has_error"],
        "error_code": decoded["error_code"],
        "error_text": decoded["error_text"],
        "fields": fields,
    }]
    payload = base64.b64encode(json.dumps(units).encode("utf-8")).decode("ascii")

    return render_template(
        "equipment/vin_decode_review.html",
        units=units, skipped_not_vin=[], skipped_errors=[], payload=payload,
        confirm_url=url_for("equipment.decode_vin_confirm"),
        back_url=url_for("equipment.detail", equipment_id=equipment_id),
    )


@bp.route("/decode-vins")
@permission_required("equipment.edit")
def decode_vins_batch_review():
    db = get_db()
    items = db.execute(
        "SELECT * FROM equipment WHERE status != ? ORDER BY unit_number", (RETIRED,)
    ).fetchall()

    eligible = []
    skipped_not_vin = []
    for item in items:
        vin = (item["serial_number"] or "").strip()
        if is_valid_vin(vin):
            eligible.append(item)
        else:
            skipped_not_vin.append({
                "unit_number": item["unit_number"],
                "value": item["serial_number"] or "(empty)",
            })

    if not eligible:
        flash("No units have a 17-character VIN in their Serial Number field.", "error")
        return redirect(url_for("equipment.list_equipment"))

    decoded_by_vin = decode_vins_batch([(item["serial_number"] or "").strip() for item in eligible])

    units = []
    skipped_errors = []
    already_current = 0
    for item in eligible:
        vin = (item["serial_number"] or "").strip()
        decoded = decoded_by_vin.get(vin)
        if decoded is None or not decoded.get("ok"):
            skipped_errors.append({
                "unit_number": item["unit_number"],
                "vin": vin,
                "reason": (decoded or {}).get("network_error") or "vPIC returned no data for this VIN.",
            })
            continue

        fields = _decode_fields_for_item(item, decoded)
        if not fields and not decoded["has_error"]:
            already_current += 1
            continue

        units.append({
            "equipment_id": item["id"],
            "unit_number": item["unit_number"],
            "vin": vin,
            "has_error": decoded["has_error"],
            "error_code": decoded["error_code"],
            "error_text": decoded["error_text"],
            "fields": fields,
        })

    if not units:
        flash(
            f"Decoded {len(eligible)} VIN{'' if len(eligible) == 1 else 's'} — "
            f"{already_current} already matched what's on file, nothing left to review.",
            "success",
        )
        return redirect(url_for("equipment.list_equipment"))

    payload = base64.b64encode(json.dumps(units).encode("utf-8")).decode("ascii")
    return render_template(
        "equipment/vin_decode_review.html",
        units=units, skipped_not_vin=skipped_not_vin, skipped_errors=skipped_errors,
        already_current=already_current, payload=payload,
        confirm_url=url_for("equipment.decode_vin_confirm"),
        back_url=url_for("equipment.list_equipment"),
    )


@bp.route("/decode-vin/confirm", methods=("POST",))
@permission_required("equipment.edit")
def decode_vin_confirm():
    try:
        units = json.loads(base64.b64decode(request.form.get("payload", "")).decode("utf-8"))
    except (ValueError, TypeError):
        flash("Something went wrong — try decoding again.", "error")
        return redirect(url_for("equipment.list_equipment"))

    db = get_db()
    applied_units = 0
    applied_fields = 0
    for unit in units:
        equipment_id = unit["equipment_id"]
        updates = {}
        for f in unit["fields"]:
            if request.form.get(f"apply__{equipment_id}__{f['field']}"):
                updates[f["field"]] = f["decoded"]
        if not updates:
            continue

        set_clause = ", ".join(f"{col} = ?" for col in updates)
        db.execute(
            f"UPDATE equipment SET {set_clause}, updated_at = datetime('now') WHERE id = ?",
            [*updates.values(), equipment_id],
        )
        for field in updates:
            if field in OPTIONAL_FIELDS:
                db.execute(
                    "INSERT OR IGNORE INTO equipment_enabled_fields (equipment_id, field_name) VALUES (?, ?)",
                    (equipment_id, field),
                )
        applied_units += 1
        applied_fields += len(updates)

    db.commit()

    if applied_fields:
        flash(
            f"Applied {applied_fields} field{'' if applied_fields == 1 else 's'} "
            f"across {applied_units} unit{'' if applied_units == 1 else 's'}.",
            "success",
        )
    else:
        flash("Nothing was checked, so nothing was changed.", "error")

    if len(units) == 1:
        return redirect(url_for("equipment.detail", equipment_id=units[0]["equipment_id"]))
    return redirect(url_for("equipment.list_equipment"))


def _normalize_header(name):
    return name.strip().lower().replace(" ", "_").replace("-", "_")


def _match_one_of(value, options):
    """Case-insensitive match of value against options; returns the
    canonically-cased option, or None if there's no match."""
    return next((o for o in options if o.lower() == value.lower()), None)


def _first(raw, *keys):
    """First non-empty value among raw[key] for each key, else ''."""
    for key in keys:
        value = raw.get(key, "")
        if value:
            return value
    return ""


def _parse_import_rows(csv_text, db):
    """Parse and validate equipment import CSV text. Returns a list of
    {line_no, data, info_items, custom_fields, errors, valid} dicts. Checks
    unit number / serial number uniqueness against both the database and
    the rest of the file, but doesn't write anything — safe to call
    repeatedly for preview.

    Recognizes both this app's own template headers (unit_number,
    equipment_type, make, ...) and a handful of common aliases (Name,
    Types, Manufacturer, VIN Number, ICBC Registration Number, ...) so a
    real-world export doesn't have to be reformatted first."""
    reader = csv.reader(io.StringIO(csv_text))
    try:
        header_row = next(reader)
    except StopIteration:
        return []
    headers = [_normalize_header(h) for h in header_row]

    existing_units = {
        row["unit_number"].lower() for row in db.execute("SELECT unit_number FROM equipment")
    }
    existing_serials = {
        row["serial_number"].lower()
        for row in db.execute("SELECT serial_number FROM equipment WHERE serial_number IS NOT NULL")
    }
    seen_units = set()
    seen_serials = set()

    rows = []
    for line_no, raw_cells in enumerate(reader, start=2):  # header is line 1
        if not any(cell.strip() for cell in raw_cells):
            continue
        raw = dict(zip(headers, [c.strip() for c in raw_cells]))
        errors = []
        data = {}
        info_items = []
        custom_fields = []

        unit_number = _first(raw, "unit_number", "name")
        if not unit_number:
            errors.append("Unit number is required.")
        elif unit_number.lower() in existing_units:
            errors.append(f"Unit number '{unit_number}' already exists.")
        elif unit_number.lower() in seen_units:
            errors.append(f"Unit number '{unit_number}' is duplicated in this file.")
        else:
            seen_units.add(unit_number.lower())
        data["unit_number"] = unit_number

        type_raw = _first(raw, "equipment_type", "types", "type")
        type_parts = [t.strip() for t in type_raw.split("|") if t.strip()]
        equipment_type = type_parts[0] if type_parts else ""
        matched_type = _match_one_of(equipment_type, EQUIPMENT_TYPES) if equipment_type else None
        if not equipment_type:
            errors.append("Equipment type is required.")
        elif not matched_type:
            errors.append(f"Equipment type '{equipment_type}' isn't one of: {', '.join(EQUIPMENT_TYPES)}.")
        data["equipment_type"] = matched_type or equipment_type
        for extra_type in type_parts[1:]:
            custom_fields.append({"label": "Additional type", "value": extra_type})

        data["make"] = _first(raw, "make", "manufacturer")

        data["model"] = raw.get("model", "")

        status_raw = raw.get("status", "")
        if status_raw:
            matched_status = _match_one_of(status_raw, STATUSES)
            if not matched_status:
                alias = IMPORT_STATUS_ALIASES.get(status_raw.lower())
                matched_status = _match_one_of(alias, STATUSES) if alias else None
            if not matched_status:
                errors.append(f"Status '{status_raw}' isn't one of: {', '.join(STATUSES)}.")
            data["status"] = matched_status or "active"
        else:
            data["status"] = "active"

        meter_type_raw = raw.get("meter_type", "")
        if meter_type_raw:
            matched_meter = _match_one_of(meter_type_raw, METER_TYPES)
            if not matched_meter:
                errors.append(f"Meter type '{meter_type_raw}' isn't one of: {', '.join(METER_TYPES)}.")
            data["meter_type"] = matched_meter or "kilometers"
        else:
            data["meter_type"] = "kilometers"

        meter_reading_raw = raw.get("meter_reading", "")
        if meter_reading_raw:
            try:
                data["meter_reading"] = int(float(meter_reading_raw))
                if data["meter_reading"] < 0:
                    errors.append("Meter reading can't be negative.")
            except ValueError:
                errors.append(f"Meter reading '{meter_reading_raw}' isn't a number.")
                data["meter_reading"] = 0
        else:
            data["meter_reading"] = 0

        year_raw = raw.get("year", "")
        if year_raw:
            try:
                data["year"] = int(year_raw)
            except ValueError:
                errors.append(f"Year '{year_raw}' isn't a number.")
                data["year"] = None
        else:
            data["year"] = None

        # VIN Number (if present) is treated as the primary serial number;
        # a file's own separate "Serial Number" column becomes a custom
        # field when it's present and differs, rather than being dropped.
        vin_value = _first(raw, "vin_number", "vin").upper()
        plain_serial_value = raw.get("serial_number", "").upper()
        if vin_value:
            serial_number = vin_value
            if plain_serial_value and plain_serial_value != serial_number:
                custom_fields.append({"label": "Additional serial number", "value": plain_serial_value})
        else:
            serial_number = plain_serial_value

        if serial_number:
            if serial_number.lower() in existing_serials:
                errors.append(f"Serial number '{serial_number}' already exists.")
            elif serial_number.lower() in seen_serials:
                errors.append(f"Serial number '{serial_number}' is duplicated in this file.")
            else:
                seen_serials.add(serial_number.lower())
            data["serial_number"] = serial_number
        else:
            data["serial_number"] = None

        data["license_plate"] = _first(raw, "license_plate", "icbc_registration_number", "registration_number") or None

        fuel_raw = raw.get("fuel_type", "")
        if fuel_raw:
            matched_fuel = _match_one_of(fuel_raw, FUEL_TYPES)
            if not matched_fuel:
                errors.append(f"Fuel type '{fuel_raw}' isn't one of: {', '.join(FUEL_TYPES)}.")
            data["fuel_type"] = matched_fuel
        else:
            data["fuel_type"] = None

        data["assigned_to"] = raw.get("assigned_to", "") or None
        data["notes"] = _first(raw, "notes", "description") or None

        maintenance_info = raw.get("maintenance_info", "")
        if maintenance_info:
            info_items.append({"label": "Maintenance info", "value": maintenance_info})

        rows.append({
            "line_no": line_no, "data": data, "info_items": info_items,
            "custom_fields": custom_fields, "errors": errors, "valid": not errors,
        })

    return rows


@bp.route("/import")
@permission_required("equipment.import")
def import_form():
    return render_template("equipment/import.html", equipment_types=EQUIPMENT_TYPES)


@bp.route("/import/template")
@login_required
def import_template():
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(IMPORT_COLUMNS)
    writer.writerow([
        "UNIT-101", "Pickup Truck", "Ford", "F-150", "active", "kilometers",
        "12000", "2023", "1FTFW1E5XPFA12345", "ABC1234", "gasoline",
        "J. Smith", "Example row — delete before importing",
    ])
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=equipment_import_template.csv"},
    )


@bp.route("/import", methods=("POST",))
@permission_required("equipment.import")
def import_preview():
    file = request.files.get("csv_file")
    if not file or not file.filename:
        flash("Choose a CSV file to import.", "error")
        return redirect(url_for("equipment.import_form"))

    try:
        csv_text = file.read().decode("utf-8-sig")
    except UnicodeDecodeError:
        flash("Couldn't read that file — make sure it's a plain CSV (UTF-8).", "error")
        return redirect(url_for("equipment.import_form"))

    rows = _parse_import_rows(csv_text, get_db())
    if not rows:
        flash("No data rows found in that file.", "error")
        return redirect(url_for("equipment.import_form"))

    valid_count = sum(1 for r in rows if r["valid"])
    return render_template(
        "equipment/import_preview.html", rows=rows, csv_text=csv_text, valid_count=valid_count,
    )


@bp.route("/import/confirm", methods=("POST",))
@permission_required("equipment.import")
def import_confirm():
    csv_text = request.form.get("csv_text", "")
    db = get_db()
    rows = _parse_import_rows(csv_text, db)

    imported = 0
    for row in rows:
        if not row["valid"]:
            continue
        data = row["data"]
        try:
            cur = db.execute(
                """INSERT INTO equipment
                   (unit_number, equipment_type, make, model, year, serial_number,
                    license_plate, fuel_type, meter_type, status, assigned_to, notes,
                    status_changed_at, status_changed_by)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), ?)""",
                (
                    data["unit_number"], data["equipment_type"], data["make"], data["model"],
                    data["year"], data["serial_number"], data["license_plate"],
                    data["fuel_type"], data["meter_type"], data["status"],
                    data["assigned_to"], data["notes"], _current_username(),
                ),
            )
            equipment_id = cur.lastrowid
            record_meter_reading(db, equipment_id, data["meter_reading"], date.today().isoformat())
            for field in OPTIONAL_FIELDS:
                if data.get(field):
                    db.execute(
                        "INSERT OR IGNORE INTO equipment_enabled_fields (equipment_id, field_name) VALUES (?, ?)",
                        (equipment_id, field),
                    )
            for item in row["info_items"]:
                db.execute(
                    "INSERT INTO equipment_info_items (equipment_id, label, value) VALUES (?, ?, ?)",
                    (equipment_id, item["label"], item["value"]),
                )
            for field in row["custom_fields"]:
                db.execute(
                    "INSERT INTO equipment_custom_fields (equipment_id, label, value) VALUES (?, ?, ?)",
                    (equipment_id, field["label"], field["value"]),
                )
            imported += 1
        except sqlite3.IntegrityError:
            continue

    db.commit()
    skipped = len(rows) - imported
    if skipped:
        flash(
            f"Imported {imported} item{'' if imported == 1 else 's'}, "
            f"skipped {skipped} row{'' if skipped == 1 else 's'} with errors.",
            "success" if imported else "error",
        )
    else:
        flash(f"Imported {imported} item{'' if imported == 1 else 's'}.", "success")
    return redirect(url_for("equipment.list_equipment"))


def _equipment_or_404(equipment_id):
    db = get_db()
    item = db.execute("SELECT * FROM equipment WHERE id = ?", (equipment_id,)).fetchone()
    if item is None:
        abort(404)
    return item


def _custom_fields_for(db, equipment_id):
    return db.execute(
        "SELECT * FROM equipment_custom_fields WHERE equipment_id = ? ORDER BY sort_order, label",
        (equipment_id,),
    ).fetchall()


def _enabled_fields_for(db, equipment_id):
    rows = db.execute(
        "SELECT field_name FROM equipment_enabled_fields WHERE equipment_id = ?", (equipment_id,)
    ).fetchall()
    return {row["field_name"] for row in rows}


def _info_items_for(db, equipment_id):
    return db.execute(
        "SELECT * FROM equipment_info_items WHERE equipment_id = ? ORDER BY sort_order, label",
        (equipment_id,),
    ).fetchall()


def tags_for(db, equipment_id):
    return [
        r["tag"] for r in db.execute(
            "SELECT tag FROM equipment_tags WHERE equipment_id = ? ORDER BY tag COLLATE NOCASE",
            (equipment_id,),
        )
    ]


def _parse_tags(text):
    """"vac, Fire ,, FIRE" -> ["vac", "Fire"]: comma-separated, trimmed,
    blanks and case-insensitive repeats dropped, order kept."""
    out, seen = [], set()
    for part in (text or "").split(","):
        tag = " ".join(part.split())
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            out.append(tag)
    return out


def _save_tags(db, equipment_id, tags):
    db.execute("DELETE FROM equipment_tags WHERE equipment_id = ?", (equipment_id,))
    for tag in tags:
        db.execute(
            "INSERT OR IGNORE INTO equipment_tags (equipment_id, tag) VALUES (?, ?)",
            (equipment_id, tag),
        )


def _current_username():
    return g.user["username"] if getattr(g, "user", None) is not None else None


def set_unit_status(db, equipment_id, status):
    """Change a unit's status and silently stamp when and by whom, so
    "days down" can be counted later. A no-op (no new stamp) if the status
    isn't actually changing. Returns True if it changed. Doesn't commit."""
    row = db.execute("SELECT status FROM equipment WHERE id = ?", (equipment_id,)).fetchone()
    if row is None or row["status"] == status:
        return False
    db.execute(
        """UPDATE equipment SET status = ?, status_changed_at = datetime('now'),
               status_changed_by = ?, updated_at = datetime('now')
           WHERE id = ?""",
        (status, _current_username(), equipment_id),
    )
    return True


def record_meter_reading(db, equipment_id, reading, recorded_at, notes=None):
    """Insert a timestamped meter-history point and resync equipment.meter_reading
    to whichever recorded reading is chronologically most recent — so a
    backdated entry never clobbers a newer current value, but a same-day
    correction (last one wins) or a genuinely new high point always does."""
    db.execute(
        "INSERT INTO equipment_meter_readings (equipment_id, reading, recorded_at, notes) VALUES (?, ?, ?, ?)",
        (equipment_id, reading, recorded_at, notes),
    )
    latest = db.execute(
        """SELECT reading FROM equipment_meter_readings
           WHERE equipment_id = ?
           ORDER BY recorded_at DESC, id DESC
           LIMIT 1""",
        (equipment_id,),
    ).fetchone()
    db.execute(
        "UPDATE equipment SET meter_reading = ?, updated_at = datetime('now') WHERE id = ?",
        (latest["reading"], equipment_id),
    )


def _resync_meter_reading(db, equipment_id):
    """Recompute equipment.meter_reading after a history row was deleted."""
    latest = db.execute(
        """SELECT reading FROM equipment_meter_readings
           WHERE equipment_id = ?
           ORDER BY recorded_at DESC, id DESC
           LIMIT 1""",
        (equipment_id,),
    ).fetchone()
    db.execute(
        "UPDATE equipment SET meter_reading = ?, updated_at = datetime('now') WHERE id = ?",
        (latest["reading"] if latest else 0, equipment_id),
    )


def _meter_chart(readings):
    """Build simple SVG chart points (oldest to newest) from meter-history
    rows, scaled into a fixed viewBox. Returns None with fewer than 2 points."""
    if len(readings) < 2:
        return None
    values = [r["reading"] for r in readings]
    lo, hi = min(values), max(values)
    span = hi - lo or 1
    width, height, pad = 320, 90, 8
    n = len(readings)
    points = []
    for i, r in enumerate(readings):
        x = pad + (width - 2 * pad) * (i / (n - 1))
        y = height - pad - (height - 2 * pad) * ((r["reading"] - lo) / span)
        points.append({"x": round(x, 1), "y": round(y, 1), "reading": r["reading"], "recorded_at": r["recorded_at"]})
    return {
        "points": points,
        "polyline": " ".join(f"{p['x']},{p['y']}" for p in points),
        "width": width,
        "height": height,
        "min": lo,
        "max": hi,
    }


@bp.route("/retired")
@login_required
def retired():
    """Every retired unit with the filters it was linked to, so an old
    unit's parts can still be looked up after it's gone from the fleet
    views."""
    db = get_db()
    units = db.execute(
        "SELECT * FROM equipment WHERE status = ? ORDER BY unit_number", (RETIRED,)
    ).fetchall()

    parts_by_unit = {}
    if units:
        unit_ids = [u["id"] for u in units]
        placeholders = ",".join("?" * len(unit_ids))
        rows = db.execute(
            f"""SELECT equipment_catalog_items.equipment_id AS equipment_id,
                       catalog_items.id AS item_id, catalog_items.value AS value,
                       catalog_items.label AS label, catalog_categories.name AS category
                FROM equipment_catalog_items
                JOIN catalog_items ON catalog_items.id = equipment_catalog_items.catalog_item_id
                JOIN catalog_categories ON catalog_categories.id = catalog_items.category_id
                WHERE equipment_catalog_items.equipment_id IN ({placeholders})
                ORDER BY catalog_categories.sort_order, catalog_categories.name, catalog_items.value""",
            unit_ids,
        ).fetchall()
        for row in rows:
            parts_by_unit.setdefault(row["equipment_id"], []).append(row)

    return render_template("equipment/retired.html", units=units, parts_by_unit=parts_by_unit)


@bp.route("/<int:equipment_id>")
@login_required
def detail(equipment_id):
    item = _equipment_or_404(equipment_id)
    db = get_db()
    records = db.execute(
        """SELECT * FROM maintenance_records
           WHERE equipment_id = ?
           ORDER BY service_date DESC, id DESC""",
        (equipment_id,),
    ).fetchall()
    custom_fields = _custom_fields_for(db, equipment_id)
    enabled_fields = _enabled_fields_for(db, equipment_id)
    info_items = _info_items_for(db, equipment_id)
    categories, items_by_category, alternates_by_item, other_equipment_by_item, _linked_ids = get_linked_tree(db, equipment_id)
    meter_readings = db.execute(
        """SELECT * FROM equipment_meter_readings
           WHERE equipment_id = ?
           ORDER BY recorded_at, id""",
        (equipment_id,),
    ).fetchall()
    return render_template(
        "equipment/detail.html",
        item=item,
        tags=tags_for(db, equipment_id),
        records=records,
        custom_fields=custom_fields,
        enabled_fields=enabled_fields,
        optional_field_labels=OPTIONAL_FIELD_LABELS,
        weight_fields=["licensed_gvw", *WEIGHT_AND_TIRE_FIELDS],
        categories=categories,
        items_by_category=items_by_category,
        alternates_by_item=alternates_by_item,
        other_equipment_by_item=other_equipment_by_item,
        info_items=info_items,
        meter_readings=list(reversed(meter_readings)),
        meter_chart=_meter_chart(meter_readings),
        comments=comments_for(db, equipment_id=equipment_id),
        board_jobs=_board_jobs(db, equipment_id),
        department_path=next(
            (d["path"] for d in department_tree(db) if d["id"] == item["department_id"]), None
        ),
    )


def _board_jobs(db, equipment_id):
    # Imported here: the whiteboard module imports from this one.
    from .whiteboard import open_jobs_for_unit
    return open_jobs_for_unit(db, equipment_id)


def _read_equipment_form(form):
    """Only the fixed fields that are always present. The optional
    built-in fields are no longer part of this form — each is its own
    field with its own edit/remove actions (see edit_optional_field)."""
    return {
        "unit_number": form["unit_number"].strip(),
        "equipment_type": form.get("equipment_type", "").strip() or None,
        "make": form["make"].strip(),
        "model": form["model"].strip(),
        "status": form.get("status", "active"),
        "meter_type": form.get("meter_type") if form.get("meter_type") in METER_TYPES else "kilometers",
        "meter_reading": form.get("meter_reading") or 0,
        "common_name": " ".join(form.get("common_name", "").split()) or None,
        "tags_text": form.get("tags", ""),
        # Standard is stored as NULL, same as a unit that predates the field.
        "priority": form.get("priority") if form.get("priority") in ("Critical", "High") else None,
        "department_id": _department_id_from_form(form.get("department_id")),
        "category": " ".join(form.get("category", "").split()) or None,
    }


def _department_id_from_form(raw):
    try:
        department_id = int(raw)
    except (TypeError, ValueError):
        return None
    row = get_db().execute("SELECT id FROM departments WHERE id = ?", (department_id,)).fetchone()
    return row["id"] if row else None


def _category_options(db):
    """Categories already in use, for the form's suggestions and the
    Equipment Table filter. Free text, like equipment type's list grows."""
    return [r[0] for r in db.execute(
        "SELECT DISTINCT category FROM equipment WHERE category IS NOT NULL AND category != ''"
        " ORDER BY category COLLATE NOCASE"
    )]


def _form_lists(db):
    return {"departments": department_tree(db), "categories": _category_options(db)}


@bp.route("/new", methods=("GET", "POST"))
@permission_required("equipment.edit")
def new():
    if request.method == "POST":
        data = _read_equipment_form(request.form)
        error = None
        if not data["unit_number"] or not data["make"] or not data["model"] or not data["equipment_type"]:
            error = "Unit number, equipment type, make, and model are required."

        if error is None:
            db = get_db()
            try:
                cur = db.execute(
                    """INSERT INTO equipment
                       (unit_number, equipment_type, make, model, meter_type, status,
                        common_name, priority, department_id, category,
                        status_changed_at, status_changed_by)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), ?)""",
                    (
                        data["unit_number"], data["equipment_type"], data["make"], data["model"],
                        data["meter_type"], data["status"], data["common_name"], data["priority"],
                        data["department_id"], data["category"], _current_username(),
                    ),
                )
                _save_tags(db, cur.lastrowid, _parse_tags(data["tags_text"]))
                record_meter_reading(
                    db, cur.lastrowid, int(data["meter_reading"] or 0), date.today().isoformat()
                )
                db.commit()
                flash(f"Added {data['unit_number']}.", "success")
                return redirect(url_for("equipment.detail", equipment_id=cur.lastrowid))
            except sqlite3.IntegrityError:
                error = "Equipment with that unit number already exists."

        flash(error, "error")
        return render_template(
            "equipment/form.html", item=data, statuses=STATUSES, custom_fields=[],
            enabled_fields=set(), optional_fields=OPTIONAL_FIELDS, optional_field_labels=OPTIONAL_FIELD_LABELS,
            meter_types=METER_TYPES, fuel_types=FUEL_TYPES, equipment_types=EQUIPMENT_TYPES, priorities=PRIORITIES, mode="new",
            **_form_lists(get_db()),
        )

    return render_template(
        "equipment/form.html", item={}, statuses=STATUSES, custom_fields=[],
        enabled_fields=set(), optional_fields=OPTIONAL_FIELDS, optional_field_labels=OPTIONAL_FIELD_LABELS,
        meter_types=METER_TYPES, fuel_types=FUEL_TYPES, equipment_types=EQUIPMENT_TYPES, priorities=PRIORITIES, mode="new",
        **_form_lists(get_db()),
    )


@bp.route("/<int:equipment_id>/edit", methods=("GET", "POST"))
@permission_required("equipment.edit")
def edit(equipment_id):
    item = _equipment_or_404(equipment_id)
    db = get_db()
    custom_fields = _custom_fields_for(db, equipment_id)
    enabled_fields = _enabled_fields_for(db, equipment_id)

    if request.method == "POST":
        data = _read_equipment_form(request.form)
        error = None
        if not data["unit_number"] or not data["make"] or not data["model"] or not data["equipment_type"]:
            error = "Unit number, equipment type, make, and model are required."

        if error is None:
            try:
                db.execute(
                    """UPDATE equipment SET
                        unit_number=?, equipment_type=?, make=?, model=?, meter_type=?,
                        common_name=?, priority=?, department_id=?, category=?,
                        updated_at=datetime('now')
                       WHERE id=?""",
                    (
                        data["unit_number"], data["equipment_type"], data["make"], data["model"],
                        data["meter_type"], data["common_name"], data["priority"],
                        data["department_id"], data["category"], equipment_id,
                    ),
                )
                set_unit_status(db, equipment_id, data["status"])
                _save_tags(db, equipment_id, _parse_tags(data["tags_text"]))
                new_reading = int(data["meter_reading"] or 0)
                if new_reading != item["meter_reading"]:
                    record_meter_reading(db, equipment_id, new_reading, date.today().isoformat())
                db.commit()
                flash(f"Updated {data['unit_number']}.", "success")
                return redirect(url_for("equipment.detail", equipment_id=equipment_id))
            except sqlite3.IntegrityError:
                error = "Equipment with that unit number already exists."

        flash(error, "error")
        data["id"] = equipment_id
        return render_template(
            "equipment/form.html", item=data, statuses=STATUSES, custom_fields=custom_fields,
            enabled_fields=enabled_fields, optional_fields=OPTIONAL_FIELDS, optional_field_labels=OPTIONAL_FIELD_LABELS,
            meter_types=METER_TYPES, fuel_types=FUEL_TYPES, equipment_types=EQUIPMENT_TYPES, priorities=PRIORITIES, mode="edit",
            **_form_lists(db),
        )

    item = dict(item)
    item["tags_text"] = ", ".join(tags_for(db, equipment_id))
    return render_template(
        "equipment/form.html", item=item, statuses=STATUSES, custom_fields=custom_fields,
        enabled_fields=enabled_fields, optional_fields=OPTIONAL_FIELDS, optional_field_labels=OPTIONAL_FIELD_LABELS,
        meter_types=METER_TYPES, fuel_types=FUEL_TYPES, equipment_types=EQUIPMENT_TYPES, priorities=PRIORITIES, mode="edit",
        **_form_lists(db),
    )


@bp.route("/<int:equipment_id>/delete", methods=("POST",))
@permission_required("equipment.delete")
def delete(equipment_id):
    item = _equipment_or_404(equipment_id)
    db = get_db()
    db.execute("DELETE FROM equipment WHERE id = ?", (equipment_id,))
    db.commit()
    flash(f"Removed {item['unit_number']}.", "success")
    return redirect(url_for("equipment.list_equipment"))


@bp.route("/<int:equipment_id>/fields/<int:field_id>/edit", methods=("POST",))
@permission_required("equipment.edit")
def edit_field(equipment_id, field_id):
    _equipment_or_404(equipment_id)
    db = get_db()
    label = request.form.get("label", "").strip()
    value = request.form.get("value", "").strip() or None

    if label:
        db.execute(
            "UPDATE equipment_custom_fields SET label=?, value=? WHERE id=? AND equipment_id=?",
            (label, value, field_id, equipment_id),
        )
        db.commit()
        flash("Field updated.", "success")
    else:
        flash("A field label is required.", "error")

    return redirect(url_for("equipment.edit", equipment_id=equipment_id))


@bp.route("/<int:equipment_id>/fields/<int:field_id>/delete", methods=("POST",))
@permission_required("equipment.edit")
def delete_field(equipment_id, field_id):
    _equipment_or_404(equipment_id)
    db = get_db()
    db.execute(
        "DELETE FROM equipment_custom_fields WHERE id = ? AND equipment_id = ?",
        (field_id, equipment_id),
    )
    db.commit()
    flash("Field removed.", "success")
    return redirect(url_for("equipment.edit", equipment_id=equipment_id))


@bp.route("/<int:equipment_id>/fields/add", methods=("POST",))
@permission_required("equipment.edit")
def add_field(equipment_id):
    """One combined 'add a field' action: either turns on one of the known
    optional fields, or creates a new custom field — so both live behind a
    single picker in the UI. A typed custom_label always wins over whatever
    the built-in-field dropdown happens to be set to, so it doesn't matter
    whether the user picked "Create new field…" first or just started typing."""
    _equipment_or_404(equipment_id)
    db = get_db()
    field_name = request.form.get("field_name", "")
    custom_label = request.form.get("custom_label", "").strip()

    if custom_label or field_name == "custom":
        label = custom_label
        value = request.form.get("custom_value", "").strip() or None
        if label:
            db.execute(
                "INSERT INTO equipment_custom_fields (equipment_id, label, value) VALUES (?, ?, ?)",
                (equipment_id, label, value),
            )
            db.commit()
            flash(f"Added field {label}.", "success")
        else:
            flash("A name is required for a custom field.", "error")
    elif field_name in OPTIONAL_FIELDS:
        db.execute(
            "INSERT OR IGNORE INTO equipment_enabled_fields (equipment_id, field_name) VALUES (?, ?)",
            (equipment_id, field_name),
        )
        db.commit()
        flash(f"Added {OPTIONAL_FIELD_LABELS[field_name]}.", "success")
    else:
        flash("Choose a field to add.", "error")

    return redirect(url_for("equipment.edit", equipment_id=equipment_id))


@bp.route("/<int:equipment_id>/optional-fields/<field_name>/edit", methods=("POST",))
@permission_required("equipment.edit")
def edit_optional_field(equipment_id, field_name):
    _equipment_or_404(equipment_id)
    if field_name not in OPTIONAL_FIELDS:
        abort(404)
    db = get_db()
    raw = request.form.get("value", "").strip()

    if field_name in ("serial_number", "engine_serial_number"):
        value = raw.upper() or None
    elif field_name == "fuel_type":
        value = raw if raw in FUEL_TYPES else None
    else:
        value = raw or None

    try:
        db.execute(
            f"UPDATE equipment SET {field_name} = ?, updated_at = datetime('now') WHERE id = ?",
            (value, equipment_id),
        )
        db.commit()
        flash(f"Updated {OPTIONAL_FIELD_LABELS[field_name]}.", "success")
    except sqlite3.IntegrityError:
        flash(f"That {OPTIONAL_FIELD_LABELS[field_name].lower()} is already in use.", "error")

    return redirect(url_for("equipment.edit", equipment_id=equipment_id))


@bp.route("/<int:equipment_id>/optional-fields/<field_name>/remove", methods=("POST",))
@permission_required("equipment.edit")
def remove_optional_field(equipment_id, field_name):
    _equipment_or_404(equipment_id)
    if field_name not in OPTIONAL_FIELDS:
        abort(404)
    db = get_db()
    db.execute(
        "DELETE FROM equipment_enabled_fields WHERE equipment_id = ? AND field_name = ?",
        (equipment_id, field_name),
    )
    db.execute(f"UPDATE equipment SET {field_name} = NULL WHERE id = ?", (equipment_id,))
    db.commit()
    flash(f"Removed {OPTIONAL_FIELD_LABELS[field_name]}.", "success")
    return redirect(url_for("equipment.edit", equipment_id=equipment_id))


@bp.route("/<int:equipment_id>/meter/new", methods=("GET", "POST"))
@permission_required("equipment.edit")
def new_meter_reading(equipment_id):
    item = _equipment_or_404(equipment_id)

    if request.method == "POST":
        reading = request.form.get("reading")
        recorded_at = request.form.get("recorded_at") or date.today().isoformat()
        notes = request.form.get("notes", "").strip() or None
        error = None if reading else "A reading is required."

        if error is None:
            db = get_db()
            record_meter_reading(db, equipment_id, int(reading), recorded_at, notes)
            db.commit()
            flash("Meter reading logged.", "success")
            return redirect(url_for("equipment.detail", equipment_id=equipment_id, _anchor="meter-history"))

        flash(error, "error")
        return render_template(
            "equipment/meter_form.html", item=item,
            reading=reading, recorded_at=recorded_at, notes=notes or "",
        )

    return render_template(
        "equipment/meter_form.html", item=item,
        reading=item["meter_reading"], recorded_at=date.today().isoformat(), notes="",
    )


@bp.route("/<int:equipment_id>/meter/<int:reading_id>/delete", methods=("POST",))
@permission_required("equipment.delete")
def delete_meter_reading(equipment_id, reading_id):
    _equipment_or_404(equipment_id)
    db = get_db()
    db.execute(
        "DELETE FROM equipment_meter_readings WHERE id = ? AND equipment_id = ?",
        (reading_id, equipment_id),
    )
    _resync_meter_reading(db, equipment_id)
    db.commit()
    flash("Meter reading removed.", "success")
    return redirect(url_for("equipment.detail", equipment_id=equipment_id, _anchor="meter-history"))


def _parse_quantity(form):
    raw = form.get("quantity", "").strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _parse_quantity_unit(form):
    return form.get("quantity_unit", "").strip() or None


@bp.route("/<int:equipment_id>/info/link", methods=("GET", "POST"))
@permission_required("equipment.edit")
def link_catalog_item(equipment_id):
    item = _equipment_or_404(equipment_id)
    db = get_db()

    if request.method == "POST":
        action = request.form.get("action")
        quantity = _parse_quantity(request.form)
        quantity_unit = _parse_quantity_unit(request.form)

        if action == "link_existing":
            catalog_item_id = request.form.get("catalog_item_id")
            if catalog_item_id:
                db.execute(
                    """INSERT OR IGNORE INTO equipment_catalog_items
                       (equipment_id, catalog_item_id, quantity, quantity_unit) VALUES (?, ?, ?, ?)""",
                    (equipment_id, catalog_item_id, quantity, quantity_unit),
                )
                db.commit()
                flash("Linked.", "success")
                return redirect(url_for("equipment.detail", equipment_id=equipment_id, _anchor="maintenance-info"))
            flash("Choose an item to link.", "error")

        else:
            category_id = request.form.get("category_id") or None
            new_category_name = request.form.get("new_category_name", "").strip()
            label = request.form.get("label", "").strip()
            value = request.form.get("value", "").strip() or None
            notes = request.form.get("notes", "").strip() or None
            error = None

            if not label:
                error = "Label is required."
            elif not category_id and not new_category_name:
                error = "Choose a category or name a new one."

            if error is None:
                try:
                    if new_category_name:
                        cur = db.execute(
                            "INSERT INTO catalog_categories (name) VALUES (?)", (new_category_name,)
                        )
                        category_id = cur.lastrowid
                    cur = db.execute(
                        "INSERT INTO catalog_items (category_id, label, value, notes) VALUES (?, ?, ?, ?)",
                        (category_id, label, value, notes),
                    )
                    new_item_id = cur.lastrowid
                    db.execute(
                        """INSERT OR IGNORE INTO equipment_catalog_items
                           (equipment_id, catalog_item_id, quantity, quantity_unit) VALUES (?, ?, ?, ?)""",
                        (equipment_id, new_item_id, quantity, quantity_unit),
                    )
                    db.commit()
                    flash(f"Added {label} to the catalog and linked it.", "success")
                    warning = search.duplicate_warning(
                        db, value, context_item_id=new_item_id, exclude_item_id=new_item_id,
                    )
                    if warning:
                        flash(warning, "warning")
                    return redirect(url_for("equipment.detail", equipment_id=equipment_id, _anchor="maintenance-info"))
                except sqlite3.IntegrityError:
                    error = "A category with that name already exists."

            flash(error, "error")

    categories = db.execute("SELECT * FROM catalog_categories ORDER BY sort_order, name").fetchall()
    _cats, _items_by_cat, _alts, _other_equip, linked_ids = get_linked_tree(db, equipment_id)
    all_items = db.execute(
        "SELECT * FROM catalog_items ORDER BY category_id, sort_order, label"
    ).fetchall()
    linkable_by_category = {}
    for row in all_items:
        if row["id"] not in linked_ids:
            linkable_by_category.setdefault(row["category_id"], []).append(row)

    linkable_ids = [row["id"] for row in all_items if row["id"] not in linked_ids]
    alternates_by_item = {}
    if linkable_ids:
        placeholders = ",".join("?" * len(linkable_ids))
        for row in db.execute(
            f"""SELECT catalog_item_id, value FROM catalog_item_alternates
                WHERE catalog_item_id IN ({placeholders})""",
            linkable_ids,
        ):
            alternates_by_item.setdefault(row["catalog_item_id"], []).append(row["value"])

    return render_template(
        "equipment/link_catalog_item.html",
        item=item, categories=categories, linkable_by_category=linkable_by_category,
        alternates_by_item=alternates_by_item,
    )


@bp.route("/<int:equipment_id>/info/links/<int:catalog_item_id>/quantity", methods=("POST",))
@permission_required("equipment.edit")
def set_link_quantity(equipment_id, catalog_item_id):
    _equipment_or_404(equipment_id)
    db = get_db()
    quantity = _parse_quantity(request.form)
    quantity_unit = _parse_quantity_unit(request.form)
    db.execute(
        """UPDATE equipment_catalog_items SET quantity = ?, quantity_unit = ?
           WHERE equipment_id = ? AND catalog_item_id = ?""",
        (quantity, quantity_unit, equipment_id, catalog_item_id),
    )
    db.commit()
    flash("Quantity updated.", "success")
    return redirect(url_for(
        "equipment.detail", equipment_id=equipment_id,
        open_item=catalog_item_id, _anchor=f"item-{catalog_item_id}",
    ))


@bp.route("/<int:equipment_id>/info/unlink/<int:catalog_item_id>", methods=("POST",))
@permission_required("equipment.edit")
def unlink_catalog_item(equipment_id, catalog_item_id):
    _equipment_or_404(equipment_id)
    db = get_db()
    db.execute(
        "DELETE FROM equipment_catalog_items WHERE equipment_id = ? AND catalog_item_id = ?",
        (equipment_id, catalog_item_id),
    )
    db.commit()
    flash("Unlinked.", "success")
    return redirect(url_for("equipment.detail", equipment_id=equipment_id, _anchor="maintenance-info"))


@bp.route("/<int:equipment_id>/info-items/new", methods=("POST",))
@permission_required("equipment.edit")
def new_info_item(equipment_id):
    _equipment_or_404(equipment_id)
    db = get_db()
    label = request.form.get("label", "").strip()
    value = request.form.get("value", "").strip() or None
    quantity = _parse_quantity(request.form)
    quantity_unit = _parse_quantity_unit(request.form)

    if label:
        db.execute(
            """INSERT INTO equipment_info_items (equipment_id, label, value, quantity, quantity_unit)
               VALUES (?, ?, ?, ?, ?)""",
            (equipment_id, label, value, quantity, quantity_unit),
        )
        db.commit()
        flash(f"Added {label}.", "success")
    else:
        flash("A name is required.", "error")

    return redirect(url_for("equipment.detail", equipment_id=equipment_id, _anchor="maintenance-info"))


@bp.route("/<int:equipment_id>/info-items/<int:item_id>/edit", methods=("POST",))
@permission_required("equipment.edit")
def edit_info_item(equipment_id, item_id):
    _equipment_or_404(equipment_id)
    db = get_db()
    label = request.form.get("label", "").strip()
    value = request.form.get("value", "").strip() or None
    quantity = _parse_quantity(request.form)
    quantity_unit = _parse_quantity_unit(request.form)

    if label:
        db.execute(
            """UPDATE equipment_info_items SET label=?, value=?, quantity=?, quantity_unit=?
               WHERE id=? AND equipment_id=?""",
            (label, value, quantity, quantity_unit, item_id, equipment_id),
        )
        db.commit()
        flash("Updated.", "success")
    else:
        flash("A name is required.", "error")

    return redirect(url_for("equipment.detail", equipment_id=equipment_id, _anchor="maintenance-info"))


@bp.route("/<int:equipment_id>/info-items/<int:item_id>/delete", methods=("POST",))
@permission_required("equipment.edit")
def delete_info_item(equipment_id, item_id):
    _equipment_or_404(equipment_id)
    db = get_db()
    db.execute(
        "DELETE FROM equipment_info_items WHERE id = ? AND equipment_id = ?",
        (item_id, equipment_id),
    )
    db.commit()
    flash("Removed.", "success")
    return redirect(url_for("equipment.detail", equipment_id=equipment_id, _anchor="maintenance-info"))
