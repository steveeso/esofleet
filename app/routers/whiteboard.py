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
import json
import re
from datetime import date, datetime, timedelta, timezone

from flask import Blueprint, abort, flash, g, make_response, redirect, render_template, request, url_for

from .. import search
from ..db import find_unit_by_number, get_db
from ..initials import initials_for
from ..sketch import clean_sketch, sketch_json
from .auth import login_required, permission_required
from .equipment import RETIRED, set_unit_status

bp = Blueprint("whiteboard", __name__, url_prefix="/whiteboard")

EDIT = "whiteboard.edit"
MAX_TEXT = 5000
MAX_LABEL = 80
# Repeated saves of one field by one person within this window are folded
# into one history row (typing autosaves every second).
HISTORY_FOLD_SECONDS = 120
# Only typed text is folded; taps (Done, status, ...) each get their own row.
FOLDED_FIELDS = {"description", "resolution", "reported_by", "reported_contact", "vendor", "date", "parts_eta"}

IN_SERVICE = "active"
REPAIR_REQUIRED = "repair_required"
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# --- helpers -----------------------------------------------------------------

def _username():
    return g.user["username"] if getattr(g, "user", None) is not None else None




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
        {"id": u["id"], "username": u["username"], "initials": initials_for(u)}
        for u in db.execute("SELECT id, username, initials FROM users ORDER BY username COLLATE NOCASE")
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


def _jobs(db, where="j.done_at IS NULL", params=(), order="j.id", limit=None):
    rows = db.execute(
        f"""SELECT j.*, e.unit_number, e.common_name, e.year, e.make, e.model,
                   e.status AS unit_status, e.priority AS unit_priority,
                   (SELECT group_concat(tag, '|') FROM equipment_tags t WHERE t.equipment_id = j.equipment_id) AS unit_tags,
                   (SELECT COUNT(*) FROM wb_job_notes n
                     WHERE n.job_id = j.id AND n.deleted_at IS NULL
                       AND (n.body != '' OR n.sketch IS NOT NULL)) AS note_count,
                   (SELECT COUNT(*) FROM wb_job_notes n
                     WHERE n.job_id = j.id AND n.deleted_at IS NULL AND n.sketch IS NOT NULL) AS sketch_count,
                   (SELECT n.id FROM wb_job_notes n
                     WHERE n.job_id = j.id AND n.deleted_at IS NULL AND n.body != ''
                     ORDER BY n.created_at DESC, n.id DESC LIMIT 1) AS latest_note_id
            FROM wb_jobs j LEFT JOIN equipment e ON e.id = j.equipment_id
            WHERE {where}
            ORDER BY {order}{f" LIMIT {int(limit)}" if limit else ""}""",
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
    latest = {}
    note_ids = [r["latest_note_id"] for r in rows if r["latest_note_id"]]
    if note_ids:
        marks = ",".join("?" * len(note_ids))
        for n in db.execute(
            f"SELECT id, body, created_by, created_at FROM wb_job_notes WHERE id IN ({marks})", note_ids
        ):
            latest[n["id"]] = {"body": n["body"], "created_by": n["created_by"], "created_at": n["created_at"]}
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
            "parts_eta_text": r["parts_eta_text"],
            "parts_eta_iso": r["parts_eta_iso"],
            "mechanic_ids": mechanics.get(r["id"], []),
            "affects_unit_status": bool(r["affects_unit_status"]),
            "struck": _struck_list(r["struck"]),
            "reported_by": r["reported_by"],
            "reported_contact": r["reported_contact"],
            "vendor": r["vendor"],
            "resolution": r["resolution"],
            "note_count": r["note_count"],
            "sketch_count": r["sketch_count"],
            "latest_note": latest.get(r["latest_note_id"]),
            "done_at": r["done_at"],
            "done_by": r["done_by"],
            "created_at": r["created_at"],
            "created_by": r["created_by"],
            "updated_at": r["updated_at"],
            "updated_by": r["updated_by"],
        })
    return out


