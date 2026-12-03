from app.db import get_db
from app.search import fold

from .conftest import login


def test_fold_ignores_separators_and_case():
    assert fold("BD103-SS") == fold("BD103SS") == fold("bd103 ss") == "bd103ss"
    assert fold("930 M") == fold("930M")
    assert fold("P-551–329") == "p551329"  # en dash too
    assert fold(None) == ""


def _equipment(app, unit, model, serial=None):
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO equipment (unit_number, equipment_type, make, model, serial_number)"
            " VALUES (?, 'Truck', 'Cat', ?, ?)",
            (unit, model, serial),
        )
        db.commit()


def test_equipment_search_ignores_dashes_both_ways(app, client):
    login(client, "viewer")
    _equipment(app, "T-101", "930 M", "ABC-123")
    _equipment(app, "202", "F-550")

    def found(q):
        page = client.get("/equipment/", query_string={"q": q}).get_data(as_text=True)
        return [u for u in ("T-101", "202") if f">{u}<" in page or f"{u}</" in page]

    assert found("T101") == ["T-101"]
    assert found("t-101") == ["T-101"]
    assert found("930M") == ["T-101"]
    assert found("ABC123") == ["T-101"]
    assert found("F550") == ["202"]
    assert found("f-550") == ["202"]
    # Stored values are untouched.
    with app.app_context():
        assert get_db().execute("SELECT unit_number FROM equipment WHERE id = 1").fetchone()[0] == "T-101"


def test_equipment_csv_export_uses_same_search(app, client):
    login(client, "viewer")
    _equipment(app, "T-101", "930 M")
    _equipment(app, "202", "F-550")
    csv = client.get("/equipment/export.csv", query_string={"q": "F550"}).get_data(as_text=True)
    assert "F-550" in csv and "930 M" not in csv


def _catalog(app):
    """Fuel Filter item BD103-SS with a Fleetguard alternate FS-19.765."""
    with app.app_context():
        db = get_db()
        cat = db.execute("INSERT INTO catalog_categories (name) VALUES ('Fuel Filters')").lastrowid
        item = db.execute(
            "INSERT INTO catalog_items (category_id, label, value) VALUES (?, 'Fuel Filter', 'BD103-SS')", (cat,)
        ).lastrowid
        db.execute(
            "INSERT INTO catalog_item_alternates (catalog_item_id, value, notes) VALUES (?, 'FS19.765', 'Fleetguard')",
            (item,),
        )
        db.commit()
        return cat, item


def test_part_number_check_endpoint(app, client):
    login(client, "viewer")
    _cat, item = _catalog(app)

    def check(**params):
        return client.get("/catalog/part-number-check", query_string=params).get_json()

    hit = check(value="bd103ss")["matches"]
    assert len(hit) == 1 and "BD103-SS" in hit[0]["text"] and "Fuel Filter" in hit[0]["text"]
    assert check(value="FS-19765")["matches"][0]["text"].startswith("FS19.765 — Fleetguard alternate")
    assert check(value="BD103")["matches"] == []          # equality, not substring
    assert check(value="BD103SS", exclude_item=item)["matches"] == []  # editing its own value
    same = check(value="BD103SS", context_item=item)["matches"][0]
    assert same["same_item"] and "this item" in same["text"]


def test_saving_near_duplicate_warns_but_saves(app, client):
    login(client, "editor")
    cat, item = _catalog(app)

    resp = client.post(f"/catalog/categories/{cat}/items/new",
                       data={"label": "Fuel Filter", "value": "BD103SS", "location_mode": "custom"},
                       follow_redirects=True)
    page = resp.get_data(as_text=True)
    assert "flash-warning" in page and "BD103-SS" in page
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM catalog_items").fetchone()[0] == 2

    # A brand-new part number: no warning.
    resp = client.post(f"/catalog/categories/{cat}/items/new",
                       data={"label": "Oil Filter", "value": "P550-425", "location_mode": "custom"},
                       follow_redirects=True)
    assert "flash-warning" not in resp.get_data(as_text=True)

    resp = client.post(f"/catalog/items/{item}/alternates/new", data={"value": "FS 19765"}, follow_redirects=True)
    assert "flash-warning" in resp.get_data(as_text=True)


def test_import_treats_dashed_and_undashed_as_same_part(app):
    from app.routers.catalog import _commit_filter_plan
    _cat, item = _catalog(app)
    plan = {"categories": {"Fuel Filters": {
        "bd103ss": {"value": "BD103SS", "notes": None, "alternates": {("Fleetguard", "FS-19765")}, "units": set()},
    }}}
    with app.app_context():
        result = _commit_filter_plan(plan, get_db())
        assert result["items_created"] == 0 and result["items_reused"] == 1
        assert result["alternates_created"] == 0
