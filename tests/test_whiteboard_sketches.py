"""Hand-drawn sketches on job notes and shop notes."""
import pytest

from app.sketch import clean_sketch

from .conftest import login

LINE = {"w": 1200, "h": 900, "g": 1, "s": [{"c": "#dc2626", "z": 9, "p": [10, 10, 200, 150, 400.4, 300]}]}


def _job(client):
    resp = client.post("/whiteboard/api/jobs", json={"description": "Hose routing"})
    assert resp.status_code == 200
    return resp.get_json()["job"]


def test_clean_sketch_keeps_strokes_compact():
    import json
    out = json.loads(clean_sketch(LINE))
    assert out == {"w": 1200, "h": 900, "g": 1, "s": [{"z": 9, "p": [10, 10, 200, 150, 400, 300], "c": "#DC2626"}]}
    assert clean_sketch(None) is None and clean_sketch({"w": 1200, "h": 900, "s": []}) is None
    eraser_only = {"w": 1200, "h": 900, "s": [{"e": 1, "z": 40, "p": [1, 1, 5, 5]}]}
    assert clean_sketch(eraser_only) is None, "nothing left to see"


@pytest.mark.parametrize("bad", [
    {"w": 5000, "h": 900, "s": LINE["s"]},
    {"w": 1200, "h": 900, "s": [{"c": "red", "z": 4, "p": [1, 2, 3, 4]}]},
    {"w": 1200, "h": 900, "s": [{"c": "#000000", "z": 4, "p": [1, 2]}] * 5000},
    {"w": 1200, "h": 900, "s": [{"c": "#000000", "z": 4, "p": list(range(400_000))}]},
    "not json",
])
def test_clean_sketch_refuses_junk(bad):
    with pytest.raises((ValueError, TypeError)):
        clean_sketch(bad)


def test_job_note_can_be_just_a_sketch(client):
    login(client, "editor")
    job = _job(client)
    resp = client.post(f"/whiteboard/api/jobs/{job['id']}/notes", json={"body": "", "sketch": LINE})
    note = resp.get_json()["note"]
    assert note["sketch"]["s"][0]["c"] == "#DC2626" and note["body"] == ""

    board_job = [j for j in client.get("/whiteboard/api/board").get_json()["jobs"] if j["id"] == job["id"]][0]
    assert board_job["sketch_count"] == 1 and board_job["note_count"] == 1
    assert board_job["latest_note"] is None, "the row's latest-note line is for words"

    detail = client.get(f"/whiteboard/api/jobs/{job['id']}").get_json()
    assert detail["notes"][0]["sketch"]["w"] == 1200
    assert any(h["field"] == "sketch" for h in detail["history"])

    # Added to later, given a caption, then deleted and restored with Undo.
    more = dict(LINE, s=LINE["s"] + [{"c": "#1B2430", "z": 4, "p": [5, 5, 50, 50]}])
    note = client.patch(f"/whiteboard/api/notes/{note['id']}", json={"sketch": more}).get_json()["note"]
    assert len(note["sketch"]["s"]) == 2
    note = client.patch(f"/whiteboard/api/notes/{note['id']}", json={"body": "routing behind the cab"}).get_json()["note"]
    assert len(note["sketch"]["s"]) == 2, "a caption edit leaves the drawing alone"
    client.delete(f"/whiteboard/api/notes/{note['id']}")
    assert client.get(f"/whiteboard/api/jobs/{job['id']}").get_json()["notes"] == []
    back = client.post(f"/whiteboard/api/notes/{note['id']}/restore").get_json()["note"]
    assert len(back["sketch"]["s"]) == 2


def test_bad_sketch_is_refused_with_a_message(client):
    login(client, "editor")
    job = _job(client)
    resp = client.post(f"/whiteboard/api/jobs/{job['id']}/notes", json={"sketch": {"w": 1, "h": 1, "s": []}})
    assert resp.status_code == 400 and "sketch" in resp.get_json()["error"]


def test_viewers_cannot_draw(client):
    login(client, "editor")
    job = _job(client)
    client.get("/auth/logout")
    login(client, "viewer")
    assert client.post(f"/whiteboard/api/jobs/{job['id']}/notes", json={"sketch": LINE}).status_code == 403
    assert client.post("/whiteboard/api/shop-notes", json={"sketch": LINE}).status_code == 403


def test_shop_note_can_be_just_a_sketch(client):
    login(client, "editor")
    note = client.post("/whiteboard/api/shop-notes", json={"sketch": LINE}).get_json()["note"]
    assert note["body"] == "" and note["sketch"]["h"] == 900
    shown = client.get("/whiteboard/api/board").get_json()["shop_notes"]
    assert [n["id"] for n in shown] == [note["id"]], "a drawing alone still shows on the panel"
    # Wiped clean with no words: it drops off the panel.
    client.patch(f"/whiteboard/api/shop-notes/{note['id']}", json={"sketch": None})
    assert client.get("/whiteboard/api/board").get_json()["shop_notes"] == []


def test_sketch_changes_refresh_open_boards(client):
    login(client, "editor")
    rev = lambda: client.get("/whiteboard/api/rev").get_json()["rev"]
    r0 = rev()
    note = client.post("/whiteboard/api/shop-notes", json={"sketch": LINE}).get_json()["note"]
    r1 = rev(); assert r1 > r0
    client.patch(f"/whiteboard/api/shop-notes/{note['id']}", json={"sketch": dict(LINE, g=0)})
    assert rev() > r1


def test_pages_load_the_sketch_pad(client):
    login(client, "viewer")
    for url in ("/whiteboard/", "/whiteboard/tv"):
        assert "whiteboard/sketch.js" in client.get(url).get_data(as_text=True), url
    client.get("/auth/logout")
    login(client, "editor")
    job = _job(client)
    assert "whiteboard/sketch.js" in client.get(f"/whiteboard/job/{job['id']}").get_data(as_text=True)
