"""Equipment Table column picker and filters, and the Department and
Category fields they filter on."""
import json
import re

import pytest

from app.db import get_db

from .conftest import login


@pytest.fixture
def fleet(app):
    """Public Works > Water, plus Fire. 101 is in Water, 202 in Fire,
    303 has no department; 101 also carries an Additional type."""
    with app.app_context():
        db = get_db()
        ids = {}
        # Public Works and Fire come from the starting list (db.py).
        ids["pw"] = db.execute("SELECT id FROM departments WHERE name = 'Public Works'").fetchone()[0]
        ids["fire"] = db.execute("SELECT id FROM departments WHERE name = 'Fire'").fetchone()[0]
        ids["water"] = db.execute(
            "INSERT INTO departments (name, parent_id) VALUES ('Water', ?)", (ids["pw"],)
        ).lastrowid
        for unit, etype, dept, category in (
            ("101", "Heavy Truck Equipment", ids["water"], "Vac truck"),
            ("202", "Heavy Truck Equipment", ids["fire"], None),
            ("303", "Automotive Equipment", None, "Pickup"),
        ):
            ids[unit] = db.execute(
                """INSERT INTO equipment (unit_number, equipment_type, make, model, department_id, category)
                   VALUES (?, ?, 'Ford', 'X', ?, ?)""",
                (unit, etype, dept, category),
            ).lastrowid
        db.execute(
            "INSERT INTO equipment_custom_fields (equipment_id, label, value) VALUES (?, 'Additional type', 'Trailers')",
            (ids["101"],),
        )
        db.execute("INSERT INTO equipment_tags (equipment_id, tag) VALUES (?, 'Vac')", (ids["101"],))
        db.commit()
    return ids


def _row_data(page, unit):
    """The data-f-* filter values on one unit's table row."""
    row = re.search(r'<tr class="row-link"(.*?)>\s*<td data-col="unit"[^>]*>' + unit + "<", page, re.S)
    assert row, unit
    return {k: json.loads(v) for k, v in re.findall(r"data-f-(\w+)='([^']*)'", row.group(1))}


def test_table_rows_carry_nested_departments_and_extra_types(client, fleet):
    login(client, "viewer")
    page = client.get("/equipment/table").get_data(as_text=True)

    water = _row_data(page, "101")
    # Filtering on Public Works must also match a unit in Water.
    assert water["department"] == [str(fleet["pw"]), str(fleet["water"])]
    assert water["type"] == ["Heavy Truck Equipment", "Trailers"]
    assert water["category"] == ["Vac truck"] and water["tag"] == ["Vac"]
    assert _row_data(page, "202")["department"] == [str(fleet["fire"])]
    assert _row_data(page, "303")["department"] == [] and _row_data(page, "303")["category"] == ["Pickup"]
    assert "Public Works › Water" in page

    # Every filter menu and the column picker are on the page.
    for key in ("type", "department", "category", "tag", "status", "fuel"):
        assert f'data-filter="{key}"' in page
    assert 'data-col-toggle="department"' in page and 'data-col-toggle="unit"' not in page


def test_table_sorts_by_department_and_category(client, fleet):
    login(client, "viewer")
    for sort in ("department", "category", "name", "priority"):
        assert client.get(f"/equipment/table?sort={sort}&dir=desc").status_code == 200


def test_link_presets_one_filter(client, fleet):
    login(client, "viewer")
    page = client.get(f"/equipment/table?department={fleet['pw']}").get_data(as_text=True)
    assert f'var PRESET = {{"department": ["{fleet["pw"]}"]}}' in page


def test_edit_form_saves_department_and_category(client, app, fleet):
    login(client, "editor")
    form = client.get(f"/equipment/{fleet['303']}/edit").get_data(as_text=True)
    assert "Public Works › Water" in form and '<option value="Vac truck">' in form

    resp = client.post(f"/equipment/{fleet['303']}/edit", data={
        "unit_number": "303", "equipment_type": "Automotive Equipment", "make": "Ford", "model": "X",
        "status": "active", "meter_type": "kilometers", "meter_reading": "0",
        "department_id": str(fleet["water"]), "category": "  Light   truck ",
    })
    assert resp.status_code == 302
    with app.app_context():
        row = get_db().execute("SELECT department_id, category FROM equipment WHERE id = ?", (fleet["303"],)).fetchone()
    assert row["department_id"] == fleet["water"] and row["category"] == "Light truck"

    detail = client.get(f"/equipment/{fleet['303']}").get_data(as_text=True)
    assert "Public Works › Water" in detail and "Light truck" in detail

    # A department that doesn't exist is saved as none, not an error.
    client.post(f"/equipment/{fleet['303']}/edit", data={
        "unit_number": "303", "equipment_type": "Automotive Equipment", "make": "Ford", "model": "X",
        "status": "active", "meter_type": "kilometers", "meter_reading": "0",
        "department_id": "9999", "category": "",
    })
    with app.app_context():
        row = get_db().execute("SELECT department_id, category FROM equipment WHERE id = ?", (fleet["303"],)).fetchone()
    assert row["department_id"] is None and row["category"] is None


