"""Whiteboard snow equipment section: trucks and machines, what's on each,
switched on for winter and off for summer by an admin."""
from app.db import get_db

from .conftest import login


def _units(app, *numbers):
    with app.app_context():
        db = get_db()
        for n in numbers:
            db.execute(
                "INSERT INTO equipment (unit_number, equipment_type, make, model) VALUES (?, 'Truck', 'Ford', 'F-550')",
                (n,),
            )
        db.commit()


def _board(client):
    return client.get("/whiteboard/api/board").get_json()


def _flashes(resp):
    return resp.get_data(as_text=True)


def test_setup_is_admin_only_by_default(client, app):
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, password_hash, role) SELECT 'mech', password_hash, 'mechanic' FROM users WHERE username = 'viewer'")
        db.commit()
    for who in ("viewer", "mech", "editor"):
        login(client, who)
        assert client.get("/whiteboard/snow/").status_code == 403, who
        assert client.post("/whiteboard/snow/switch", data={"on": "1"}).status_code == 403, who
        assert "Snow</a>" not in client.get("/whiteboard/").get_data(as_text=True), who
        client.get("/auth/logout")
    login(client, "admin")
    assert client.get("/whiteboard/snow/").status_code == 200
    assert "Snow</a>" in client.get("/whiteboard/").get_data(as_text=True)


def test_hidden_until_switched_on_and_list_kept_through_summer(client, app):
    _units(app, "046", "047", "084", "207")
    login(client, "admin")
    assert _board(client)["snow"] is None   # off until someone turns it on

    resp = client.post("/whiteboard/snow/add", data={"kind": "truck", "units": "46, 047 999"}, follow_redirects=True)
    page = _flashes(resp)
    assert "Added to Trucks: 046, 047." in page and "No single unit matches 999" in page
    client.post("/whiteboard/snow/add", data={"kind": "machine", "units": "84;207"})
    client.post("/whiteboard/snow/switch", data={"on": "1"})

    snow = _board(client)["snow"]
    assert [g["title"] for g in snow["groups"]] == ["Trucks", "Machines"]
    trucks, machines = snow["groups"]
    assert [g["label"] for g in trucks["gear"]] == ["Front plow", "Belly plow", "Sander"]
    assert [g["label"] for g in machines["gear"]] == ["Plow", "Blower"]
    assert [u["number"] for u in trucks["units"]] == ["046", "047"]
    assert [u["number"] for u in machines["units"]] == ["084", "207"]

    # Summer: hidden, but the list and ticks are kept.
    t046 = trucks["units"][0]["id"]
    client.patch(f"/whiteboard/api/snow/{t046}", json={"gear": "sander", "on": True})
    client.post("/whiteboard/snow/switch", data={"on": "0"})
    assert _board(client)["snow"] is None
    client.post("/whiteboard/snow/switch", data={"on": "1"})
    assert _board(client)["snow"]["groups"][0]["units"][0]["gear"] == ["sander"]


def test_ticking_gear_saves_who_and_only_takes_the_groups_own_gear(client, app):
    _units(app, "051", "209")
    login(client, "admin")
    client.post("/whiteboard/snow/add", data={"kind": "truck", "units": "051"})
    client.post("/whiteboard/snow/add", data={"kind": "machine", "units": "209"})
    client.post("/whiteboard/snow/switch", data={"on": "1"})
    client.get("/auth/logout")

    # Anyone who can use the board ticks; viewers can't.
    with app.app_context():
        ids = {r["unit_number"]: r["id"] for r in get_db().execute("SELECT id, unit_number FROM equipment")}
    login(client, "viewer")
    assert client.patch(f"/whiteboard/api/snow/{ids['051']}", json={"gear": "sander", "on": True}).status_code == 403
    client.get("/auth/logout")

    login(client, "editor")
    url = f"/whiteboard/api/snow/{ids['051']}"
    r = client.patch(url, json={"gear": "sander", "on": True}).get_json()
    assert r["unit"]["gear"] == ["sander"] and r["unit"]["updated_by"] == "editor"
    r = client.patch(url, json={"gear": "front_plow", "on": True}).get_json()
    assert r["unit"]["gear"] == ["front_plow", "sander"]   # always in display order
    r = client.patch(url, json={"gear": "sander", "on": False}).get_json()
    assert r["unit"]["gear"] == ["front_plow"]
    # A truck has no blower; a machine has no sander.
    assert client.patch(url, json={"gear": "blower", "on": True}).status_code == 400
    assert client.patch(f"/whiteboard/api/snow/{ids['209']}", json={"gear": "sander", "on": True}).status_code == 400
    assert client.patch(f"/whiteboard/api/snow/{ids['209']}", json={"gear": "blower", "on": True}).get_json()["unit"]["gear"] == ["blower"]
    # Not on the list: 404.
    with app.app_context():
        db = get_db()
        db.commit()
    _units(app, "777")
    with app.app_context():
        db = get_db()
        other = db.execute("SELECT id FROM equipment WHERE unit_number = '777'").fetchone()["id"]
    assert client.patch(f"/whiteboard/api/snow/{other}", json={"gear": "sander", "on": True}).status_code == 404


