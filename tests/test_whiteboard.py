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


# --- stage 3: job detail page ------------------------------------------------

def test_checklist_strike_follows_line_text(client, units):
    login(client, "editor")
    job = _create(client, description="Cab light out\nDriver mirror loose\nWiper blades")
    out = client.patch(f"/whiteboard/api/jobs/{job['id']}", json={"struck": ["cab light out", "nonsense", "CAB  LIGHT OUT"]}).get_json()["job"]
    assert out["struck"] == ["cab light out"], "only real lines, normalised, no repeats"
    # Lines added and moved around: still struck.
    out = client.patch(f"/whiteboard/api/jobs/{job['id']}", json={"description": "Wiper blades\nCab light out\nHorn"}).get_json()["job"]
    assert out["struck"] == ["cab light out"]
    # The struck line deleted: it drops out.
    out = client.patch(f"/whiteboard/api/jobs/{job['id']}", json={"description": "Wiper blades\nHorn"}).get_json()["job"]
    assert out["struck"] == []


def test_detail_fields_save_and_clear(client, units):
    login(client, "editor")
    job = _create(client, description="x")
    out = client.patch(f"/whiteboard/api/jobs/{job['id']}", json={
        "reported_by": "  Dave   (roads) ", "reported_contact": "ext 4410", "vendor": "Kal Tire",
        "resolution": "Replaced both\nfront pads",
    }).get_json()["job"]
    assert out["reported_by"] == "Dave (roads)" and out["reported_contact"] == "ext 4410"
    assert out["vendor"] == "Kal Tire" and out["resolution"] == "Replaced both\nfront pads"
    out = client.patch(f"/whiteboard/api/jobs/{job['id']}", json={"vendor": "   ", "resolution": ""}).get_json()["job"]
    assert out["vendor"] is None and out["resolution"] is None


def test_notes_log(client, app, units):
    login(client, "editor")
    job = _create(client, equipment_id=units["806"], description="front brakes are shot, needs everything")
    note = client.post(f"/whiteboard/api/jobs/{job['id']}/notes", json={"body": "Called Ford for parts"}).get_json()["note"]
    assert note["created_by"] == "editor"
    client.patch(f"/whiteboard/api/notes/{note['id']}", json={"body": "Called Ford for parts, waiting on Franz"})
    second = client.post(f"/whiteboard/api/jobs/{job['id']}/notes", json={"body": "Franz: pads Thursday"}).get_json()["note"]

    board = client.get("/whiteboard/api/board").get_json()["jobs"][0]
    assert board["note_count"] == 2
    assert board["latest_note"]["body"] == "Franz: pads Thursday"

    detail = client.get(f"/whiteboard/api/jobs/{job['id']}").get_json()
    assert [n["body"] for n in detail["notes"]] == ["Called Ford for parts, waiting on Franz", "Franz: pads Thursday"]

    # Remove, then Undo.
    client.delete(f"/whiteboard/api/notes/{second['id']}")
    board = client.get("/whiteboard/api/board").get_json()["jobs"][0]
    assert board["note_count"] == 1 and board["latest_note"]["body"].startswith("Called Ford")
    client.post(f"/whiteboard/api/notes/{second['id']}/restore")
    assert client.get("/whiteboard/api/board").get_json()["jobs"][0]["note_count"] == 2


def test_viewer_cannot_add_notes(client, units):
    login(client, "editor")
    job = _create(client, description="x")
    client.get("/auth/logout")
    login(client, "viewer")
    assert client.post(f"/whiteboard/api/jobs/{job['id']}/notes", json={"body": "hi"}).status_code == 403
    assert client.get(f"/whiteboard/job/{job['id']}").status_code == 200


