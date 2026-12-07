"""Whiteboard status admin (stage 7): add, rename, reorder, colour and
remove the statuses a job can have, and pick which one new jobs start at
and which ask for a Parts ETA.

Everything saves as it's changed. Removing a status moves its jobs to
another one; Undo puts the status back and moves them back."""
import re
import sqlite3

from flask import Blueprint, render_template, request

from ..db import get_db
from .auth import permission_required
from .whiteboard import _record

bp = Blueprint("whiteboard_statuses", __name__, url_prefix="/whiteboard/statuses")

MANAGE = "whiteboard.statuses"
COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
# Offered as swatches. All dark enough for white text on the TV.
PALETTE = ["#7C3AED", "#2563EB", "#0891B2", "#059669", "#65A30D", "#D97706",
           "#B45309", "#DC2626", "#DB2777", "#4B5563", "#1E3A8A", "#7F1D1D"]
NAME_MAX = 40


def _error(message, code=400):
    return {"ok": False, "error": message}, code


def _list(db):
    rows = db.execute(
        """SELECT s.*,
                  (SELECT COUNT(*) FROM wb_jobs j WHERE j.status_id = s.id AND j.done_at IS NULL) AS open_jobs
           FROM wb_statuses s ORDER BY s.sort_order, s.id"""
    ).fetchall()
    return [dict(r) for r in rows]


def _status_or_404(db, status_id):
    row = db.execute("SELECT * FROM wb_statuses WHERE id = ?", (status_id,)).fetchone()
    if row is None:
        return None
    return row


def _renumber(db, ids):
    for order, sid in enumerate(ids):
        db.execute("UPDATE wb_statuses SET sort_order = ? WHERE id = ?", (order, sid))


def _ordered_ids(db):
    return [r[0] for r in db.execute("SELECT id FROM wb_statuses ORDER BY sort_order, id")]


def _response(db, **extra):
    return {"ok": True, "statuses": _list(db), **extra}


@bp.route("/")
@permission_required(MANAGE)
def page():
    return render_template("whiteboard/statuses.html", palette=PALETTE)


@bp.route("/api")
@permission_required(MANAGE, json=True)
def api_list():
    return _response(get_db())


@bp.route("/api", methods=("POST",))
@permission_required(MANAGE, json=True)
def api_create():
    db = get_db()
    data = request.get_json(silent=True) or {}
    taken = {r[0].lower() for r in db.execute("SELECT name FROM wb_statuses")}
    name = (data.get("name") or "").strip()[:NAME_MAX]
    if not name:
        name, n = "New status", 2
        while name.lower() in taken:
            name, n = f"New status {n}", n + 1
    elif name.lower() in taken:
        return _error(f'There is already a status called "{name}".')
    used = {r[0].upper() for r in db.execute("SELECT color FROM wb_statuses")}
    color = next((c for c in PALETTE if c.upper() not in used), PALETTE[-3])
    order = db.execute("SELECT COALESCE(MAX(sort_order), -1) + 1 FROM wb_statuses").fetchone()[0]
    new_id = db.execute(
        "INSERT INTO wb_statuses (name, color, sort_order) VALUES (?, ?, ?)", (name, color, order)
    ).lastrowid
    db.commit()
    return _response(db, created=new_id)


@bp.route("/api/<int:status_id>", methods=("PATCH",))
@permission_required(MANAGE, json=True)
def api_update(status_id):
    db = get_db()
    status = _status_or_404(db, status_id)
    if status is None:
        return _error("That status was removed.", 404)
    data = request.get_json(silent=True) or {}

    if "name" in data:
        name = (data["name"] or "").strip()[:NAME_MAX]
        if not name:
            return _error("A status needs a name.")
        try:
            db.execute("UPDATE wb_statuses SET name = ? WHERE id = ?", (name, status_id))
        except sqlite3.IntegrityError:
            return _error(f'There is already a status called "{name}".')
    if "color" in data:
        if not COLOR.match(str(data["color"] or "")):
            return _error("Pick a colour.")
        db.execute("UPDATE wb_statuses SET color = ? WHERE id = ?", (data["color"].upper(), status_id))
    if "asks_parts_eta" in data:
        db.execute("UPDATE wb_statuses SET asks_parts_eta = ? WHERE id = ?",
                   (1 if data["asks_parts_eta"] else 0, status_id))
    if data.get("is_default"):
        # Exactly one: new jobs start here.
        db.execute("UPDATE wb_statuses SET is_default = CASE WHEN id = ? THEN 1 ELSE 0 END", (status_id,))
    db.commit()
    return _response(db)