# --- checklist ---------------------------------------------------------------
# Each line of a job's description is a checklist item. Struck lines are
# remembered by their text (trimmed, case-insensitive), so they stay struck
# when lines are added or moved around, and drop out when a line is deleted.

def _line_key(line):
    return " ".join(line.split()).lower()


def _struck_list(raw):
    try:
        value = json.loads(raw) if raw else []
    except ValueError:
        return []
    return [v for v in value if isinstance(v, str)]


def _clean_struck(struck, description):
    lines = {_line_key(line) for line in (description or "").splitlines() if line.strip()}
    out = []
    for item in struck or []:
        key = _line_key(str(item))
        if key in lines and key not in out:
            out.append(key)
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
    if field in FOLDED_FIELDS and last and last["field"] == field and last["changed_by"] == who:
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


@bp.route("/tv")
@login_required
def tv():
    """The shop TV: read-only, no menus, live. Meant for its own Viewer
    account, signed in once on the TV's browser."""
    return render_template("whiteboard/tv.html")


# --- JSON API ----------------------------------------------------------------

@bp.route("/api/board")
@login_required
def api_board():
    db = get_db()
    # Read first: a change landing mid-request then just means one extra
    # reload next time, never a missed one.
    rev = board_revision(db)
    return {
        "statuses": [dict(s) for s in statuses(db)],
        "users": _users(db),
        "jobs": _jobs(db),
        "oos": oos_units(db),
        "shop_notes": shop_notes(db),
        "shop_for": SHOP_FOR_TAGS,
        "snow": snow_panel(db),
        "can_set_up_snow": "whiteboard.snow" in g.perms,
        "rev": rev,
        "me": g.user["id"],
        "can_edit": EDIT in g.perms,
    }


def board_revision(db):
    row = db.execute("SELECT rev FROM wb_revision WHERE id = 1").fetchone()
    return row[0] if row else 0


@bp.route("/api/rev")
@login_required
def api_rev():
    """Polled every few seconds by every open board, job page and TV: tiny on
    purpose. A screen reloads the board only when this number has moved."""
    return {"rev": board_revision(get_db())}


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

    description = job["description"]
    if "description" in data:
        description = str(data["description"] or "")[:MAX_TEXT]
        change("description", "description", job["description"], description)

    if "struck" in data or "description" in data:
        wanted = data["struck"] if "struck" in data and isinstance(data["struck"], list) else job["struck"]
        struck = _clean_struck(wanted, description)
        if struck != job["struck"]:
            sets.append("struck = ?")
            params.append(json.dumps(struck) if struck else None)
            if "struck" in data:
                _record(db, job_id, "checklist", ", ".join(job["struck"]), ", ".join(struck))

    for field, limit in (("reported_by", MAX_LABEL), ("reported_contact", MAX_LABEL),
                         ("vendor", MAX_LABEL), ("resolution", MAX_TEXT)):
        if field in data:
            value = str(data[field] or "")[:limit]
            value = (value if field == "resolution" else " ".join(value.split())) or None
            if value is not None and not value.strip():
                value = None
            change(field, field, job[field], value)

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

    if "parts_eta_text" in data or "parts_eta_iso" in data:
        text = " ".join(str(data.get("parts_eta_text") or "").split())[:MAX_LABEL] or None
        iso = _clean_iso(data.get("parts_eta_iso")) if text else None
        if text != job["parts_eta_text"] or iso != job["parts_eta_iso"]:
            sets += ["parts_eta_text = ?", "parts_eta_iso = ?"]
            params += [text, iso]
            _record(db, job_id, "parts_eta", job["parts_eta_iso"] or job["parts_eta_text"], iso or text)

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


# --- job detail page ---------------------------------------------------------

def _notes(db, job_id):
    out = [
        dict(n) for n in db.execute(
            """SELECT id, body, sketch, created_at, created_by, updated_at, updated_by
               FROM wb_job_notes WHERE job_id = ? AND deleted_at IS NULL
               ORDER BY created_at, id""",
            (job_id,),
        )
    ]
    for n in out:
        n["sketch"] = sketch_json(n["sketch"])
    return out


