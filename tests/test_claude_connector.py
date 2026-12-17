"""The Claude connector: OAuth sign-in (app/oauth.py) and /mcp (app/mcp_server.py,
app/mcp_tools.py)."""
import base64
import hashlib
import json
import os
from urllib.parse import parse_qs, urlsplit

import pytest

from app.db import get_db
from tests.conftest import login

REDIRECT = "https://claude.ai/api/mcp/auth_callback"
VERIFIER = "v" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()


@pytest.fixture
def fleet(app):
    """Units 169 and 170 sharing one fuel filter; 169 also has an old one."""
    with app.app_context():
        db = get_db()
        for unit in ("169", "170"):
            db.execute("INSERT INTO equipment (unit_number, equipment_type, make, model) VALUES (?, 'Truck', "
                       "'Freightliner', 'M2')", (unit,))
        fuel = db.execute("INSERT INTO catalog_categories (name) VALUES ('Fuel Filter')").lastrowid
        db.execute("INSERT INTO catalog_categories (name) VALUES ('Oil Filter')")
        shared = db.execute("INSERT INTO catalog_items (category_id, label, value) VALUES (?, 'Fuel filter', "
                            "'A9360900651')", (fuel,)).lastrowid
        old = db.execute("INSERT INTO catalog_items (category_id, label, value) VALUES (?, 'Fuel filter', "
                         "'A0000904851')", (fuel,)).lastrowid
        db.execute("INSERT INTO catalog_item_alternates (catalog_item_id, value, notes) VALUES (?, 'FK13850', "
                   "'Fleetguard')", (shared,))
        for unit_id in (1, 2):
            db.execute("INSERT INTO equipment_catalog_items (equipment_id, catalog_item_id) VALUES (?, ?)",
                       (unit_id, shared))
        db.execute("INSERT INTO equipment_catalog_items (equipment_id, catalog_item_id) VALUES (1, ?)", (old,))
        db.commit()
    return {"shared": shared, "old": old}


def _register(client, uris=(REDIRECT,)):
    return client.post("/oauth/register", json={"client_name": "Claude", "redirect_uris": list(uris)})


def _connect(client, username="editor"):
    """Full sign-in as `username`; returns (client_id, token response json)."""
    client_id = _register(client).get_json()["client_id"]
    login(client, username)
    params = {"response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "state": "xyz",
              "code_challenge": CHALLENGE, "code_challenge_method": "S256"}
    page = client.get("/oauth/authorize", query_string=params)
    assert page.status_code == 200 and b"Allow" in page.data
    with client.session_transaction() as s:
        nonce = s["oauth_nonce"]
    resp = client.post("/oauth/authorize", data={**params, "nonce": nonce, "decision": "allow"})
    assert resp.status_code == 302
    back = urlsplit(resp.headers["Location"])
    q = parse_qs(back.query)
    assert back.netloc == "claude.ai" and q["state"] == ["xyz"]
    client.get("/auth/logout")  # the connector must work without the browser session
    tok = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": q["code"][0],
                                            "client_id": client_id, "redirect_uri": REDIRECT,
                                            "code_verifier": VERIFIER})
    assert tok.status_code == 200, tok.get_json()
    return client_id, tok.get_json()


