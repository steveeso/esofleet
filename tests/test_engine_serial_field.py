"""Engine serial number: an optional built-in field every unit can turn on,
like the VIN (serial number) and registration number."""
from app.db import _migrate, get_db

from .conftest import login


def _unit(app):
    with app.app_context():
        db = get_db()
        eid = db.execute("INSERT INTO equipment (unit_number, equipment_type, make, model) "
                         "VALUES ('169', 'Heavy Truck Equipment', 'Freightliner', 'M2 106')").lastrowid
        db.commit()
    return eid


def test_migration_adds_the_column_to_an_older_database(app):
    with app.app_context():
        db = get_db()
        cols = {r["name"] for r in db.execute("PRAGMA table_info(equipment)")}
        assert "engine_serial_number" in cols
        _migrate(db)  # safe to run again


def test_add_edit_show_and_search_engine_serial(client, app):
    eid = _unit(app)
    login(client, "editor")
    edit_page = client.get(f"/equipment/{eid}/edit").get_data(as_text=True)
    assert 'value="engine_serial_number"' in edit_page and "Engine serial number" in edit_page

    client.post(f"/equipment/{eid}/fields/add", data={"field_name": "engine_serial_number"})
    client.post(f"/equipment/{eid}/optional-fields/engine_serial_number/edit", data={"value": " 936917s0045698 "})
    with app.app_context():
        row = get_db().execute("SELECT engine_serial_number FROM equipment WHERE id = ?", (eid,)).fetchone()
    assert row["engine_serial_number"] == "936917S0045698"

    detail = client.get(f"/equipment/{eid}").get_data(as_text=True)
    assert "Engine serial number" in detail and "936917S0045698" in detail
    listing = client.get("/equipment/", query_string={"q": "0045698"}).get_data(as_text=True)
    assert "169" in listing
    table = client.get("/equipment/table").get_data(as_text=True)
    assert "936917S0045698" in table

    client.post(f"/equipment/{eid}/optional-fields/engine_serial_number/remove")
    with app.app_context():
        row = get_db().execute("SELECT engine_serial_number FROM equipment WHERE id = ?", (eid,)).fetchone()
    assert row["engine_serial_number"] is None
