"""Departments: the groups a unit belongs to (Fire, Public Works, ...),
used as a column and a filter on the Equipment Table.

A department can sit inside another one (Water inside Public Works). A unit
picks its most specific department, and filtering on a department also
matches every unit in the departments inside it. So a Water truck shows up
under both Water and Public Works, and Fire trucks under neither."""
import sqlite3

from flask import Blueprint, flash, redirect, render_template, request, url_for

from ..db import get_db
from .auth import login_required, permission_required

bp = Blueprint("departments", __name__, url_prefix="/departments")

EDIT = "equipment.edit"
NAME_MAX = 60
PATH_SEP = " › "


def department_tree(db):
    """Every department in tree order (each followed by the ones inside it,
    alphabetical at each level), as dicts with depth, full path ("Public
    Works › Water") and ancestor_ids (outermost first). A broken parent
    link (a loop, or a missing parent) is treated as top level."""
    rows = [dict(r) for r in db.execute("SELECT id, name, parent_id FROM departments")]
    by_id = {r["id"]: r for r in rows}
    children = {}
    for r in rows:
        parent = r["parent_id"] if r["parent_id"] in by_id else None
        children.setdefault(parent, []).append(r)

    out, seen = [], set()

    def walk(parent_id, depth, ancestors):
        for r in sorted(children.get(parent_id, []), key=lambda d: d["name"].lower()):
            if r["id"] in seen:
                continue
            seen.add(r["id"])
            path_names = [by_id[a]["name"] for a in ancestors] + [r["name"]]
            out.append({**r, "depth": depth, "path": PATH_SEP.join(path_names),
                        "ancestor_ids": list(ancestors)})
            walk(r["id"], depth + 1, ancestors + [r["id"]])

    walk(None, 0, [])
    # Anything only reachable through a loop: show it at the top level.
    for r in sorted(rows, key=lambda d: d["name"].lower()):
        if r["id"] not in seen:
            seen.add(r["id"])
            out.append({**r, "depth": 0, "path": r["name"], "ancestor_ids": []})
            walk(r["id"], 1, [r["id"]])
    return out


def descendant_ids(tree, department_id):
    """The department itself and every department inside it, at any depth."""
    return {d["id"] for d in tree if d["id"] == department_id or department_id in d["ancestor_ids"]}


def _clean_name(raw):
    return " ".join((raw or "").split())[:NAME_MAX]


def _parent_from_form(db, raw):
    try:
        parent_id = int(raw)
    except (TypeError, ValueError):
        return None
    row = db.execute("SELECT id FROM departments WHERE id = ?", (parent_id,)).fetchone()
    return row["id"] if row else None


@bp.route("/")
@login_required
def index():
    db = get_db()
    tree = department_tree(db)
    direct = {r["department_id"]: r["n"] for r in db.execute(
        "SELECT department_id, COUNT(*) AS n FROM equipment"
        " WHERE department_id IS NOT NULL AND status != 'retired' GROUP BY department_id"
    )}
    for d in tree:
        d["direct_units"] = direct.get(d["id"], 0)
        d["all_units"] = sum(direct.get(i, 0) for i in descendant_ids(tree, d["id"]))
        # A department can't move inside itself or anything inside it.
        blocked = descendant_ids(tree, d["id"])
        d["parent_choices"] = [p for p in tree if p["id"] not in blocked]
    unassigned = db.execute(
        "SELECT COUNT(*) FROM equipment WHERE department_id IS NULL AND status != 'retired'"
    ).fetchone()[0]
    return render_template("departments/index.html", tree=tree, unassigned=unassigned)


@bp.route("/new", methods=("POST",))
@permission_required(EDIT)
def create():
    db = get_db()
    name = _clean_name(request.form.get("name"))
    if not name:
        flash("Give the department a name.", "error")
        return redirect(url_for("departments.index"))
    try:
        db.execute(
            "INSERT INTO departments (name, parent_id) VALUES (?, ?)",
            (name, _parent_from_form(db, request.form.get("parent_id"))),
        )
        db.commit()
        flash(f"Added {name}.", "success")
    except sqlite3.IntegrityError:
        flash(f"There's already a department called {name}.", "error")
    return redirect(url_for("departments.index"))


@bp.route("/<int:department_id>/edit", methods=("POST",))
@permission_required(EDIT)
def edit(department_id):
    db = get_db()
    tree = department_tree(db)
    if not any(d["id"] == department_id for d in tree):
        flash("That department no longer exists.", "error")
        return redirect(url_for("departments.index"))
    name = _clean_name(request.form.get("name"))
    if not name:
        flash("A department needs a name.", "error")
        return redirect(url_for("departments.index"))
    parent_id = _parent_from_form(db, request.form.get("parent_id"))
    if parent_id in descendant_ids(tree, department_id):
        flash("A department can't go inside itself or one of its own sub-departments.", "error")
        return redirect(url_for("departments.index"))
    try:
        db.execute("UPDATE departments SET name = ?, parent_id = ? WHERE id = ?",
                   (name, parent_id, department_id))
        db.commit()
        flash(f"Saved {name}.", "success")
    except sqlite3.IntegrityError:
        flash(f"There's already a department called {name}.", "error")
    return redirect(url_for("departments.index"))


@bp.route("/<int:department_id>/delete", methods=("POST",))
@permission_required(EDIT)
def delete(department_id):
    db = get_db()
    row = db.execute("SELECT * FROM departments WHERE id = ?", (department_id,)).fetchone()
    if row is None:
        return redirect(url_for("departments.index"))
    # Sub-departments move up to where this one was; its units keep
    # everything else and just have no department until one is picked.
    db.execute("UPDATE departments SET parent_id = ? WHERE parent_id = ?", (row["parent_id"], department_id))
    db.execute("UPDATE equipment SET department_id = NULL WHERE department_id = ?", (department_id,))
    db.execute("DELETE FROM departments WHERE id = ?", (department_id,))
    db.commit()
    flash(f"Removed {row['name']}.", "success")
    return redirect(url_for("departments.index"))
