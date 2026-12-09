"""Brings what Eso collected in the Notion "Fleet Audit" table (read
2026-12-09) into EsoFleet.

What it does, unit by unit:
  * Factory GVW from the door decal -> equipment.factory_gvw ("56,000 lb
    (25,401 kg)"). Only fills a blank or a generic vPIC class string.
  * License plate -> equipment.plate_number. Only fills a blank.
  * A few blanks the audit has a value for (make, model, year, serial,
    fuel, description) -> those columns. Only fills a blank.
  * Name clean-ups for consistency (Chevy -> Chevrolet, ...). Only applied
    when the current value is still exactly the old one.
  * Licensed GVW, and GAWR and tire size per axle -> their own fields
    (licensed_gvw, gawr_axle_N, tire_size_axle_N). Fill-only. If an earlier
    run put them in custom fields, they're moved into the real fields.
  * Everything else the audit collected (axles, brake type, trailer hitch,
    seats, PM fleet, fire extinguisher, special equipment, parking stall)
    -> custom fields on the unit. A label the unit already has is never overwritten;
    a different existing value is reported as a conflict instead.
  * Department -> equipment.department_id once the Departments feature is
    deployed and a department of that name exists; until then it's listed
    under "Left alone" to set by hand. Never a custom field, so it can't
    clash with the real Department field.
  * Turns on the optional field on the unit (equipment_enabled_fields)
    wherever it sets one, so the value actually shows.

Status, category, location and the other baseline columns are left alone:
they were seeded from EsoFleet/MaintainX, and EsoFleet's are current.

Dry run by default. With --apply it backs the database up next to itself
first (SQLite online backup), then makes every change in one transaction.

    python scripts/import_fleet_audit_2026_12_09.py /opt/esofleet/instance/fleet.sqlite
    python scripts/import_fleet_audit_2026_12_09.py /opt/esofleet/instance/fleet.sqlite --apply
"""
import argparse
import os
import sqlite3
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clear_generic_gvw import is_generic_gvw  # noqa: E402

FACTORY_GVW = {'025': '66,002 lb (29,938 kg)',
 '054': '41,740 lb (18,933 kg)',
 '061': '19,000 lb (8,618 kg)',
 '169': '66,000 lb (29,937 kg)',
 '186': '61,984 lb (28,115 kg)',
 '187': '56,000 lb (25,401 kg)',
 '805': '47,000 lb (21,319 kg)'}
PLATE_NUMBERS = {'025': 'NB9569',
 '054': 'XF5379',
 '061': '3923KY',
 '169': 'XR8708',
 '186': 'PV8692',
 '187': 'RR6925',
 '805': 'LK 6053'}