def _rpc(client, token, method, params=None, msg_id=1):
    resp = client.post("/mcp", json={"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}},
                       headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200, resp.data
    return resp.get_json()


def _tool(client, token, name, **args):
    result = _rpc(client, token, "tools/call", {"name": name, "arguments": args})["result"]
    return result


# --- sign-in -----------------------------------------------------------------

def test_discovery_documents(client):
    pr = client.get("/.well-known/oauth-protected-resource").get_json()
    assert pr["resource"].endswith("/mcp")
    meta = client.get("/.well-known/oauth-authorization-server").get_json()
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["registration_endpoint"].endswith("/oauth/register")


def test_mcp_needs_a_token(client):
    resp = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert resp.status_code == 401
    assert "resource_metadata=" in resp.headers["WWW-Authenticate"]


def test_browser_session_is_not_enough(client):
    login(client, "admin")
    resp = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert resp.status_code == 401


def test_register_only_accepts_claude_or_local_redirects(client):
    assert _register(client, ["https://evil.example.com/cb"]).status_code == 400
    assert _register(client, ["https://claude.ai.evil.com/cb"]).status_code == 400
    assert _register(client, ["http://claude.ai/cb"]).status_code == 400
    assert _register(client, ["http://localhost:33418/callback"]).status_code == 201
    assert _register(client, ["https://claude.com/api/mcp/auth_callback"]).status_code == 201


def test_authorize_with_unknown_redirect_shows_error_not_redirect(client):
    client_id = _register(client).get_json()["client_id"]
    login(client, "editor")
    resp = client.get("/oauth/authorize", query_string={
        "response_type": "code", "client_id": client_id, "redirect_uri": "https://claude.ai/other",
        "code_challenge": CHALLENGE, "code_challenge_method": "S256"})
    assert resp.status_code == 400


def test_authorize_sends_signed_out_person_to_login(client):
    client_id = _register(client).get_json()["client_id"]
    resp = client.get("/oauth/authorize", query_string={
        "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
        "code_challenge": CHALLENGE, "code_challenge_method": "S256"})
    assert resp.status_code == 302 and "/auth/login" in resp.headers["Location"]


def test_wrong_pkce_verifier_is_refused(client):
    client_id = _register(client).get_json()["client_id"]
    login(client, "editor")
    params = {"response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
              "code_challenge": CHALLENGE, "code_challenge_method": "S256"}
    client.get("/oauth/authorize", query_string=params)
    with client.session_transaction() as s:
        nonce = s["oauth_nonce"]
    resp = client.post("/oauth/authorize", data={**params, "nonce": nonce, "decision": "allow"})
    code = parse_qs(urlsplit(resp.headers["Location"]).query)["code"][0]
    bad = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": code,
                                            "client_id": client_id, "code_verifier": "w" * 64})
    assert bad.status_code == 400
    # and the code is used up
    again = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": code,
                                              "client_id": client_id, "code_verifier": VERIFIER})
    assert again.status_code == 400


def test_deny_sends_access_denied(client):
    client_id = _register(client).get_json()["client_id"]
    login(client, "editor")
    params = {"response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
              "code_challenge": CHALLENGE, "code_challenge_method": "S256"}
    client.get("/oauth/authorize", query_string=params)
    with client.session_transaction() as s:
        nonce = s["oauth_nonce"]
    resp = client.post("/oauth/authorize", data={**params, "nonce": nonce, "decision": "deny"})
    assert "error=access_denied" in resp.headers["Location"]


def test_consent_post_needs_the_pages_nonce(client):
    client_id = _register(client).get_json()["client_id"]
    login(client, "editor")
    resp = client.post("/oauth/authorize", data={
        "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
        "code_challenge": CHALLENGE, "code_challenge_method": "S256", "decision": "allow", "nonce": "guess"})
    assert resp.status_code == 400


def test_refresh_rotates_and_revoke_ends_access(client):
    client_id, tok = _connect(client)
    new = client.post("/oauth/token", data={"grant_type": "refresh_token", "client_id": client_id,
                                            "refresh_token": tok["refresh_token"]}).get_json()
    assert new["access_token"] != tok["access_token"]
    # old access and refresh tokens no longer work
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                       headers={"Authorization": f"Bearer {tok['access_token']}"}).status_code == 401
    assert client.post("/oauth/token", data={"grant_type": "refresh_token", "client_id": client_id,
                                             "refresh_token": tok["refresh_token"]}).status_code == 400
    _rpc(client, new["access_token"], "ping")

    login(client, "editor")
    page = client.get("/auth/connections")
    assert page.status_code == 200 and b"Claude" in page.data
    with client.application.app_context():
        grant_id = get_db().execute("SELECT id FROM oauth_grants").fetchone()["id"]
    client.post(f"/auth/connections/{grant_id}/revoke")
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                       headers={"Authorization": f"Bearer {new['access_token']}"}).status_code == 401


