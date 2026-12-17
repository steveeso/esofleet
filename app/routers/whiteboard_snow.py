"""Whiteboard snow equipment setup: switch the snow section on for winter
and off for summer, and choose which trucks are on it. What each truck has
on (front plow, belly plow, sander) is ticked on the board itself.

Switching it off only hides the section: the truck list and what's ticked
are kept for next winter."""
import re

from flask import Blueprint, flash, redirect, render_template, request, url_for

from ..db import find_unit_by_number, get_db
from .auth import permission_required
from .whiteboard import SNOW_KINDS, SNOW_SETTING, snow_enabled, snow_units

bp = Blueprint("whiteboard_snow", __name__, url_prefix="/whiteboard/snow")

MANAGE = "whiteboard.snow"


@bp.route("/")
@permission_required(MANAGE)
def page():
    db = get_db()
    units = snow_units(db)
    for u in units:
        labels = dict(SNOW_KINDS[u["kind"]][1])
        u["gear_labels"] = [labels[k] for k in u["gear"]]
    groups = [
        {"kind": kind, "title": title, "labels": dict(gear), "units": [u for u in units if u["kind"] == kind]}
        for kind, (title, gear) in SNOW_KINDS.items()
    ]
    return render_template("whiteboard/snow.html", enabled=snow_enabled(db), groups=groups, total=len(units))


@bp.route("/switch", methods=("POST",))
@permission_required(MANAGE)
def switch():
    db = get_db()
    on = request.form.get("on") == "1"
    db.execute(
        "INSERT INTO wb_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SNOW_SETTING, "1" if on else "0"),
    )
    db.commit()
    flash("Snow equipment is showing on the board." if on else
          "Snow equipment is hidden from the board. The list and what's ticked are kept for next winter.",
          "success")
    return redirect(url_for(".page"))


@bp.route("/add", methods=("POST",))
@permission_required(MANAGE)
def add():
    """One or more unit numbers: "046, 047 051", into one group (kind).
    Numbers that don't match exactly one unit are listed back, not guessed
    at. A unit already in the other group is moved, and starts unticked
    (its Broken mark stays: that is about the unit, not what is on it)."""
    db = get_db()
    kind = request.form.get("kind", "truck")
    if kind not in SNOW_KINDS:
        kind = "truck"
    numbers = [n for n in re.split(r"[\s,;]+", request.form.get("units", "")) if n]
    added, already, moved, unknown = [], [], [], []
    for n in numbers:
        unit = find_unit_by_number(db, n)
        if unit is None:
            unknown.append(n)
            continue
        have = db.execute("SELECT kind FROM wb_snow_units WHERE equipment_id = ?", (unit["id"],)).fetchone()
        if have is None:
            db.execute("INSERT INTO wb_snow_units (equipment_id, kind) VALUES (?, ?)", (unit["id"], kind))
            added.append(unit["unit_number"])
        elif have["kind"] == kind:
            already.append(unit["unit_number"])
        else:
            db.execute(
                "UPDATE wb_snow_units SET kind = ?, gear = '[]', ready = 0 WHERE equipment_id = ?", (kind, unit["id"])
            )
            moved.append(unit["unit_number"])
    db.commit()
    title = SNOW_KINDS[kind][0]
    if added:
        flash(f"Added to {title}: " + ", ".join(added) + ".", "success")
    if moved:
        flash(f"Moved to {title}: " + ", ".join(moved) + ".", "success")
    if already:
        flash("Already on the list: " + ", ".join(already) + ".", "success")
    if unknown:
        flash("No single unit matches " + ", ".join(unknown) +
              ". Check the number (or that it isn't shared by two units).", "error")
    if not numbers:
        flash("Type one or more unit numbers.", "error")
    return redirect(url_for(".page"))


@bp.route("/<int:equipment_id>/remove", methods=("POST",))
@permission_required(MANAGE)
def remove(equipment_id):
    db = get_db()
    row = db.execute(
        """SELECT e.unit_number FROM wb_snow_units s JOIN equipment e ON e.id = s.equipment_id
           WHERE s.equipment_id = ?""",
        (equipment_id,),
    ).fetchone()
    db.execute("DELETE FROM wb_snow_units WHERE equipment_id = ?", (equipment_id,))
    db.commit()
    if row:
        flash(f"Took {row['unit_number']} off the snow list.", "success")
    return redirect(url_for(".page"))