def test_suggestions_include_past_names_and_suppliers(client, app, units):
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO suppliers (name) VALUES ('Bytown Diesel')")
        db.commit()
    login(client, "editor")
    for vendor in ("Kal Tire", "Kal Tire", "Ford"):
        job = _create(client, description="x")
        client.patch(f"/whiteboard/api/jobs/{job['id']}", json={"vendor": vendor, "reported_by": "Dave"})
    vendors = client.get("/whiteboard/api/suggest/vendor").get_json()["values"]
    assert vendors[:2] == ["Kal Tire", "Ford"] and "Bytown Diesel" in vendors
    assert client.get("/whiteboard/api/suggest/reported_by").get_json()["values"] == ["Dave"]
    assert client.get("/whiteboard/api/suggest/password_hash").status_code == 404


def test_finished_list_and_search(client, units):
    login(client, "editor")
    a = _create(client, equipment_id=units["806"], description="Front brakes")
    client.patch(f"/whiteboard/api/jobs/{a['id']}", json={"vendor": "Kal Tire"})
    client.post(f"/whiteboard/api/jobs/{a['id']}/notes", json={"body": "waiting on Franz"})
    b = _create(client, unit_text="Shop", description="Order 15W-40")
    _create(client, description="still open")
    for job in (a, b):
        client.post(f"/whiteboard/api/jobs/{job['id']}/done")

    def finished(q=""):
        return client.get("/whiteboard/finished", query_string={"q": q}).get_data(as_text=True)
    page = finished()
    assert "Front brakes" in page and "Order 15W-40" in page and "still open" not in page
    for q, hit in (("franz", "Front brakes"), ("kal", "Front brakes"), ("fire", "Front brakes"),
                   ("ladder", "Front brakes"), ("15w", "Order 15W-40"), ("shop", "Order 15W-40")):
        page = finished(q)
        assert hit in page, q
    assert "Order 15W-40" not in finished("franz")
    # Dashes and spaces don't matter ("15W40" finds "15W-40").
    assert "Order 15W-40" in finished("15W40")
    assert "Order 15W-40" in finished("15 w 40")


def test_job_page_loads(client, units):
    login(client, "editor")
    job = _create(client, description="x")
    assert client.get(f"/whiteboard/job/{job['id']}").status_code == 200
    assert client.get("/whiteboard/job/99999").status_code == 404


def test_done_then_undo_both_show_in_history(client, app, units):
    login(client, "editor")
    job = _create(client, description="x")
    client.post(f"/whiteboard/api/jobs/{job['id']}/done")
    client.post(f"/whiteboard/api/jobs/{job['id']}/undone")
    history = client.get(f"/whiteboard/api/jobs/{job['id']}").get_json()["history"]
    assert [(h["old_value"], h["new_value"]) for h in history if h["field"] == "done"] == [("done", None), (None, "done")]


# --- Stage 4: Out of Service panel ---------------------------------------------

def _unit_row(app, unit_id):
    with app.app_context():
        return dict(get_db().execute(
            "SELECT status, status_changed_at, status_changed_by FROM equipment WHERE id = ?", (unit_id,)
        ).fetchone())


def test_oos_panel_lists_out_of_service_units(client, app, units):
    login(client, "viewer")
    oos = client.get("/whiteboard/api/board").get_json()["oos"]
    assert [u["number"] for u in oos] == ["100"]
    assert oos[0]["job_id"] is None


def test_oos_panel_order_critical_first_then_longest_down(client, app, units):
    with app.app_context():
        db = get_db()
        db.execute("UPDATE equipment SET status='out_of_service', status_changed_at='2026-12-01 08:00:00' WHERE id=?", (units["806"],))
        db.execute("UPDATE equipment SET status='out_of_service', status_changed_at='2026-11-01 08:00:00' WHERE id=?", (units["025"],))
        db.execute("UPDATE equipment SET status='out_of_service', status_changed_at='2026-12-05 08:00:00', priority='Critical' WHERE id=?", (units["046"],))
        db.commit()
    login(client, "viewer")
    oos = client.get("/whiteboard/api/board").get_json()["oos"]
    # Critical first; then oldest; unit 100 has no date so it goes last.
    assert [u["number"] for u in oos] == ["046", "025", "806", "100"]