def test_moving_between_groups_and_removing(client, app):
    _units(app, "100")
    login(client, "admin")
    client.post("/whiteboard/snow/add", data={"kind": "truck", "units": "100"})
    with app.app_context():
        uid = get_db().execute("SELECT id FROM equipment WHERE unit_number = '100'").fetchone()["id"]
    client.patch(f"/whiteboard/api/snow/{uid}", json={"gear": "sander", "on": True})

    page = _flashes(client.post("/whiteboard/snow/add", data={"kind": "truck", "units": "100"}, follow_redirects=True))
    assert "Already on the list: 100." in page
    page = _flashes(client.post("/whiteboard/snow/add", data={"kind": "machine", "units": "100"}, follow_redirects=True))
    assert "Moved to Machines: 100." in page
    client.post("/whiteboard/snow/switch", data={"on": "1"})
    groups = _board(client)["snow"]["groups"]
    assert [g["kind"] for g in groups] == ["machine"] and groups[0]["units"][0]["gear"] == []

    client.post(f"/whiteboard/snow/{uid}/remove")
    assert _board(client)["snow"]["groups"] == []


def test_changes_bump_the_board_revision(client, app):
    _units(app, "054")
    login(client, "admin")
    rev = client.get("/whiteboard/api/rev").get_json()["rev"]
    client.post("/whiteboard/snow/add", data={"kind": "truck", "units": "054"})
    rev2 = client.get("/whiteboard/api/rev").get_json()["rev"]
    assert rev2 > rev
    client.post("/whiteboard/snow/switch", data={"on": "1"})
    assert client.get("/whiteboard/api/rev").get_json()["rev"] > rev2


def test_winter_ops_ready_is_its_own_box(client, app):
    """Dump trucks keep their belly plows on all winter, so gear ticks don't
    mean ready: Winter ops ready is a separate flag."""
    _units(app, "060")
    login(client, "admin")
    client.post("/whiteboard/snow/add", data={"kind": "truck", "units": "060"})
    client.post("/whiteboard/snow/switch", data={"on": "1"})
    snow = _board(client)["snow"]
    assert snow["ready_label"] == "Winter ops ready"
    unit = snow["groups"][0]["units"][0]
    assert unit["ready"] is False
    url = f"/whiteboard/api/snow/{unit['id']}"

    # A belly plow on doesn't make it ready.
    r = client.patch(url, json={"gear": "belly_plow", "on": True}).get_json()
    assert r["unit"]["gear"] == ["belly_plow"] and r["unit"]["ready"] is False

    client.get("/auth/logout")
    login(client, "viewer")
    assert client.patch(url, json={"ready": True}).status_code == 403
    client.get("/auth/logout")

    login(client, "editor")
    r = client.patch(url, json={"ready": True}).get_json()
    assert r["unit"]["ready"] is True and r["unit"]["updated_by"] == "editor"
    assert r["unit"]["gear"] == ["belly_plow"]   # gear untouched
    assert _board(client)["snow"]["groups"][0]["units"][0]["ready"] is True
    assert client.patch(url, json={"ready": False}).get_json()["unit"]["ready"] is False
    client.patch(url, json={"ready": True})
    client.get("/auth/logout")

    # Moving to another group starts it over, ready flag included.
    login(client, "admin")
    client.post("/whiteboard/snow/add", data={"kind": "machine", "units": "060"})
    assert _board(client)["snow"]["groups"][0]["units"][0]["ready"] is False


def test_ready_column_added_to_an_older_database(app):
    """The live database has wb_snow_units without ready: startup adds it,
    and units already on the list start not ready."""
    from app.db import _migrate
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO equipment (unit_number, equipment_type, make, model) VALUES ('070', 'Truck', 'Mack', 'Granite')")
        db.execute("ALTER TABLE wb_snow_units DROP COLUMN ready")
        db.execute("INSERT INTO wb_snow_units (equipment_id, kind, gear) "
                   "SELECT id, 'truck', '[\"belly_plow\"]' FROM equipment WHERE unit_number = '070'")
        db.commit()
        _migrate(db)
        db.commit()
        row = db.execute("SELECT gear, ready FROM wb_snow_units").fetchone()
    assert row["ready"] == 0 and row["gear"] == '["belly_plow"]'


