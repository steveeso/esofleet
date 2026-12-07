"""The Whiteboard: the shop job board (docs/whiteboard-spec.md).

Self-contained module: its own wb_* tables, this router, the
templates/whiteboard/ pages and static/whiteboard/ scripts. It reads users
and equipment, and the only thing it writes outside wb_* is a unit's
status, through the rollup in sync_unit_status():

- an open job on an In Service unit puts the unit in Repair Required
- finishing the unit's last such job puts it back In Service, but only
  if it was the board that raised it (wb_unit_status_raised)
- Out of Service / Retired / Urgent Repair Required are never touched
- jobs with affects_unit_status = 0 ("info only") don't count

The page is drawn by static/whiteboard/board.js from the JSON API below,
so it can be refreshed in place without disturbing whoever is typing.
Saving is live: every field is sent as it's typed (no Save button), and
history is recorded silently in wb_job_history.
"""
import re
from datetime import date, datetime, timedelta, timezone

from flask import Blueprint, abort, g, render_template, request

from ..db import find_unit_by_number, get_db
from .auth import login_required, permission_required
from .equipment import RETIRED, set_unit_status

bp = Blueprint("whiteboard", __name__, url_prefix="/whiteboard")

EDIT = "whiteboard.edit"
MAX_TEXT = 5000
MAX_LABEL = 80
# Repeated saves of one field by one person within this window are folded
# into one history row (typing autosaves every second).
HISTORY_FOLD_SECONDS = 120

IN_SERVICE = "active"
REPAIR_REQUIRED = "repair_required"
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# --- helpers -----------------------------------------------------------------

def _username():
    return g.user["username"] if getattr(g, "user", None) is not None else None


def initials(username):
    """"steve.eso" -> "SE", "Mike" -> "MI": first letter of each part if the
    name has separators, else its first two letters."""
    parts = [p for p in re.split(r"[\s._\-]+", username or "") if p]
    if len(parts) >= 2:
        return (parts[0][0] + parts[1][0]).upper()
    return (parts[0][:2] if parts else "?").upper()


def _clean_iso(value):
    """A real YYYY-MM-DD date string, or None."""
    if not value or not ISO_DATE.match(value):
        return None
    try:
        date.fromisoformat(value)
    except ValueError:
        return None
    return value


def statuses(db):
    return db.execute("SELECT * FROM wb_statuses ORDER BY sort_order, id").fetchall()


def default_status_id(db):
    row = db.execute(
        "SELECT id FROM wb_statuses ORDER BY is_default DESC, sort_order, id LIMIT 1"
    ).fetchone()
    return row["id"] if row else None


def _users(db):
    return [
        {"id": u["id"], "username": u["username"], "initials": initials(u["username"])}
        for u in db.execute("SELECT id, username FROM users ORDER BY username COLLATE NOCASE")
    ]


def _unit_json(row):
    if row is None:
        return None
    ymm = " ".join(str(v) for v in (row["year"], row["make"], row["model"]) if v)
    return {
        "id": row["id"],
        "number": row["unit_number"],
        "common_name": row["common_name"],
        "ymm": ymm,
        "status": row["status"],
        "priority": row["priority"] or "Standard",
        "tags": row["tags"].split("|") if "tags" in row.keys() and row["tags"] else [],
    }