def test_tag_out_then_undo_restores_status_date_and_board_ownership(client, app, units):
    login(client, "editor")
    _create(client, equipment_id=units["806"], description="brakes")
    before = _unit_row(app, units["806"])
    assert before["status"] == "repair_required"
    resp = client.post(f"/whiteboard/api/units/{units['806']}/tag-out").get_json()
    assert resp["unit"]["status"] == "out_of_service"
    assert "806" in [u["number"] for u in resp["oos"]]
    entry = [u for u in resp["oos"] if u["number"] == "806"][0]
    assert entry["job_id"] and entry["job_status"] == "Needs Diagnosis"
    assert resp["previous"]["raised"] is True
    # Undo: back to Repair Required with the original date, still owned by the board.
    client.post(f"/whiteboard/api/units/{units['806']}/restore-status", json=resp["previous"])
    assert _unit_row(app, units["806"]) == before
    job_id = client.get("/whiteboard/api/board").get_json()["jobs"][0]["id"]
    client.post(f"/whiteboard/api/jobs/{job_id}/done")
    assert _status(app, units["806"]) == "active", "board still owned the status, so finishing clears it"


def test_back_in_service_with_open_jobs_goes_to_repair_required(client, app, units):
    login(client, "editor")
    _create(client, equipment_id=units["806"], description="brakes")
    client.post(f"/whiteboard/api/units/{units['806']}/tag-out")
    resp = client.post(f"/whiteboard/api/units/{units['806']}/back-in-service").get_json()
    assert resp["unit"]["status"] == "repair_required"
    resp = client.post(f"/whiteboard/api/units/{units['100']}/back-in-service").get_json()
    assert resp["unit"]["status"] == "active" and resp["oos"] == []
    # Undo puts it back down, keeping the original "since" (none here).
    client.post(f"/whiteboard/api/units/{units['100']}/restore-status", json=resp["previous"])
    assert _unit_row(app, units["100"])["status"] == "out_of_service"


def test_back_in_service_leaves_other_statuses_alone(client, app, units):
    login(client, "editor")
    client.post(f"/whiteboard/api/units/{units['046']}/back-in-service")
    assert _status(app, units["046"]) == "repair_required"


def test_cannot_tag_out_retired_or_restore_nonsense(client, app, units):
    login(client, "editor")
    assert client.post(f"/whiteboard/api/units/{units['096']}/tag-out").status_code == 400
    assert _status(app, units["096"]) == "retired"
    bad = client.post(f"/whiteboard/api/units/{units['806']}/restore-status", json={"status": "retired"})
    assert bad.status_code == 400
    bad = client.post(f"/whiteboard/api/units/{units['806']}/restore-status",
                      json={"status": "active", "status_changed_at": "yesterday"})
    assert bad.status_code == 400


def test_viewer_cannot_tag_out(client, app, units):
    login(client, "viewer")
    assert client.post(f"/whiteboard/api/units/{units['806']}/tag-out").status_code == 403
    assert client.post(f"/whiteboard/units/{units['806']}/tag-out").status_code in (302, 403)
    assert _status(app, units["806"]) == "active"


def test_unit_page_tag_out_buttons(client, app, units):
    login(client, "editor")
    page = client.get(f"/equipment/{units['806']}").get_data(as_text=True)
    assert "Tag out of service" in page
    resp = client.post(f"/whiteboard/units/{units['806']}/tag-out")
    assert resp.status_code == 302
    assert _unit_row(app, units["806"])["status_changed_by"] == "editor"
    page = client.get(f"/equipment/{units['806']}").get_data(as_text=True)
    assert "Back in service" in page
    client.post(f"/whiteboard/units/{units['806']}/back-in-service")
    assert _status(app, units["806"]) == "active"
    page = client.get(f"/equipment/{units['096']}").get_data(as_text=True)
    assert "Tag out of service" not in page


