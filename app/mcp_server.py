"""The Claude connector endpoint: Model Context Protocol over "Streamable
HTTP", at /mcp. See docs/claude-connector.md.

Kept deliberately small: no extra packages, no long-lived connections.
Every request is a JSON-RPC POST answered with plain JSON (the protocol
allows a server to never open an event stream), so it runs as an ordinary
Flask route under the existing gunicorn service.

Every request needs a Bearer token from the sign-in in oauth.py. The token
decides which EsoFleet user Claude is acting as; their permissions are
looked up fresh each time. Browser session cookies are ignored here.
"""
import json

from flask import Blueprint, current_app, g, jsonify, request

from . import mcp_tools, permissions
from .db import get_db
from .oauth import public_base_url, user_for_bearer

bp = Blueprint("mcp", __name__)

SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SERVER_VERSION = "1.0"

INSTRUCTIONS = """EsoFleet is a fleet equipment and maintenance tracker. Units (trucks, \
mowers, etc.) are identified by unit number. Parts (filters, etc.) live in a SHARED catalog: \
one part can be on many units, and each part can have alternate/cross part numbers, usually \
with the brand as the note (Fram, Donaldson, Fleetguard, Baldwin, NAPA, or the OEM like Detroit).

Changing anything is two steps. First call preview_changes and show the person the summary \
and every warning in plain words, especially when a part is shared with other units. Then \
call apply_changes with the change_id only after the person has said yes to that preview. \
Never apply a change the person hasn't seen. If they want something different, preview again."""

_STR = {"type": "string"}
_NUM = {"type": "number"}

TOOLS = [
    {
        "name": "find_units",
        "title": "Find units",
        "description": "Search units by unit number, name, make, model, VIN/serial, plate or tag.",
        "inputSchema": {"type": "object", "properties": {"query": _STR, "limit": {"type": "integer"}},
                        "required": ["query"]},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
        "fn": lambda a: mcp_tools.find_units(a.get("query"), a.get("limit", 20)),
    },
    {
        "name": "get_unit",
        "title": "Get a unit",
        "description": "Everything about one unit: details, its parts (with part_id, alternates and which "
                       "other units share each part) and its own maintenance info lines.",
        "inputSchema": {"type": "object", "properties": {"unit": {**_STR, "description": "Unit number, e.g. 169"}},
                        "required": ["unit"]},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
        "fn": lambda a: mcp_tools.get_unit(a.get("unit")),
    },
    {
        "name": "find_parts",
        "title": "Find parts",
        "description": "Search the parts catalog by part number, alternate number or label. Spaces, dashes "
                       "and case are ignored. Shows which units use each part.",
        "inputSchema": {"type": "object", "properties": {"query": _STR, "limit": {"type": "integer"}},
                        "required": ["query"]},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
        "fn": lambda a: mcp_tools.find_parts(a.get("query"), a.get("limit", 30)),
    },
    {
        "name": "get_part",
        "title": "Get a part",
        "description": "One catalog part by part_id, with its alternates and every unit that uses it.",
        "inputSchema": {"type": "object", "properties": {"part_id": {"type": "integer"}},
                        "required": ["part_id"]},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
        "fn": lambda a: mcp_tools.get_part(a.get("part_id")),
    },
    {
        "name": "list_categories",
        "title": "List part categories",
        "description": "The parts catalog's categories (e.g. Oil Filter, Fuel Filter) and how many parts each has.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
        "fn": lambda a: mcp_tools.list_categories(),
    },
    {
        "name": "recent_changes",
        "title": "Recent connector changes",
        "description": "The latest changes saved through this connector: when, by whom, what, and the "
                       "backup snapshot taken before each.",
        "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer"}}},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
        "fn": lambda a: mcp_tools.recent_changes(a.get("limit", 10)),
    },
    {
        "name": "preview_changes",
        "title": "Preview changes",
        "description": (
            "Check a list of changes and describe them, WITHOUT saving. Returns a change_id, a summary and "
            "warnings to show the person. Operations (each an object with 'op'):\n"
            + "\n".join(f"- {k}: {v}" for k, v in mcp_tools.OPS.items())
            + "\nExisting parts are given by part_id (from get_unit/find_parts). A part made by create_part "
              "in the same list can be used later in the list as part_ref (its 'ref'). To swap a unit's "
              "part for another, unlink_part the old one and link_part the new one; editing a shared "
              "part changes it on every unit that uses it."),
        "inputSchema": {
            "type": "object",
            "properties": {"operations": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "op": {"type": "string", "enum": list(mcp_tools.OPS)},
                    "unit": _STR, "part_id": {"type": "integer"}, "part_ref": _STR, "ref": _STR,
                    "category": _STR, "create_category": {"type": "boolean"},
                    "part_number": _STR, "brand": _STR, "label": _STR, "notes": _STR, "value": _STR,
                    "quantity": _NUM, "quantity_unit": _STR, "field": _STR,
                    "alternates": {"type": "array", "items": {
                        "type": "object", "properties": {"part_number": _STR, "brand": _STR},
                        "required": ["part_number"]}},
                },
                "required": ["op"],
            }}},
            "required": ["operations"],
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
        "fn": lambda a: mcp_tools.preview_changes(a.get("operations")),
    },
    {
        "name": "apply_changes",
        "title": "Apply previewed changes",
        "description": "Save a change that preview_changes described, by its change_id. Only call this after "
                       "the person has seen that preview and said yes. Takes a backup snapshot first.",
        "inputSchema": {"type": "object", "properties": {"change_id": _STR}, "required": ["change_id"]},
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False,
                        "openWorldHint": False},
        "fn": lambda a: mcp_tools.apply_changes(a.get("change_id")),
    },
]
TOOLS_BY_NAME = {t["name"]: t for t in TOOLS}


