from app import create_app
from app.db import get_db

from .conftest import login


def _part(app):
    with app.app_context():
        db = get_db()
        cat = db.execute("INSERT INTO catalog_categories (name) VALUES ('Filters')").lastrowid
        item = db.execute(
            "INSERT INTO catalog_items (category_id, label, value) VALUES (?, 'Oil filter', 'PH10890')", (cat,)
        ).lastrowid
        db.commit()
        return item


def _reports(app):
    with app.app_context():
        return [dict(r) for r in get_db().execute("SELECT * FROM reports ORDER BY id")]


def test_new_comment_notifies_admins(app, client):
    item = _part(app)
    login(client, "editor")
    client.post("/comments/new", data={"item": item, "body": "Use a strap wrench"})
    [report] = _reports(app)
    assert report["kind"] == "comment" and report["message"] == "Use a strap wrench"
    assert report["catalog_item_id"] == item and report["comment_id"] == 1 and report["status"] == "open"
    # Not in the commenter's own Reports list -- they didn't file a report.
    page = client.get("/reports/").get_data(as_text=True)
    assert "strap wrench" not in page and 'Open <span class="count">0<' in page
    client.get("/auth/logout")

    login(client, "admin")
    assert 'nav-badge-alert">1<' in client.get("/").get_data(as_text=True)
    page = client.get("/reports/").get_data(as_text=True)
    assert "New comment" in page and "Use a strap wrench" in page
    assert f'href="/catalog/items/{item}#comment-1"' in page
    assert "Mark seen" in page and 'name="admin_reply"' not in page

    client.post("/reports/1/resolve")
    assert "nav-badge-alert" not in client.get("/").get_data(as_text=True)
    assert "Seen by admin" in client.get("/reports/?status=resolved").get_data(as_text=True)


def test_admins_own_comments_dont_notify(app, client):
    item = _part(app)
    login(client, "admin")
    client.post("/comments/new", data={"item": item, "body": "Note to self"})
    assert _reports(app) == []


def test_unit_comment_links_to_the_unit(app, client):
    with app.app_context():
        db = get_db()
        unit = db.execute(
            "INSERT INTO equipment (unit_number, equipment_type, make, model) VALUES ('001', 'Truck', 'Ford', 'F-550')"
        ).lastrowid
        db.commit()
    login(client, "viewer")
    client.post("/comments/new", data={"equipment": unit, "body": "Filter behind the battery box"})
    client.get("/auth/logout")
    login(client, "admin")
    assert f'href="/equipment/{unit}#comment-1"' in client.get("/reports/").get_data(as_text=True)


def test_edit_and_delete_keep_the_notification_in_step(app, client):
    item = _part(app)
    login(client, "editor")
    client.post("/comments/new", data={"item": item, "body": "typo'd"})
    client.post("/comments/1/edit", data={"body": "fixed"})
    assert _reports(app)[0]["message"] == "fixed"
    client.post("/comments/1/delete")
    assert _reports(app) == []


def test_ordinary_reports_unchanged_for_their_sender(app, client):
    item = _part(app)
    login(client, "viewer")
    client.post("/reports/new", data={"item": item, "kind": "reorder", "message": "Order more"})
    client.post("/comments/new", data={"item": item, "body": "Also a comment"})
    page = client.get("/reports/").get_data(as_text=True)
    assert "Order more" in page and "Also a comment" not in page


def test_existing_database_gets_the_comment_id_column(tmp_path):
    path = str(tmp_path / "old.sqlite")
    app = create_app({"TESTING": True, "DATABASE": path})
    with app.app_context():
        db = get_db()
        # Rebuild reports the way it was before comment_id existed, with a row in it.
        db.execute("DROP TABLE reports")
        db.execute("""CREATE TABLE reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL DEFAULT 'problem',
            message TEXT NOT NULL, catalog_item_id INTEGER, equipment_id INTEGER,
            created_by_id INTEGER, created_by TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')),
            status TEXT NOT NULL DEFAULT 'open', resolved_by TEXT, resolved_at TEXT, admin_reply TEXT)""")
        db.execute("INSERT INTO reports (message) VALUES ('old report')")
        db.commit()

    app = create_app({"TESTING": True, "DATABASE": path})
    with app.app_context():
        row = get_db().execute("SELECT message, comment_id FROM reports").fetchone()
        assert row["message"] == "old report" and row["comment_id"] is None