def _note_json(row):
    n = dict(row)
    n["sketch"] = sketch_json(n.get("sketch"))
    return n


def _sketch_from(data):
    """(present, stored_value) for a request's "sketch"; aborts on junk."""
    if "sketch" not in data:
        return False, None
    try:
        return True, clean_sketch(data["sketch"])
    except (ValueError, TypeError):
        abort(make_response({"ok": False, "error": "That sketch couldn't be saved."}, 400))


def _history(db, job_id, limit=60):
    return [
        dict(h) for h in db.execute(
            """SELECT field, old_value, new_value, changed_by, changed_at
               FROM wb_job_history WHERE job_id = ? ORDER BY id DESC LIMIT ?""",
            (job_id, limit),
        )
    ]


@bp.route("/job/<int:job_id>")
@login_required
def job_page(job_id):
    db = get_db()
    _job_or_404(db, job_id)
    return render_template("whiteboard/job.html", job_id=job_id, can_edit=EDIT in g.perms)


@bp.route("/api/jobs/<int:job_id>")
@login_required
def api_job(job_id):
    db = get_db()
    rev = board_revision(db)
    return {
        "rev": rev,
        "job": _job_or_404(db, job_id),
        "notes": _notes(db, job_id),
        "history": _history(db, job_id),
        "statuses": [dict(s) for s in statuses(db)],
        "users": _users(db),
        "me": g.user["id"],
        "can_edit": EDIT in g.perms,
    }


@bp.route("/api/suggest/<field>")
@login_required
def api_suggest(field):
    """Type-ahead for Reported by / Vendor: names used before, most used
    first. Vendor also offers EsoFleet's supplier list."""
    if field not in ("reported_by", "vendor"):
        abort(404)
    db = get_db()
    values = [
        r[0] for r in db.execute(
            f"""SELECT {field} FROM wb_jobs WHERE {field} IS NOT NULL AND {field} != ''
                GROUP BY {field} COLLATE NOCASE ORDER BY COUNT(*) DESC, MAX(id) DESC LIMIT 200"""
        )
    ]
    if field == "vendor":
        seen = {v.lower() for v in values}
        for r in db.execute("SELECT name FROM suppliers ORDER BY name COLLATE NOCASE"):
            if r["name"] and r["name"].lower() not in seen:
                seen.add(r["name"].lower())
                values.append(r["name"])
    return {"values": values}


def _note_or_404(db, note_id):
    note = db.execute("SELECT * FROM wb_job_notes WHERE id = ?", (note_id,)).fetchone()
    if note is None:
        abort(404)
    return note


def _touch_job(db, job_id):
    db.execute(
        "UPDATE wb_jobs SET updated_at = datetime('now'), updated_by = ? WHERE id = ?",
        (_username(), job_id),
    )


@bp.route("/api/jobs/<int:job_id>/notes", methods=("POST",))
@permission_required(EDIT, json=True)
def api_add_note(job_id):
    """Called on a note's first character (so an untouched box leaves
    nothing behind); its timestamp is when it was started."""
    db = get_db()
    _job_or_404(db, job_id)
    data = _payload()
    body = str(data.get("body") or "")[:MAX_TEXT]
    _, sketch = _sketch_from(data)
    cur = db.execute(
        "INSERT INTO wb_job_notes (job_id, body, sketch, created_by, updated_by) VALUES (?, ?, ?, ?, ?)",
        (job_id, body, sketch, _username(), _username()),
    )
    if sketch:
        _record(db, job_id, "sketch", None, "added")
    _touch_job(db, job_id)
    db.commit()
    return {"ok": True, "note": _note_json(_note_or_404(db, cur.lastrowid))}