# --- Stage 4: Shop notes panel ---------------------------------------------------

def _shop(client):
    return client.get("/whiteboard/api/board").get_json()["shop_notes"]


def test_shop_note_create_edit_and_list(client, units):
    login(client, "editor")
    n = client.post("/whiteboard/api/shop-notes", json={"body": "Shop meeting 2pm"}).get_json()["note"]
    assert n["created_by"] == "editor" and n["for_tag"] is None
    client.patch(f"/whiteboard/api/shop-notes/{n['id']}", json={"for_tag": "Day  Shift", "body": "Shop meeting 3pm"})
    notes = _shop(client)
    assert [x["body"] for x in notes] == ["Shop meeting 3pm"] and notes[0]["for_tag"] == "Day Shift"
    second = client.post("/whiteboard/api/shop-notes", json={"body": "Newer"}).get_json()["note"]
    assert [x["id"] for x in _shop(client)] == [second["id"], n["id"]], "newest first"


def test_shop_note_checklist_strikes_only_items(client, units):
    login(client, "editor")
    n = client.post("/whiteboard/api/shop-notes", json={"body": "Before Friday\nSweep bay 3\nOrder oil"}).get_json()["note"]
    r = client.patch(f"/whiteboard/api/shop-notes/{n['id']}",
                     json={"struck": ["before friday", "sweep bay 3"]}).get_json()["note"]
    assert r["struck"] == ["sweep bay 3"], "the title line can't be struck"
    r = client.patch(f"/whiteboard/api/shop-notes/{n['id']}", json={"body": "Before Friday\nOrder oil"}).get_json()["note"]
    assert r["struck"] == [], "a removed line takes its tick with it"


def test_shop_note_done_undo_and_expiry(client, app, units):
    login(client, "editor")
    n = client.post("/whiteboard/api/shop-notes", json={"body": "Fire drill"}).get_json()["note"]
    client.post(f"/whiteboard/api/shop-notes/{n['id']}/done")
    assert _shop(client) == []
    client.post(f"/whiteboard/api/shop-notes/{n['id']}/undone")
    assert len(_shop(client)) == 1
    client.patch(f"/whiteboard/api/shop-notes/{n['id']}", json={"expires_on": "2020-01-01"})
    assert _shop(client) == [], "expired notes drop off"
    client.patch(f"/whiteboard/api/shop-notes/{n['id']}", json={"expires_on": "2999-01-01"})
    assert len(_shop(client)) == 1
    client.patch(f"/whiteboard/api/shop-notes/{n['id']}", json={"expires_on": None})
    assert _shop(client)[0]["expires_on"] is None
    empty = client.post("/whiteboard/api/shop-notes", json={"body": ""}).get_json()["note"]
    assert empty["id"] not in [x["id"] for x in _shop(client)], "empty notes never show"


def test_viewer_cannot_write_shop_notes(client, units):
    login(client, "viewer")
    assert client.post("/whiteboard/api/shop-notes", json={"body": "x"}).status_code == 403
    assert client.get("/whiteboard/api/board").get_json()["shop_for"][0] == "Everyone"


# --- Parts ETA -------------------------------------------------------------------

def test_waiting_on_parts_asks_for_an_eta(client, units):
    login(client, "editor")
    statuses = client.get("/whiteboard/api/board").get_json()["statuses"]
    asks = [s["name"] for s in statuses if s["asks_parts_eta"]]
    assert asks == ["Waiting on Parts"]


