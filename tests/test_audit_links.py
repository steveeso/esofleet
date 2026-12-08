from app.db import get_db
from tests.conftest import login


def _unit(app, unit_number="027"):
    with app.app_context():
        db = get_db()
        cur = db.execute(
            "INSERT INTO equipment (unit_number, equipment_type, make, model) VALUES (?, 'Heavy Equipment', 'UD', 'UD3300')",
            (unit_number,),
        )
        db.commit()
        return cur.lastrowid


def test_admin_sees_audit_buttons_for_the_unit(app, client):
    eid = _unit(app)
    html = login(client, "admin").get(f"/equipment/{eid}").get_data(as_text=True)
    assert app.config["FLEET_AUDIT_URL"] + "#/u/027" in html
    assert app.config["MAINTENANCE_AUDIT_URL"] + "#/u/027" in html


def test_non_admins_do_not_see_audit_buttons(app, client):
    eid = _unit(app)
    html = login(client, "editor").get(f"/equipment/{eid}").get_data(as_text=True)
    assert "Fleet audit" not in html
    assert app.config["FLEET_AUDIT_URL"] not in html


def test_blank_url_hides_that_button(app, client):
    eid = _unit(app)
    app.config["MAINTENANCE_AUDIT_URL"] = ""
    html = login(client, "admin").get(f"/equipment/{eid}").get_data(as_text=True)
    assert "Fleet audit" in html
    assert "Maintenance audit" not in html