@bp.route("/api/notes/<int:note_id>", methods=("PATCH",))
@permission_required(EDIT, json=True)
def api_update_note(note_id):
    db = get_db()
    note = _note_or_404(db, note_id)
    data = _payload()
    body = str(data["body"] or "")[:MAX_TEXT] if "body" in data else note["body"]
    has_sketch, sketch = _sketch_from(data)
    if not has_sketch:
        sketch = note["sketch"]
    if body != note["body"] or sketch != note["sketch"]:
        db.execute(
            "UPDATE wb_job_notes SET body = ?, sketch = ?, updated_at = datetime('now'), updated_by = ? WHERE id = ?",
            (body, sketch, _username(), note_id),
        )
        if sketch and not note["sketch"]:
            _record(db, note["job_id"], "sketch", None, "added")
        _touch_job(db, note["job_id"])
        db.commit()
    return {"ok": True, "note": _note_json(_note_or_404(db, note_id))}


@bp.route("/api/notes/<int:note_id>", methods=("DELETE",))
@permission_required(EDIT, json=True)
def api_delete_note(note_id):
    db = get_db()
    note = _note_or_404(db, note_id)
    db.execute("UPDATE wb_job_notes SET deleted_at = datetime('now'), updated_by = ? WHERE id = ?",
               (_username(), note_id))
    _record(db, note["job_id"], "note removed", note["body"] or ("(sketch)" if note["sketch"] else ""), None)
    _touch_job(db, note["job_id"])
    db.commit()
    return {"ok": True}


@bp.route("/api/notes/<int:note_id>/restore", methods=("POST",))
@permission_required(EDIT, json=True)
def api_restore_note(note_id):
    """Undo for removing a note."""
    db = get_db()
    note = _note_or_404(db, note_id)
    db.execute("UPDATE wb_job_notes SET deleted_at = NULL WHERE id = ?", (note_id,))
    _record(db, note["job_id"], "note removed", None, note["body"] or ("(sketch)" if note["sketch"] else ""))
    _touch_job(db, note["job_id"])
    db.commit()
    return {"ok": True, "note": _note_json(_note_or_404(db, note_id))}


# --- finished jobs -----------------------------------------------------------

@bp.route("/finished")
@login_required
def finished():
    """Jobs marked Done, newest first, searchable. A convenience, not the
    official service record."""
    db = get_db()
    q = " ".join(request.args.get("q", "").split())
    where, params = "j.done_at IS NOT NULL", []
    if q:
        # Dashes and spaces don't matter ("930M" finds "930 M"); see app/search.py.
        digits = (q.lstrip("0") or "0") if q.isdigit() else None
        fields_sql, fields_params = search.match_any(
            ("j.description", "j.unit_label", "j.vendor", "j.resolution", "j.reported_by",
             "e.unit_number", "e.common_name"), q)
        tag_sql, tag_params = search.match("t.tag", q)
        note_sql, note_params = search.match("n.body", q)
        where += f""" AND (
            {fields_sql}
            OR (? IS NOT NULL AND LTRIM(e.unit_number, '0') = ?)
            OR EXISTS (SELECT 1 FROM equipment_tags t WHERE t.equipment_id = j.equipment_id AND {tag_sql})
            OR EXISTS (SELECT 1 FROM wb_job_notes n WHERE n.job_id = j.id AND n.deleted_at IS NULL AND {note_sql})
        )"""
        params = fields_params + [digits, digits] + tag_params + note_params
    jobs = _jobs(db, where, params, order="j.done_at DESC, j.id DESC", limit=300)
    names = {s["id"]: s["name"] for s in statuses(db)}
    return render_template("whiteboard/finished.html", jobs=jobs, q=q, status_names=names)


# --- Out of Service panel ----------------------------------------------------
# Driven by the unit record: every unit whose status is Out of Service. One
# source of truth, so the dashboard, unit pages and this panel always agree.

OUT_OF_SERVICE = "out_of_service"
RESTORABLE_STATUSES = {"active", "repair_required", "urgent_repair_required", "out_of_service"}