def test_parts_eta_saves_clears_and_is_in_history(client, app, units):
    login(client, "editor")
    job = _create(client, equipment_id=units["806"], description="brakes")
    waiting = [s for s in client.get("/whiteboard/api/board").get_json()["statuses"] if s["asks_parts_eta"]][0]
    r = client.patch(f"/whiteboard/api/jobs/{job['id']}",
                     json={"status_id": waiting["id"], "parts_eta_text": "Thu Dec 10", "parts_eta_iso": "2026-12-10"}).get_json()["job"]
    assert (r["parts_eta_text"], r["parts_eta_iso"]) == ("Thu Dec 10", "2026-12-10")
    r = client.patch(f"/whiteboard/api/jobs/{job['id']}", json={"parts_eta_text": "next week sometime", "parts_eta_iso": None}).get_json()["job"]
    assert r["parts_eta_iso"] is None and r["parts_eta_text"] == "next week sometime"
    r = client.patch(f"/whiteboard/api/jobs/{job['id']}", json={"parts_eta_text": "", "parts_eta_iso": "2026-12-10"}).get_json()["job"]
    assert r["parts_eta_text"] is None and r["parts_eta_iso"] is None, "no text means no ETA"
    history = client.get(f"/whiteboard/api/jobs/{job['id']}").get_json()["history"]
    assert any(h["field"] == "parts_eta" for h in history)


def test_oos_panel_shows_eta_only_while_waiting_on_parts(client, app, units):
    login(client, "editor")
    job = _create(client, equipment_id=units["806"], description="brakes")
    statuses = client.get("/whiteboard/api/board").get_json()["statuses"]
    waiting = [s for s in statuses if s["asks_parts_eta"]][0]
    here = [s for s in statuses if s["name"] == "Parts Here"][0]
    client.patch(f"/whiteboard/api/jobs/{job['id']}",
                 json={"status_id": waiting["id"], "parts_eta_text": "Dec 10", "parts_eta_iso": "2026-12-10"})
    oos = client.post(f"/whiteboard/api/units/{units['806']}/tag-out").get_json()["oos"]
    assert [u["parts_eta_iso"] for u in oos if u["number"] == "806"] == ["2026-12-10"]
    client.patch(f"/whiteboard/api/jobs/{job['id']}", json={"status_id": here["id"]})
    oos = client.get("/whiteboard/api/board").get_json()["oos"]
    assert [u["parts_eta_iso"] for u in oos if u["number"] == "806"] == [None]


def test_parts_eta_flag_added_to_older_databases(tmp_path):
    import sqlite3
    from app import create_app
    path = tmp_path / "old.sqlite"
    create_app({"DATABASE": str(path), "TESTING": True})
    con = sqlite3.connect(path)
    con.execute("UPDATE wb_statuses SET asks_parts_eta = 0")
    con.execute("DELETE FROM schema_migrations WHERE name = '0010_parts_eta_status'")
    con.commit(); con.close()
    create_app({"DATABASE": str(path), "TESTING": True})
    con = sqlite3.connect(path)
    assert con.execute("SELECT name FROM wb_statuses WHERE asks_parts_eta = 1").fetchall() == [("Waiting on Parts",)]


# --- Stage 5: live updates ----------------------------------------------------------

def _rev(client):
    return client.get("/whiteboard/api/rev").get_json()["rev"]


def test_revision_moves_on_every_board_change(client, app, units):
    login(client, "editor")
    r0 = _rev(client)
    job = _create(client, equipment_id=units["806"], description="a")
    r1 = _rev(client)
    assert r1 > r0
    client.patch(f"/whiteboard/api/jobs/{job['id']}", json={"description": "ab"})
    r2 = _rev(client); assert r2 > r1
    client.post(f"/whiteboard/api/jobs/{job['id']}/notes", json={"body": "called Ford"})
    r3 = _rev(client); assert r3 > r2
    client.post("/whiteboard/api/shop-notes", json={"body": "meeting"})
    r4 = _rev(client); assert r4 > r3
    client.post(f"/whiteboard/api/units/{units['025']}/tag-out")
    r5 = _rev(client); assert r5 > r4
    assert client.get("/whiteboard/api/board").get_json()["rev"] == r5


