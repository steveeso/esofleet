"""The Whiteboard board (stage 2): jobs, live-save API, unit status rollup."""
import pytest

from app.db import get_db

from .conftest import login


@pytest.fixture
def units(app):
    with app.app_context():
        db = get_db()
        ids = {}
        for number, status, name in (
            ("806", "active", "Ladder 6"), ("025", "active", "Flusher Truck"),
            ("046", "repair_required", None), ("100", "out_of_service", None), ("096", "retired", None),
        ):
            ids[number] = db.execute(
                """INSERT INTO equipment (unit_number, equipment_type, make, model, year, status, common_name)
                   VALUES (?, 'Trailers', 'Pierce', 'Impel', 2010, ?, ?)""",
                (number, status, name),
            ).lastrowid
        db.execute("INSERT INTO equipment_tags (equipment_id, tag) VALUES (?, 'fire')", (ids["806"],))
        db.execute("INSERT INTO equipment_tags (equipment_id, tag) VALUES (?, 'vac')", (ids["025"],))
        db.commit()
    return ids


def _status(app, unit_id):
    with app.app_context():
        return get_db().execute("SELECT status FROM equipment WHERE id = ?", (unit_id,)).fetchone()[0]


def _create(client, **data):
    resp = client.post("/whiteboard/api/jobs", json=data)
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()["job"]


def test_board_page_and_data_load(client, units):
    login(client, "viewer")
    assert client.get("/whiteboard/").status_code == 200
    data = client.get("/whiteboard/api/board").get_json()
    assert [s["name"] for s in data["statuses"]][:2] == ["Needs Diagnosis", "Waiting on Repair"]
    assert data["jobs"] == [] and data["can_edit"] is False


def test_viewer_cannot_change_the_board(client, units):
    login(client, "viewer")
    resp = client.post("/whiteboard/api/jobs", json={"description": "x"})
    assert resp.status_code == 403


def test_new_job_defaults_and_unit_goes_repair_required(client, app, units):
    login(client, "editor")
    job = _create(client, equipment_id=units["806"], description="Hyd leak at boo")
    data = client.get("/whiteboard/api/board").get_json()
    default = [s for s in data["statuses"] if s["is_default"]][0]
    assert job["status_id"] == default["id"] and job["mechanic_ids"] == []
    assert job["unit"]["number"] == "806" and job["unit"]["common_name"] == "Ladder 6"
    assert job["unit"]["tags"] == ["fire"]
    assert _status(app, units["806"]) == "repair_required"


def test_finishing_last_job_restores_in_service_and_undo_reraises(client, app, units):
    login(client, "editor")
    a = _create(client, equipment_id=units["806"], description="one")
    b = _create(client, equipment_id=units["806"], description="two")
    client.post(f"/whiteboard/api/jobs/{a['id']}/done")
    assert _status(app, units["806"]) == "repair_required", "another job is still open"
    client.post(f"/whiteboard/api/jobs/{b['id']}/done")
    assert _status(app, units["806"]) == "active"
    assert client.get("/whiteboard/api/board").get_json()["jobs"] == []
    client.post(f"/whiteboard/api/jobs/{b['id']}/undone")
    assert _status(app, units["806"]) == "repair_required"


def test_board_never_clears_a_status_it_did_not_set(client, app, units):
    login(client, "editor")
    job = _create(client, equipment_id=units["046"], description="already marked by hand")
    client.post(f"/whiteboard/api/jobs/{job['id']}/done")
    assert _status(app, units["046"]) == "repair_required"


def test_out_of_service_and_retired_are_left_alone(client, app, units):
    login(client, "editor")
    job = _create(client, equipment_id=units["100"], description="waiting on parts")
    assert _status(app, units["100"]) == "out_of_service"
    client.post(f"/whiteboard/api/jobs/{job['id']}/done")
    assert _status(app, units["100"]) == "out_of_service"


def test_hand_change_while_job_open_is_respected(client, app, units):
    """Board raised it, then someone tagged it out and back in by hand:
    finishing the job must not override their choice."""
    login(client, "editor")
    job = _create(client, equipment_id=units["806"], description="x")
    with app.app_context():
        db = get_db()
        db.execute("UPDATE equipment SET status = 'out_of_service' WHERE id = ?", (units["806"],))
        db.commit()
    client.patch(f"/whiteboard/api/jobs/{job['id']}", json={"description": "x y"})
    client.post(f"/whiteboard/api/jobs/{job['id']}/done")
    assert _status(app, units["806"]) == "out_of_service"


def test_info_only_job_does_not_change_unit(client, app, units):
    login(client, "editor")
    job = _create(client, equipment_id=units["806"], description="research tire chains", affects_unit_status=False)
    assert _status(app, units["806"]) == "active"
    client.patch(f"/whiteboard/api/jobs/{job['id']}", json={"affects_unit_status": True})
    assert _status(app, units["806"]) == "repair_required"
    client.patch(f"/whiteboard/api/jobs/{job['id']}", json={"affects_unit_status": False})
    assert _status(app, units["806"]) == "active"