def test_new_unit_with_department(client, app, fleet):
    login(client, "editor")
    resp = client.post("/equipment/new", data={
        "unit_number": "404", "equipment_type": "Boat", "make": "Zodiac", "model": "Y",
        "status": "active", "meter_type": "hours", "meter_reading": "0",
        "department_id": str(fleet["fire"]), "category": "Rescue boat",
    })
    assert resp.status_code == 302
    with app.app_context():
        row = get_db().execute("SELECT department_id, category FROM equipment WHERE unit_number = '404'").fetchone()
    assert row["department_id"] == fleet["fire"] and row["category"] == "Rescue boat"


def test_departments_page_counts_nested_units(client, fleet):
    login(client, "viewer")
    page = client.get("/departments/").get_data(as_text=True)
    assert "Public Works" in page and "Water" in page and "Fire" in page
    assert "1 <span class=\"muted\">(0 direct)</span>" in page   # Public Works: 1 unit, via Water
    assert "1 unit with no department yet" in page
    assert "Add</button>" not in page   # viewers can't change the list


def test_departments_add_rename_move_and_remove(client, app, fleet):
    login(client, "editor")
    client.post("/departments/new", data={"name": "Roads", "parent_id": str(fleet["pw"])})
    resp = client.post("/departments/new", data={"name": "roads", "parent_id": ""})
    with app.app_context():
        db = get_db()
        roads = db.execute("SELECT * FROM departments WHERE name = 'Roads'").fetchone()
        assert roads["parent_id"] == fleet["pw"]
        assert db.execute("SELECT COUNT(*) FROM departments WHERE name = 'roads' COLLATE NOCASE").fetchone()[0] == 1

    # Public Works can't move inside Water, which is inside it.
    client.post(f"/departments/{fleet['pw']}/edit", data={"name": "Public Works", "parent_id": str(fleet["water"])})
    with app.app_context():
        assert get_db().execute("SELECT parent_id FROM departments WHERE id = ?", (fleet["pw"],)).fetchone()[0] is None

    client.post(f"/departments/{fleet['water']}/edit", data={"name": "Water & Sewer", "parent_id": str(fleet["pw"])})

    # Removing Public Works moves Water up a level and leaves units alone.
    client.post(f"/departments/{fleet['pw']}/delete")
    with app.app_context():
        db = get_db()
        water = db.execute("SELECT * FROM departments WHERE id = ?", (fleet["water"],)).fetchone()
        assert water["name"] == "Water & Sewer" and water["parent_id"] is None
        assert db.execute("SELECT department_id FROM equipment WHERE id = ?", (fleet["101"],)).fetchone()[0] == fleet["water"]

    client.post(f"/departments/{fleet['water']}/delete")
    with app.app_context():
        assert get_db().execute("SELECT department_id FROM equipment WHERE id = ?", (fleet["101"],)).fetchone()[0] is None


def test_viewers_cannot_change_departments(client, app, fleet):
    login(client, "viewer")
    resp = client.post("/departments/new", data={"name": "Cemetery"})
    assert resp.status_code in (302, 403)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM departments WHERE name = 'Cemetery'").fetchone()[0] == 0


def test_starting_departments_and_audited_units(app):
    """The seed adds the starting list once, fills only empty departments,
    and never runs again (so a removed department stays removed)."""
    from app.db import _migrate

    with app.app_context():
        db = get_db()
        tree = {r["name"]: r for r in db.execute(
            "SELECT d.name, p.name AS parent FROM departments d LEFT JOIN departments p ON p.id = d.parent_id"
        )}
        assert {n: r["parent"] for n, r in tree.items()} == {
            "Public Works": None, "Utilities (Water/Sewer)": "Public Works",
            "Roads": "Public Works", "Parks": "Public Works", "Fire": None,
        }

        fire = db.execute("SELECT id FROM departments WHERE name = 'Fire'").fetchone()[0]
        for unit, dept in (("001", None), ("187", fire), ("805", None)):
            db.execute(
                "INSERT INTO equipment (unit_number, equipment_type, make, model, department_id) VALUES (?, 'Boat', 'A', 'B', ?)",
                (unit, dept),
            )
        db.execute("DELETE FROM schema_migrations WHERE name = '0013_seed_departments'")
        db.execute("DELETE FROM departments WHERE name = 'Roads'")
        _migrate(db)
        got = dict(db.execute(
            "SELECT e.unit_number, d.name FROM equipment e LEFT JOIN departments d ON d.id = e.department_id"
        ).fetchall())
        assert got == {"001": "Utilities (Water/Sewer)", "187": "Fire", "805": "Fire"}

        db.execute("DELETE FROM departments WHERE name = 'Parks'")
        _migrate(db)
        assert db.execute("SELECT COUNT(*) FROM departments WHERE name = 'Parks'").fetchone()[0] == 0
