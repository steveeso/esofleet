"""One-off: tidy the per-unit Maintenance Info items agreed with Steve on
2026-12-08 (see the cleanup list of that date).

    python scripts/cleanup_2026_12_08.py path/to/fleet.sqlite            # dry run
    python scripts/cleanup_2026_12_08.py path/to/fleet.sqlite --apply    # write it

1. Oil items get one label, "Engine oil": value = grade, quantity = capacity
   (001, 002, 808; 210's "2.0L 5W-30 or 10W-30" is split into the two).
2. Generic "Maintenance info" items get real labels (084 Final drive oil,
   180 Engine, 191 Tire size).
3. 027's "Maintenance info" item is deleted: it only repeated the A/B
   engine filters, which are linked and tagged A Engine / B Engine.
4. 080's Fan belt / A/C belt custom fields are deleted: the same values are
   Maintenance Info items on the unit.
5. "OEM part number" items whose number is already an alternate on one of
   that unit's parts are deleted (nothing is lost).
6. 089's "Maintenance info" item (service-mode password and undercarriage
   warning) is moved into the unit's Notes.
7. The rest of the "OEM part number" items are moved onto the filter they
   belong to as alternates (note = the OEM brand), paired from the old
   filter spreadsheet's rows (see OEM_TO_ALTERNATE; reviewed by Steve).
   "A/B" numbers become one alternate each.
8. Ventrac 21.0122 (25 micron hydraulic) is linked to 207, 208 and 209,
   next to 21.0124 (10 micron); their "21.0122" OEM items are dropped.
9. OEM items that were mistakes are deleted: 027 D654NY108 (typo of
   D6546NY108, already on the unit) and 208 21.0125 (not a filter).
10. 029's Kohler 24-789-01-S becomes a "Service kit" item.
11. OEM numbers with no part in EsoFleet yet (144, 146, 147, 206) are left
    as they are and flagged in the Reports inbox for review.
12. AF25133's note becomes "Pre-filter. Will likely never need replacing."

Every change names the exact row it expects (unit + label + value). A row
that isn't there any more, or was edited since, is skipped and listed, never
guessed at. A dry run does everything inside a transaction, prints it, and
rolls back. --apply first copies the database to
<db>.before-cleanup-<timestamp> (SQLite backup API, safe while the app is
running), then commits.
"""
import argparse
import re
import sqlite3
import sys
from datetime import datetime

MI = "Maintenance info"

# (unit, current label, current value) -> new label, new value, quantity, unit
# A quantity of None means "leave the quantity as it is".
RELABEL = [
    ("001", "Oil Capacity", "15W-40", "Engine oil", "15W-40", None, None),
    ("002", "Engine Oil Capacty", "5W-20", "Engine oil", "5W-20", None, None),
    ("808", "Engine Oil Capacity", "15W-40", "Engine oil", "15W-40", None, None),
    ("210", MI, "2.0L 5W-30 or 10W-30", "Engine oil", "5W-30 or 10W-30", 2.0, "L"),
    ("084", MI, "Final Drive Oil: 80W-90 gear oil, 1L each side",
     "Final drive oil", "80W-90 gear oil (each side)", 1.0, "L"),
    ("180", MI, "Engine: Cummins ISC 4945985", "Engine", "Cummins ISC 4945985", None, None),
    ("191", MI, "245/70R19.5", "Tire size", "245/70R19.5", None, None),
]
DELETE_INFO = [
    ("027", MI, "A Engine (Nissan UD3300 7.7L): CA7139, CA7139SY, RK444Z5002, BF209Z5008. "
                "B Engine (JD Powertech 4.5L): CA10790, CA10790SY, RE541922, RE504836"),
]
DELETE_CUSTOM = [
    ("080", "Fan belt", "Y129612-42330"),
    ("080", "A/C belt", "16210-75061"),
]
MOVE_TO_NOTES = [("089", MI, "Service Mode Password: 9992")]  # value starts with this
OEM = "OEM part number"