def test_moving_a_job_to_another_unit_resyncs_both(client, app, units):
    login(client, "editor")
    job = _create(client, equipment_id=units["806"], description="x")
    client.patch(f"/whiteboard/api/jobs/{job['id']}", json={"equipment_id": units["025"]})
    assert _status(app, units["806"]) == "active"
    assert _status(app, units["025"]) == "repair_required"


@pytest.mark.parametrize("text,expect", [
    ("806", "806"), ("25", "025"), ("0025", "025"), ("ladder 6", "806"), ("LADDER 6", "806"),
])
def test_typed_unit_text_links_when_unambiguous(client, units, text, expect):
    login(client, "editor")
    job = _create(client, unit_text=text, description="x")
    assert job["unit"] and job["unit"]["number"] == expect and job["unit_label"] is None


@pytest.mark.parametrize("text", ["Shop", "fire", "96"])
def test_other_text_stays_a_label(client, units, text):
    """Free text, a tag (a group, not a unit), or a retired unit's number."""
    login(client, "editor")
    job = _create(client, unit_text=text, description="x")
    assert job["unit"] is None and job["unit_label"] == text


def test_unit_search(client, units):
    login(client, "viewer")
    def numbers(q):
        return [u["number"] for u in client.get("/whiteboard/api/units", query_string={"q": q}).get_json()["units"]]
    assert numbers("46") == ["046"]
    assert numbers("8")[0] == "806"
    assert numbers("ladder") == ["806"]
    assert numbers("vac") == ["025"]
    assert numbers("fire") == ["806"]
    assert "096" not in numbers("96"), "retired units aren't offered"


def test_dates_mechanics_and_status_save(client, app, units):
    login(client, "editor")
    job = _create(client, description="x")
    data = client.get("/whiteboard/api/board").get_json()
    users = {u["username"]: u["id"] for u in data["users"]}
    parts = [s for s in data["statuses"] if s["name"] == "Waiting on Parts"][0]
    out = client.patch(f"/whiteboard/api/jobs/{job['id']}", json={
        "date_text": "Thu", "date_iso": "2026-12-10",
        "mechanic_ids": [users["editor"], users["admin"], users["editor"], 9999],
        "status_id": parts["id"],
    }).get_json()["job"]
    assert out["date_text"] == "Thu" and out["date_iso"] == "2026-12-10"
    assert out["mechanic_ids"] == [users["editor"], users["admin"]]
    assert out["status_id"] == parts["id"]

    out = client.patch(f"/whiteboard/api/jobs/{job['id']}", json={"date_text": "whenever", "date_iso": "not-a-date"}).get_json()["job"]
    assert out["date_text"] == "whenever" and out["date_iso"] is None, "unreadable text is kept, just can't go overdue"

    out = client.patch(f"/whiteboard/api/jobs/{job['id']}", json={"date_text": "", "date_iso": "2026-12-10"}).get_json()["job"]
    assert out["date_text"] is None and out["date_iso"] is None


def test_typing_bursts_fold_into_one_history_row(client, app, units):
    login(client, "editor")
    job = _create(client, description="H")
    for text in ("Hy", "Hyd", "Hyd leak", "Hyd leak at boo"):
        client.patch(f"/whiteboard/api/jobs/{job['id']}", json={"description": text})
    with app.app_context():
        rows = get_db().execute(
            "SELECT field, old_value, new_value, changed_by FROM wb_job_history WHERE job_id = ? AND field = 'description'",
            (job["id"],),
        ).fetchall()
    assert [tuple(r) for r in rows] == [("description", "", "Hyd leak at boo", "editor")]


def test_unit_page_lists_open_board_jobs(client, units):
    login(client, "editor")
    _create(client, equipment_id=units["806"], description="Hyd leak\nsecond line")
    page = client.get(f"/equipment/{units['806']}").get_data(as_text=True)
    assert "Needs Diagnosis" in page and "Hyd leak" in page and "second line" not in page


def test_editors_get_the_whiteboard_permission(client):
    login(client, "editor")
    assert client.get("/whiteboard/api/board").get_json()["can_edit"] is True


def test_mechanic_role_can_use_the_board_but_not_edit_units(client, app, units):
    from werkzeug.security import generate_password_hash
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO users (username, password_hash, role) VALUES ('andrew', ?, 'mechanic')",
            (generate_password_hash("pw"),),
        )
        db.commit()
    login(client, "andrew")
    assert client.get("/whiteboard/api/board").get_json()["can_edit"] is True
    _create(client, equipment_id=units["806"], description="x")
    assert client.get(f"/equipment/{units['806']}/edit").status_code == 403


def test_mechanic_role_is_added_to_older_databases(tmp_path):
    from app import create_app
    from app.db import _migrate
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "old.sqlite")})
    with app.app_context():
        db = get_db()
        db.execute("DELETE FROM role_permissions WHERE role = 'mechanic'")
        db.execute("DELETE FROM roles WHERE name = 'mechanic'")
        db.execute("DELETE FROM schema_migrations WHERE name = '0009_seed_mechanic_role'")
        db.commit()
        _migrate(db)
        perms = [r[0] for r in db.execute("SELECT permission FROM role_permissions WHERE role = 'mechanic'")]
        assert perms == ["whiteboard.edit"]