def test_other_users_cannot_revoke_your_connection(client):
    _connect(client, "editor")
    login(client, "viewer")
    with client.application.app_context():
        grant_id = get_db().execute("SELECT id FROM oauth_grants").fetchone()["id"]
    assert client.post(f"/auth/connections/{grant_id}/revoke").status_code == 403


# --- protocol and tools ------------------------------------------------------

def test_initialize_and_list_tools(client):
    _, tok = _connect(client)
    init = _rpc(client, tok["access_token"], "initialize",
                {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}})
    assert init["result"]["protocolVersion"] == "2025-06-18"
    assert "preview_changes" in init["result"]["instructions"]
    note = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                       headers={"Authorization": f"Bearer {tok['access_token']}"})
    assert note.status_code == 202
    names = {t["name"] for t in _rpc(client, tok["access_token"], "tools/list")["result"]["tools"]}
    assert {"get_unit", "find_parts", "preview_changes", "apply_changes"} <= names


def test_get_unit_and_find_parts(client, fleet):
    _, tok = _connect(client, "viewer")
    unit = _tool(client, tok["access_token"], "get_unit", unit="0169")["structuredContent"]
    numbers = {p["part_number"]: p for p in unit["parts"]}
    assert numbers["A9360900651"]["also_used_on_units"] == ["170"]
    assert numbers["A9360900651"]["alternates"] == [{"part_number": "FK13850", "brand": "Fleetguard"}]
    found = _tool(client, tok["access_token"], "find_parts", query="fk-13850")["structuredContent"]
    assert found["parts"][0]["part_id"] == fleet["shared"]
    missing = _tool(client, tok["access_token"], "get_unit", unit="999")
    assert missing.get("isError")


def test_viewer_cannot_change_anything(client, fleet):
    _, tok = _connect(client, "viewer")
    res = _tool(client, tok["access_token"], "preview_changes",
                operations=[{"op": "unlink_part", "unit": "169", "part_id": fleet["old"]}])
    assert res.get("isError") and "permission" in res["content"][0]["text"]


def test_preview_then_apply_unit_169(client, app, fleet):
    _, tok = _connect(client, "editor")
    token = tok["access_token"]
    ops = [
        {"op": "unlink_part", "unit": "169", "part_id": fleet["old"]},
        {"op": "create_part", "ref": "sep", "category": "fuel filter", "part_number": "A0000905251",
         "alternates": [{"part_number": "P552709", "brand": "Donaldson"},
                        {"part_number": "FS20176", "brand": "Fleetguard"}]},
        {"op": "link_part", "unit": "169", "part_ref": "sep"},
        {"op": "remove_alternate", "part_id": fleet["shared"], "part_number": "FK13850"},
        {"op": "set_maintenance_info", "unit": "169", "label": "Engine oil", "value": "15W-40",
         "quantity": 25, "quantity_unit": "L"},
    ]
    preview = _tool(client, token, "preview_changes", operations=ops)["structuredContent"]
    assert any("shared" in w and "170" in w for w in preview["warnings"])
    assert any("New part: Fuel Filter A0000905251" in s for s in preview["summary"])

    # nothing saved yet
    unit = _tool(client, token, "get_unit", unit="169")["structuredContent"]
    assert {p["part_number"] for p in unit["parts"]} == {"A9360900651", "A0000904851"}

    applied = _tool(client, token, "apply_changes", change_id=preview["change_id"])["structuredContent"]
    assert applied["applied"]
    assert os.path.exists(os.path.join(app.config["BACKUP_DIR"], applied["backup_snapshot"]))

    unit = _tool(client, token, "get_unit", unit="169")["structuredContent"]
    parts = {p["part_number"]: p for p in unit["parts"]}
    assert set(parts) == {"A9360900651", "A0000905251"}
    assert parts["A9360900651"]["alternates"] == []
    assert {a["brand"] for a in parts["A0000905251"]["alternates"]} == {"Donaldson", "Fleetguard"}
    assert unit["maintenance_info"] == [{"label": "Engine oil", "value": "15W-40", "quantity": 25.0,
                                         "quantity_unit": "L"}]
    # the old part is still in the catalog
    assert not _tool(client, token, "get_part", part_id=fleet["old"]).get("isError")
    # can't apply twice
    assert _tool(client, token, "apply_changes", change_id=preview["change_id"]).get("isError")
    log = _tool(client, token, "recent_changes")["structuredContent"]["changes"]
    assert log[0]["by"] == "editor"


