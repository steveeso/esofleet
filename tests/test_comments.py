import sqlite3

import pytest

from app.db import get_db

from .conftest import login


def _part_and_unit(app):
    with app.app_context():
        db = get_db()
        cat = db.execute("INSERT INTO catalog_categories (name) VALUES ('Filters')").lastrowid
        item = db.execute(
            "INSERT INTO catalog_items (category_id, label, value) VALUES (?, 'Oil filter', 'PH10890')", (cat,)
        ).lastrowid
        unit = db.execute(
            "INSERT INTO equipment (unit_number, equipment_type, make, model) VALUES ('001', 'Truck', 'Ford', 'F-550')"
        ).lastrowid
        db.commit()
        return item, unit


def _comments(app):
    with app.app_context():
        return [dict(r) for r in get_db().execute("SELECT * FROM comments ORDER BY id")]


def test_anyone_can_comment_on_a_part_and_a_unit(app, client):
    item, unit = _part_and_unit(app)
    login(client, "viewer")
    resp = client.post("/comments/new", data={"item": item, "body": "Use a strap wrench, it's on tight"})
    assert resp.headers["Location"] == f"/catalog/items/{item}#comments"
    resp = client.post("/comments/new", data={"equipment": unit, "body": "Filter is behind the battery box"})
    assert resp.headers["Location"] == f"/equipment/{unit}#comments"

    part_page = client.get(f"/catalog/items/{item}").get_data(as_text=True)
    assert "it&#39;s on tight" in part_page and "battery box" not in part_page
    unit_page = client.get(f"/equipment/{unit}").get_data(as_text=True)
    assert "battery box" in unit_page and 'href="#comments">Comments (1)' in unit_page

    rows = _comments(app)
    assert [r["created_by"] for r in rows] == ["viewer", "viewer"]


def test_newest_first(app, client):
    item, _ = _part_and_unit(app)
    login(client, "editor")
    client.post("/comments/new", data={"item": item, "body": "first"})
    with app.app_context():
        db = get_db()
        db.execute("UPDATE comments SET created_at = '2026-01-01 00:00:00'")
        db.commit()
    client.post("/comments/new", data={"item": item, "body": "second"})
    page = client.get(f"/catalog/items/{item}").get_data(as_text=True)
    page = page[page.index('class="comment-list"'):]
    assert page.index("second") < page.index("first")


def test_empty_and_bad_targets_rejected(app, client):
    item, unit = _part_and_unit(app)
    login(client, "editor")
    client.post("/comments/new", data={"item": item, "body": "   "})
    assert _comments(app) == []
    assert client.post("/comments/new", data={"body": "no target"}).status_code == 400
    assert client.post("/comments/new", data={"item": item, "equipment": unit, "body": "both"}).status_code == 400
    assert client.post("/comments/new", data={"item": 9999, "body": "gone"}).status_code == 404
    assert client.post("/comments/new", data={"item": item, "body": "x" * 4001}).status_code == 302
    assert _comments(app) == []


def test_only_author_edits_author_or_admin_deletes(app, client):
    item, _ = _part_and_unit(app)
    login(client, "editor")
    client.post("/comments/new", data={"item": item, "body": "orignal typo"})
    page = client.get(f"/catalog/items/{item}").get_data(as_text=True)
    assert "/comments/1/edit" in page and "/comments/1/delete" in page
    client.post("/comments/1/edit", data={"body": "original, fixed"})
    row = _comments(app)[0]
    assert row["body"] == "original, fixed" and row["edited_at"] is not None
    client.get("/auth/logout")

    login(client, "viewer")
    assert "/comments/1/edit" not in client.get(f"/catalog/items/{item}").get_data(as_text=True)
    assert client.post("/comments/1/edit", data={"body": "hijacked"}).status_code == 403
    assert client.post("/comments/1/delete").status_code == 403
    assert _comments(app)[0]["body"] == "original, fixed"
    client.get("/auth/logout")

    login(client, "admin")
    page = client.get(f"/catalog/items/{item}").get_data(as_text=True)
    assert "/comments/1/delete" in page and "/comments/1/edit" not in page
    assert client.post("/comments/1/edit", data={"body": "admin rewrite"}).status_code == 403
    client.post("/comments/1/delete")
    assert _comments(app) == []


def test_comments_go_with_their_page_but_outlive_their_author(app, client):
    item, unit = _part_and_unit(app)
    login(client, "viewer")
    client.post("/comments/new", data={"item": item, "body": "on the part"})
    client.post("/comments/new", data={"equipment": unit, "body": "on the unit"})
    with app.app_context():
        db = get_db()
        db.execute("DELETE FROM users WHERE username = 'viewer'")
        db.execute("DELETE FROM catalog_items WHERE id = ?", (item,))
        db.commit()
    rows = _comments(app)
    assert [r["body"] for r in rows] == ["on the unit"]
    assert rows[0]["created_by"] == "viewer" and rows[0]["created_by_id"] is None


def test_a_comment_belongs_to_exactly_one_page(app):
    item, unit = _part_and_unit(app)
    with app.app_context():
        db = get_db()
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO comments (catalog_item_id, equipment_id, body) VALUES (?, ?, 'x')", (item, unit))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO comments (body) VALUES ('x')")