CUSTOM_FIELDS = {'001': [('PM fleet', 'Yes'),
         ('Fire extinguisher', 'Yes'),
         ('Parking stall', 'Wantage')],
 '002': [('Parking stall', '55')],
 '003': [('Parking stall', '56')],
 '004': [('Parking stall', 'Shop')],
 '005': [('Parking stall', '49')],
 '006': [('Parking stall', '36')],
 '007': [('Parking stall', '37')],
 '008': [('Parking stall', '38')],
 '012': [('Parking stall', '51')],
 '015': [('Parking stall', '52')],
 '016': [('Parking stall', '42')],
 '017': [('Parking stall', '45')],
 '018': [('Parking stall', '53')],
 '019': [('Parking stall', '43')],
 '020': [('Parking stall', '54')],
 '025': [('Licensed GVW', '59,260 lb (26,880 kg)'),
         ('GAWR axle 1', '20,000 lb (9,072 kg)'),
         ('Tire size axle 1', '425/65R22.5'),
         ('GAWR axle 2', '23,001 lb (10,433 kg)'),
         ('Tire size axle 2', '11R22.5'),
         ('GAWR axle 3', '23,001 lb (10,433 kg)'),
         ('Tire size axle 3', '11R22.5'),
         ('Axles', '3'),
         ('Brake type', 'Air'),
         ('Trailer hitch', 'No'),
         ('Seats', '2'),
         ('PM fleet', 'Yes'),
         ('Special equipment', 'Flusher and Vacuum')],
 '031': [('Parking stall', 'Shop')],
 '032': [('Parking stall', 'Shop')],
 '033': [('Parking stall', 'Between Buildings')],
 '034': [('Parking stall', 'Between Buildings')],
 '037': [('Parking stall', '40')],
 '038': [('Parking stall', '41')],
 '039': [('Parking stall', 'Old Public Works - Charging Station')],
 '045': [('Parking stall', 'Between Buildings')],
 '047': [('Parking stall', '47')],
 '048': [('Parking stall', '46')],
 '054': [('Licensed GVW', '41,740 lb (18,933 kg)'),
         ('GAWR axle 1', '18,740 lb (8,500 kg)'),
         ('Tire size axle 1', '385/65R22.5'),
         ('GAWR axle 2', '23,000 lb (10,433 kg)'),
         ('Tire size axle 2', '11R22.5'),
         ('Brake type', 'Air'),
         ('Seats', '2'),
         ('PM fleet', 'Yes')],
 '061': [('Licensed GVW', '18,999 lb (8,618 kg)'),
         ('GAWR axle 1', '6,500 lb (2,948 kg)'),
         ('Tire size axle 1', '225/70R19.5'),
         ('GAWR axle 2', '13,660 lb (6,196 kg)'),
         ('Tire size axle 2', '225/70R19.5'),
         ('Axles', '2'),
         ('Brake type', 'Hydraulic'),
         ('Trailer hitch', 'Gooseneck'),
         ('Seats', '3'),
         ('Parking stall', 'Old Public Works Yard with Trailer')],
 '063': [('Parking stall', '48')],
 '065': [('Parking stall', 'Between Buildings')],
 '119': [('Parking stall', '57')],
 '120': [('Parking stall', '58')],
 '169': [('Licensed GVW', '66,000 lb (29,937 kg)'),
         ('GAWR axle 1', '20,000 lb (9,072 kg)'),
         ('Tire size axle 1', '385/65R22.5'),
         ('GAWR axle 2', '23,000 lb (10,433 kg)'),
         ('Tire size axle 2', '11R22.5'),
         ('GAWR axle 3', '23,000 lb (10,433 kg)'),
         ('Tire size axle 3', '11R22.5'),
         ('Axles', '3'),
         ('Brake type', 'Air'),
         ('Trailer hitch', 'Yes'),
         ('Seats', '2'),
         ('PM fleet', 'Yes'),
         ('Special equipment', 'Tandem axle dump truck with front plow, belly plow, and sander.')],
 '183': [('Licensed GVW', '58,001 lb (26,309 kg)')],
 '186': [('Licensed GVW', '56,617 lb (25,681 kg)'),
         ('GAWR axle 1', '15,996 lb (7,256 kg)'),
         ('Tire size axle 1', '315/80R22.5'),
         ('GAWR axle 2', '22,994 lb (10,430 kg)'),
         ('Tire size axle 2', '11R22.5'),
         ('GAWR axle 3', '22,994 lb (10,430 kg)'),
         ('Tire size axle 3', '11R22.5'),
         ('Axles', '3'),
         ('Brake type', 'Air'),
         ('Trailer hitch', 'No'),
         ('Seats', '3'),
         ('PM fleet', 'Yes'),
         ('Special equipment', '60/40 Rear load garbage truck w/ tippers')],
 '187': [('Licensed GVW', '59,922 lb (27,180 kg)'),
         ('GAWR axle 1', '16,000 lb (7,257 kg)'),
         ('Tire size axle 1', '385/65R22.5'),
         ('GAWR axle 2', '20,000 lb (9,072 kg)'),
         ('Tire size axle 2', '11R22.5'),
         ('GAWR axle 3', '16,000 lb (7,257 kg)'),
         ('Tire size axle 3', '11R22.5'),
         ('Axles', '3'),
         ('Brake type', 'Air'),
         ('Trailer hitch', 'No'),
         ('Seats', '3'),
         ('PM fleet', 'Yes'),
         ('Special equipment', '60/40 Rear Load Garbage Truck w/ Tippers'),
         ('Parking stall', 'Wantage')],
 '190': [('Parking stall', '34')],
 '191': [('Parking stall', '35')],
 '356': [('Parking stall', '39')],
 '359': [('Parking stall', '50')],
 '805': [('Licensed GVW', '45,819 lb (20,783 kg)'),
         ('GAWR axle 1', '20,000 lb (9,072 kg)'),
         ('Tire size axle 1', '386/65R22.5'),
         ('GAWR axle 2', '27,000 lb (12,247 kg)'),
         ('Tire size axle 2', '12R22.5'),
         ('Axles', '2'),
         ('Brake type', 'Air'),
         ('Trailer hitch', 'No'),
         ('Seats', '4'),
         ('PM fleet', 'Yes')]}

# Department from the audit. Goes into equipment.department_id (the
# Departments page) when that column exists and a department of that name
# is already set up; otherwise it's listed under "Left alone" to set by hand.
DEPARTMENTS = {'001': 'Water/Sewer', '187': 'Parks', '805': 'Fire'}