# (unit, OEM number as stored before the "(Brand)", brand, part number on that unit)
OEM_TO_ALTERNATE = [
    ('001', 'FA1909', 'Ford', 'AF25133'),
    ('001', 'FA2061', 'Ford', 'CA10888'),
    ('001', 'FD4637', 'Ford', 'PF46172 KIT'),
    ('001', 'FL2124S', 'Ford', 'PH10890'),
    ('002', '4892339AA/MO-339', 'Mopar', 'PH10060'),
    ('002', '68190705AB', 'Mopar', 'CA9401'),
    ('003', '68190705AB', 'Mopar', 'CA12375'),
    ('003', '68191349AC/MO-349', 'Mopar', 'P9600'),
    ('003', '68318365AA', 'Mopar', 'PA10136'),
    ('004', '2C5Z9155BC', 'Ford', 'G10166'),
    ('004', 'FA1883', 'Ford', 'CA10262'),
    ('004', 'FL820S', 'Ford', 'PH2'),
    ('006', '12735811/PF63E', 'ACDelco', 'PH10575'),
    ('006', '84121217/A3246C', 'ACDelco', 'CA12404'),
    ('006', 'CF118', 'ACDelco', 'PA4486'),
    ('007', 'FA1883', 'Ford', 'CA10262'),
    ('007', 'FL820S', 'Ford', 'PH2'),
    ('008', 'FA1883', 'Ford', 'CA10262'),
    ('008', 'FL820S', 'Ford', 'PH2'),
    ('009', 'RB-X339', 'Rotax', 'CH6104'),
    ('010', '11FK-20080', 'Hyundai', 'CA9246'),
    ('011', '68190705AB', 'Mopar', 'CA9401'),
    ('012', '68190705AB', 'Mopar', 'CA9401'),
    ('012', '68191349AC/MO-349', 'Mopar', 'P9600'),
    ('012', '68318365AA', 'Mopar', 'PA10136'),
    ('015', '12735811/PF63E', 'ACDelco', 'PH10575'),
    ('015', '84121217/A3246C', 'ACDelco', 'CA12404'),
    ('015', 'CF118', 'ACDelco', 'PA4486'),
    ('016', 'FA1883', 'Ford', 'CA10262'),
    ('016', 'FL-500S', 'Ford', 'PH10575'),
    ('017', 'FA1883', 'Ford', 'CA10262'),
    ('017', 'FL-500S', 'Ford', 'PH10575'),
    ('018', '12735811/PF63E', 'ACDelco', 'PH10575'),
    ('018', '22845992/A3181C', 'ACDelco', 'CA8755'),
    ('019', '2C5Z9155BC', 'Ford', 'G10166'),
    ('019', 'FA1883', 'Ford', 'CA10262'),
    ('019', 'FL820S', 'Ford', 'PH2'),
    ('020', '68190705AB', 'Mopar', 'CA9401'),
    ('020', '68191349AC/MO-349', 'Mopar', 'P9600'),
    ('020', '68318365AA', 'Mopar', 'PA10136'),
    ('029', '1205001', 'Kohler', 'PH8170'),
    ('029', '4708303', 'Kohler', 'CA79'),
    ('030', 'FL820S', 'Ford', 'PH2'),
    ('031', '2C5Z9155BC', 'Ford', 'G10166'),
    ('031', 'FA1883', 'Ford', 'CA10262'),
    ('031', 'FL820S', 'Ford', 'PH2'),
    ('032', '2C5Z9155BC', 'Ford', 'G10166'),
    ('032', 'FA1883', 'Ford', 'CA10262'),
    ('032', 'FL820S', 'Ford', 'PH2'),
    ('033', 'FA1883', 'Ford', 'CA10262'),
    ('033', 'FL820S', 'Ford', 'PH2'),
    ('034', 'FA1883', 'Ford', 'CA10262'),
    ('034', 'FL820S', 'Ford', 'PH2'),
    ('037', 'FL820S', 'Ford', 'PH2'),
    ('038', 'FL820S', 'Ford', 'PH2'),
    ('041', 'FL820S', 'Ford', 'PH2'),
    ('044', '4892339AA/MO-339', 'Mopar', 'PH10060'),
    ('044', '53032404AC', 'Mopar', 'CA9401'),
    ('045', '4892339AA/MO-339', 'Mopar', 'PH10060'),
    ('045', '53032404AC', 'Mopar', 'CA9401'),
    ('046', 'FA1883', 'Ford', 'CA10262'),
    ('046', 'FL820S', 'Ford', 'PH2'),
    ('047', 'BC349601AC', 'Ford', 'CA10888'),
    ('048', 'BC349601AC', 'Ford', 'CA10888'),
    ('051', 'N10G 36000006', 'ABP', 'PA10188'),
    ('051', 'R61709', 'Racor', 'FS20176'),
    ('052', '3551814C1', 'International', 'CA10305'),
    ('052', '3551815C1', 'International', 'CA10305SY'),
    ('052', 'U3L3FE', 'Buyers', 'PH3567'),
    ('054', 'N10G 36000006', 'ABP', 'PA10188'),
    ('054', 'U3L3FE', 'Buyers', 'PH3567'),
    ('055', '1841606C1', 'International', 'PH9971A'),
    ('055', '3532799C1', 'International', 'CA9346'),
    ('055', '3532800C1', 'International', 'CA9346SY'),
    ('058', '68190705AB', 'Mopar', 'CA9401'),
    ('058', 'FE292', 'Mopar', 'PH16'),
    ('059', '13.0149-2', '', 'CA9248'),
    ('059', '13.0149-3', '', 'CA9248SY'),
    ('061', 'FA1886', 'Ford', 'CA10270'),
    ('061', 'FD4609', 'Ford', 'CS10263A'),
    ('061', 'FL2016', 'Ford', 'CH9549'),
    ('063', '68190705AB', 'Mopar', 'CA9401'),
    ('068', '2C5Z9155BC', 'Ford', 'G10166'),
    ('068', 'FA1883', 'Ford', 'CA10262'),
    ('068', 'FL820S', 'Ford', 'PH2'),
    ('069', '22845992/A3181C', 'ACDelco', 'CA8755'),
    ('074', '4700376554', 'Dynapac', 'PH3614'),
    ('074', '4700376555', 'Dynapac', 'BF954'),
    ('074', '4700939802', 'Dynapac', 'CA10982'),
    ('074', '4700939803', 'Dynapac', 'CA10982SY'),
    ('088', '3831236', 'Volvo', '17457469'),
    ('089', '322-3156', 'CAT', '378-3187'),
    ('089', '322-3157', 'CAT', '590-9787'),
    ('090', 'AT171854', 'John Deere', 'CA8737SY'),
    ('090', 'KV16429', 'John Deere', 'CA8737'),
    ('093', 'M806418', 'John Deere', 'PH6017A'),
    ('093', 'RG60690', 'John Deere', 'CA9550'),
    ('094', '322-3181', 'John Deere', '8983507160'),
    ('095', '322-3185', 'CAT', '252-6338'),
    ('095', 'AT171854', 'John Deere', 'CA8737SY'),
    ('095', 'KV16429', 'John Deere', 'CA8737'),
    ('101', '15711010', '', 'FF166'),
    ('108', 'FA1883', 'Ford', 'CA10262'),
    ('108', 'FL820S', 'Ford', 'PH2'),
    ('119', '53034051AB', 'Mopar', 'PA4318'),
    ('119', '68318365AA', 'Mopar', 'PA10136'),
    ('120', '53034051AB', 'Mopar', 'PA4318'),
    ('120', '68318365AA', 'Mopar', 'PA10136'),
    ('144', '070185E', '', 'PH2840'),
    ('145', '070185E', '', 'PH2840'),
    ('148', 'AT171854', 'John Deere', 'CA8737SY'),
    ('153', '8980188580', 'Isuzu', 'LF17501'),
    ('187', 'N10G 36000006', 'ABP', 'PA10188'),
    ('187', 'R61709', 'Racor', 'FS20176'),
    ('190', 'FA1928', 'Ford', 'CA12183'),
    ('190', 'FL820S', 'Ford', 'PH2'),
    ('190', 'FP92', 'Ford', 'AF56142'),
    ('191', 'FA-2031', 'Ford', 'PA10428'),
    ('191', 'FL-2015S', 'Ford', 'PH10890'),
    ('191', 'FP92', 'Ford', 'AF56142'),
    ('206', '13.0057', '', 'PH2840'),
    ('206', '13.0149-2', '', 'CA9248'),
    ('206', '13.0149-3', '', 'CA9248SY'),
    ('207', '13.0053', 'Ventrac', '1G-7206'),
    ('207', '13.0060', 'Ventrac', 'CA9550'),
    ('207', '13.0061', 'Ventrac', 'CA9550SY'),
    ('208', '13.0053', 'Ventrac', '1G-7206'),
    ('208', '13.0060', 'Ventrac', 'CA9550'),
    ('208', '13.0061', 'Ventrac', 'CA9550SY'),
    ('209', '13.0053', 'Ventrac', '1G-7206'),
    ('209', '13.0060', 'Ventrac', 'CA9550'),
    ('209', '13.0061', 'Ventrac', 'CA9550SY'),
    ('213', '1J800-43170', 'Kubota', 'P3726'),
    ('213', 'TA040-93230', 'Kubota', 'CA9550'),
    ('214', '1J800-43170', 'Kubota', 'P3726'),
    ('356', 'FA1744', 'Ford', 'CA9563'),
    ('356', 'FL400S', 'Ford', 'PH3600'),
    ('358', 'FA1744', 'Ford', 'CA9563'),
    ('358', 'FL400S', 'Ford', 'PH3600'),
    ('359', 'FA1744', 'Ford', 'CA9563'),
    ('359', 'FL400S', 'Ford', 'PH3600'),
    ('361', '68191349AC/MO-349', 'Mopar', 'P9600'),
    ('806', '3401544', 'Cummins', 'HPH6349'),
    ('806', '4940647', 'Cummins', 'P10780'),
    ('808', '400820014', 'Racor', 'AH19210'),
    ('808', '5575298', 'Cummins', 'LF14001NN'),
    ('852', 'FL820S', 'Ford', 'PH2'),
    ('874', '68190705AB', 'Mopar', 'CA9401'),
    ('878', '68190705AB', 'Mopar', 'CA9401'),
    ('903', '68127809AA', '', 'AF55839'),
    ('903', '68191349AC/MO-349', 'Mopar', 'P9600'),
]