@bp.route("/api/order", methods=("POST",))
@permission_required(MANAGE, json=True)
def api_order():
    db = get_db()
    ids = (request.get_json(silent=True) or {}).get("ids") or []
    current = _ordered_ids(db)
    if sorted(map(str, ids)) != sorted(map(str, current)):
        # Someone added or removed one meanwhile: send back the real list.
        return _error("The list changed on another screen. Try again.", 409)
    _renumber(db, [int(i) for i in ids])
    db.commit()
    return _response(db)


@bp.route("/api/<int:status_id>", methods=("DELETE",))
@permission_required(MANAGE, json=True)
def api_remove(status_id):
    """Remove a status, moving every job on it (open and finished) to
    move_to. Returns what Undo needs to put it all back."""
    db = get_db()
    status = _status_or_404(db, status_id)
    if status is None:
        return _error("That status was already removed.", 404)
    ids = _ordered_ids(db)
    if len(ids) < 2:
        return _error("The board needs at least one status.")
    data = request.get_json(silent=True) or {}
    move_to = data.get("move_to")
    target = _status_or_404(db, move_to) if move_to is not None else None
    if target is None or target["id"] == status_id:
        return _error("Pick where its jobs should go.")

    jobs = db.execute("SELECT id, done_at FROM wb_jobs WHERE status_id = ?", (status_id,)).fetchall()
    for j in jobs:
        db.execute("UPDATE wb_jobs SET status_id = ? WHERE id = ?", (target["id"], j["id"]))
        if j["done_at"] is None:
            _record(db, j["id"], "status", status["name"], target["name"])
    if status["is_default"]:
        db.execute("UPDATE wb_statuses SET is_default = 1 WHERE id = ?", (target["id"],))
    db.execute("DELETE FROM wb_statuses WHERE id = ?", (status_id,))
    _renumber(db, [i for i in ids if i != status_id])
    db.commit()
    return _response(db, removed={
        "status": dict(status), "position": ids.index(status_id),
        "moved": [j["id"] for j in jobs], "move_to": target["id"],
    })


@bp.route("/api/restore", methods=("POST",))
@permission_required(MANAGE, json=True)
def api_restore():
    """Undo a removal: the status comes back where it was, with the jobs
    that were moved off it (if they haven't been changed since)."""
    db = get_db()
    data = request.get_json(silent=True) or {}
    s = data.get("status") or {}
    try:
        sid, name = int(s["id"]), str(s["name"]).strip()[:NAME_MAX]
    except (KeyError, TypeError, ValueError):
        return _error("Nothing to undo.")
    color = s.get("color") if COLOR.match(str(s.get("color") or "")) else PALETTE[-3]
    if _status_or_404(db, sid) is not None:
        return _response(db)   # already back
    try:
        db.execute(
            "INSERT INTO wb_statuses (id, name, color, sort_order, is_default, asks_parts_eta) VALUES (?, ?, ?, 0, 0, ?)",
            (sid, name, color, 1 if s.get("asks_parts_eta") else 0),
        )
    except sqlite3.IntegrityError:
        return _error(f'Can\'t undo: there is a status called "{name}" again now.', 409)
    ids = [i for i in _ordered_ids(db) if i != sid]
    pos = max(0, min(int(data.get("position") or 0), len(ids)))
    _renumber(db, ids[:pos] + [sid] + ids[pos:])
    if s.get("is_default"):
        db.execute("UPDATE wb_statuses SET is_default = CASE WHEN id = ? THEN 1 ELSE 0 END", (sid,))

    move_to = data.get("move_to")
    back = db.execute(
        "SELECT name FROM wb_statuses WHERE id = ?", (move_to,)
    ).fetchone()
    for job_id in data.get("moved") or []:
        job = db.execute("SELECT id, done_at FROM wb_jobs WHERE id = ? AND status_id = ?", (job_id, move_to)).fetchone()
        if job is None:
            continue   # changed since: leave it where someone put it
        db.execute("UPDATE wb_jobs SET status_id = ? WHERE id = ?", (sid, job["id"]))
        if job["done_at"] is None and back:
            _record(db, job["id"], "status", back["name"], name)
    db.commit()
    return _response(db)