# Blanks in EsoFleet that the audit has a value for. Fill-only.
FILL_BLANKS = {
    ("020", "notes"): "Supervisor Pickup",
    ("097", "notes"): "Mini Excavator",
    ("100", "year"): 2026,
    ("100", "model"): "930M",
    ("100", "serial_number"): "PHZ00459",
    ("100", "notes"): "Loader",
    ("093", "make"): "John Deere",
    ("153", "make"): "Atlas Copco",
    ("153", "model"): "QAS70",
    ("162", "make"): "Gorman-Rupp",
    ("805", "fuel_type"): "diesel",
}

# (unit, column): (value EsoFleet has now, value to use). Applied only while
# the current value is still exactly the first one.
NAME_FIXES = {
    ("018", "make"): ("Chevy", "Chevrolet"),
    ("015", "model"): ("1500", "Silverado 1500"),
    ("089", "make"): ("Caterpillar", "CAT"),
    ("180", "make"): ("STERLING TRUCK", "Sterling"),
    ("073", "make"): ("MIRAGE TRAILERS", "Mirage"),
    ("073", "model"): ("Mirage Trailers", "Mueq7"),
    ("052", "model"): ("SF667", "Workstar 7600"),
}

# Audit labels that have their own EsoFleet field (added Dec 2026). They go
# into those columns, and a custom field of the same label left by an
# earlier run of this script is moved into the column and removed.
LABEL_COLUMNS = {
    "Licensed GVW": "licensed_gvw",
    **{f"GAWR axle {n}": f"gawr_axle_{n}" for n in range(1, 5)},
    **{f"Tire size axle {n}": f"tire_size_axle_{n}" for n in range(1, 5)},
}

OPTIONAL_COLUMNS = {"year", "serial_number", "plate_number", "fuel_type", "factory_gvw", "notes",
                    *LABEL_COLUMNS.values()}


def plan(db):
    """Returns (changes, notes). Each change is a tuple understood by apply()."""
    units = {r["unit_number"]: r for r in db.execute("SELECT * FROM equipment")}
    changes, notes = [], []
    columns = {c[1] for c in db.execute("PRAGMA table_info(equipment)")}
    missing = [c for c in LABEL_COLUMNS.values() if c not in columns]
    if missing:
        raise SystemExit("This database doesn't have the Licensed GVW / axle fields yet. "
                         "Deploy the latest EsoFleet (esofleet-update) first, then re-run.")
    pending = set()  # (unit, column) already given a value in this plan

    def unit(u):
        row = units.get(u)
        if row is None:
            notes.append(f"{u}: not in EsoFleet, skipped")
        return row

    def blank(v):
        return v is None or (isinstance(v, str) and not v.strip())

    def set_col(u, col, new, why, allow=lambda cur: blank(cur)):
        row = unit(u)
        if row is None:
            return
        cur = row[col]
        if cur == new or (isinstance(cur, str) and cur.strip() == str(new)):
            return
        if not allow(cur):
            notes.append(f"{u}: {col} kept as {cur!r} (audit has {new!r})")
            return
        if col == "serial_number":
            other = db.execute("SELECT unit_number FROM equipment WHERE serial_number = ? AND id != ?",
                               (new, row["id"])).fetchone()
            if other:
                notes.append(f"{u}: serial {new} already on unit {other[0]}, skipped")
                return
        changes.append(("col", row["id"], u, col, cur, new, why))
        pending.add((u, col))

    for u, v in FACTORY_GVW.items():
        set_col(u, "factory_gvw", v, "door decal", allow=lambda cur: blank(cur) or is_generic_gvw(cur))
    for u, v in PLATE_NUMBERS.items():
        set_col(u, "plate_number", v, "plate")
    for (u, col), v in FILL_BLANKS.items():
        set_col(u, col, v, "fill blank")
    for (u, col), (old, new) in NAME_FIXES.items():
        set_col(u, col, new, "name fix", allow=lambda cur, old=old: cur == old)

    has_dept = any(c[1] == "department_id" for c in db.execute("PRAGMA table_info(equipment)"))
    for u, name in DEPARTMENTS.items():
        row = unit(u)
        if row is None:
            continue
        dept = db.execute("SELECT id FROM departments WHERE name = ? COLLATE NOCASE", (name,)).fetchone() if has_dept else None
        if dept is None:
            notes.append(f"{u}: department {name!r} not set (no such department in EsoFleet yet; set it by hand)")
        elif row["department_id"] is None:
            changes.append(("col", row["id"], u, "department_id", None, dept[0], f"department {name}"))
        elif row["department_id"] != dept[0]:
            notes.append(f"{u}: department kept (audit has {name!r})")

    # Custom fields an earlier run created for what now has a real field.
    by_id = {r["id"]: r for r in units.values()}
    for cf in db.execute("SELECT id, equipment_id, label, value FROM equipment_custom_fields").fetchall():
        col = next((c for lbl, c in LABEL_COLUMNS.items() if lbl.lower() == cf["label"].strip().lower()), None)
        row = by_id.get(cf["equipment_id"])
        if col is None or row is None:
            continue
        u, cur, val = row["unit_number"], row[col], (cf["value"] or "").strip()
        if blank(cur) and val and (u, col) not in pending:
            changes.append(("col", row["id"], u, col, cur, val, "moved from custom field"))
            pending.add((u, col))
        elif not blank(cur) and cur.strip() != val:
            notes.append(f"{u}: custom field {cf['label']!r} = {val!r} kept, {col} already {cur!r}")
            continue
        changes.append(("delcustom", row["id"], u, cf["label"], cf["value"], cf["id"], "now a real field"))

    for u, fields in CUSTOM_FIELDS.items():
        for label, value in fields:
            col = LABEL_COLUMNS.get(label)
            if col and (u, col) not in pending:
                set_col(u, col, value, "audit")
        fields = [(label, value) for label, value in fields if label not in LABEL_COLUMNS]
        if not fields:
            continue
        row = unit(u)
        if row is None:
            continue
        existing = {r["label"].strip().lower(): r["value"] for r in db.execute(
            "SELECT label, value FROM equipment_custom_fields WHERE equipment_id = ?", (row["id"],))}
        for label, value in fields:
            have = existing.get(label.lower())
            if have is None:
                changes.append(("custom", row["id"], u, label, None, value, "audit"))
            elif (have or "").strip() != value:
                notes.append(f"{u}: custom field {label!r} kept as {have!r} (audit has {value!r})")
    return changes, notes