LINK_PART = [("207", "21.0122"), ("208", "21.0122"), ("209", "21.0122")]
DROP_OEM_AFTER_LINK = [("207", "21.0122"), ("208", "21.0122"), ("209", "21.0122")]
DELETE_OEM = [("027", "D654NY108"), ("208", "21.0125")]
RELABEL_OEM = [("029", "24-789-01-S", "Service kit", "Kohler 24-789-01-S")]
REVIEW_UNITS = ["144", "146", "147", "206"]
REVIEW_MESSAGE = ("Filter cleanup 2026-12-08: OEM number(s) {nums} on this unit don't match any part "
                  "in EsoFleet yet. Decide whether to add them as new parts.")
PART_NOTES = [("AF25133", "Pre-filter", "Pre-filter. Will likely never need replacing.")]


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def split_oem(value):
    """'FL2124S (Ford)' -> 'FL2124S'; '4892339AA/MO-339 (Mopar)' -> both numbers."""
    m = re.match(r"^(.*?)\s*\(([^()]*)\)\s*$", value or "")
    number = m.group(1) if m else (value or "")
    return [n for n in (norm(x) for x in number.split("/")) if n]


def unit_id(db, unit):
    row = db.execute("SELECT id FROM equipment WHERE unit_number = ?", (unit,)).fetchone()
    return row["id"] if row else None