def oos_units(db):
    """Critical units first, then longest down (unknown start date last)."""
    rows = db.execute(
        """SELECT e.*, (SELECT group_concat(tag, '|') FROM equipment_tags t WHERE t.equipment_id = e.id) AS tags
           FROM equipment e WHERE e.status = ?
           ORDER BY (e.priority = 'Critical') DESC, (e.priority = 'High') DESC,
                    e.status_changed_at IS NULL, e.status_changed_at, CAST(e.unit_number AS INTEGER)""",
        (OUT_OF_SERVICE,),
    ).fetchall()
    names = {s["id"]: s for s in statuses(db)}
    out = []
    for r in rows:
        unit = _unit_json(r)
        job = db.execute(
            """SELECT id, status_id, parts_eta_text, parts_eta_iso FROM wb_jobs
               WHERE equipment_id = ? AND done_at IS NULL ORDER BY id LIMIT 1""",
            (r["id"],),
        ).fetchone()
        st = names.get(job["status_id"]) if job else None
        unit.update({
            "since": r["status_changed_at"],
            "since_by": r["status_changed_by"],
            "job_id": job["id"] if job else None,
            "job_status": st["name"] if st else None,
            "job_status_color": st["color"] if st else None,
            # Only while the job's status is one that asks for it.
            "parts_eta_iso": job["parts_eta_iso"] if st and st["asks_parts_eta"] else None,
            "parts_eta_text": job["parts_eta_text"] if st and st["asks_parts_eta"] else None,
        })
        out.append(unit)
    return out


def _status_snapshot(db, equipment_id):
    row = db.execute(
        "SELECT status, status_changed_at, status_changed_by FROM equipment WHERE id = ?", (equipment_id,)
    ).fetchone()
    if row is None:
        abort(404)
    snap = dict(row)
    # Whether the board was holding it in Repair Required, so Undo can
    # hand that back too.
    snap["raised"] = db.execute(
        "SELECT 1 FROM wb_unit_status_raised WHERE equipment_id = ?", (equipment_id,)
    ).fetchone() is not None
    return snap


def tag_out(db, equipment_id):
    """Deliberate, never prompted: mark the unit Out of Service."""
    set_unit_status(db, equipment_id, OUT_OF_SERVICE)
    sync_unit_status(db, equipment_id)   # the board no longer owns its status


def back_in_service(db, equipment_id):
    """In Service again -- or Repair Required if open jobs still say so."""
    set_unit_status(db, equipment_id, IN_SERVICE)
    sync_unit_status(db, equipment_id)


def _status_response(db, equipment_id, previous):
    db.commit()
    return {
        "ok": True,
        "previous": previous,
        "unit": _unit_json(db.execute("SELECT * FROM equipment WHERE id = ?", (equipment_id,)).fetchone()),
        "oos": oos_units(db),
    }


@bp.route("/api/units/<int:equipment_id>/tag-out", methods=("POST",))
@permission_required(EDIT, json=True)
def api_tag_out(equipment_id):
    db = get_db()
    previous = _status_snapshot(db, equipment_id)
    if previous["status"] == RETIRED:
        return {"ok": False, "error": "That unit is retired."}, 400
    tag_out(db, equipment_id)
    return _status_response(db, equipment_id, previous)


@bp.route("/api/units/<int:equipment_id>/back-in-service", methods=("POST",))
@permission_required(EDIT, json=True)
def api_back_in_service(equipment_id):
    db = get_db()
    previous = _status_snapshot(db, equipment_id)
    if previous["status"] == OUT_OF_SERVICE:
        back_in_service(db, equipment_id)
    return _status_response(db, equipment_id, previous)


