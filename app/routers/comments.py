from flask import Blueprint, abort, flash, g, redirect, request, url_for

from .. import permissions
from ..db import get_db
from .auth import login_required
from .reports import notify_new_comment

bp = Blueprint("comments", __name__, url_prefix="/comments")

MAX_LENGTH = 4000


def comments_for(db, catalog_item_id=None, equipment_id=None):
    """A part's or a unit's comments, newest first -- the latest word on
    something is usually the one that matters."""
    column = "catalog_item_id" if catalog_item_id is not None else "equipment_id"
    return db.execute(
        f"SELECT * FROM comments WHERE {column} = ? ORDER BY created_at DESC, id DESC",
        (catalog_item_id if catalog_item_id is not None else equipment_id,),
    ).fetchall()


def _page_for(comment_or_ids):
    if comment_or_ids["catalog_item_id"]:
        return url_for("catalog.item_detail", item_id=comment_or_ids["catalog_item_id"], _anchor="comments")
    return url_for("equipment.detail", equipment_id=comment_or_ids["equipment_id"], _anchor="comments")


def _comment_or_404(db, comment_id):
    comment = db.execute("SELECT * FROM comments WHERE id = ?", (comment_id,)).fetchone()
    if comment is None:
        abort(404)
    return comment


def _is_author(comment):
    return comment["created_by_id"] is not None and comment["created_by_id"] == g.user["id"]


def _read_body():
    body = (request.form.get("body") or "").strip()
    if not body:
        return None, "A comment can't be empty."
    if len(body) > MAX_LENGTH:
        return None, f"That's too long -- keep a comment under {MAX_LENGTH:,} characters."
    return body, None


@bp.route("/new", methods=("POST",))
@login_required
def new():
    db = get_db()
    try:
        item_id = int(request.form.get("item") or 0) or None
        equipment_id = int(request.form.get("equipment") or 0) or None
    except ValueError:
        abort(400)
    if (item_id is None) == (equipment_id is None):
        abort(400)
    if item_id and not db.execute("SELECT 1 FROM catalog_items WHERE id = ?", (item_id,)).fetchone():
        abort(404)
    if equipment_id and not db.execute("SELECT 1 FROM equipment WHERE id = ?", (equipment_id,)).fetchone():
        abort(404)
    target = {"catalog_item_id": item_id, "equipment_id": equipment_id}

    body, error = _read_body()
    if error:
        flash(error, "error")
        return redirect(_page_for(target))
    cur = db.execute(
        """INSERT INTO comments (catalog_item_id, equipment_id, body, created_by_id, created_by)
           VALUES (?, ?, ?, ?, ?)""",
        (item_id, equipment_id, body, g.user["id"], g.user["username"]),
    )
    notify_new_comment(db, cur.lastrowid)
    db.commit()
    return redirect(_page_for(target))


@bp.route("/<int:comment_id>/edit", methods=("POST",))
@login_required
def edit(comment_id):
    """Only the author can reword their own comment."""
    db = get_db()
    comment = _comment_or_404(db, comment_id)
    if not _is_author(comment):
        abort(403)
    body, error = _read_body()
    if error:
        flash(error, "error")
    elif body != comment["body"]:
        db.execute(
            "UPDATE comments SET body = ?, edited_at = datetime('now') WHERE id = ?", (body, comment_id)
        )
        # So the admins' notification shows what the comment says now.
        db.execute("UPDATE reports SET message = ? WHERE comment_id = ?", (body, comment_id))
        db.commit()
    return redirect(_page_for(comment))


@bp.route("/<int:comment_id>/delete", methods=("POST",))
@login_required
def delete(comment_id):
    """The author can remove their own comment; an admin can remove anyone's
    (spam, something out of date, something that shouldn't be there)."""
    db = get_db()
    comment = _comment_or_404(db, comment_id)
    if not (_is_author(comment) or g.user["role"] == permissions.ADMIN_ROLE):
        abort(403)
    db.execute("DELETE FROM comments WHERE id = ?", (comment_id,))
    # A notification for a comment that's gone has nothing left to see.
    db.execute("DELETE FROM reports WHERE comment_id = ?", (comment_id,))
    db.commit()
    flash("Comment deleted.", "success")
    return redirect(_page_for(comment))