def test_broken_is_its_own_box_and_ready_and_broken_clear_each_other(client, app):
    """Three states: Ready (check), Broken (red X: not ready and can't be
    made ready), or neither (not ready yet, but could be made ready)."""
    _units(app, "047", "051")
    login(client, "admin")
    client.post("/whiteboard/snow/add", data={"kind": "truck", "units": "047 051"})
    client.post("/whiteboard/snow/switch", data={"on": "1"})
    snow = _board(client)["snow"]
    assert snow["broken_label"] == "Broken"
    t047, t051 = snow["groups"][0]["units"]
    assert t047["broken"] is False and t047["ready"] is False
    url = f"/whiteboard/api/snow/{t047['id']}"
    client.patch(url, json={"gear": "front_plow", "on": True})
    client.get("/auth/logout")

    login(client, "viewer")
    assert client.patch(url, json={"broken": True}).status_code == 403
    client.get("/auth/logout")

    login(client, "editor")
    r = client.patch(url, json={"broken": True}).get_json()["unit"]
    assert r["broken"] is True and r["ready"] is False and r["updated_by"] == "editor"
    assert r["gear"] == ["front_plow"]   # gear untouched, like the shop board's 047
    # Marking it ready clears Broken, and marking it broken clears Ready.
    r = client.patch(url, json={"ready": True}).get_json()["unit"]
    assert r["ready"] is True and r["broken"] is False
    r = client.patch(url, json={"broken": True}).get_json()["unit"]
    assert r["broken"] is True and r["ready"] is False
    # Turning Broken off leaves it not ready (neither box).
    r = client.patch(url, json={"broken": False}).get_json()["unit"]
    assert r["broken"] is False and r["ready"] is False
    # Turning Ready off doesn't touch Broken.
    client.patch(url, json={"broken": True})
    r = client.patch(url, json={"ready": False}).get_json()["unit"]
    assert r["broken"] is True and r["ready"] is False
    # The other unit is untouched.
    other = [u for u in _board(client)["snow"]["groups"][0]["units"] if u["number"] == "051"][0]
    assert other["broken"] is False and other["ready"] is False
    client.get("/auth/logout")

    # Broken shows on the setup page and stays when the unit changes group.
    login(client, "admin")
    assert '<strong class="ss-broken">Broken</strong>' in client.get("/whiteboard/snow/").get_data(as_text=True)
    client.post("/whiteboard/snow/add", data={"kind": "machine", "units": "047"})
    moved = [g for g in _board(client)["snow"]["groups"] if g["kind"] == "machine"][0]["units"][0]
    assert moved["number"] == "047" and moved["broken"] is True and moved["gear"] == []


def test_broken_changes_bump_the_board_revision(client, app):
    _units(app, "055")
    login(client, "admin")
    client.post("/whiteboard/snow/add", data={"kind": "truck", "units": "055"})
    client.post("/whiteboard/snow/switch", data={"on": "1"})
    uid = _board(client)["snow"]["groups"][0]["units"][0]["id"]
    rev = client.get("/whiteboard/api/rev").get_json()["rev"]
    client.patch(f"/whiteboard/api/snow/{uid}", json={"broken": True})
    assert client.get("/whiteboard/api/rev").get_json()["rev"] > rev


def test_broken_column_added_to_an_older_database(app):
    """The live database has wb_snow_units with ready but without broken:
    startup adds it, and every unit already on the list keeps its ticks and
    ready flag and starts not broken."""
    from app.db import _migrate
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO equipment (unit_number, equipment_type, make, model) VALUES ('071', 'Truck', 'Mack', 'Granite')")
        db.execute("ALTER TABLE wb_snow_units DROP COLUMN broken")
        db.execute("INSERT INTO wb_snow_units (equipment_id, kind, gear, ready) "
                   "SELECT id, 'truck', '[\"sander\"]', 1 FROM equipment WHERE unit_number = '071'")
        db.commit()
        _migrate(db)
        db.commit()
        row = db.execute("SELECT gear, ready, broken FROM wb_snow_units").fetchone()
    assert row["broken"] == 0 and row["ready"] == 1 and row["gear"] == '["sander"]'