def test_apply_refuses_if_data_changed_after_preview(client, app, fleet):
    _, tok = _connect(client, "editor")
    preview = _tool(client, tok["access_token"], "preview_changes", operations=[
        {"op": "add_alternate", "part_id": fleet["shared"], "part_number": "WF10825", "brand": "WIX"}],
    )["structuredContent"]
    with app.app_context():
        db = get_db()
        db.execute("UPDATE catalog_items SET notes = 'edited on the website' WHERE id = ?", (fleet["shared"],))
        db.commit()
    res = _tool(client, tok["access_token"], "apply_changes", change_id=preview["change_id"])
    assert res.get("isError") and "after the preview" in res["content"][0]["text"]
    with app.app_context():
        n = get_db().execute("SELECT COUNT(*) AS n FROM catalog_item_alternates WHERE value = 'WF10825'").fetchone()
    assert n["n"] == 0


def test_preview_catches_mistakes(client, fleet):
    _, tok = _connect(client, "editor")
    token = tok["access_token"]

    def err(ops):
        res = _tool(client, token, "preview_changes", operations=ops)
        assert res.get("isError")
        return res["content"][0]["text"]

    assert "already in the catalog" in err([{"op": "create_part", "category": "Fuel Filter",
                                              "part_number": "a936 0900 651"}])
    assert "already on unit" in err([{"op": "link_part", "unit": "169", "part_id": fleet["shared"]}])
    assert "isn't on unit" in err([{"op": "unlink_part", "unit": "170", "part_id": fleet["old"]}])
    assert "no category" in err([{"op": "create_part", "category": "Cabin Filter", "part_number": "X1"}])
    assert "part_ref" in err([{"op": "link_part", "unit": "169", "part_ref": "nope"}])


def test_someone_elses_preview_cannot_be_applied(client, fleet):
    _, tok = _connect(client, "editor")
    preview = _tool(client, tok["access_token"], "preview_changes", operations=[
        {"op": "unlink_part", "unit": "169", "part_id": fleet["old"]}])["structuredContent"]
    client.get("/auth/logout")
    _, admin_tok = _connect(client, "admin")
    assert _tool(client, admin_tok["access_token"], "apply_changes", change_id=preview["change_id"]).get("isError")


def test_set_unit_field_engine_serial(client, app, fleet):
    _, tok = _connect(client, "editor")
    token = tok["access_token"]
    preview = _tool(client, token, "preview_changes", operations=[
        {"op": "set_unit_field", "unit": "169", "field": "engine_serial_number", "value": "936917s0045698"},
    ])["structuredContent"]
    assert preview["summary"] == [
        "Unit 169: set Engine serial number to '936917S0045698' (was empty; adds the field to this unit)"]
    assert _tool(client, token, "get_unit", unit="169")["structuredContent"]["unit"]["engine_serial_number"] is None

    assert _tool(client, token, "apply_changes", change_id=preview["change_id"])["structuredContent"]["applied"]
    unit = _tool(client, token, "get_unit", unit="169")["structuredContent"]["unit"]
    assert unit["engine_serial_number"] == "936917S0045698"
    with app.app_context():
        on = get_db().execute("SELECT 1 FROM equipment_enabled_fields WHERE equipment_id = 1 AND "
                              "field_name = 'engine_serial_number'").fetchone()
    assert on is not None
    found = _tool(client, token, "find_units", query="0045698")["structuredContent"]["units"]
    assert [u["unit_number"] for u in found] == ["169"]