def _jobs(db, where="j.done_at IS NULL", params=()):
    rows = db.execute(
        f"""SELECT j.*, e.unit_number, e.common_name, e.year, e.make, e.model,
                   e.status AS unit_status, e.priority AS unit_priority,
                   (SELECT group_concat(tag, '|') FROM equipment_tags t WHERE t.equipment_id = j.equipment_id) AS unit_tags
            FROM wb_jobs j LEFT JOIN equipment e ON e.id = j.equipment_id
            WHERE {where}
            ORDER BY j.id""",
        params,
    ).fetchall()
    mechanics = {}
    if rows:
        ids = [r["id"] for r in rows]
        marks = ",".join("?" * len(ids))
        for m in db.execute(
            f"SELECT job_id, user_id FROM wb_job_mechanics WHERE job_id IN ({marks}) ORDER BY rowid", ids
        ):
            mechanics.setdefault(m["job_id"], []).append(m["user_id"])
    out = []
    for r in rows:
        unit = None
        if r["equipment_id"] is not None:
            unit = {
                "id": r["equipment_id"],
                "number": r["unit_number"],
                "common_name": r["common_name"],
                "ymm": " ".join(str(v) for v in (r["year"], r["make"], r["model"]) if v),
                "status": r["unit_status"],
                "priority": r["unit_priority"] or "Standard",
                "tags": r["unit_tags"].split("|") if r["unit_tags"] else [],
            }
        out.append({
            "id": r["id"],
            "unit": unit,
            "unit_label": r["unit_label"],
            "description": r["description"],
            "status_id": r["status_id"],
            "date_text": r["date_text"],
            "date_iso": r["date_iso"],
            "mechanic_ids": mechanics.get(r["id"], []),
            "affects_unit_status": bool(r["affects_unit_status"]),
            "done_at": r["done_at"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
            "updated_by": r["updated_by"],
        })
    return out


def _job_or_404(db, job_id):
    jobs = _jobs(db, "j.id = ?", (job_id,))
    if not jobs:
        abort(404)
    return jobs[0]


def _record(db, job_id, field, old, new):
    """Silent history. Folds a burst of edits to one field by one person
    into a single row, keeping the value from before the burst."""
    if (old or "") == (new or ""):
        return
    who = _username()
    last = db.execute(
        """SELECT id, changed_by, changed_at, field FROM wb_job_history
           WHERE job_id = ? ORDER BY id DESC LIMIT 1""",
        (job_id,),
    ).fetchone()
    if last and last["field"] == field and last["changed_by"] == who:
        now = datetime.now(timezone.utc).replace(tzinfo=None)  # SQLite's datetime('now') is UTC
        age = now - datetime.fromisoformat(last["changed_at"])
        if age <= timedelta(seconds=HISTORY_FOLD_SECONDS):
            db.execute(
                "UPDATE wb_job_history SET new_value = ?, changed_at = datetime('now') WHERE id = ?",
                (new, last["id"]),
            )
            return
    db.execute(
        "INSERT INTO wb_job_history (job_id, field, old_value, new_value, changed_by) VALUES (?, ?, ?, ?, ?)",
        (job_id, field, old, new, who),
    )


# --- unit status rollup ------------------------------------------------------

def sync_unit_status(db, equipment_id):
    """Make the unit's summary status agree with its open jobs (see the
    module docstring for the rules). Safe to call any time."""
    if equipment_id is None:
        return
    unit = db.execute("SELECT status FROM equipment WHERE id = ?", (equipment_id,)).fetchone()
    if unit is None:
        return
    open_jobs = db.execute(
        """SELECT COUNT(*) FROM wb_jobs
           WHERE equipment_id = ? AND done_at IS NULL AND affects_unit_status = 1""",
        (equipment_id,),
    ).fetchone()[0]
    raised = db.execute(
        "SELECT 1 FROM wb_unit_status_raised WHERE equipment_id = ?", (equipment_id,)
    ).fetchone() is not None

    if open_jobs and unit["status"] == IN_SERVICE:
        set_unit_status(db, equipment_id, REPAIR_REQUIRED)
        db.execute("INSERT OR IGNORE INTO wb_unit_status_raised (equipment_id) VALUES (?)", (equipment_id,))
    elif not open_jobs and raised:
        if unit["status"] == REPAIR_REQUIRED:
            set_unit_status(db, equipment_id, IN_SERVICE)
        # Whatever happened, the board no longer holds this unit up.
        db.execute("DELETE FROM wb_unit_status_raised WHERE equipment_id = ?", (equipment_id,))
    elif open_jobs and raised and unit["status"] != REPAIR_REQUIRED:
        # Someone changed it by hand since (e.g. tagged it out); from now
        # on it's theirs, so the board won't later put it back In Service.
        db.execute("DELETE FROM wb_unit_status_raised WHERE equipment_id = ?", (equipment_id,))


# --- unit lookup -------------------------------------------------------------

def search_units(db, q, limit=12):
    """Units for the type-ahead: by number (leading zeros ignored, so "46"
    finds "046"), Common Name, or tag ("fire" lists every fire unit).
    Best matches first; retired units left out."""
    q = " ".join((q or "").split())
    if not q:
        return []
    digits = (q.lstrip("0") or "0") if q.isdigit() else None
    like = f"%{q}%"
    rows = db.execute(
        f"""SELECT e.*,
                (SELECT group_concat(tag, '|') FROM equipment_tags t WHERE t.equipment_id = e.id) AS tags,
                CASE
                  WHEN ? IS NOT NULL AND LTRIM(e.unit_number, '0') = ? THEN 0
                  WHEN ? IS NOT NULL AND LTRIM(e.unit_number, '0') LIKE ? || '%' THEN 1
                  WHEN e.common_name LIKE ? THEN 2
                  WHEN e.common_name LIKE ? || '%' THEN 3
                  WHEN EXISTS (SELECT 1 FROM equipment_tags t WHERE t.equipment_id = e.id AND t.tag LIKE ?) THEN 4
                  ELSE 5
                END AS rank
            FROM equipment e
            WHERE e.status != ?
              AND (
                (? IS NOT NULL AND LTRIM(e.unit_number, '0') LIKE ? || '%')
                OR e.unit_number LIKE ?
                OR e.common_name LIKE ?
                OR EXISTS (SELECT 1 FROM equipment_tags t WHERE t.equipment_id = e.id AND t.tag LIKE ?)
              )
            ORDER BY rank, CAST(e.unit_number AS INTEGER), e.unit_number
            LIMIT ?""",
        (digits, digits, digits, digits, q, q, q, RETIRED, digits, digits, like, like, like, limit),
    ).fetchall()
    return [_unit_json(r) for r in rows]


def resolve_unit_text(db, text):
    """Free text typed in the Unit box, not picked from the list: link it to
    a unit when it can only mean one (its number, or its exact Common
    Name); otherwise keep it as a label ("Shop"). Tags aren't used here --
    "fire" is a group, not a unit. Returns (equipment_id, label)."""
    text = " ".join((text or "").split())[:MAX_LABEL]
    if not text:
        return None, None
    if text.isdigit():
        unit = find_unit_by_number(db, text)
        if unit is not None and unit["status"] != RETIRED:
            return unit["id"], None
    rows = db.execute(
        "SELECT id FROM equipment WHERE common_name = ? COLLATE NOCASE AND status != ?", (text, RETIRED)
    ).fetchall()
    if len(rows) == 1:
        return rows[0]["id"], None
    return None, text


# --- pages -------------------------------------------------------------------

@bp.route("/")
@login_required
def board():
    return render_template("whiteboard/board.html", can_edit=EDIT in g.perms)


# --- JSON API ----------------------------------------------------------------

@bp.route("/api/board")
@login_required
def api_board():
    db = get_db()
    return {
        "statuses": [dict(s) for s in statuses(db)],
        "users": _users(db),
        "jobs": _jobs(db),
        "me": g.user["id"],
        "can_edit": EDIT in g.perms,
    }


@bp.route("/api/units")
@login_required
def api_units():
    return {"units": search_units(get_db(), request.args.get("q", ""))}


def _apply(db, job, data):
    """Apply the fields present in `data` to the job (a dict from _jobs, or
    None for a brand-new one whose row already exists). Returns the set of
    equipment ids whose status may need re-syncing."""
    job_id = job["id"]
    touched = set()
    sets, params = [], []

    def change(field, column, old, new):
        if (old if old is not None else "") != (new if new is not None else ""):
            sets.append(f"{column} = ?")
            params.append(new)
            _record(db, job_id, field, None if old is None else str(old), None if new is None else str(new))

    if "equipment_id" in data or "unit_text" in data:
        if data.get("equipment_id"):
            row = db.execute("SELECT id FROM equipment WHERE id = ?", (data["equipment_id"],)).fetchone()
            equipment_id, label = (row["id"], None) if row else (None, None)
        else:
            equipment_id, label = resolve_unit_text(db, data.get("unit_text"))
        old_eid = job["unit"]["id"] if job["unit"] else None
        old_display = job["unit"]["number"] if job["unit"] else job["unit_label"]
        new_display = label
        if equipment_id:
            new_display = db.execute("SELECT unit_number FROM equipment WHERE id = ?", (equipment_id,)).fetchone()[0]
        if old_eid != equipment_id or (job["unit_label"] or None) != label:
            sets += ["equipment_id = ?", "unit_label = ?"]
            params += [equipment_id, label]
            _record(db, job_id, "unit", old_display, new_display)
            touched.update(x for x in (old_eid, equipment_id) if x)

    if "description" in data:
        change("description", "description", job["description"], str(data["description"] or "")[:MAX_TEXT])

    if "status_id" in data:
        new = data["status_id"]
        if new is not None and not db.execute("SELECT 1 FROM wb_statuses WHERE id = ?", (new,)).fetchone():
            new = job["status_id"]
        if new != job["status_id"]:
            names = {s["id"]: s["name"] for s in statuses(db)}
            sets.append("status_id = ?")
            params.append(new)
            _record(db, job_id, "status", names.get(job["status_id"]), names.get(new))

    if "date_text" in data or "date_iso" in data:
        text = " ".join(str(data.get("date_text") or "").split())[:MAX_LABEL] or None
        iso = _clean_iso(data.get("date_iso")) if text else None
        if text != job["date_text"] or iso != job["date_iso"]:
            sets += ["date_text = ?", "date_iso = ?"]
            params += [text, iso]
            _record(db, job_id, "date", job["date_iso"] or job["date_text"], iso or text)

    if "affects_unit_status" in data:
        new = 1 if data["affects_unit_status"] else 0
        if new != int(job["affects_unit_status"]):
            sets.append("affects_unit_status = ?")
            params.append(new)
            _record(db, job_id, "affects_unit_status", str(int(job["affects_unit_status"])), str(new))
            if job["unit"]:
                touched.add(job["unit"]["id"])

    if "mechanic_ids" in data:
        valid = {r["id"] for r in db.execute("SELECT id FROM users")}
        wanted = []
        for uid in data["mechanic_ids"] or []:
            if isinstance(uid, int) and uid in valid and uid not in wanted:
                wanted.append(uid)
        if wanted != job["mechanic_ids"]:
            db.execute("DELETE FROM wb_job_mechanics WHERE job_id = ?", (job_id,))
            for uid in wanted:
                db.execute("INSERT INTO wb_job_mechanics (job_id, user_id) VALUES (?, ?)", (job_id, uid))
            names = {u["id"]: u["username"] for u in _users(db)}
            _record(
                db, job_id, "mechanics",
                ", ".join(names.get(u, "?") for u in job["mechanic_ids"]),
                ", ".join(names.get(u, "?") for u in wanted),
            )
            sets.append("id = id")  # still bump updated_at

    if sets:
        db.execute(
            f"UPDATE wb_jobs SET {', '.join(sets)}, updated_at = datetime('now'), updated_by = ? WHERE id = ?",
            params + [_username(), job_id],
        )
    return touched


def _payload():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    return data


@bp.route("/api/jobs", methods=("POST",))
@permission_required(EDIT, json=True)
def api_create_job():
    """Called the moment a new row gets its first character or unit, so a
    "+" that's never typed into leaves nothing behind."""
    db = get_db()
    data = _payload()
    cur = db.execute(
        "INSERT INTO wb_jobs (status_id, created_by, updated_by) VALUES (?, ?, ?)",
        (default_status_id(db), _username(), _username()),
    )
    job_id = cur.lastrowid
    touched = _apply(db, _job_or_404(db, job_id), data)
    job = _job_or_404(db, job_id)
    if job["unit"]:
        touched.add(job["unit"]["id"])
    for eid in touched:
        sync_unit_status(db, eid)
    db.commit()
    return {"ok": True, "job": _job_or_404(db, job_id)}


@bp.route("/api/jobs/<int:job_id>", methods=("PATCH",))
@permission_required(EDIT, json=True)
def api_update_job(job_id):
    db = get_db()
    job = _job_or_404(db, job_id)
    touched = _apply(db, job, _payload())
    if job["done_at"] is None:
        for eid in touched:
            sync_unit_status(db, eid)
    db.commit()
    return {"ok": True, "job": _job_or_404(db, job_id)}


@bp.route("/api/jobs/<int:job_id>/done", methods=("POST",))
@permission_required(EDIT, json=True)
def api_done(job_id):
    db = get_db()
    job = _job_or_404(db, job_id)
    if job["done_at"] is None:
        db.execute(
            "UPDATE wb_jobs SET done_at = datetime('now'), done_by = ?, updated_at = datetime('now'), updated_by = ? WHERE id = ?",
            (_username(), _username(), job_id),
        )
        _record(db, job_id, "done", None, "done")
        if job["unit"]:
            sync_unit_status(db, job["unit"]["id"])
        db.commit()
    return {"ok": True, "job": _job_or_404(db, job_id)}


@bp.route("/api/jobs/<int:job_id>/undone", methods=("POST",))
@permission_required(EDIT, json=True)
def api_undone(job_id):
    """Undo for Done: back on the board, unit status re-synced."""
    db = get_db()
    job = _job_or_404(db, job_id)
    if job["done_at"] is not None:
        db.execute(
            "UPDATE wb_jobs SET done_at = NULL, done_by = NULL, updated_at = datetime('now'), updated_by = ? WHERE id = ?",
            (_username(), job_id),
        )
        _record(db, job_id, "done", "done", None)
        if job["unit"]:
            sync_unit_status(db, job["unit"]["id"])
        db.commit()
    return {"ok": True, "job": _job_or_404(db, job_id)}


def open_jobs_for_unit(db, equipment_id):
    """For the unit page: this unit's jobs still on the board, with their
    status names."""
    names = {s["id"]: s for s in statuses(db)}
    jobs = _jobs(db, "j.done_at IS NULL AND j.equipment_id = ?", (equipment_id,))
    for j in jobs:
        s = names.get(j["status_id"])
        j["status_name"] = s["name"] if s else None
        j["status_color"] = s["color"] if s else None
    return jobs