@bp.route("/api/units/<int:equipment_id>/restore-status", methods=("POST",))
@permission_required(EDIT, json=True)
def api_restore_status(equipment_id):
    """Undo for tag out / back in service: put back the status and the date
    it was set, so "days down" carries on from where it was."""
    db = get_db()
    data = _payload()
    status = data.get("status")
    if status not in RESTORABLE_STATUSES:
        abort(400)
    changed_at = data.get("status_changed_at")
    if changed_at is not None and not re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", str(changed_at)):
        abort(400)
    _status_snapshot(db, equipment_id)
    db.execute(
        """UPDATE equipment SET status = ?, status_changed_at = ?, status_changed_by = ?, updated_at = datetime('now')
           WHERE id = ?""",
        (status, changed_at, str(data.get("status_changed_by") or "")[:MAX_LABEL] or None, equipment_id),
    )
    if data.get("raised") and status == REPAIR_REQUIRED:
        db.execute("INSERT OR IGNORE INTO wb_unit_status_raised (equipment_id) VALUES (?)", (equipment_id,))
    else:
        db.execute("DELETE FROM wb_unit_status_raised WHERE equipment_id = ?", (equipment_id,))
    sync_unit_status(db, equipment_id)
    return _status_response(db, equipment_id, None)


# From the unit's own page (plain form buttons, back to the page).
@bp.route("/units/<int:equipment_id>/tag-out", methods=("POST",))
@permission_required(EDIT)
def form_tag_out(equipment_id):
    db = get_db()
    if _status_snapshot(db, equipment_id)["status"] != RETIRED:
        tag_out(db, equipment_id)
        db.commit()
        flash("Tagged out of service.", "success")
    return redirect(url_for("equipment.detail", equipment_id=equipment_id))


@bp.route("/units/<int:equipment_id>/back-in-service", methods=("POST",))
@permission_required(EDIT)
def form_back_in_service(equipment_id):
    db = get_db()
    if _status_snapshot(db, equipment_id)["status"] == OUT_OF_SERVICE:
        back_in_service(db, equipment_id)
        db.commit()
        flash("Back in service.", "success")
    return redirect(url_for("equipment.detail", equipment_id=equipment_id))


# --- Shop notes panel --------------------------------------------------------

SHOP_FOR_TAGS = ["Everyone", "Day Shift", "Afternoon Shift"]


def _shop_note_json(r):
    return {
        "id": r["id"], "body": r["body"], "sketch": sketch_json(r["sketch"]), "struck": _struck_list(r["struck"]),
        "for_tag": r["for_tag"], "expires_on": r["expires_on"],
        "created_at": r["created_at"], "created_by": r["created_by"],
        "updated_at": r["updated_at"], "updated_by": r["updated_by"],
        "done_at": r["done_at"],
    }


def shop_notes(db):
    """Open notes that haven't expired, newest first."""
    rows = db.execute(
        """SELECT * FROM wb_shop_notes
           WHERE done_at IS NULL AND (body != '' OR sketch IS NOT NULL)
             AND (expires_on IS NULL OR expires_on >= ?)
           ORDER BY created_at DESC, id DESC""",
        (date.today().isoformat(),),
    ).fetchall()
    return [_shop_note_json(r) for r in rows]


def _shop_note_or_404(db, note_id):
    r = db.execute("SELECT * FROM wb_shop_notes WHERE id = ?", (note_id,)).fetchone()
    if r is None:
        abort(404)
    return r


def _apply_shop_note(db, note, data):
    body = note["body"]
    sets, params = [], []
    if "body" in data:
        body = str(data["body"] or "")[:MAX_TEXT]
        sets.append("body = ?"); params.append(body)
    if "struck" in data or "body" in data:
        wanted = data["struck"] if isinstance(data.get("struck"), list) else _struck_list(note["struck"])
        # Only list items (not the title line) can be struck.
        items = "\n".join(body.splitlines()[1:])
        struck = _clean_struck(wanted, items)
        sets.append("struck = ?"); params.append(json.dumps(struck) if struck else None)
    if "for_tag" in data:
        tag = " ".join(str(data["for_tag"] or "").split())[:MAX_LABEL] or None
        sets.append("for_tag = ?"); params.append(tag)
    if "expires_on" in data:
        sets.append("expires_on = ?"); params.append(_clean_iso(data["expires_on"]))
    has_sketch, sketch = _sketch_from(data)
    if has_sketch:
        sets.append("sketch = ?"); params.append(sketch)
    if sets:
        db.execute(
            f"UPDATE wb_shop_notes SET {', '.join(sets)}, updated_at = datetime('now'), updated_by = ? WHERE id = ?",
            params + [_username(), note["id"]],
        )


