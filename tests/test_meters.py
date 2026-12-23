from datetime import date, timedelta

import pytest

from app.db import get_db

from .conftest import login

YESTERDAY = (date.today() - timedelta(days=1)).isoformat()


def day(days_ago):
    return (date.today() - timedelta(days=days_ago)).isoformat()


@pytest.fixture
def truck(app):
    """Unit 027 with the 0 placeholder every unit starts with, then 50,000 km a month ago."""
    with app.app_context():
        db = get_db()
        truck_id = db.execute(
            """INSERT INTO equipment (unit_number, equipment_type, make, model, meter_reading)
               VALUES ('027', 'Heavy Truck Equipment', 'UD', 'UD3300', 50000)"""
        ).lastrowid
        for reading, on in ((0, day(90)), (50000, day(30))):
            db.execute(
                "INSERT INTO equipment_meter_readings (equipment_id, reading, recorded_at) VALUES (?, ?, ?)",
                (truck_id, reading, on),
            )
        db.commit()
    return truck_id


def save(client, unit_id, reading, on=YESTERDAY, **extra):
    return client.post("/meters/", json={"equipment_id": unit_id, "reading": reading, "recorded_at": on, **extra})


def current(app, unit_id):
    with app.app_context():
        return get_db().execute("SELECT meter_reading FROM equipment WHERE id = ?", (unit_id,)).fetchone()[0]


def test_page_defaults_to_yesterday(client, truck):
    login(client, "editor")
    page = client.get("/meters/").get_data(as_text=True)
    assert f'value="{YESTERDAY}"' in page and '"unit": "027"' in page
    assert 'href="/meters/"' in client.get("/").get_data(as_text=True)


def test_viewers_cannot_enter_readings(app, client, truck):
    login(client, "viewer")
    assert client.get("/meters/").status_code == 403
    assert save(client, truck, "51000").status_code == 403
    assert 'href="/meters/"' not in client.get("/").get_data(as_text=True)
    assert current(app, truck) == 50000


def test_signed_out(client, truck):
    assert client.get("/meters/").status_code == 302
    assert save(client, truck, "51000").status_code == 401


def test_saving_updates_the_unit_and_its_history(app, client, truck):
    login(client, "editor")
    reply = save(client, truck, "51,234").get_json()
    assert reply["ok"] and reply["reading"] == 51234 and reply["previous"] == 50000
    assert reply["unit"]["last"] == 51234 and reply["unit"]["last_date"] == YESTERDAY
    assert current(app, truck) == 51234
    assert "51,234" in client.get(f"/equipment/{truck}").get_data(as_text=True)


@pytest.mark.parametrize("reading, says", [("5123", "lower"), ("512340", "more than")])
def test_likely_typos_are_questioned_then_saved_if_confirmed(app, client, truck, reading, says):
    login(client, "editor")
    reply = save(client, truck, reading).get_json()
    assert not reply["ok"] and says in reply["warnings"][0]
    assert current(app, truck) == 50000
    assert save(client, truck, reading, confirm=True).get_json()["ok"]
    assert current(app, truck) == int(reading)


def test_entering_the_same_form_twice_is_questioned(client, truck):
    login(client, "editor")
    assert save(client, truck, "51000").get_json()["ok"]
    assert "already saved" in save(client, truck, "51000").get_json()["warnings"][0]


def test_older_form_does_not_replace_a_newer_reading(app, client, truck):
    login(client, "editor")
    assert save(client, truck, "49000", day(60)).get_json()["ok"]
    assert current(app, truck) == 50000
    assert "higher than the later" in save(client, truck, "50500", day(50)).get_json()["warnings"][-1]


def test_first_reading_is_not_compared_with_the_zero_placeholder(app, client):
    with app.app_context():
        db = get_db()
        unit = db.execute(
            "INSERT INTO equipment (unit_number, equipment_type, make, model) VALUES ('1', 'Trailers', 'A', 'B')"
        ).lastrowid
        db.execute(
            "INSERT INTO equipment_meter_readings (equipment_id, reading, recorded_at) VALUES (?, 0, ?)",
            (unit, day(5)),
        )
        db.commit()
    login(client, "editor")
    reply = save(client, unit, "187000").get_json()
    assert reply["ok"] and reply["previous"] is None


@pytest.mark.parametrize("reading, on, field", [
    ("", YESTERDAY, "reading"), ("abc", YESTERDAY, "reading"), ("-5", YESTERDAY, "reading"),
    ("0", YESTERDAY, "reading"), ("99999999999999999999", YESTERDAY, "reading"),
    ("51000", "", "date"), ("51000", "nope", "date"), ("51000", day(-3), "date"),
])
def test_bad_input_is_refused(app, client, truck, reading, on, field):
    login(client, "editor")
    resp = save(client, truck, reading, on)
    assert resp.status_code == 400 and resp.get_json()["field"] == field
    assert current(app, truck) == 50000


def test_unknown_unit_is_refused(client, truck):
    login(client, "editor")
    for unit in (9999, None, "027"):
        assert save(client, unit, "51000").get_json()["field"] == "unit"
    assert client.post("/meters/", data="junk").status_code == 400


def test_undo_restores_the_previous_reading(app, client, truck):
    login(client, "editor")
    reading_id = save(client, truck, "51000").get_json()["id"]
    reply = client.post(f"/meters/{reading_id}/undo").get_json()
    assert reply["ok"] and reply["unit"]["last"] == 50000
    assert current(app, truck) == 50000
    assert client.post(f"/meters/{reading_id}/undo").status_code == 404