def _unauthorized():
    resp = jsonify({"error": "invalid_token",
                    "error_description": "Sign in to EsoFleet from Claude's connector settings."})
    resp.status_code = 401
    resp.headers["WWW-Authenticate"] = (
        f'Bearer realm="EsoFleet", resource_metadata="{public_base_url()}/.well-known/oauth-protected-resource"')
    return resp


def _result(msg_id, result):
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _call_tool(params):
    name = params.get("name")
    tool = TOOLS_BY_NAME.get(name)
    if tool is None:
        return None, f"Unknown tool: {name}"
    args = params.get("arguments") or {}
    try:
        data = tool["fn"](args)
    except mcp_tools.ToolError as e:
        return {"content": [{"type": "text", "text": str(e)}], "isError": True}, None
    except Exception:  # never leak a traceback to the outside
        current_app.logger.exception("Claude connector tool %s failed", name)
        get_db().rollback()
        return {"content": [{"type": "text", "text": "EsoFleet hit an error doing that. Nothing was saved. "
                                                     "The details are in EsoFleet's server log."}],
                "isError": True}, None
    return {"content": [{"type": "text", "text": json.dumps(data, indent=1, default=str)}],
            "structuredContent": data}, None


def _handle(msg):
    """One JSON-RPC message -> a response dict, or None for a notification."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        return _error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid request")
    msg_id = msg.get("id")
    method = msg["method"]
    params = msg.get("params") or {}
    if msg_id is None:  # notification (e.g. notifications/initialized): nothing to send back
        return None

    if method == "initialize":
        asked = params.get("protocolVersion")
        return _result(msg_id, {
            "protocolVersion": asked if asked in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "esofleet", "title": "EsoFleet", "version": SERVER_VERSION},
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {"tools": [{k: v for k, v in t.items() if k != "fn"} for t in TOOLS]})
    if method == "tools/call":
        result, err = _call_tool(params)
        return _error(msg_id, -32602, err) if err else _result(msg_id, result)
    if method in ("resources/list", "prompts/list"):
        return _result(msg_id, {method.split("/")[0]: []})
    return _error(msg_id, -32601, f"Method not found: {method}")


@bp.route("/mcp", methods=("POST", "GET", "DELETE"))
def mcp():
    user = user_for_bearer(request.headers.get("Authorization", ""))
    if user is None:
        return _unauthorized()
    if request.method != "POST":
        # No server-to-client event stream and no sessions to end.
        return "", 405, {"Allow": "POST"}

    # Act as the token's user, not whoever's browser cookie came along.
    g.user = user
    g.perms = permissions.effective_permissions(get_db(), user["id"], user["role"])

    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify(_error(None, -32700, "Parse error")), 400
    if isinstance(payload, list):
        replies = [r for r in (_handle(m) for m in payload) if r is not None]
        return (jsonify(replies), 200) if replies else ("", 202)
    reply = _handle(payload)
    return (jsonify(reply), 200) if reply is not None else ("", 202)