@bp.route("/api/shop-notes", methods=("POST",))
@permission_required(EDIT, json=True)
def api_create_shop_note():
    """Called on the note's first character; its stamp is when it was started."""
    db = get_db()
    cur = db.execute(
        "INSERT INTO wb_shop_notes (created_by, updated_by) VALUES (?, ?)", (_username(), _username())
    )
    _apply_shop_note(db, _shop_note_or_404(db, cur.lastrowid), _payload())
    db.commit()
    return {"ok": True, "note": _shop_note_json(_shop_note_or_404(db, cur.lastrowid))}


@bp.route("/api/shop-notes/<int:note_id>", methods=("PATCH",))
@permission_required(EDIT, json=True)
def api_update_shop_note(note_id):
    db = get_db()
    _apply_shop_note(db, _shop_note_or_404(db, note_id), _payload())
    db.commit()
    return {"ok": True, "note": _shop_note_json(_shop_note_or_404(db, note_id))}


@bp.route("/api/shop-notes/<int:note_id>/done", methods=("POST",))
@permission_required(EDIT, json=True)
def api_shop_note_done(note_id):
    db = get_db()
    _shop_note_or_404(db, note_id)
    db.execute(
        "UPDATE wb_shop_notes SET done_at = COALESCE(done_at, datetime('now')), done_by = COALESCE(done_by, ?) WHERE id = ?",
        (_username(), note_id),
    )
    db.commit()
    return {"ok": True, "note": _shop_note_json(_shop_note_or_404(db, note_id))}


@bp.route("/api/shop-notes/<int:note_id>/undone", methods=("POST",))
@permission_required(EDIT, json=True)
def api_shop_note_undone(note_id):
    db = get_db()
    _shop_note_or_404(db, note_id)
    db.execute("UPDATE wb_shop_notes SET done_at = NULL, done_by = NULL WHERE id = ?", (note_id,))
    db.commit()
    return {"ok": True, "note": _shop_note_json(_shop_note_or_404(db, note_id))}


# --- snow equipment ------------------------------------------------------------
# Units that get plows, sanders and blowers put on and taken off through the
# winter. Anyone who can use the board ticks what's on each one; which units
# are listed, and whether the section shows at all, is set on the Snow
# equipment page (whiteboard_snow.py) by whoever has "whiteboard.snow".

# kind: (group heading, [(gear key, label), ...]). Order is display order.
SNOW_KINDS = {
    "truck": ("Trucks", [("front_plow", "Front plow"), ("belly_plow", "Belly plow"), ("sander", "Sander")]),
    "machine": ("Machines", [("plow", "Plow"), ("blower", "Blower")]),
}
SNOW_SETTING = "snow_panel"
# The bold last box on each row. Separate from the gear ticks: a dump truck
# keeps its belly plow on all winter, so ticks alone don't mean it's ready.
SNOW_READY_LABEL = "Winter ops ready"
# The box after it: not ready and can't be made ready (down for repairs).
# Neither box ticked means not ready yet, but it could be made ready.
# Ready and Broken can't both be on: ticking one clears the other.
SNOW_BROKEN_LABEL = "Broken"