def test_revision_catches_unit_edits_outside_the_board_but_not_unrelated_ones(client, app, units):
    login(client, "viewer")
    r0 = _rev(client)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE equipment SET notes = 'x' WHERE id = ?", (units["806"],))
        db.commit()
    assert _rev(client) == r0, "a column the board doesn't show"
    with app.app_context():
        db = get_db()
        db.execute("UPDATE equipment SET common_name = 'Ladder Six' WHERE id = ?", (units["806"],))
        db.commit()
    assert _rev(client) > r0


def test_tv_page_loads_read_only(client, units):
    login(client, "viewer")
    page = client.get("/whiteboard/tv")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'id="tv"' in html and "wb-add" not in html


# --- initials each person picks ---------------------------------------------

def _mech_initials(client):
    return {u["username"]: u["initials"] for u in client.get("/whiteboard/api/board").get_json()["users"]}


def test_everyone_can_pick_their_own_initials(client, units):
    login(client, "editor")
    assert _mech_initials(client)["editor"] == "ED", "made from the username until picked"
    r0 = _rev(client)
    resp = client.post("/auth/initials", data={"initials": " Seb "})
    assert resp.status_code == 302
    assert _mech_initials(client)["editor"] == "Seb", "kept as typed"
    assert _rev(client) > r0, "screens showing the board pick it up"
    client.post("/auth/initials", data={"initials": ""})
    assert _mech_initials(client)["editor"] == "ED", "blank goes back to automatic"


def test_initials_are_checked(client, units):
    login(client, "viewer")
    for bad in ("A", "ABCD", "A.B", "é1"):
        client.post("/auth/initials", data={"initials": bad})
        assert _mech_initials(client)["viewer"] == "VI", bad
    # Someone else's initials, picked or automatic, any case: refused.
    client.post("/auth/initials", data={"initials": "ed"})
    assert _mech_initials(client)["viewer"] == "VI"
    page = client.get("/auth/password").get_data(as_text=True)
    assert "editor already uses ED" in page


def test_admin_sets_initials_for_someone(client, app, units):
    with app.app_context():
        uid = get_db().execute("SELECT id FROM users WHERE username = 'editor'").fetchone()[0]
    login(client, "editor")
    assert client.post(f"/users/{uid}/initials", data={"initials": "AB"}).status_code in (302, 403)
    assert _mech_initials(client)["editor"] == "ED", "only admins set other people's"
    client.get("/auth/logout")
    login(client, "admin")
    client.post(f"/users/{uid}/initials", data={"initials": "AB"})
    assert _mech_initials(client)["editor"] == "AB"
    assert 'value="AB"' in client.get(f"/users/{uid}").get_data(as_text=True)


def test_initials_trigger_refreshed_on_older_databases(tmp_path):
    import sqlite3
    from app import create_app
    path = tmp_path / "old.sqlite"
    create_app({"DATABASE": str(path), "TESTING": True})
    con = sqlite3.connect(path)
    # As an older database had it: the trigger only watching username.
    con.execute("DROP TRIGGER wb_rev_users_update")
    con.execute("""CREATE TRIGGER wb_rev_users_update AFTER UPDATE OF username ON users
                   BEGIN UPDATE wb_revision SET rev = rev + 1 WHERE id = 1; END""")
    con.execute("DELETE FROM schema_migrations WHERE name = '0011_board_watch_user_initials'")
    con.execute("INSERT INTO users (username, password_hash) VALUES ('x', 'x')")
    con.commit(); con.close()
    create_app({"DATABASE": str(path), "TESTING": True})
    con = sqlite3.connect(path)
    before = con.execute("SELECT rev FROM wb_revision").fetchone()[0]
    con.execute("UPDATE users SET initials = 'XX' WHERE username = 'x'")
    assert con.execute("SELECT rev FROM wb_revision").fetchone()[0] > before