def find_info(db, unit, label, value=None, startswith=None):
    eid = unit_id(db, unit)
    if eid is None:
        return []
    rows = db.execute(
        "SELECT * FROM equipment_info_items WHERE equipment_id = ? AND label = ?", (eid, label)
    ).fetchall()
    if startswith is not None:
        return [r for r in rows if (r["value"] or "").startswith(startswith)]
    return [r for r in rows if (r["value"] or "").replace("\r\n", "\n").strip()
            == value.replace("\r\n", "\n").strip()]


def find_oem(db, unit, number):
    eid = unit_id(db, unit)
    if eid is None:
        return []
    rows = db.execute(
        "SELECT * FROM equipment_info_items WHERE equipment_id = ? AND label = ?", (eid, OEM)
    ).fetchall()
    return [r for r in rows if split_oem(r["value"]) == split_oem(number)]


def linked_part(db, unit, part_value):
    eid = unit_id(db, unit)
    return db.execute(
        """SELECT ci.* FROM equipment_catalog_items x JOIN catalog_items ci ON ci.id = x.catalog_item_id
           WHERE x.equipment_id = ? AND ci.value = ?""", (eid, part_value)
    ).fetchall() if eid else []


def run(db):
    done, skipped = [], []

    for unit, label, value, new_label, new_value, qty, qty_unit in RELABEL:
        rows = find_info(db, unit, label, value)
        if len(rows) != 1:
            skipped.append(f"{unit}: '{label}: {value}' -- found {len(rows)}, expected 1")
            continue
        r = rows[0]
        if qty is None:
            db.execute("UPDATE equipment_info_items SET label = ?, value = ? WHERE id = ?",
                       (new_label, new_value, r["id"]))
            q = f" (quantity {r['quantity']} {r['quantity_unit'] or ''} kept)".rstrip() if r["quantity"] is not None else ""
        else:
            db.execute("UPDATE equipment_info_items SET label = ?, value = ?, quantity = ?, quantity_unit = ? WHERE id = ?",
                       (new_label, new_value, qty, qty_unit, r["id"]))
            q = f" (quantity {qty} {qty_unit})"
        done.append(f"{unit}: '{label}: {value}' -> '{new_label}: {new_value}'{q}")

    for unit, label, value in DELETE_INFO:
        rows = find_info(db, unit, label, value)
        if len(rows) != 1:
            skipped.append(f"{unit}: delete '{label}' -- found {len(rows)}, expected 1")
            continue
        db.execute("DELETE FROM equipment_info_items WHERE id = ?", (rows[0]["id"],))
        done.append(f"{unit}: deleted '{label}: {value[:60]}...'")

    for unit, label, value in DELETE_CUSTOM:
        eid = unit_id(db, unit)
        rows = db.execute(
            "SELECT id FROM equipment_custom_fields WHERE equipment_id = ? AND label = ? AND value = ?",
            (eid, label, value),
        ).fetchall() if eid else []
        twin = find_info(db, unit, label, value)
        if len(rows) != 1 or not twin:
            skipped.append(f"{unit}: delete custom field '{label}: {value}' -- found {len(rows)}, "
                           f"Maintenance Info copy {'present' if twin else 'MISSING'}")
            continue
        db.execute("DELETE FROM equipment_custom_fields WHERE id = ?", (rows[0]["id"],))
        done.append(f"{unit}: deleted custom field '{label}: {value}' (kept as Maintenance Info)")

    for unit, label, prefix in MOVE_TO_NOTES:
        rows = find_info(db, unit, label, startswith=prefix)
        if len(rows) != 1:
            skipped.append(f"{unit}: move '{label}' to notes -- found {len(rows)}, expected 1")
            continue
        r = rows[0]
        notes = db.execute("SELECT notes FROM equipment WHERE id = ?", (r["equipment_id"],)).fetchone()["notes"]
        text = (r["value"] or "").replace("\r\n", "\n").strip()
        new_notes = f"{notes.rstrip()}\n\n{text}" if notes and notes.strip() else text
        db.execute("UPDATE equipment SET notes = ?, updated_at = datetime('now') WHERE id = ?",
                   (new_notes, r["equipment_id"]))
        db.execute("DELETE FROM equipment_info_items WHERE id = ?", (r["id"],))
        done.append(f"{unit}: moved '{label}' into Notes")

    oem_rows = db.execute(
        """SELECT i.*, e.unit_number FROM equipment_info_items i
           JOIN equipment e ON e.id = i.equipment_id
           WHERE lower(i.label) = 'oem part number'"""
    ).fetchall()
    for r in oem_rows:
        known = set()
        for p in db.execute(
            """SELECT ci.value v, a.value av FROM equipment_catalog_items x
               JOIN catalog_items ci ON ci.id = x.catalog_item_id
               LEFT JOIN catalog_item_alternates a ON a.catalog_item_id = ci.id
               WHERE x.equipment_id = ?""", (r["equipment_id"],)
        ):
            known.add(norm(p["v"]))
            known.add(norm(p["av"]))
        if any(n in known for n in split_oem(r["value"])):
            db.execute("DELETE FROM equipment_info_items WHERE id = ?", (r["id"],))
            done.append(f"{r['unit_number']}: deleted OEM part number '{r['value']}' (already an alternate)")

    for unit, number, brand, part_value in OEM_TO_ALTERNATE:
        items, parts = find_oem(db, unit, number), linked_part(db, unit, part_value)
        if len(items) != 1 or len(parts) != 1:
            skipped.append(f"{unit}: OEM {number} -> {part_value} -- found {len(items)} OEM item(s), "
                           f"{len(parts)} linked part(s); expected 1 and 1")
            continue
        part = parts[0]
        existing = {norm(a["value"]) for a in db.execute(
            "SELECT value FROM catalog_item_alternates WHERE catalog_item_id = ?", (part["id"],))}
        existing.add(norm(part["value"]))
        added = []
        for n in [x.strip() for x in number.split("/") if x.strip()]:
            if norm(n) in existing:
                continue
            order = db.execute("SELECT coalesce(max(sort_order), -1) + 1 FROM catalog_item_alternates "
                               "WHERE catalog_item_id = ?", (part["id"],)).fetchone()[0]
            db.execute("INSERT INTO catalog_item_alternates (catalog_item_id, value, notes, sort_order) "
                       "VALUES (?, ?, ?, ?)", (part["id"], n, brand or "OEM", order))
            existing.add(norm(n))
            added.append(n)
        db.execute("DELETE FROM equipment_info_items WHERE id = ?", (items[0]["id"],))
        what = f"added {', '.join(added)} ({brand or 'OEM'}) as alternate" if added else "already an alternate"
        done.append(f"{unit}: OEM {number} -> {part_value}: {what}")

    for unit, part_value in LINK_PART:
        eid = unit_id(db, unit)
        parts = db.execute("SELECT id FROM catalog_items WHERE value = ?", (part_value,)).fetchall()
        if eid is None or len(parts) != 1:
            skipped.append(f"{unit}: link {part_value} -- found {len(parts)} part(s)")
            continue
        cur = db.execute("INSERT OR IGNORE INTO equipment_catalog_items (equipment_id, catalog_item_id) VALUES (?, ?)",
                         (eid, parts[0]["id"]))
        done.append(f"{unit}: linked {part_value}" if cur.rowcount else f"{unit}: {part_value} already linked")

    for unit, number in DROP_OEM_AFTER_LINK + DELETE_OEM:
        items = find_oem(db, unit, number)
        if len(items) != 1:
            skipped.append(f"{unit}: delete OEM {number} -- found {len(items)}, expected 1")
            continue
        db.execute("DELETE FROM equipment_info_items WHERE id = ?", (items[0]["id"],))
        done.append(f"{unit}: deleted OEM {items[0]['value']}")

    for unit, number, label, value in RELABEL_OEM:
        items = find_oem(db, unit, number)
        if len(items) != 1:
            skipped.append(f"{unit}: relabel OEM {number} -- found {len(items)}, expected 1")
            continue
        db.execute("UPDATE equipment_info_items SET label = ?, value = ? WHERE id = ?", (label, value, items[0]["id"]))
        done.append(f"{unit}: OEM {items[0]['value']} -> '{label}: {value}'")

    for unit in REVIEW_UNITS:
        eid = unit_id(db, unit)
        nums = [r["value"] for r in db.execute(
            "SELECT value FROM equipment_info_items WHERE equipment_id = ? AND label = ? ORDER BY id", (eid, OEM))] if eid else []
        if not nums:
            skipped.append(f"{unit}: review flag -- no OEM items left on the unit")
            continue
        msg = REVIEW_MESSAGE.format(nums=", ".join(nums))
        if db.execute("SELECT 1 FROM reports WHERE equipment_id = ? AND message = ? AND status = 'open'", (eid, msg)).fetchone():
            done.append(f"{unit}: review flag already open")
            continue
        db.execute("INSERT INTO reports (kind, message, equipment_id, created_by) VALUES ('other', ?, ?, ?)",
                   (msg, eid, "cleanup script"))
        done.append(f"{unit}: flagged for review in Reports ({', '.join(nums)})")

    for part_value, old, new in PART_NOTES:
        parts = db.execute("SELECT id, notes FROM catalog_items WHERE value = ?", (part_value,)).fetchall()
        if len(parts) != 1 or (parts[0]["notes"] or "") not in (old, new):
            skipped.append(f"{part_value}: note -- found {len(parts)} part(s) / note changed since")
            continue
        if parts[0]["notes"] != new:
            db.execute("UPDATE catalog_items SET notes = ? WHERE id = ?", (new, parts[0]["id"]))
            done.append(f"{part_value}: note -> '{new}'")

    return done, skipped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("database")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    db = sqlite3.connect(args.database, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")

    if args.apply:
        backup_path = f"{args.database}.before-cleanup-{datetime.now():%Y%m%d-%H%M%S}"
        dest = sqlite3.connect(backup_path)
        db.backup(dest)
        dest.close()
        print(f"Backup: {backup_path}")

    db.execute("BEGIN IMMEDIATE")
    try:
        done, skipped = run(db)
    except Exception:
        db.execute("ROLLBACK")
        raise
    print(f"\n{len(done)} change(s):")
    for line in done:
        print("  " + line)
    if skipped:
        print(f"\n{len(skipped)} skipped (left exactly as they are):")
        for line in skipped:
            print("  " + line)
    if args.apply:
        db.execute("COMMIT")
        print("\nCommitted.")
    else:
        db.execute("ROLLBACK")
        print("\nDry run: nothing written. Add --apply to write it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
