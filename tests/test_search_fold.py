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
