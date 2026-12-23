"""Switches the units Eso confirmed on 2026-12-23 from kilometers to hours
(equipment.meter_type). Every unit starts out on kilometers by default, so
the machines, generators, mowers, boats and so on were never set.

Only the meter type changes; readings are never converted. If a listed unit
already has a reading, it is still switched, and the number is printed so it
can be checked against the machine. A unit set to miles was set by hand, so
it is reported and left alone. Unit 027 (possibly miles) isn't in the list.

Dry run by default. With --apply it backs the database up next to itself
first (SQLite online backup), then makes every change in one transaction.
Safe to run twice: units already on hours are skipped.

    python scripts/set_hour_meters_2026_12_23.py /opt/esofleet/instance/fleet.sqlite
    python scripts/set_hour_meters_2026_12_23.py /opt/esofleet/instance/fleet.sqlite --apply
"""
import argparse
import os
import sqlite3
import sys
from datetime import datetime

HOUR_UNITS = (
    # Excavators, loaders, backhoe, skid steer
    "080", "082", "084", "085", "086", "088", "097", "100", "101",
    # Forklifts, rollers, tractors
    "010", "099", "071", "074", "093", "213", "214",
    # Mowers, Zambonis
    "206", "207", "208", "209", "210", "212", "900", "902",
    # Generators
    "072", "144", "145", "146", "147", "148", "149", "153",
    # Compressor, welders, pump, chipper, light tower
    "049", "029", "078", "162", "095", "115",
    # Side-by-side, crack sealer, asphalt recycler, KM8000, boats
    "009", "021", "059", "102", "150", "151", "152",
)


def plan(db):
    """Sorts the listed units into to_switch, already, miles and missing.
    The first three hold (id, unit_number, make, model, meter_reading)."""
    to_switch, already, miles, missing = [], [], [], []
    buckets = {"kilometers": to_switch, "hours": already, "miles": miles}
    for unit in HOUR_UNITS:
        row = db.execute(
            "SELECT id, unit_number, make, model, meter_reading, meter_type"
            " FROM equipment WHERE unit_number = ?", (unit,)
        ).fetchone()
        if row is None:
            missing.append(unit)
        else:
            buckets[row[5]].append(tuple(row[:5]))
    return to_switch, already, miles, missing


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("database")
    ap.add_argument("--apply", action="store_true", help="actually switch (default is a dry run)")
    args = ap.parse_args(argv)

    if not os.path.isfile(args.database):
        print(f"No database at {args.database}")
        return 1
    db = sqlite3.connect(args.database)
    to_switch, already, miles, missing = plan(db)

    print(f"Kilometers -> hours: {len(to_switch)} unit(s)")
    for _id, unit, make, model, reading in to_switch:
        flag = f"  <-- CHECK: has a reading of {reading:,}, number is kept as is" if reading else ""
        print(f"  {unit}  {' '.join(filter(None, (make, model)))}{flag}")
    print(f"Already on hours: {', '.join(r[1] for r in already) or 'none'}")
    if miles:
        print(f"Set to miles, left alone: {', '.join(r[1] for r in miles)}")
    if missing:
        print(f"Not found in EsoFleet: {', '.join(missing)}")

    if not args.apply:
        print("\nDry run only. Re-run with --apply to back up and switch.")
        return 0
    if not to_switch:
        print("\nNothing to switch.")
        return 0

    backup_path = f"{args.database}.before-hour-meters-{datetime.now():%Y%m%d-%H%M%S}"
    dest = sqlite3.connect(backup_path)
    db.backup(dest)
    dest.close()
    print(f"\nBackup written: {backup_path}")

    with db:
        switched = sum(
            db.execute(
                "UPDATE equipment SET meter_type = 'hours', updated_at = datetime('now')"
                " WHERE id = ? AND meter_type = 'kilometers'", (row[0],)
            ).rowcount
            for row in to_switch
        )
    print(f"Switched {switched} unit(s) to hours.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
