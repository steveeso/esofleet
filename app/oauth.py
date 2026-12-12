"""Sign-in for the Claude connector: a small OAuth 2.1 authorization server.

How it fits together (see docs/claude-connector.md for the user-facing side):

1. Claude asks /mcp for something, gets 401, and reads the two
   /.well-known/ documents below to learn where to sign in.
2. Claude registers itself at /oauth/register (dynamic client registration).
   Only redirect addresses on Claude's own sites, or on this computer for
   Claude Code, are accepted, so nobody can point a look-alike app's sign-in
   at EsoFleet to collect tokens.
3. The person is sent to /oauth/authorize: EsoFleet's normal sign-in page if
   they aren't signed in, then an "Allow Claude?" page.
4. Claude swaps the one-time code for tokens at /oauth/token (PKCE S256 is
   required). Access tokens last an hour; refresh tokens 90 days, replaced
   on every use.

Every token belongs to one EsoFleet user. The connector acts as that user,
and their permissions are worked out fresh on every request, so changing a
role or deleting the account takes effect immediately. Revoking a
connection (Account > Claude connections) ends it at once.
"""
import base64
import hashlib
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

from flask import (Blueprint, abort, current_app, flash, g, jsonify, redirect,
                   render_template, request, session, url_for)

from .db import get_db

bp = Blueprint("oauth", __name__)

ACCESS_TOKEN_LIFETIME = timedelta(hours=1)
REFRESH_TOKEN_LIFETIME = timedelta(days=90)
CODE_LIFETIME = timedelta(minutes=5)

# Where a registered app may send the person back to after "Allow". Claude's
# web, desktop and phone apps use claude.ai / claude.com; Claude Code listens
# on localhost. Override with a comma-separated FLEET_OAUTH_REDIRECT_HOSTS.
DEFAULT_REDIRECT_HOSTS = ("claude.ai", "claude.com")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None).replace(microsecond=0)


