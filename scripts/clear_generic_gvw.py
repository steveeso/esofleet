"""Clears the generic GVW weight-class text that the VIN decoder (NHTSA vPIC)
put into equipment.factory_gvw, e.g.

    "Class 8: 33,001 lb and above (14,969 kg and above)"

Only values that match vPIC's class-range wording exactly are cleared; a
real number typed in from a door decal or insurance papers is never touched.

Dry run by default (prints what it would clear). With --apply it first copies
the database next to itself (fleet.sqlite.before-gvw-cleanup-<timestamp>)
using SQLite's online backup, then clears the matches in one transaction.

    python scripts/clear_generic_gvw.py /opt/esofleet/instance/fleet.sqlite
    python scripts/clear_generic_gvw.py /opt/esofleet/instance/fleet.sqlite --apply
"""
import argparse
import re
import sqlite3
import sys
from datetime import datetime

_NUM = r"[\d,]+"
GENERIC_GVW_RE = re.compile(
    rf"^Class \d[A-Z]?: {_NUM}(?: - {_NUM})? lb(?: or less| and above)?"
    rf" \({_NUM}(?: - {_NUM})? kg(?: or less| and above)?\)$"
)


def is_generic_gvw(value):
    return bool(value) and bool(GENERIC_GVW_RE.match(str(value).strip()))


def find_generic(db):
    rows = db.execute(
        "SELECT id, unit_number, factory_gvw FROM equipment"
        " WHERE factory_gvw IS NOT NULL AND TRIM(factory_gvw) <> ''"
        " ORDER BY unit_number"
    ).fetchall()
    matches = [r for r in rows if is_generic_gvw(r[2])]
    kept = [r for r in rows if not is_generic_gvw(r[2])]
    return matches, kept


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("database")
    ap.add_argument("--apply", action="store_true", help="actually clear (default is a dry run)")
    args = ap.parse_args(argv)

    db = sqlite3.connect(args.database)
    matches, kept = find_generic(db)

    print(f"Generic class text to clear: {len(matches)} unit(s)")
    for _id, unit, val in matches:
        print(f"  {unit:>6}  {val}")
    print(f"Other Factory GVW values left alone: {len(kept)}")
    for _id, unit, val in kept:
        print(f"  {unit:>6}  {val}")

    if not args.apply:
        print("\nDry run only. Re-run with --apply to back up and clear.")
        return 0
    if not matches:
        print("Nothing to clear.")
        return 0

    backup_path = f"{args.database}.before-gvw-cleanup-{datetime.now():%Y%m%d-%H%M%S}"
    with sqlite3.connect(backup_path) as dest:
        db.backup(dest)
    print(f"\nBackup written: {backup_path}")

    with db:
        for _id, _unit, val in matches:
            db.execute(
                "UPDATE equipment SET factory_gvw = NULL WHERE id = ? AND factory_gvw = ?",
                (_id, val),
            )
    remaining, _ = find_generic(db)
    print(f"Cleared {len(matches)}. Generic values remaining: {len(remaining)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
