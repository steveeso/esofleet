import sqlite3

from app.db import get_db
from scripts import import_fleet_audit_2026_12_09 as imp


def _db(app):
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO equipment (unit_number, equipment_type, make, model, factory_gvw)"
                   " VALUES ('187', 'Heavy Truck Equipment', 'Freightliner', 'M2',"
                   " 'Class 8: 33,001 lb and above (14,969 kg and above)')")
        db.execute("INSERT INTO equipment (unit_number, equipment_type, make, model, plate_number)"
                   " VALUES ('186', 'Heavy Truck Equipment', 'Peterbilt', '', 'OLD123')")
        db.execute("INSERT INTO equipment (unit_number, equipment_type, make, model)"
                   " VALUES ('018', 'Automotive Equipment', 'GMC', 'Silverado 1500')")
        eid = db.execute("SELECT id FROM equipment WHERE unit_number = '186'").fetchone()[0]
        db.execute("INSERT INTO equipment_custom_fields (equipment_id, label, value) VALUES (?, 'Seats', '2')", (eid,))
        # left by the first version of the import: now a real field
        db.execute("INSERT INTO equipment_custom_fields (equipment_id, label, value)"
                   " VALUES (?, 'Licensed GVW', '56,617 lb (25,681 kg)')", (eid,))
        db.commit()
    return app.config["DATABASE"]


def test_import_fills_blanks_and_never_overwrites(app):
    path = _db(app)
    assert imp.main([path]) == 0  # dry run changes nothing
    db = sqlite3.connect(path)
    assert db.execute("SELECT factory_gvw FROM equipment WHERE unit_number='187'").fetchone()[0].startswith("Class 8")

    assert imp.main([path, "--apply"]) == 0
    row = lambda u, c: db.execute(f"SELECT {c} FROM equipment WHERE unit_number=?", (u,)).fetchone()[0]
    assert row("187", "factory_gvw") == "56,000 lb (25,401 kg)"   # generic class replaced
    assert row("187", "plate_number") == "RR6925"
    assert row("186", "plate_number") == "OLD123"                  # existing value kept
    assert row("018", "make") == "GMC"                             # name fix only from the exact old value
    seats = db.execute("SELECT value FROM equipment_custom_fields c JOIN equipment e ON e.id = c.equipment_id"
                       " WHERE unit_number='186' AND label='Seats'").fetchall()
    assert seats == [("2",)]
    assert row("187", "licensed_gvw") == "59,922 lb (27,180 kg)"
    assert row("187", "gawr_axle_1") == "16,000 lb (7,257 kg)"
    assert row("187", "tire_size_axle_3") == "11R22.5"
    assert row("186", "licensed_gvw") == "56,617 lb (25,681 kg)"   # moved from the custom field...
    assert db.execute("SELECT COUNT(*) FROM equipment_custom_fields WHERE label IN ('Licensed GVW', 'GAWR axle 1')"
                      ).fetchone()[0] == 0                        # ...which is gone, and none created                                       # existing custom field kept, not duplicated
    enabled = db.execute("SELECT field_name FROM equipment_enabled_fields f JOIN equipment e ON e.id = f.equipment_id"
                         " WHERE unit_number='187'").fetchall()
    assert ("factory_gvw",) in enabled and ("plate_number",) in enabled

    again = sqlite3.connect(path)
    again.row_factory = sqlite3.Row
    changes, _ = imp.plan(again)
    assert all(c[2] not in ("187", "018") for c in changes)       # re-run is a no-op for these


def test_axle_fields_show_on_unit_page_and_table(app, client):
    from tests.conftest import login
    with app.app_context():
        db = get_db()
        eid = db.execute("INSERT INTO equipment (unit_number, equipment_type, make, model, licensed_gvw, tire_size_axle_2)"
                         " VALUES ('900', 'Heavy Truck Equipment', 'Ford', 'F-550', '19,500 lb (8,845 kg)', '11R22.5')").lastrowid
        db.executemany("INSERT INTO equipment_enabled_fields (equipment_id, field_name) VALUES (?, ?)",
                       [(eid, "licensed_gvw"), (eid, "tire_size_axle_2")])
        db.commit()
    login(client, "admin")
    html = client.get(f"/equipment/{eid}").get_data(as_text=True)
    assert "Licensed GVW" in html and "19,500 lb (8,845 kg)" in html
    assert "Tire size axle 2" in html and "11R22.5" in html
    table = client.get("/equipment/table").get_data(as_text=True)
    assert 'data-col="gawr_axle_1"' in table and "11R22.5" in table
