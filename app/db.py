import sqlite3
from datetime import datetime, date

import click
from flask import current_app, g

from . import permissions, search


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(
            current_app.config["DATABASE"],
            detect_types=sqlite3.PARSE_DECLTYPES,
        )
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        search.register(g.db)
    return g.db


def close_db(e=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    """Create any tables/indexes that don't exist yet. Safe to run against
    an existing database — schema.sql is additive (CREATE ... IF NOT
    EXISTS), so this never drops a table or touches existing rows."""
    db = get_db()
    with current_app.open_resource("schema.sql") as f:
        db.executescript(f.read().decode("utf8"))
    _migrate(db)


def _migrate(db):
    """One-off migration steps schema.sql's CREATE ... IF NOT EXISTS can't
    express on its own (e.g. replacing a table, or backfilling a new
    tracking table from existing data). Each step must be safe to run
    repeatedly and must never discard data that might be real."""
    db.execute(
        """CREATE TABLE IF NOT EXISTS schema_migrations (
            name TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL DEFAULT (datetime('now'))
        )"""
    )

    # The old per-equipment maintenance-info tables were replaced by the
    # shared catalog_* tables. Drop them only if empty, so this can never
    # discard data — if they're not empty (an old install), they're just
    # left in place, unused, rather than risk deleting something real.
    for legacy_table in (
        "maintenance_info_alternates", "maintenance_info_items", "maintenance_info_categories",
    ):
        exists = db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?", (legacy_table,)
        ).fetchone()
        if exists:
            count = db.execute(f"SELECT COUNT(*) AS n FROM {legacy_table}").fetchone()["n"]
            if count == 0:
                db.execute(f"DROP TABLE {legacy_table}")

    _backfill_enabled_fields(db)
    _remap_equipment_statuses(db)
    _seed_roles(db)
    _seed_supplier_categories(db)
    _grant_new_permission(db, "0005_grant_suppliers_edit", "suppliers.edit")
    _ensure_column(db, "equipment_catalog_items", "quantity", "REAL")
    _ensure_column(db, "equipment_info_items", "quantity", "REAL")
    _ensure_column(db, "equipment_catalog_items", "quantity_unit", "TEXT")
    _ensure_column(db, "equipment_info_items", "quantity_unit", "TEXT")
    _ensure_column(db, "equipment", "plate_number", "TEXT")
    _ensure_column(db, "catalog_items", "location", "TEXT")
    _ensure_column(db, "catalog_items", "location_code", "TEXT")
    _ensure_column(db, "catalog_items", "quantity_on_hand", "INTEGER")
    _ensure_column(db, "catalog_item_specs", "flagged", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(db, "catalog_items", "supplier_stock", "INTEGER")
    _ensure_column(db, "catalog_items", "supplier_stock_checked_at", "TEXT")
    _ensure_column(db, "catalog_items", "napa_stock", "INTEGER")
    _ensure_column(db, "catalog_items", "napa_stock_checked_at", "TEXT")
    _ensure_column(db, "equipment", "engine_size", "TEXT")
    _ensure_column(db, "equipment", "engine_configuration", "TEXT")
    # Engine serial number (Dec 2026). Nullable: no unit has one until it's typed in.
    _ensure_column(db, "equipment", "engine_serial_number", "TEXT")
    _ensure_column(db, "equipment", "factory_gvw", "TEXT")
    # Licensed GVW and per-axle GAWR / tire size from door decals and
    # registration papers (fleet audit, Dec 2026).
    for col in ["licensed_gvw"] + [f"{p}_axle_{n}" for n in range(1, 5) for p in ("gawr", "tire_size")]:
        _ensure_column(db, "equipment", col, "TEXT")
    _ensure_column(db, "reports", "comment_id", "INTEGER")
    # Unit-record fields the Whiteboard needs (docs/whiteboard-spec.md).
    # All nullable, so existing rows are untouched: no common name, no
    # priority (shown as Standard), status-change date unknown.
    _ensure_column(db, "equipment", "common_name", "TEXT")
    _ensure_column(db, "equipment", "priority", "TEXT")
    _ensure_column(db, "equipment", "status_changed_at", "TEXT")
    _ensure_column(db, "equipment", "status_changed_by", "TEXT")
    _aliases_to_tags(db)
    _seed_common_names(db)
    _seed_whiteboard_statuses(db)
    _grant_new_permission(db, "0008_grant_whiteboard_edit", "whiteboard.edit")
    _seed_mechanic_role(db)
    # Whiteboard job detail page (stage 3). Nullable: existing jobs simply
    # have nothing struck, no reporter, vendor or "what was done".
    _ensure_column(db, "wb_jobs", "struck", "TEXT")
    _ensure_column(db, "wb_jobs", "reported_by", "TEXT")
    _ensure_column(db, "wb_jobs", "reported_contact", "TEXT")
    _ensure_column(db, "wb_jobs", "vendor", "TEXT")
    _ensure_column(db, "wb_jobs", "resolution", "TEXT")
    # Parts ETA: a status can ask for one (Waiting on Parts does). Nullable:
    # no existing job has an ETA until someone sets it.
    _ensure_column(db, "wb_statuses", "asks_parts_eta", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(db, "wb_jobs", "parts_eta_text", "TEXT")
    _ensure_column(db, "wb_jobs", "parts_eta_iso", "TEXT")
    _flag_parts_eta_status(db)
    # Whiteboard initials each person picks ("Eso", "Seb", "AB"). Nullable:
    # nobody has chosen yet, so everyone keeps the ones made from their name.
    _ensure_column(db, "users", "initials", "TEXT")
    _rewatch_user_initials(db)
    # Sketches on job notes and shop notes. Nullable: no note has one yet.
    _ensure_column(db, "wb_job_notes", "sketch", "TEXT")
    _ensure_column(db, "wb_shop_notes", "sketch", "TEXT")
    # Snow equipment "Winter ops ready" flag. 0 for every unit already on
    # the list: nobody has said any of them is ready yet.
    _ensure_column(db, "wb_snow_units", "ready", "INTEGER NOT NULL DEFAULT 0")
    # Snow equipment "Broken" flag: not ready and can't be made ready. 0 for
    # every unit already on the list: none has been marked broken yet.
    _ensure_column(db, "wb_snow_units", "broken", "INTEGER NOT NULL DEFAULT 0")
    # Status admin screen (stage 7): editors get it, like every new permission.
    _grant_new_permission(db, "0012_grant_whiteboard_statuses", "whiteboard.statuses")
    _ensure_board_revision_triggers(db)
    _refresh_warehouse_location_text(db)
    # Equipment Table filters: each unit's department (see the departments
    # table) and a free-text category. Nullable: every unit starts with
    # neither until someone fills them in.
    _ensure_column(db, "equipment", "department_id", "INTEGER REFERENCES departments(id) ON DELETE SET NULL")
    _ensure_column(db, "equipment", "category", "TEXT")
    _seed_departments(db)

    db.commit()


def _migration_applied(db, name):
    return db.execute(
        "SELECT 1 FROM schema_migrations WHERE name = ?", (name,)
    ).fetchone() is not None


def _mark_migration_applied(db, name):
    db.execute("INSERT OR IGNORE INTO schema_migrations (name) VALUES (?)", (name,))


def _ensure_column(db, table, column, decl):
    """Add a column to an existing table if it's not already there. Safe to
    run repeatedly (checked via PRAGMA table_info first) and additive only —
    for when CREATE TABLE IF NOT EXISTS alone can't add a column to a table
    that already exists on an older database."""
    existing = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
    if column not in existing:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


# Starting department list (Eso, 2026-12-09). Names vary in practice
# ("Water/Sewer" vs "Utilities"), so Utilities carries both. Roads and Parks
# are sometimes one crew: a truck they share can sit on Public Works itself.
SEED_DEPARTMENTS = [
    ("Public Works", None),
    ("Utilities (Water/Sewer)", "Public Works"),
    ("Roads", "Public Works"),
    ("Parks", "Public Works"),
    ("Fire", None),
]
# Departments the 2026-12-09 fleet audit recorded for these units.
SEED_UNIT_DEPARTMENTS = [
    ("001", "Utilities (Water/Sewer)"),
    ("187", "Parks"),
    ("805", "Fire"),
]


def _seed_departments(db):
    """One-time only (tracked in schema_migrations): add the starting
    departments, skipping any name already there, and give the audited
    units their department only where they have none yet."""
    name = "0013_seed_departments"
    if _migration_applied(db, name):
        return
    for dept, parent in SEED_DEPARTMENTS:
        parent_row = db.execute(
            "SELECT id FROM departments WHERE name = ?", (parent,)
        ).fetchone() if parent else None
        db.execute(
            "INSERT OR IGNORE INTO departments (name, parent_id) VALUES (?, ?)",
            (dept, parent_row["id"] if parent_row else None),
        )
    for unit, dept in SEED_UNIT_DEPARTMENTS:
        db.execute(
            """UPDATE equipment SET department_id = (SELECT id FROM departments WHERE name = ?)
               WHERE unit_number = ? AND department_id IS NULL""",
            (dept, unit),
        )
    _mark_migration_applied(db, name)


def _refresh_warehouse_location_text(db):
    """Runs every startup (idempotent): for items placed with the warehouse
    picker, rewrite the human-readable `location` from its machine
    `location_code`, which is the source of truth. The text depends on
    whether locations name their room (see warehouse.compose), so shelves
    saved before that rule changed would otherwise disagree with ones saved
    after. Codes that no longer match the floor plan are left alone, and
    this isn't a user edit, so it isn't added to the location history."""
    from . import warehouse

    rows = db.execute(
        "SELECT id, location, location_code FROM catalog_items WHERE location_code IS NOT NULL AND location_code != ''"
    ).fetchall()
    for row in rows:
        parsed = warehouse.parse_code(row["location_code"])
        if parsed is None:
            continue
        room, aisle, bank, shelf = parsed
        human, _code = warehouse.compose(aisle, bank, shelf, room)
        if human != row["location"]:
            db.execute("UPDATE catalog_items SET location = ? WHERE id = ?", (human, row["id"]))


def _backfill_enabled_fields(db):
    """One-time only (tracked in schema_migrations): mark the optional
    built-in fields (year, serial_number, license_plate, fuel_type,
    assigned_to, notes) as 'enabled' for any equipment item that already
    has a value in that column, so existing data doesn't just vanish from
    the edit screen now that these fields are opt-in. Only runs once —
    otherwise a field a user later removes (which clears the column) would
    get silently re-enabled on the next init-db if it happened to be
    non-null for some other reason."""
    name = "0001_backfill_enabled_fields"
    if _migration_applied(db, name):
        return
    for field in ("year", "serial_number", "license_plate", "fuel_type", "assigned_to", "notes"):
        db.execute(
            f"""INSERT OR IGNORE INTO equipment_enabled_fields (equipment_id, field_name)
                SELECT id, ? FROM equipment WHERE {field} IS NOT NULL""",
            (field,),
        )
    _mark_migration_applied(db, name)


def _remap_equipment_statuses(db):
    """One-time only (tracked in schema_migrations): the equipment.status
    vocabulary changed from active/in_shop/retired to active/repair_required/
    urgent_repair_required/out_of_service. Remap existing rows so old values
    don't linger as statuses the UI no longer has colors or labels for."""
    name = "0002_remap_equipment_statuses"
    if _migration_applied(db, name):
        return
    db.execute("UPDATE equipment SET status = 'repair_required' WHERE status = 'in_shop'")
    db.execute("UPDATE equipment SET status = 'out_of_service' WHERE status = 'retired'")
    _mark_migration_applied(db, name)


def _seed_roles(db):
    """One-time only: create the built-in roles and their default
    permissions. Existing users keep their admin/editor role; "editor" gets
    every permission so nothing changes for them until an admin edits it."""
    name = "0003_seed_roles"
    if _migration_applied(db, name):
        return
    for role, (description, perms) in permissions.BUILTIN_ROLES.items():
        db.execute(
            "INSERT OR IGNORE INTO roles (name, description, is_builtin) VALUES (?, ?, 1)",
            (role, description),
        )
        for perm in perms:
            db.execute(
                "INSERT OR IGNORE INTO role_permissions (role, permission) VALUES (?, ?)",
                (role, perm),
            )
    _mark_migration_applied(db, name)


def _seed_mechanic_role(db):
    """One-time only: the built-in Mechanic role for databases created
    before it existed (new ones get it from 0003_seed_roles). Nobody is
    moved into it -- an admin assigns it on the Users page."""
    name = "0009_seed_mechanic_role"
    if _migration_applied(db, name):
        return
    description, perms = permissions.BUILTIN_ROLES["mechanic"]
    db.execute(
        "INSERT OR IGNORE INTO roles (name, description, is_builtin) VALUES ('mechanic', ?, 1)",
        (description,),
    )
    for perm in perms:
        db.execute(
            "INSERT OR IGNORE INTO role_permissions (role, permission) VALUES ('mechanic', ?)", (perm,)
        )
    _mark_migration_applied(db, name)


SUPPLIER_CATEGORIES = [
    "Parts", "Filters", "Tires", "Dealer", "Glass", "Hydraulics",
    "Towing", "Fuel", "Fabrication", "Other",
]


def _seed_supplier_categories(db):
    """One-time only: the starting supplier category list. Tracked so a
    category an admin later deletes or renames doesn't come back on the
    next startup."""
    name = "0004_seed_supplier_categories"
    if _migration_applied(db, name):
        return
    for order, category in enumerate(SUPPLIER_CATEGORIES):
        db.execute(
            "INSERT OR IGNORE INTO supplier_categories (name, sort_order) VALUES (?, ?)",
            (category, order),
        )
    _mark_migration_applied(db, name)


def _grant_new_permission(db, name, permission):
    """One-time only: give a newly added permission to the built-in editor
    role, matching 0003_seed_roles' promise that editors can change
    everything. Custom roles are left alone -- an admin decides for those --
    and an admin who later unticks it for editors keeps that choice."""
    if _migration_applied(db, name):
        return
    if db.execute("SELECT 1 FROM roles WHERE name = 'editor'").fetchone():
        db.execute(
            "INSERT OR IGNORE INTO role_permissions (role, permission) VALUES ('editor', ?)",
            (permission,),
        )
    _mark_migration_applied(db, name)


# Call signs / nicknames the shop already uses, from the Whiteboard spec.
# (unit number, common name, [tags])
SEED_COMMON_NAMES = [
    ("805", "Engine 5", []),
    ("806", "Ladder 6", []),
    ("808", "Engine 8", []),
    ("852", "Med 1", []),
    ("025", "Flusher Truck", ["Vac Truck"]),
    ("027", "Sweeper", []),
]


def find_unit_by_number(db, number):
    """The equipment row whose unit number matches, ignoring leading zeros
    ("025" finds unit "25" and vice versa). None if there's no match or
    more than one (e.g. both "25" and "025" exist) -- better to skip than
    to guess."""
    wanted = number.strip().lstrip("0") or "0"
    rows = db.execute(
        "SELECT * FROM equipment WHERE (CASE WHEN LTRIM(unit_number, '0') = '' THEN '0' ELSE LTRIM(unit_number, '0') END) = ?",
        (wanted,),
    ).fetchall()
    return rows[0] if len(rows) == 1 else None


def _aliases_to_tags(db):
    """Unit "aliases" became "tags" (same idea, plus groups like "fire")
    before ever reaching production. A test database migrated in between
    has an equipment_aliases table: copy its rows into equipment_tags, and
    drop it only once every row is confirmed copied."""
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'equipment_aliases'"
    ).fetchone():
        return
    db.execute(
        "INSERT OR IGNORE INTO equipment_tags (equipment_id, tag) SELECT equipment_id, alias FROM equipment_aliases"
    )
    missing = db.execute(
        """SELECT COUNT(*) FROM equipment_aliases a WHERE NOT EXISTS (
               SELECT 1 FROM equipment_tags t
               WHERE t.equipment_id = a.equipment_id AND t.tag = a.alias COLLATE NOCASE)"""
    ).fetchone()[0]
    if missing == 0:
        db.execute("DROP TABLE equipment_aliases")


def _seed_common_names(db):
    """One-time only: fill in the known Common Names. Never overwrites a
    common name someone has already typed, and a unit that isn't in the
    database is just skipped (and logged), not created."""
    name = "0006_seed_common_names"
    if _migration_applied(db, name):
        return
    # A brand-new, empty database: wait until units exist (e.g. after a CSV
    # import) rather than marking this done with nothing to name.
    if db.execute("SELECT 1 FROM equipment LIMIT 1").fetchone() is None:
        return
    for number, common_name, tags in SEED_COMMON_NAMES:
        unit = find_unit_by_number(db, number)
        if unit is None:
            current_app.logger.warning("Common Name seed: no single unit %s found, skipped", number)
            continue
        if not (unit["common_name"] or "").strip():
            db.execute("UPDATE equipment SET common_name = ? WHERE id = ?", (common_name, unit["id"]))
        for tag in tags:
            db.execute(
                "INSERT OR IGNORE INTO equipment_tags (equipment_id, tag) VALUES (?, ?)",
                (unit["id"], tag),
            )
    _mark_migration_applied(db, name)


# The Whiteboard's starting job statuses, in workflow order, with their
# colours. Admin-editable afterwards; no "In Progress" on purpose (the shop
# doesn't update the board while wrenching).
WHITEBOARD_STATUSES = [
    ("Needs Diagnosis", "#7C3AED"),
    ("Waiting on Repair", "#2563EB"),
    ("Needs Parts Ordered", "#D97706"),
    ("Waiting on Parts", "#B45309"),
    ("Parts Here", "#059669"),
]


def _seed_whiteboard_statuses(db):
    """One-time only, so a status an admin later renames or removes doesn't
    come back on the next startup."""
    name = "0007_seed_whiteboard_statuses"
    if _migration_applied(db, name):
        return
    for order, (status, color) in enumerate(WHITEBOARD_STATUSES):
        db.execute(
            "INSERT OR IGNORE INTO wb_statuses (name, color, sort_order, is_default) VALUES (?, ?, ?, ?)",
            (status, color, order, 1 if order == 0 else 0),
        )
    _mark_migration_applied(db, name)


# What the Whiteboard shows, and so what bumps wb_revision. For equipment
# only the columns the board displays count (not e.g. a location edit).
BOARD_WATCHED = {
    "wb_jobs": None, "wb_job_mechanics": None, "wb_job_notes": None, "wb_shop_notes": None,
    "wb_statuses": None, "equipment_tags": None, "wb_snow_units": None, "wb_settings": None,
    "equipment": "status, status_changed_at, common_name, priority, unit_number, year, make, model",
    "users": "username, initials",
}


def _ensure_board_revision_triggers(db):
    """Idempotent: CREATE TRIGGER IF NOT EXISTS. Each trigger is one cheap
    UPDATE of a single row."""
    for table, cols in BOARD_WATCHED.items():
        for event in ("INSERT", "UPDATE", "DELETE"):
            on = f"UPDATE OF {cols}" if event == "UPDATE" and cols else event
            db.execute(
                f"""CREATE TRIGGER IF NOT EXISTS wb_rev_{table}_{event.lower()}
                    AFTER {on} ON {table}
                    BEGIN UPDATE wb_revision SET rev = rev + 1 WHERE id = 1; END"""
            )


def _rewatch_user_initials(db):
    """One-time only: the users UPDATE trigger was made watching just
    username. Drop it so it's made again watching initials too."""
    name = "0011_board_watch_user_initials"
    if _migration_applied(db, name):
        return
    db.execute("DROP TRIGGER IF EXISTS wb_rev_users_update")
    _mark_migration_applied(db, name)


def _flag_parts_eta_status(db):
    """One-time only: "Waiting on Parts" asks for a Parts ETA. Later the
    status admin screen decides which statuses ask."""
    name = "0010_parts_eta_status"
    if _migration_applied(db, name):
        return
    db.execute("UPDATE wb_statuses SET asks_parts_eta = 1 WHERE name = 'Waiting on Parts' COLLATE NOCASE")
    _mark_migration_applied(db, name)


@click.command("init-db")
def init_db_command():
    """Create any missing database tables/indexes. Safe to re-run — never
    wipes existing data."""
    init_db()
    click.echo("Database is up to date.")


@click.command("seed-db")
def seed_db_command():
    """Populate the database with sample fleet data for testing."""
    from .seed import run_seed

    run_seed(get_db())
    click.echo("Seeded the database with sample data.")


def init_app(app):
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)
    app.cli.add_command(seed_db_command)