def test_set_unit_field_checks_like_the_website(client, app, fleet):
    _, tok = _connect(client, "editor")
    token = tok["access_token"]

    def err(op):
        res = _tool(client, token, "preview_changes", operations=[{"op": "set_unit_field", "unit": "169", **op}])
        assert res.get("isError")
        return res["content"][0]["text"]

    assert "isn't a unit field" in err({"field": "make", "value": "Mack"})
    assert "Fuel type" in err({"field": "fuel_type", "value": "coal"})
    assert "4-digit year" in err({"field": "year", "value": "next year"})
    assert "already empty" in err({"field": "engine_serial_number", "value": ""})
    with app.app_context():
        db = get_db()
        db.execute("UPDATE equipment SET serial_number = '3ALHCYD23VDXJ3112' WHERE unit_number = '170'")
        db.commit()
    assert "Unit 170 already has" in err({"field": "serial_number", "value": "3alhcyd23vdxj3112"})


def test_set_unit_field_refuses_if_unit_edited_after_preview(client, app, fleet):
    _, tok = _connect(client, "editor")
    preview = _tool(client, tok["access_token"], "preview_changes", operations=[
        {"op": "set_unit_field", "unit": "169", "field": "engine_serial_number", "value": "ABC123"},
    ])["structuredContent"]
    with app.app_context():
        db = get_db()
        db.execute("UPDATE equipment SET engine_serial_number = 'TYPED' WHERE unit_number = '169'")
        db.commit()
    res = _tool(client, tok["access_token"], "apply_changes", change_id=preview["change_id"])
    assert res.get("isError") and "after the preview" in res["content"][0]["text"]


def test_connector_search_ignores_dashes_and_spaces(client, app, fleet):
    """Same matching as the website's search boxes (app/search.py)."""
    with app.app_context():
        db = get_db()
        db.execute("UPDATE equipment SET engine_serial_number = '936-917 S0045698' WHERE unit_number = '170'")
        db.execute("INSERT INTO catalog_item_alternates (catalog_item_id, value, notes) VALUES (?, 'BD103-SS', "
                   "'Baldwin')", (fleet["old"],))
        db.commit()
    _, tok = _connect(client, "viewer")
    token = tok["access_token"]
    for q in ("936917S0045698", "936-917-s0045698"):
        units = _tool(client, token, "find_units", query=q)["structuredContent"]["units"]
        assert [u["unit_number"] for u in units] == ["170"], q
    for q in ("BD103SS", "bd103 ss", "BD103-SS", "A9360900651", "a 936 090 06 51"):
        parts = _tool(client, token, "find_parts", query=q)["structuredContent"]["parts"]
        assert parts, q
    parts = _tool(client, token, "find_parts", query="bd103ss")["structuredContent"]["parts"]
    assert [p["part_id"] for p in parts] == [fleet["old"]]


def test_preview_warns_about_near_duplicate_part_numbers(client, app, fleet):
    """A part number that matches one already in the catalog (ignoring dashes
    and spaces) gets the website's heads-up in the preview; it's a warning,
    not a refusal."""
    _, tok = _connect(client, "editor")
    token = tok["access_token"]

    def warnings(op):
        preview = _tool(client, token, "preview_changes", operations=[op])
        assert not preview.get("isError"), preview
        return preview["structuredContent"]["warnings"]

    # New part in another category whose number is a fuel filter's main number.
    w = warnings({"op": "create_part", "category": "Oil Filter", "part_number": "A936-090-0651"})
    assert any("A9360900651" in x and "main part number" in x and "ignoring dashes" in x for x in w), w
    # New part whose number is someone's alternate.
    w = warnings({"op": "create_part", "category": "Oil Filter", "part_number": "FK-13850"})
    assert any("FK13850" in x and "alternate" in x for x in w), w
    # Adding an alternate that is another part's main number.
    w = warnings({"op": "add_alternate", "part_id": fleet["shared"], "part_number": "A0000-904851"})
    assert any("A0000904851" in x for x in w), w
    # Renumbering a part onto another part's number.
    w = warnings({"op": "update_part", "part_id": fleet["old"], "part_number": "FK 13850"})
    assert any("FK13850" in x for x in w), w
    # Nothing similar: no near-duplicate warning.
    w = warnings({"op": "create_part", "category": "Oil Filter", "part_number": "LF3000"})
    assert not any("ignoring dashes" in x for x in w), w
