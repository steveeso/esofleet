"""Whiteboard stage 6: home-screen app, staying signed in, filters."""
from .conftest import login


def test_manifest_is_public_and_opens_the_board(client):
    resp = client.get("/manifest.webmanifest")
    assert resp.status_code == 200 and resp.mimetype == "application/manifest+json"
    data = resp.get_json(force=True)
    assert data["start_url"] == "/whiteboard/" and data["display"] == "standalone"
    sizes = {(i["sizes"], i["purpose"]) for i in data["icons"]}
    assert ("192x192", "any") in sizes and ("512x512", "maskable") in sizes
    for icon in data["icons"]:
        assert client.get(icon["src"]).status_code == 200, icon["src"]


def test_service_worker_and_offline_page_served(client):
    sw = client.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.mimetype
    assert "offline.html" in sw.get_data(as_text=True)
    assert client.get("/static/offline.html").status_code == 200


def test_pages_link_the_app_manifest(client):
    assert 'rel="manifest"' in client.get("/auth/login").get_data(as_text=True)
    login(client, "viewer")
    assert 'rel="manifest"' in client.get("/whiteboard/").get_data(as_text=True)


def _session_cookie(resp):
    return [h for h in resp.headers.getlist("Set-Cookie") if h.startswith("session=")][0]


def test_keep_me_signed_in_lasts_beyond_the_browser(client):
    page = client.get("/auth/login").get_data(as_text=True)
    assert 'name="remember"' in page and "checked" in page, "on by default"
    resp = client.post("/auth/login", data={"username": "viewer", "password": "pw", "remember": "1"})
    cookie = _session_cookie(resp)
    assert "Expires=" in cookie, "stored on the device, not dropped when the browser closes"


def test_without_keep_me_signed_in_it_ends_with_the_browser(client):
    resp = client.post("/auth/login", data={"username": "viewer", "password": "pw"})
    assert "Expires=" not in _session_cookie(resp)


def test_board_has_status_and_mechanic_filters(client):
    login(client, "viewer")
    html = client.get("/whiteboard/").get_data(as_text=True)
    assert 'id="wb-f-status"' in html and 'id="wb-f-mech"' in html
