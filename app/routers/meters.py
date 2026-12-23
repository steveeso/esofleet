"""Rapid meter entry: work through a stack of paper trip forms without
opening each unit. Type the unit number, Tab, the reading, Enter, repeat.
Saves into the same meter history as a unit's own "Log reading" form."""
import re
from datetime import date, timedelta

from flask import Blueprint, render_template, request, url_for

from ..db import get_db
from .auth import permission_required
from .equipment import _resync_meter_reading, record_meter_reading

bp = Blueprint("meters", __name__, url_prefix="/meters")

# More than this per day since the last reading is far more likely a slipped
# digit than real use, so the page asks before saving it.
MAX_PER_DAY = {"kilometers": 500, "miles": 300, "hours": 24}
MAX_READING = 9_999_999


def _units(db, equipment_id=None):
    """What the page needs to know about each unit (or just one). A reading
    of 0 is the placeholder a unit starts with, not something anyone read
    off a dash, so it never counts as the last reading."""
    where, params = ("WHERE e.id = ?", (equipment_id,)) if equipment_id else ("", ())
    rows = db.execute(
        f"""SELECT e.id, e.unit_number, e.common_name, e.year, e.make, e.model,
                   e.equipment_type, e.meter_type, e.status, r.reading, r.recorded_at
            FROM equipment e
            LEFT JOIN equipment_meter_readings r ON r.id = (
                SELECT id FROM equipment_meter_readings
                WHERE equipment_id = e.id AND reading > 0
                ORDER BY recorded_at DESC, id DESC LIMIT 1)
            {where}
            ORDER BY e.unit_number""",
        params,
    ).fetchall()
    return [
        {
            "id": r["id"],
            "unit": r["unit_number"],
            "common_name": r["common_name"] or "",
            "name": " ".join(str(p) for p in (r["year"], r["make"], r["model"]) if p) or r["equipment_type"],
            "meter_type": r["meter_type"],
            "retired": r["status"] == "retired",
            "last": r["reading"],
            "last_date": r["recorded_at"],
            "url": url_for("equipment.detail", equipment_id=r["id"], _anchor="meter-history"),
        }
        for r in rows
    ]


def _parse_reading(raw):
    """A whole number from what was typed ("68,432", "3218.5"), or None.
    Readings are stored whole, so tenths are dropped."""
    text = re.sub(r"[,\s]", "", str(raw or ""))
    if not re.fullmatch(r"[0-9]+(\.[0-9]*)?", text):
        return None
    return int(text.split(".")[0])


def _warnings(db, unit, reading, on):
    """Reasons this reading looks like a typo. Compared with the readings
    either side of its date, so a backdated one isn't judged against today's."""
    meter = unit["meter_type"]
    before = db.execute(
        """SELECT reading, recorded_at FROM equipment_meter_readings
           WHERE equipment_id = ? AND reading > 0 AND recorded_at <= ?
           ORDER BY recorded_at DESC, id DESC LIMIT 1""",
        (unit["id"], on.isoformat()),
    ).fetchone()
    after = db.execute(
        """SELECT reading, recorded_at FROM equipment_meter_readings
           WHERE equipment_id = ? AND reading > 0 AND recorded_at > ?
           ORDER BY recorded_at, id LIMIT 1""",
        (unit["id"], on.isoformat()),
    ).fetchone()

    warnings = []
    if unit["retired"]:
        warnings.append("This unit is retired.")
    if before:
        gain = reading - before["reading"]
        same_day = before["recorded_at"][:10] == on.isoformat()
        if gain == 0 and same_day:
            warnings.append("This exact reading is already saved for that date.")
        elif gain < 0:
            warnings.append(
                f"That's lower than {before['reading']:,} {meter} on {before['recorded_at'][:10]}.")
        else:
            try:
                days = max(1, (on - date.fromisoformat(before["recorded_at"][:10])).days)
            except ValueError:
                days = None
            if days and gain > MAX_PER_DAY[meter] * days:
                warnings.append(
                    f"That's {gain:,} {meter} more than on {before['recorded_at'][:10]}.")
    if after and reading > after["reading"]:
        warnings.append(
            f"That's higher than the later reading of {after['reading']:,} {meter} on {after['recorded_at'][:10]}.")
    return warnings


@bp.route("/")
@permission_required("equipment.edit")
def index():
    return render_template(
        "meters/index.html",
        units=_units(get_db()),
        yesterday=(date.today() - timedelta(days=1)).isoformat(),
    )


@bp.route("/", methods=("POST",))
@permission_required("equipment.edit", json=True)
def save():
    """Save one reading. If it looks like a typo, nothing is saved and the
    reply says why; the page sends it again with confirm once told to."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return {"ok": False, "error": "Nothing to save."}, 400
    db = get_db()

    equipment_id = data.get("equipment_id")
    found = _units(db, equipment_id) if isinstance(equipment_id, int) and equipment_id > 0 else []
    if not found:
        return {"ok": False, "field": "unit", "error": "That unit isn't in EsoFleet."}, 400
    unit = found[0]

    reading = _parse_reading(data.get("reading"))
    if not reading or reading > MAX_READING:
        return {"ok": False, "field": "reading", "error": "Type the meter reading as a number."}, 400

    try:
        on = date.fromisoformat(str(data.get("recorded_at") or ""))
    except ValueError:
        return {"ok": False, "field": "date", "error": "Pick a date."}, 400
    # One day's grace: the browser's clock can be ahead of the server's.
    if on > date.today() + timedelta(days=1):
        return {"ok": False, "field": "date", "error": "That date is in the future."}, 400

    if data.get("confirm") is not True:
        warnings = _warnings(db, unit, reading, on)
        if warnings:
            return {"ok": False, "field": "reading", "warnings": warnings}

    record_meter_reading(db, unit["id"], reading, on.isoformat())
    reading_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
    db.commit()
    return {
        "ok": True,
        "id": reading_id,
        "reading": reading,
        "recorded_at": on.isoformat(),
        "previous": unit["last"],
        "unit": _units(db, unit["id"])[0],
    }


@bp.route("/<int:reading_id>/undo", methods=("POST",))
@permission_required("equipment.delete", json=True)
def undo(reading_id):
    db = get_db()
    row = db.execute(
        "SELECT equipment_id FROM equipment_meter_readings WHERE id = ?", (reading_id,)
    ).fetchone()
    if row is None:
        return {"ok": False, "error": "That reading was already removed."}, 404
    db.execute("DELETE FROM equipment_meter_readings WHERE id = ?", (reading_id,))
    _resync_meter_reading(db, row["equipment_id"])
    db.commit()
    return {"ok": True, "unit": _units(db, row["equipment_id"])[0]}