def setting(db, key, default=None):
    row = db.execute("SELECT value FROM wb_settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def snow_enabled(db):
    return setting(db, SNOW_SETTING, "0") == "1"


def _gear_list(raw, kind):
    keys = {k for k, _ in SNOW_KINDS.get(kind, SNOW_KINDS["truck"])[1]}
    try:
        val = json.loads(raw or "[]")
    except ValueError:
        return []
    return [k for k in val if k in keys] if isinstance(val, list) else []


def snow_units(db):
    rows = db.execute(
        """SELECT e.*, s.kind, s.gear, s.ready AS snow_ready, s.broken AS snow_broken, s.updated_at AS gear_updated_at, s.updated_by AS gear_updated_by,
                  (SELECT COUNT(*) FROM wb_jobs j WHERE j.equipment_id = e.id AND j.done_at IS NULL) AS open_jobs
           FROM wb_snow_units s JOIN equipment e ON e.id = s.equipment_id
           ORDER BY CAST(e.unit_number AS INTEGER), e.unit_number"""
    ).fetchall()
    out = []
    for r in rows:
        kind = r["kind"] if r["kind"] in SNOW_KINDS else "truck"
        unit = _unit_json(r)
        unit.update({
            "kind": kind,
            "gear": _gear_list(r["gear"], kind),
            "ready": bool(r["snow_ready"]),
            "broken": bool(r["snow_broken"]),
            "updated_at": r["gear_updated_at"],
            "updated_by": r["gear_updated_by"],
            "open_jobs": r["open_jobs"],
        })
        out.append(unit)
    return out


def snow_groups(db):
    """[{kind, title, gear: [{key, label}], units: [...]}, ...]; groups with no units left out."""
    units = snow_units(db)
    out = []
    for kind, (title, gear) in SNOW_KINDS.items():
        mine = [u for u in units if u["kind"] == kind]
        if mine:
            out.append({"kind": kind, "title": title,
                        "gear": [{"key": k, "label": label} for k, label in gear], "units": mine})
    return out


def snow_panel(db):
    """None while the section is switched off (summer)."""
    if not snow_enabled(db):
        return None
    return {"groups": snow_groups(db), "ready_label": SNOW_READY_LABEL, "broken_label": SNOW_BROKEN_LABEL}


@bp.route("/api/snow/<int:equipment_id>", methods=("PATCH",))
@permission_required(EDIT, json=True)
def api_snow_gear(equipment_id):
    """Tick or untick one thing on a unit: {"gear": "sander", "on": true},
    the Winter ops ready box: {"ready": true}, or the Broken box:
    {"broken": true}. Ready and Broken can't both be on, so turning one on
    turns the other off."""
    db = get_db()
    row = db.execute("SELECT * FROM wb_snow_units WHERE equipment_id = ?", (equipment_id,)).fetchone()
    if row is None:
        abort(404)
    data = request.get_json(silent=True) or {}
    if "ready" in data or "broken" in data:
        flag, other = ("ready", "broken") if "ready" in data else ("broken", "ready")
        on = 1 if data.get(flag) else 0
        db.execute(
            f"""UPDATE wb_snow_units SET {flag} = ?, {other} = CASE WHEN ? THEN 0 ELSE {other} END,
                   updated_at = datetime('now'), updated_by = ?
               WHERE equipment_id = ?""",
            (on, on, _username(), equipment_id),
        )
        db.commit()
        unit = next((u for u in snow_units(db) if u["id"] == equipment_id), None)
        return {"ok": True, "unit": unit}
    kind = row["kind"] if row["kind"] in SNOW_KINDS else "truck"
    keys = [k for k, _ in SNOW_KINDS[kind][1]]
    key = data.get("gear")
    if key not in keys:
        return {"error": "That isn't something this unit takes."}, 400
    gear = set(_gear_list(row["gear"], kind))
    if data.get("on"):
        gear.add(key)
    else:
        gear.discard(key)
    db.execute(
        """UPDATE wb_snow_units SET gear = ?, updated_at = datetime('now'), updated_by = ?
           WHERE equipment_id = ?""",
        (json.dumps([k for k in keys if k in gear]), _username(), equipment_id),
    )
    db.commit()
    unit = next((u for u in snow_units(db) if u["id"] == equipment_id), None)
    return {"ok": True, "unit": unit}
