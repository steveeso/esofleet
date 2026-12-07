"""Unit-record fields added for the Whiteboard: Common Name, tags,
Priority, and the silently stamped status-change date."""
import sqlite3

import pytest

from app import create_app
from app.db import _migrate, get_db

from .conftest import login


def _add_unit(db, number, status="active"):
    return db.execute(
        """INSERT INTO equipment (unit_number, equipment_type, make, model, status)
           VALUES (?, 'Trailers', 'Ford', 'F550', ?)""",
        (number, status),
    ).lastrowid


def _form(**overrides):
    data = {
        "unit_number": "806", "equipment_type": "Trailers", "make": "Pierce",
        "model": "Arrow", "status": "active", "meter_type": "kilometers",
        "meter_reading": "0", "common_name": "", "tags": "", "priority": "Standard",
    }
    data.update(overrides)
    return data


def test_seed_fills_common_names_ignoring_leading_zeros(tmp_path):
    """The seed runs when an existing database (one that already has units)
    is first started on this code -- the real-world case."""
    path = tmp_path / "old.sqlite"
    app = create_app({"TESTING": True, "DATABASE": str(path)})
    with app.app_context():
        db = get_db()
        # Pretend this is an older database: units exist, seed not yet run.
        db.execute("DELETE FROM schema_migrations WHERE name = '0006_seed_common_names'")
        _add_unit(db, "806")
        _add_unit(db, "25")      # stored without the leading zero
        _add_unit(db, "027")
        sweeper = db.execute("SELECT id FROM equipment WHERE unit_number = '027'").fetchone()["id"]
        db.execute("UPDATE equipment SET common_name = 'Big Broom' WHERE id = ?", (sweeper,))
        db.commit()

        _migrate(db)

        names = {r["unit_number"]: r["common_name"] for r in db.execute("SELECT * FROM equipment")}
        assert names["806"] == "Ladder 6"
        assert names["25"] == "Flusher Truck"
        assert names["027"] == "Big Broom", "a name someone already typed is never overwritten"
        tags = [r["tag"] for r in db.execute("SELECT tag FROM equipment_tags")]
        assert tags == ["Vac Truck"]

        # One-time only: clearing a name afterwards doesn't bring it back.
        db.execute("UPDATE equipment SET common_name = NULL WHERE unit_number = '806'")
        _migrate(db)
        assert db.execute("SELECT common_name FROM equipment WHERE unit_number = '806'").fetchone()[0] is None


def test_existing_rows_survive_the_new_columns(app):
    with app.app_context():
        db = get_db()
        _add_unit(db, "100", status="repair_required")
        db.commit()
        row = db.execute("SELECT * FROM equipment WHERE unit_number = '100'").fetchone()
        assert row["status"] == "repair_required"
        assert row["priority"] is None and row["common_name"] is None and row["status_changed_at"] is None


def test_edit_saves_common_name_tags_and_priority(client, app):
    with app.app_context():
        db = get_db()
        unit_id = _add_unit(db, "806")
        db.commit()
    login(client, "editor")
    client.post(f"/equipment/{unit_id}/edit", data=_form(
        common_name="  Ladder   6 ", tags="ladder, Aerial ,, LADDER", priority="Critical",
    ))
    with app.app_context():
        db = get_db()
        row = db.execute("SELECT * FROM equipment WHERE id = ?", (unit_id,)).fetchone()
        assert row["common_name"] == "Ladder 6"
        assert row["priority"] == "Critical"
        tags = sorted(r["tag"] for r in db.execute("SELECT tag FROM equipment_tags"))
        assert tags == ["Aerial", "ladder"]

    page = client.get(f"/equipment/{unit_id}").get_data(as_text=True)
    assert "806 · Ladder 6" in page and "Critical priority" in page and ">Aerial</a>" in page and ">ladder</a>" in page

    # Standard is stored as NULL, same as units that predate the field.
    client.post(f"/equipment/{unit_id}/edit", data=_form(common_name="Ladder 6", priority="Standard"))
    with app.app_context():
        assert get_db().execute("SELECT priority FROM equipment WHERE id = ?", (unit_id,)).fetchone()[0] is None


def test_status_change_is_stamped_only_when_it_changes(client, app):
    with app.app_context():
        db = get_db()
        unit_id = _add_unit(db, "806")
        db.commit()
    login(client, "editor")

    client.post(f"/equipment/{unit_id}/edit", data=_form(make="Pierce2"))
    with app.app_context():
        row = get_db().execute("SELECT * FROM equipment WHERE id = ?", (unit_id,)).fetchone()
        assert row["status_changed_at"] is None, "editing other fields isn't a status change"

    client.post(f"/equipment/{unit_id}/edit", data=_form(status="out_of_service"))
    with app.app_context():
        row = get_db().execute("SELECT * FROM equipment WHERE id = ?", (unit_id,)).fetchone()
        assert row["status"] == "out_of_service"
        assert row["status_changed_at"] is not None
        assert row["status_changed_by"] == "editor"


def test_new_unit_gets_fields_and_status_stamp(client, app):
    login(client, "editor")
    client.post("/equipment/new", data=_form(unit_number="025", common_name="Flusher Truck", tags="Vac Truck", priority="High"))
    with app.app_context():
        db = get_db()
        row = db.execute("SELECT * FROM equipment WHERE unit_number = '025'").fetchone()
        assert row["common_name"] == "Flusher Truck" and row["priority"] == "High"
        assert row["status_changed_at"] is not None
        assert [r["tag"] for r in db.execute("SELECT tag FROM equipment_tags")] == ["Vac Truck"]


@pytest.mark.parametrize("q", ["ladder", "LADDER 6", "aerial"])
def test_equipment_search_matches_common_name_and_tag(client, app, q):
    with app.app_context():
        db = get_db()
        unit_id = _add_unit(db, "806")
        db.execute("UPDATE equipment SET common_name = 'Ladder 6' WHERE id = ?", (unit_id,))
        db.execute("INSERT INTO equipment_tags (equipment_id, tag) VALUES (?, 'Aerial')", (unit_id,))
        _add_unit(db, "100")
        db.commit()
    login(client, "viewer")
    page = client.get("/equipment/", query_string={"q": q}).get_data(as_text=True)
    assert ">806" in page and ">100<" not in page


def test_a_tag_on_many_units_finds_the_whole_group(client, app):
    with app.app_context():
        db = get_db()
        for number in ("805", "806", "500"):
            unit_id = _add_unit(db, number)
            if number != "500":
                db.execute("INSERT INTO equipment_tags (equipment_id, tag) VALUES (?, 'Fire')", (unit_id,))
        db.commit()
    login(client, "viewer")
    page = client.get("/equipment/", query_string={"q": "fire"}).get_data(as_text=True)
    assert ">805" in page and ">806" in page and ">500<" not in page


def test_old_aliases_table_is_carried_over_to_tags(tmp_path):
    """A test database migrated while these were still called aliases."""
    path = tmp_path / "mid.sqlite"
    app = create_app({"TESTING": True, "DATABASE": str(path)})
    with app.app_context():
        db = get_db()
        unit_id = _add_unit(db, "025")
        db.execute("CREATE TABLE equipment_aliases (id INTEGER PRIMARY KEY, equipment_id INTEGER, alias TEXT)")
        db.execute("INSERT INTO equipment_aliases (equipment_id, alias) VALUES (?, 'Vac Truck')", (unit_id,))
        db.commit()
        _migrate(db)
        assert [r["tag"] for r in db.execute("SELECT tag FROM equipment_tags")] == ["Vac Truck"]
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name = 'equipment_aliases'").fetchone() is None
