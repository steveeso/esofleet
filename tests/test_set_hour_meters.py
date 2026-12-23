from app.db import get_db
from scripts.set_hour_meters_2026_12_23 import HOUR_UNITS, main


def _add(db, unit, meter_type, reading=0):
    db.execute(
        "INSERT INTO equipment (unit_number, equipment_type, make, model, meter_type, meter_reading)"
        " VALUES (?, 'Heavy Equipment', 'CAT', '310', ?, ?)", (unit, meter_type, reading))


def _meters(db):
    return {r[0]: (r[1], r[2]) for r in db.execute(
        "SELECT unit_number, meter_type, meter_reading FROM equipment")}


def test_list_is_the_45_confirmed_units_without_027():
    assert len(HOUR_UNITS) == len(set(HOUR_UNITS)) == 45
    assert "027" not in HOUR_UNITS


def test_switches_only_listed_kilometer_units(app, tmp_path, capsys):
    path = str(tmp_path / "fleet.sqlite")
    with app.app_context():
        db = get_db()
        _add(db, "080", "kilometers")
        _add(db, "082", "kilometers", 1200)
        _add(db, "084", "miles", 5)
        _add(db, "027", "kilometers")
        db.commit()
        before = _meters(db)

        assert main([path]) == 0
        assert _meters(db) == before
        assert not list(tmp_path.glob("*.before-hour-meters-*"))
        assert "CHECK: has a reading of 1,200" in capsys.readouterr().out

        assert main([path, "--apply"]) == 0
        assert _meters(db) == {**before, "080": ("hours", 0), "082": ("hours", 1200)}
        assert len(list(tmp_path.glob("*.before-hour-meters-*"))) == 1

        assert main([path, "--apply"]) == 0
        assert "Nothing to switch" in capsys.readouterr().out
