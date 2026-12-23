import json
import os
from datetime import date, datetime, timedelta
from flask import Flask, render_template, send_from_directory, url_for

from . import db


def _environment(app):
    """"test" or "production". The FLEET_ENV variable wins; otherwise a
    one-word instance/environment file, so a machine's role sticks no matter
    how the server gets started. instance/ is git-ignored, which is what lets
    the same code be "test" on one machine and "production" on another."""
    value = os.environ.get("FLEET_ENV", "")
    if not value:
        try:
            with open(os.path.join(app.instance_path, "environment"), encoding="utf-8") as f:
                value = f.read()
        except OSError:
            pass
    return "test" if value.strip().lower() == "test" else "production"


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("FLEET_SECRET_KEY", "dev-secret-change-me"),
        DATABASE=os.path.join(app.instance_path, "fleet.sqlite"),
        # Server-side snapshots from the Backup page (admin only).
        BACKUP_DIR=os.path.join(app.instance_path, "backups"),
        # "Keep me signed in" (phones, the shop TV): 90 days, counted from
        # the last visit, so anyone using it weekly never has to sign in.
        PERMANENT_SESSION_LIFETIME=timedelta(days=90),
        # Steve's phone data-entry forms for the fleet and maintenance audits
        # (Claude artifacts that save into Notion). Each opens straight to
        # one unit when "#u-<unit number>" is added (only a plain #name
        # survives a claude.ai link). Shown to admins only,
        # as buttons on a unit's page; set to "" to hide a button.
        FLEET_AUDIT_URL=os.environ.get(
            "FLEET_AUDIT_URL", "https://claude.ai/artifact/2doQKXUqmT13vSrCKU3Kcf"),
        MAINTENANCE_AUDIT_URL=os.environ.get(
            "MAINTENANCE_AUDIT_URL", "https://claude.ai/artifact/SYexnYiPQXuD51XvRkaFuU"),
    )

    if test_config:
        app.config.update(test_config)

    os.makedirs(app.instance_path, exist_ok=True)

    db.init_app(app)

    # Idempotent (see db.init_db), so the auth tables always exist before
    # the first request instead of depending on `flask init-db` being run
    # by hand after an update.
    with app.app_context():
        db.init_db()

    app_env = _environment(app)
    app.config["FLEET_ENV"] = app_env

    @app.context_processor
    def inject_environment():
        return {"app_env": app_env, "app_name": "TestFleet" if app_env == "test" else "EsoFleet"}

    @app.errorhandler(403)
    def forbidden(e):
        return render_template("errors/403.html"), 403

    @app.template_filter("days_ago")
    def days_ago(value):
        """"N days ago" (or "today"/"1 day ago") for a "YYYY-MM-DD"-ish date
        string, for showing how stale a supplier stock snapshot is."""
        if not value:
            return None
        try:
            checked = datetime.strptime(value[:10], "%Y-%m-%d").date()
        except ValueError:
            return None
        delta = (date.today() - checked).days
        if delta < 0:
            return None
        if delta == 0:
            return "today"
        if delta == 1:
            return "1 day ago"
        return f"{delta} days ago"

    # Home-screen app (PWA). Both public: the browser fetches them before
    # anyone signs in. The service worker lives at the root so it covers
    # every page, not just /static/.
    @app.route("/manifest.webmanifest")
    def app_manifest():
        test = app_env == "test"
        prefix = "/static/icons/test-" if test else "/static/icons/"
        manifest = {
            "name": "TestFleet Whiteboard" if test else "Whiteboard",
            "short_name": "Test Board" if test else "Whiteboard",
            "start_url": url_for("whiteboard.board"),
            "scope": "/",
            "display": "standalone",
            "background_color": "#EEF0F2",
            "theme_color": "#1B2430",
            "icons": [
                {"src": prefix + "icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                {"src": prefix + "icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
                {"src": prefix + "icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
            ],
        }
        resp = app.response_class(json.dumps(manifest), mimetype="application/manifest+json")
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.route("/sw.js")
    def service_worker():
        resp = send_from_directory(app.static_folder, "sw.js", mimetype="text/javascript", max_age=0)
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    from .routers import auth, backup, catalog, comments, departments, picklist, reports, dashboard, equipment, maintenance, meters, suppliers, users, whiteboard, whiteboard_snow, whiteboard_statuses

    app.register_blueprint(auth.bp)
    app.register_blueprint(dashboard.bp)
    app.register_blueprint(equipment.bp)
    app.register_blueprint(maintenance.bp)
    app.register_blueprint(meters.bp)
    app.register_blueprint(catalog.bp)
    app.register_blueprint(suppliers.bp)
    app.register_blueprint(users.bp)
    app.register_blueprint(backup.bp)
    app.register_blueprint(comments.bp)
    app.register_blueprint(picklist.bp)
    app.register_blueprint(reports.bp)
    app.register_blueprint(whiteboard.bp)
    app.register_blueprint(whiteboard_statuses.bp)
    app.register_blueprint(whiteboard_snow.bp)
    app.register_blueprint(departments.bp)

    # Claude connector: OAuth sign-in and the /mcp endpoint.
    from . import mcp_server, oauth
    app.register_blueprint(oauth.bp)
    app.register_blueprint(mcp_server.bp)

    return app