def apply(db, changes):
    for kind, eid, _u, name, _old, new, _why in changes:
        if kind == "col":
            db.execute(f"UPDATE equipment SET {name} = ?, updated_at = datetime('now') WHERE id = ?", (new, eid))
            if name in OPTIONAL_COLUMNS:
                db.execute("INSERT OR IGNORE INTO equipment_enabled_fields (equipment_id, field_name) VALUES (?, ?)",
                           (eid, name))
        elif kind == "delcustom":
            db.execute("DELETE FROM equipment_custom_fields WHERE id = ? AND equipment_id = ?", (new, eid))
        else:
            nxt = db.execute("SELECT COALESCE(MAX(sort_order), -1) + 1 FROM equipment_custom_fields WHERE equipment_id = ?",
                             (eid,)).fetchone()[0]
            db.execute("INSERT INTO equipment_custom_fields (equipment_id, label, value, sort_order) VALUES (?, ?, ?, ?)",
                       (eid, name, new, nxt))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Import the Notion fleet audit into EsoFleet.")
    ap.add_argument("database")
    ap.add_argument("--apply", action="store_true", help="back up, then write (default is a dry run)")
    args = ap.parse_args(argv)

    db = sqlite3.connect(args.database)
    db.row_factory = sqlite3.Row
    changes, notes = plan(db)

    cols = [c for c in changes if c[0] == "col"]
    custom = [c for c in changes if c[0] == "custom"]
    moved = [c for c in changes if c[0] == "delcustom"]
    print(f"Column changes: {len(cols)}")
    for _k, _id, u, col, old, new, why in sorted(cols, key=lambda c: (c[2], c[3])):
        print(f"  {u:>5}  {col:<14} {old!r} -> {new!r}  [{why}]")
    print(f"\nCustom fields to add: {len(custom)} on {len({c[2] for c in custom})} unit(s)")
    for _k, _id, u, label, _o, new, _w in sorted(custom, key=lambda c: c[2]):
        print(f"  {u:>5}  {label}: {new}")
    if moved:
        print(f"\nCustom fields removed (now real fields): {len(moved)}")
        for _k, _id, u, label, old, _cid, _w in sorted(moved, key=lambda c: c[2]):
            print(f"  {u:>5}  {label}: {old}")
    print(f"\nLeft alone: {len(notes)}")
    for n in notes:
        print(f"  {n}")

    if not args.apply:
        print("\nDry run only. Re-run with --apply to back up and write.")
        return 0
    if not changes:
        print("Nothing to do.")
        return 0

    backup_path = f"{args.database}.before-audit-import-{datetime.now():%Y%m%d-%H%M%S}"
    with sqlite3.connect(backup_path) as dest:
        db.backup(dest)
    print(f"\nBackup written: {backup_path}")
    with db:
        apply(db, changes)
    remaining, _ = plan(db)
    print(f"Applied {len(changes)} change(s). Still to do on a re-run: {len(remaining)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
