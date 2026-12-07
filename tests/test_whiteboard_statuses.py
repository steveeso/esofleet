"""Whiteboard stage 7: the status admin screen."""
from app.db import get_db

from .conftest import login

API = "/whiteboard/statuses/api"


def _names(client):
    return [s["name"] for s in client.get(API).get_json()["statuses"]]


def _by_name(client, name):
    return [s for s in client.get(API).get_json()["statuses"] if s["name"] == name][0]


def _job(client, **data):
    resp = client.post("/whiteboard/api/jobs", json=data)
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()["job"]


def test_admins_and_editors_only(client, app):
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, password_hash, role) SELECT 'mech', password_hash, 'mechanic' FROM users WHERE username = 'viewer'")
        db.commit()
    for who in ("viewer", "mech"):
        login(client, who)
        assert client.get(API).status_code == 403, who
        assert client.patch(API + "/1", json={"name": "x"}).status_code == 403, who
        assert client.get("/whiteboard/statuses/").status_code == 403, who
        assert "Statuses</a>" not in client.get("/whiteboard/").get_data(as_text=True), who
        client.get("/auth/logout")
    for who in ("editor", "admin"):
        login(client, who)
        assert client.get("/whiteboard/statuses/").status_code == 200, who
        assert "Statuses</a>" in client.get("/whiteboard/").get_data(as_text=True), who
        client.get("/auth/logout")


def test_editors_on_older_databases_get_it(tmp_path):
    import sqlite3
    from app import create_app
    path = tmp_path / "old.sqlite"
    create_app({"DATABASE": str(path), "TESTING": True})
    con = sqlite3.connect(path)
    con.execute("DELETE FROM role_permissions WHERE permission = 'whiteboard.statuses'")
    con.execute("DELETE FROM schema_migrations WHERE name = '0012_grant_whiteboard_statuses'")
    con.commit(); con.close()
    create_app({"DATABASE": str(path), "TESTING": True})
    con = sqlite3.connect(path)
    assert con.execute("SELECT role FROM role_permissions WHERE permission = 'whiteboard.statuses'").fetchall() == [("editor",)]


def test_add_rename_colour_and_flags(client):
    login(client, "admin")
    data = client.post(API, json={}).get_json()
    new = [s for s in data["statuses"] if s["id"] == data["created"]][0]
    assert new["name"] == "New status" and new == data["statuses"][-1], "added at the end"
    assert client.post(API, json={}).get_json()["statuses"][-1]["name"] == "New status 2"

    resp = client.patch(f"{API}/{new['id']}", json={"name": "  Waiting on Vendor ", "color": "#0891b2",
                                                    "asks_parts_eta": True})
    s = [x for x in resp.get_json()["statuses"] if x["id"] == new["id"]][0]
    assert (s["name"], s["color"], s["asks_parts_eta"]) == ("Waiting on Vendor", "#0891B2", 1)

    # The board sees it straight away, chip colour and all.
    board = client.get("/whiteboard/api/board").get_json()
    assert "Waiting on Vendor" in [x["name"] for x in board["statuses"]]


def test_bad_names_and_colours_are_refused(client):
    login(client, "admin")
    first = client.get(API).get_json()["statuses"][0]
    assert client.patch(f"{API}/{first['id']}", json={"name": "   "}).status_code == 400
    resp = client.patch(f"{API}/{first['id']}", json={"name": "waiting ON parts"})
    assert resp.status_code == 400 and "already" in resp.get_json()["error"]
    assert client.patch(f"{API}/{first['id']}", json={"color": "red"}).status_code == 400
    assert _names(client)[0] == first["name"]


def test_exactly_one_default(client):
    login(client, "admin")
    target = _by_name(client, "Parts Here")
    data = client.patch(f"{API}/{target['id']}", json={"is_default": True}).get_json()
    assert [s["name"] for s in data["statuses"] if s["is_default"]] == ["Parts Here"]
    client.get("/auth/logout")
    login(client, "editor")
    assert _job(client, description="new one")["status_id"] == target["id"]