def _iso(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def hash_secret(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def public_base_url():
    """https://host[/prefix] that Claude reaches EsoFleet at. FLEET_PUBLIC_URL
    wins, because behind a reverse proxy the request may look like plain
    http on 127.0.0.1."""
    configured = current_app.config.get("PUBLIC_URL") or os.environ.get("FLEET_PUBLIC_URL", "")
    if configured:
        return configured.rstrip("/")
    return request.url_root.rstrip("/")


def _allowed_redirect_hosts():
    raw = os.environ.get("FLEET_OAUTH_REDIRECT_HOSTS", "")
    hosts = [h.strip().lower() for h in raw.split(",") if h.strip()]
    return hosts or list(DEFAULT_REDIRECT_HOSTS)


def redirect_uri_allowed(uri):
    try:
        parts = urlsplit(uri)
    except ValueError:
        return False
    if parts.fragment or not parts.hostname:
        return False
    host = parts.hostname.lower()
    if parts.scheme == "http":
        return host in ("localhost", "127.0.0.1", "::1")
    if parts.scheme != "https":
        return False
    return any(host == h or host.endswith("." + h) for h in _allowed_redirect_hosts())


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def _protected_resource_metadata():
    base = public_base_url()
    return {
        "resource": base + "/mcp",
        "authorization_servers": [base],
        "bearer_methods_supported": ["header"],
        "resource_name": "EsoFleet",
    }


@bp.route("/.well-known/oauth-protected-resource")
@bp.route("/.well-known/oauth-protected-resource/mcp")
def protected_resource_metadata():
    return jsonify(_protected_resource_metadata())


@bp.route("/.well-known/oauth-authorization-server")
@bp.route("/.well-known/oauth-authorization-server/mcp")
@bp.route("/.well-known/openid-configuration")
def authorization_server_metadata():
    base = public_base_url()
    return jsonify({
        "issuer": base,
        "authorization_endpoint": base + url_for("oauth.authorize"),
        "token_endpoint": base + url_for("oauth.token"),
        "registration_endpoint": base + url_for("oauth.register"),
        "revocation_endpoint": base + url_for("oauth.revoke_token"),
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": ["esofleet"],
    })


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

def _oauth_error(error, description, status=400):
    return jsonify({"error": error, "error_description": description}), status


@bp.route("/oauth/register", methods=("POST",))
def register():
    data = request.get_json(silent=True) or {}
    uris = data.get("redirect_uris")
    if not isinstance(uris, list) or not uris or not all(isinstance(u, str) for u in uris):
        return _oauth_error("invalid_redirect_uri", "redirect_uris must be a list of addresses.")
    bad = [u for u in uris if not redirect_uri_allowed(u)]
    if bad:
        return _oauth_error("invalid_redirect_uri",
                            "Only Claude's own sign-in return addresses are accepted here.")
    name = str(data.get("client_name") or "Claude")[:100]
    client_id = "esofleet-" + secrets.token_urlsafe(24)
    db = get_db()
    _prune_unused_clients(db)
    db.execute(
        "INSERT INTO oauth_clients (client_id, client_name, redirect_uris) VALUES (?, ?, ?)",
        (client_id, name, json.dumps(uris)),
    )
    db.commit()
    return jsonify({
        "client_id": client_id,
        "client_name": name,
        "redirect_uris": uris,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }), 201


def _prune_unused_clients(db):
    """Registrations nobody ever approved, older than a day. Anyone can
    register, so this keeps the table from growing without bound."""
    db.execute(
        """DELETE FROM oauth_clients
           WHERE created_at < datetime('now', '-1 day')
             AND client_id NOT IN (SELECT client_id FROM oauth_grants)"""
    )


def _client(db, client_id):
    if not client_id:
        return None
    return db.execute("SELECT * FROM oauth_clients WHERE client_id = ?", (client_id,)).fetchone()


# ---------------------------------------------------------------------------
# Authorize ("Allow Claude?")
# ---------------------------------------------------------------------------

@bp.route("/oauth/authorize", methods=("GET", "POST"))
def authorize():
    db = get_db()
    args = request.values
    client = _client(db, args.get("client_id"))
    redirect_uri = args.get("redirect_uri", "")
    # Without a known client and an exact redirect match, never redirect:
    # show an error page instead, so this can't be used to bounce people
    # to an arbitrary site.
    if client is None or redirect_uri not in json.loads(client["redirect_uris"]):
        return render_template("oauth/error.html",
                               message="This sign-in link isn't valid. Start again from Claude."), 400

    state = args.get("state")

    def back_with(**params):
        if state is not None:
            params["state"] = state
        sep = "&" if "?" in redirect_uri else "?"
        return redirect(redirect_uri + sep + urlencode(params))

    if args.get("response_type") != "code":
        return back_with(error="unsupported_response_type")
    challenge = args.get("code_challenge", "")
    if args.get("code_challenge_method") != "S256" or not (43 <= len(challenge) <= 128):
        return back_with(error="invalid_request", error_description="PKCE with S256 is required.")

    if g.user is None:
        return redirect(url_for("auth.login", next=request.full_path))

    if request.method == "GET":
        nonce = secrets.token_urlsafe(16)
        session["oauth_nonce"] = nonce
        return render_template("oauth/consent.html", client=client, nonce=nonce,
                               params=request.args.to_dict(), can_edit=_can_edit_anything())

    # POST: the person pressed Allow or Cancel on the page above.
    if not secrets.compare_digest(request.form.get("nonce", ""), session.pop("oauth_nonce", "") or "x"):
        abort(400)
    if request.form.get("decision") != "allow":
        return back_with(error="access_denied")

    code = secrets.token_urlsafe(32)
    db.execute(
        """INSERT INTO oauth_codes (code_hash, client_id, user_id, redirect_uri, code_challenge, expires_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (hash_secret(code), client["client_id"], g.user["id"], redirect_uri, challenge,
         _iso(_now() + CODE_LIFETIME)),
    )
    db.commit()
    return back_with(code=code)


def _can_edit_anything():
    return bool({"catalog.edit", "equipment.edit"} & set(getattr(g, "perms", ())))


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------

def _pkce_matches(verifier, challenge):
    digest = hashlib.sha256(verifier.encode("ascii", "replace")).digest()
    expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return secrets.compare_digest(expected, challenge)


def _issue(db, grant_id):
    access = secrets.token_urlsafe(32)
    refresh = secrets.token_urlsafe(32)
    db.execute(
        """UPDATE oauth_grants SET access_token_hash = ?, access_expires_at = ?,
                  refresh_token_hash = ?, refresh_expires_at = ?
           WHERE id = ?""",
        (hash_secret(access), _iso(_now() + ACCESS_TOKEN_LIFETIME),
         hash_secret(refresh), _iso(_now() + REFRESH_TOKEN_LIFETIME), grant_id),
    )
    db.commit()
    resp = jsonify({
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": int(ACCESS_TOKEN_LIFETIME.total_seconds()),
        "refresh_token": refresh,
        "scope": "esofleet",
    })
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route("/oauth/token", methods=("POST",))
def token():
    db = get_db()
    form = request.form
    grant_type = form.get("grant_type")
    client = _client(db, form.get("client_id"))
    if client is None:
        return _oauth_error("invalid_client", "Unknown client.", 401)

    if grant_type == "authorization_code":
        row = db.execute("SELECT * FROM oauth_codes WHERE code_hash = ?",
                         (hash_secret(form.get("code", "")),)).fetchone()
        if row is not None:
            # One use only, whatever happens next.
            db.execute("DELETE FROM oauth_codes WHERE code_hash = ?", (row["code_hash"],))
            db.commit()
        if (row is None or row["client_id"] != client["client_id"]
                or row["expires_at"] < _iso(_now())
                or form.get("redirect_uri", row["redirect_uri"]) != row["redirect_uri"]
                or not _pkce_matches(form.get("code_verifier", ""), row["code_challenge"])):
            return _oauth_error("invalid_grant", "The sign-in code isn't valid. Start again from Claude.")
        cur = db.execute("INSERT INTO oauth_grants (client_id, user_id) VALUES (?, ?)",
                         (client["client_id"], row["user_id"]))
        return _issue(db, cur.lastrowid)

    if grant_type == "refresh_token":
        row = db.execute("SELECT * FROM oauth_grants WHERE refresh_token_hash = ?",
                         (hash_secret(form.get("refresh_token", "")),)).fetchone()
        if (row is None or row["client_id"] != client["client_id"]
                or row["refresh_expires_at"] < _iso(_now())):
            return _oauth_error("invalid_grant", "This connection has ended. Connect EsoFleet again.")
        return _issue(db, row["id"])

    return _oauth_error("unsupported_grant_type", "Only authorization_code and refresh_token are supported.")


@bp.route("/oauth/revoke", methods=("POST",))
def revoke_token():
    value = request.form.get("token", "")
    if value:
        db = get_db()
        h = hash_secret(value)
        db.execute("DELETE FROM oauth_grants WHERE access_token_hash = ? OR refresh_token_hash = ?", (h, h))
        db.commit()
    return "", 200


def user_for_bearer(header):
    """The users row a "Bearer <token>" header belongs to, or None."""
    if not header or not header.lower().startswith("bearer "):
        return None
    db = get_db()
    row = db.execute(
        """SELECT oauth_grants.id AS grant_id, oauth_grants.access_expires_at,
                  users.id, users.username, users.role
           FROM oauth_grants JOIN users ON users.id = oauth_grants.user_id
           WHERE oauth_grants.access_token_hash = ?""",
        (hash_secret(header[7:].strip()),),
    ).fetchone()
    if row is None or row["access_expires_at"] < _iso(_now()):
        return None
    db.execute("UPDATE oauth_grants SET last_used_at = ? WHERE id = ?", (_iso(_now()), row["grant_id"]))
    db.commit()
    return row


# ---------------------------------------------------------------------------
# Account > Claude connections
# ---------------------------------------------------------------------------

@bp.route("/auth/connections")
def connections():
    if g.user is None:
        return redirect(url_for("auth.login", next=request.path))
    db = get_db()
    is_admin = g.user["role"] == "admin"
    rows = db.execute(
        f"""SELECT oauth_grants.id, oauth_grants.created_at, oauth_grants.last_used_at,
                   oauth_clients.client_name, users.username
            FROM oauth_grants
            JOIN oauth_clients ON oauth_clients.client_id = oauth_grants.client_id
            JOIN users ON users.id = oauth_grants.user_id
            {'' if is_admin else 'WHERE oauth_grants.user_id = ?'}
            ORDER BY oauth_grants.created_at DESC""",
        () if is_admin else (g.user["id"],),
    ).fetchall()
    changes = db.execute(
        f"""SELECT * FROM mcp_change_log {'' if is_admin else 'WHERE username = ?'}
            ORDER BY applied_at DESC LIMIT 50""",
        () if is_admin else (g.user["username"],),
    ).fetchall()
    return render_template("oauth/connections.html", grants=rows, is_admin=is_admin,
                           changes=[dict(c, lines=json.loads(c["summary"])) for c in changes],
                           mcp_url=public_base_url() + "/mcp")


@bp.route("/auth/connections/<int:grant_id>/revoke", methods=("POST",))
def revoke_connection(grant_id):
    if g.user is None:
        return redirect(url_for("auth.login"))
    db = get_db()
    row = db.execute("SELECT user_id FROM oauth_grants WHERE id = ?", (grant_id,)).fetchone()
    if row is None:
        abort(404)
    if row["user_id"] != g.user["id"] and g.user["role"] != "admin":
        abort(403)
    db.execute("DELETE FROM oauth_grants WHERE id = ?", (grant_id,))
    db.commit()
    flash("Connection ended. Claude will have to be allowed again to use EsoFleet.", "success")
    return redirect(url_for("oauth.connections"))