def test_reorder(client):
    login(client, "admin")
    ids = [s["id"] for s in client.get(API).get_json()["statuses"]]
    flipped = list(reversed(ids))
    data = client.post(API + "/order", json={"ids": flipped}).get_json()
    assert [s["id"] for s in data["statuses"]] == flipped
    # A stale list (one added meanwhile) is refused rather than half-applied.
    assert client.post(API + "/order", json={"ids": ids[:-1]}).status_code == 409


def test_remove_moves_jobs_and_undo_puts_them_back(client, app):
    login(client, "admin")
    parts = _by_name(client, "Waiting on Parts")
    diag = _by_name(client, "Needs Diagnosis")
    a = _job(client, description="alternator", status_id=parts["id"])
    b = _job(client, description="hoses", status_id=parts["id"])
    position = _names(client).index("Waiting on Parts")

    # Its jobs need somewhere to go.
    assert client.delete(f"{API}/{parts['id']}", json={}).status_code == 400
    resp = client.delete(f"{API}/{parts['id']}", json={"move_to": diag["id"]})
    removed = resp.get_json()["removed"]
    assert "Waiting on Parts" not in _names(client)
    assert sorted(removed["moved"]) == sorted([a["id"], b["id"]])
    jobs = {j["id"]: j for j in client.get("/whiteboard/api/board").get_json()["jobs"]}
    assert jobs[a["id"]]["status_id"] == diag["id"] == jobs[b["id"]]["status_id"]

    # Meanwhile someone moves one of them on purpose: Undo leaves that one.
    other = _by_name(client, "Parts Here")
    client.patch(f"/whiteboard/api/jobs/{b['id']}", json={"status_id": other["id"]})

    client.post(API + "/restore", json=removed)
    assert _names(client).index("Waiting on Parts") == position, "back where it was"
    back = _by_name(client, "Waiting on Parts")
    assert back["id"] == parts["id"] and back["asks_parts_eta"] == 1 and back["color"] == parts["color"]
    jobs = {j["id"]: j for j in client.get("/whiteboard/api/board").get_json()["jobs"]}
    assert jobs[a["id"]]["status_id"] == parts["id"]
    assert jobs[b["id"]]["status_id"] == other["id"]
    with app.app_context():
        hist = [r[0] for r in get_db().execute(
            "SELECT new_value FROM wb_job_history WHERE job_id = ? AND field = 'status' ORDER BY id", (a["id"],))]
    assert hist[-2:] == ["Needs Diagnosis", "Waiting on Parts"], "moves show in the job's history"


def test_removing_the_default_hands_it_on(client):
    login(client, "admin")
    default = [s for s in client.get(API).get_json()["statuses"] if s["is_default"]][0]
    target = _by_name(client, "Parts Here")
    data = client.delete(f"{API}/{default['id']}", json={"move_to": target["id"]}).get_json()
    assert [s["name"] for s in data["statuses"] if s["is_default"]] == ["Parts Here"]
    data = client.post(API + "/restore", json=data["removed"]).get_json()
    assert [s["name"] for s in data["statuses"] if s["is_default"]] == [default["name"]]


def test_last_status_cannot_be_removed(client):
    login(client, "admin")
    statuses = client.get(API).get_json()["statuses"]
    keep = statuses[0]
    for s in statuses[1:]:
        client.delete(f"{API}/{s['id']}", json={"move_to": keep["id"]})
    assert client.delete(f"{API}/{keep['id']}", json={"move_to": keep["id"]}).status_code == 400
    assert _names(client) == [keep["name"]]


def test_status_changes_refresh_open_boards(client):
    login(client, "admin")
    r0 = client.get("/whiteboard/api/rev").get_json()["rev"]
    first = client.get(API).get_json()["statuses"][0]
    client.patch(f"{API}/{first['id']}", json={"color": "#DC2626"})
    assert client.get("/whiteboard/api/rev").get_json()["rev"] > r0
