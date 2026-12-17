-- Every statement here is additive (CREATE ... IF NOT EXISTS) so this file
-- is safe to re-run against an existing database — it never drops a table
-- or touches existing rows. Adding a column to an already-existing table
-- needs an explicit migration step instead (see db.py's _migrate()).

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'editor',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    initials TEXT  -- Whiteboard initials they picked; NULL = made from username
);

-- users.role names a row here (checked in the app, not with a foreign key,
-- so the existing users table never needs rebuilding).
CREATE TABLE IF NOT EXISTS roles (
    name TEXT PRIMARY KEY,
    description TEXT,
    is_builtin INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS role_permissions (
    role TEXT NOT NULL REFERENCES roles(name) ON DELETE CASCADE ON UPDATE CASCADE,
    permission TEXT NOT NULL,
    PRIMARY KEY (role, permission)
);

-- Per-user exceptions to their role: allowed=1 grants, allowed=0 denies.
-- No row means "inherit from the role".
CREATE TABLE IF NOT EXISTS user_permissions (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    permission TEXT NOT NULL,
    allowed INTEGER NOT NULL,
    PRIMARY KEY (user_id, permission)
);

CREATE TABLE IF NOT EXISTS equipment (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    unit_number TEXT UNIQUE NOT NULL,
    equipment_type TEXT NOT NULL,
    make TEXT NOT NULL,
    model TEXT NOT NULL,
    year INTEGER,
    serial_number TEXT UNIQUE,
    license_plate TEXT,
    plate_number TEXT,
    fuel_type TEXT CHECK (fuel_type IN ('gasoline', 'diesel', 'propane', 'electric', 'other')),
    meter_type TEXT NOT NULL DEFAULT 'kilometers' CHECK (meter_type IN ('kilometers', 'hours', 'miles')),
    meter_reading INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    assigned_to TEXT,
    notes TEXT,
    -- Free text on purpose, not just liters: most engines are L, but this
    -- should also take "350ci" or "1998cc" typed by hand. VIN-decode always
    -- suggests the "X.XL" form since that's what vPIC's DisplacementL gives.
    engine_size TEXT,
    -- e.g. "V8", "Inline-6", "Rotary" -- built from vPIC's own
    -- EngineConfiguration + EngineCylinders fields when decoding a VIN.
    engine_configuration TEXT,
    -- Engine serial number from the engine's own label (e.g. Detroit's
    -- "936917S0045698"), separate from the unit's VIN in serial_number.
    engine_serial_number TEXT,
    -- Factory GVW from the door decal, e.g. "56,000 lb (25,401 kg)". (The
    -- VIN decoder no longer fills this: vPIC only knows the weight class.)
    factory_gvw TEXT,
    -- Licensed (registered) GVW, and GAWR + tire size per axle, all plain
    -- text from the door decal / registration papers.
    licensed_gvw TEXT,
    gawr_axle_1 TEXT,
    tire_size_axle_1 TEXT,
    gawr_axle_2 TEXT,
    tire_size_axle_2 TEXT,
    gawr_axle_3 TEXT,
    tire_size_axle_3 TEXT,
    gawr_axle_4 TEXT,
    tire_size_axle_4 TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Which of the optional built-in fields (year, serial_number,
-- license_plate, fuel_type, assigned_to, notes — see equipment.py's
-- OPTIONAL_FIELDS) are turned on for a given equipment item. The
-- underlying equipment column is only ever populated while its field_name
-- is present here; removing a field clears the column and deletes this row.
CREATE TABLE IF NOT EXISTS equipment_enabled_fields (
    equipment_id INTEGER NOT NULL REFERENCES equipment(id) ON DELETE CASCADE,
    field_name TEXT NOT NULL,
    PRIMARY KEY (equipment_id, field_name)
);

-- Ad-hoc extra fields for equipment that don't fit the fixed columns above
-- (e.g. "Gross Vehicle Weight", "Snowplow Capable") — added/removed per
-- item from the Edit Equipment screen.
CREATE TABLE IF NOT EXISTS equipment_custom_fields (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipment_id INTEGER NOT NULL REFERENCES equipment(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    value TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Timestamped meter-reading history — every reading that gets recorded
-- (equipment creation/edit, a logged maintenance record, or a dedicated
-- reading log entry) lands here so it can be charted over time. recorded_at
-- is user-editable so a reading can be backdated; equipment.meter_reading
-- always mirrors whichever row here is chronologically most recent.
CREATE TABLE IF NOT EXISTS equipment_meter_readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipment_id INTEGER NOT NULL REFERENCES equipment(id) ON DELETE CASCADE,
    reading INTEGER NOT NULL,
    recorded_at TEXT NOT NULL,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS maintenance_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipment_id INTEGER NOT NULL REFERENCES equipment(id) ON DELETE CASCADE,
    service_date TEXT NOT NULL,
    service_type TEXT NOT NULL,
    description TEXT,
    cost REAL,
    meter_reading_at_service INTEGER,
    next_due_date TEXT,
    next_due_meter_reading INTEGER,
    performed_by TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Shared reference catalog (filters, oil types and capacities, etc.) — NOT
-- owned by any single equipment item. Categories group items (e.g. "Oil
-- Filter: PN-XYZ"), and items can list alternate part numbers/specs.
-- Equipment items link to catalog items (see equipment_catalog_items)
-- rather than owning private copies, so one catalog entry can be reused —
-- and updated — across every equipment item that uses it.
CREATE TABLE IF NOT EXISTS catalog_categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS catalog_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id INTEGER NOT NULL REFERENCES catalog_categories(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    value TEXT,
    notes TEXT,
    location TEXT,
    -- Machine-sortable form of location, e.g. "05-C-4" for "Aisle 05, Bank
    -- C, Shelf 4" -- only set when location was assigned via the warehouse
    -- picker (see app/warehouse.py); NULL for freeform locations, and
    -- cleared whenever location is edited as plain text (Inventory Audit's
    -- inline editor) since that can no longer be trusted to match.
    location_code TEXT,
    -- Physical count from walking the shop (Inventory Audit page), distinct
    -- from supplier_stock/napa_stock which are external supplier snapshots.
    -- No history table for this one, unlike location -- just the latest count.
    quantity_on_hand INTEGER,
    -- Snapshot of on-hand quantity at a supplier (Bytown Diesel), looked up
    -- by Baldwin cross-reference number. A point-in-time figure, not live —
    -- re-check the supplier before relying on it for an actual order.
    supplier_stock INTEGER,
    supplier_stock_checked_at TEXT,
    -- Same idea as supplier_stock, but for the local NAPA store, looked up
    -- by NAPA cross-reference number via napaprolink.ca.
    napa_stock INTEGER,
    napa_stock_checked_at TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- One row per change to a catalog item's Location, oldest first. Written
-- alongside every location update (the Inventory Audit inline editor and
-- the regular Edit item form) so a bad edit can be traced and manually
-- corrected -- this is a log, not an undo mechanism.
CREATE TABLE IF NOT EXISTS catalog_item_location_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    catalog_item_id INTEGER NOT NULL REFERENCES catalog_items(id) ON DELETE CASCADE,
    old_location TEXT,
    new_location TEXT,
    changed_by TEXT,
    changed_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS catalog_item_alternates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    catalog_item_id INTEGER NOT NULL REFERENCES catalog_items(id) ON DELETE CASCADE,
    value TEXT NOT NULL,
    notes TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Free-form label/value spec fields for a catalog item (dimensions, thread
-- size, gasket ID/OD, bypass PSI, etc.) — same label/value/sort_order shape
-- as equipment_custom_fields, since the relevant specs vary by filter type
-- and a fixed set of columns can't cover all of them. Shown on the item's
-- own page, never as Parts List columns (that page stays one row per part).
-- flagged marks a spec that's uncertain or conflicts between sources (e.g.
-- two cross-referenced part numbers gave different dimensions) — surfaced
-- as an icon on the item page and a review column on the Parts List, so a
-- human can eyeball anything sourced from research rather than measured.
CREATE TABLE IF NOT EXISTS catalog_item_specs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    catalog_item_id INTEGER NOT NULL REFERENCES catalog_items(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    value TEXT,
    flagged INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS equipment_catalog_items (
    equipment_id INTEGER NOT NULL REFERENCES equipment(id) ON DELETE CASCADE,
    catalog_item_id INTEGER NOT NULL REFERENCES catalog_items(id) ON DELETE CASCADE,
    quantity REAL,
    quantity_unit TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (equipment_id, catalog_item_id)
);

-- Unlike catalog_items, these belong to one equipment item only — for specs
-- that genuinely aren't meant to be shared (e.g. this specific unit's oil
-- capacity). Shown in the Maintenance Info section alongside catalog links,
-- but never linkable from other equipment.
CREATE TABLE IF NOT EXISTS equipment_info_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipment_id INTEGER NOT NULL REFERENCES equipment(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    value TEXT,
    quantity REAL,
    quantity_unit TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_maintenance_equipment ON maintenance_records(equipment_id);
CREATE INDEX IF NOT EXISTS idx_equipment_status ON equipment(status);
CREATE INDEX IF NOT EXISTS idx_custom_fields_equipment ON equipment_custom_fields(equipment_id);
CREATE INDEX IF NOT EXISTS idx_enabled_fields_equipment ON equipment_enabled_fields(equipment_id);
CREATE INDEX IF NOT EXISTS idx_meter_readings_equipment ON equipment_meter_readings(equipment_id);
CREATE INDEX IF NOT EXISTS idx_catalog_items_category ON catalog_items(category_id);
CREATE INDEX IF NOT EXISTS idx_catalog_alternates_item ON catalog_item_alternates(catalog_item_id);
CREATE INDEX IF NOT EXISTS idx_location_history_item ON catalog_item_location_history(catalog_item_id);
CREATE INDEX IF NOT EXISTS idx_catalog_item_specs_item ON catalog_item_specs(catalog_item_id);
CREATE INDEX IF NOT EXISTS idx_equipment_catalog_items_item ON equipment_catalog_items(catalog_item_id);
CREATE INDEX IF NOT EXISTS idx_info_items_equipment ON equipment_info_items(equipment_id);

-- Supplier "Rolodex": who to call for parts, service and support. Suppliers
-- are never hard-deleted -- is_active=0 hides them from the default list but
-- keeps the record (and anything that later links to it) intact.
-- created_by/updated_by hold the username as text, like
-- catalog_item_location_history.changed_by, so a since-deleted user's edits
-- still show who made them.
CREATE TABLE IF NOT EXISTS suppliers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    account_number TEXT,
    phone TEXT,
    email TEXT,
    website TEXT,
    address TEXT,
    hours TEXT,
    notes TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_by TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_by TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- The editable category list (Parts, Filters, Tires, ...), seeded once by
-- the 0004_seed_supplier_categories migration. A supplier can be in several.
CREATE TABLE IF NOT EXISTS supplier_categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS supplier_category_links (
    supplier_id INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
    category_id INTEGER NOT NULL REFERENCES supplier_categories(id) ON DELETE CASCADE,
    PRIMARY KEY (supplier_id, category_id)
);

-- People at a supplier. role is free text; suppliers.py's CONTACT_ROLES are
-- only offered as suggestions.
CREATE TABLE IF NOT EXISTS supplier_contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    supplier_id INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    role TEXT,
    direct_phone TEXT,
    cell_phone TEXT,
    email TEXT,
    notes TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Brands/lines a supplier carries (Baldwin, Donaldson, ...) as free-text
-- tags. Case-insensitive unique per supplier so "baldwin" and "Baldwin"
-- don't both get stored.
CREATE TABLE IF NOT EXISTS supplier_brands (
    supplier_id INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
    brand TEXT NOT NULL COLLATE NOCASE,
    PRIMARY KEY (supplier_id, brand)
);

CREATE INDEX IF NOT EXISTS idx_suppliers_active ON suppliers(is_active);
CREATE INDEX IF NOT EXISTS idx_supplier_category_links_category ON supplier_category_links(category_id);
CREATE INDEX IF NOT EXISTS idx_supplier_contacts_supplier ON supplier_contacts(supplier_id);

-- Each user's own pick list ("shopping cart" of parts to pull from the
-- shelves). One row per part; adding a part already on the list adds to
-- its quantity. Cleared by the user, optionally subtracting the quantities
-- from catalog_items.quantity_on_hand.
CREATE TABLE IF NOT EXISTS pick_list_items (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    catalog_item_id INTEGER NOT NULL REFERENCES catalog_items(id) ON DELETE CASCADE,
    quantity INTEGER NOT NULL DEFAULT 1,
    added_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, catalog_item_id)
);

-- Problems and requests flagged by anyone for an admin to look at ("this
-- filter is wrong", "order more of these"). Optionally about one part or
-- unit; ON DELETE SET NULL so a report outlives the thing it was about.
-- Usernames are stored as text (like suppliers.updated_by) so a report
-- still shows who sent it after that user is deleted.
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL DEFAULT 'problem',
    message TEXT NOT NULL,
    catalog_item_id INTEGER REFERENCES catalog_items(id) ON DELETE SET NULL,
    equipment_id INTEGER REFERENCES equipment(id) ON DELETE SET NULL,
    created_by_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_by TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    status TEXT NOT NULL DEFAULT 'open',
    resolved_by TEXT,
    resolved_at TEXT,
    admin_reply TEXT,
    -- Set for kind 'comment': the admin notification for a new comment.
    -- Kept in step by routers/comments.py (edited -> message updated,
    -- deleted -> notification deleted).
    comment_id INTEGER
);

CREATE INDEX IF NOT EXISTS idx_pick_list_items_item ON pick_list_items(catalog_item_id);
CREATE INDEX IF NOT EXISTS idx_reports_status ON reports(status);
CREATE INDEX IF NOT EXISTS idx_reports_created_by ON reports(created_by_id);

-- Free-form comments anyone signed in can leave on a part's page or a
-- unit's page ("use a strap wrench on this one", "this unit's filter is
-- behind the battery box"). Exactly one of catalog_item_id / equipment_id
-- is set. Deleted along with the part or unit they're on. The author's
-- username is kept as text (like reports.created_by) so a comment still
-- shows who wrote it after that user is deleted.
CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    catalog_item_id INTEGER REFERENCES catalog_items(id) ON DELETE CASCADE,
    equipment_id INTEGER REFERENCES equipment(id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    created_by_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_by TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    edited_at TEXT,
    CHECK ((catalog_item_id IS NULL) != (equipment_id IS NULL))
);

CREATE INDEX IF NOT EXISTS idx_comments_item ON comments(catalog_item_id);
CREATE INDEX IF NOT EXISTS idx_comments_equipment ON comments(equipment_id);

-- Words a unit can be found by: a nickname on one unit ("vac" for the
-- flusher truck) or a group shared by many ("fire", "dump"). Searching a
-- tag finds every unit that has it. The unit's display name is
-- equipment.common_name ("Ladder 6"); tags are search terms only.
CREATE TABLE IF NOT EXISTS equipment_tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipment_id INTEGER NOT NULL REFERENCES equipment(id) ON DELETE CASCADE,
    tag TEXT NOT NULL,
    UNIQUE (equipment_id, tag COLLATE NOCASE)
);

CREATE INDEX IF NOT EXISTS idx_equipment_tags_equipment ON equipment_tags(equipment_id);
CREATE INDEX IF NOT EXISTS idx_equipment_tags_tag ON equipment_tags(tag COLLATE NOCASE);

-- ---------------------------------------------------------------------------
-- The Whiteboard (docs/whiteboard-spec.md): the shop job board. Its own
-- tables, all prefixed wb_, so the module stays self-contained. It reads
-- users and equipment, and writes only equipment.status (via the rollup in
-- routers/whiteboard.py), never anything else outside wb_*.
-- ---------------------------------------------------------------------------

-- Admin-managed job statuses ("Waiting on Parts"), in workflow order.
CREATE TABLE IF NOT EXISTS wb_statuses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    color TEXT NOT NULL DEFAULT '#6B7280',
    sort_order INTEGER NOT NULL DEFAULT 0,
    -- New jobs start here (exactly one should be set; see whiteboard.py).
    is_default INTEGER NOT NULL DEFAULT 0
);

-- One job on the board. equipment_id is set when the job is for a unit;
-- unit_label holds free text for non-unit jobs ("Shop", "FLO cabinet").
-- date_text is what was typed ("Thu"); date_iso is how it was read
-- (2026-12-10), NULL when it couldn't be read -- that row just can't go
-- overdue. done_at NULL = still on the board.
CREATE TABLE IF NOT EXISTS wb_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipment_id INTEGER REFERENCES equipment(id) ON DELETE SET NULL,
    unit_label TEXT,
    description TEXT NOT NULL DEFAULT '',
    status_id INTEGER REFERENCES wb_statuses(id) ON DELETE SET NULL,
    date_text TEXT,
    date_iso TEXT,
    -- On (the default): an open job puts its unit in Repair Required.
    -- Off: an "info only" job ("research tire chains") that doesn't.
    affects_unit_status INTEGER NOT NULL DEFAULT 1,
    done_at TEXT,
    done_by TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    created_by TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_by TEXT
);

-- Detail-page fields (stage 3) are added to wb_jobs by db.py's
-- _ensure_column so databases created before them get them too:
-- struck (JSON list of checklist lines struck off), reported_by,
-- reported_contact, vendor, resolution ("what was done").

CREATE INDEX IF NOT EXISTS idx_wb_jobs_open ON wb_jobs(done_at);
CREATE INDEX IF NOT EXISTS idx_wb_jobs_equipment ON wb_jobs(equipment_id);

CREATE TABLE IF NOT EXISTS wb_job_mechanics (
    job_id INTEGER NOT NULL REFERENCES wb_jobs(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (job_id, user_id)
);

-- Silent who/when history of every change to a job. Typing is saved
-- every second, so a burst of edits to one field by one person is folded
-- into a single row rather than one row per pause.
CREATE TABLE IF NOT EXISTS wb_job_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES wb_jobs(id) ON DELETE CASCADE,
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    changed_by TEXT,
    changed_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_wb_job_history_job ON wb_job_history(job_id);

-- Units whose Repair Required status was set by the board (an open job),
-- so finishing the last job puts back only what the board itself changed.
-- A unit someone marked Repair Required by hand is never cleared by it.
CREATE TABLE IF NOT EXISTS wb_unit_status_raised (
    equipment_id INTEGER PRIMARY KEY REFERENCES equipment(id) ON DELETE CASCADE,
    raised_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- The running notes log on a job ("called Ford, waiting on Franz"). Saved
-- live like everything else; created_at is when the note was started.
-- Deleting only hides it (deleted_at), so Undo can bring it back.
CREATE TABLE IF NOT EXISTS wb_job_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES wb_jobs(id) ON DELETE CASCADE,
    body TEXT NOT NULL DEFAULT '',
    sketch TEXT,  -- hand-drawn sketch as pen strokes (JSON, see app/sketch.py); a note may be only a sketch
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    created_by TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_by TEXT,
    deleted_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_wb_job_notes_job ON wb_job_notes(job_id);

-- Shop notes panel: supply reminders, contacts, follow-ups, short lists
-- ("Ventrac parts to order: turbo kit, turn signals"). One line is a plain
-- note; more lines make the first a title and the rest strikeable items
-- (struck: JSON list of struck item texts, as on jobs). for_tag is
-- "Day Shift" / "Afternoon Shift" / "Everyone" / a username, or NULL.
-- expires_on (YYYY-MM-DD): hidden from the panel after that day.
CREATE TABLE IF NOT EXISTS wb_shop_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    body TEXT NOT NULL DEFAULT '',
    sketch TEXT,  -- as on job notes
    struck TEXT,
    for_tag TEXT,
    expires_on TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    created_by TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_by TEXT,
    done_at TEXT,
    done_by TEXT
);

CREATE INDEX IF NOT EXISTS idx_wb_shop_notes_open ON wb_shop_notes(done_at);

-- Snow equipment panel: the units that get plows, sanders and blowers put
-- on and taken off through the winter, and what each has on right now.
-- kind picks the group and its ticks (SNOW_KINDS in routers/whiteboard.py):
-- 'truck' = front plow / belly plow / sander, 'machine' = plow / blower.
-- gear is a JSON list of the ticked ones, e.g. ["front_plow","sander"].
-- ready = 1 when someone has said the unit is ready for snow removal. Kept
-- apart from gear because the dump trucks keep their belly plows on all
-- winter, so a tick under Belly plow doesn't mean the truck is ready.
-- broken = 1 when the unit is not ready and can't be made ready (it's down
-- for repairs). The opposite of ready, so setting one clears the other.
-- Neither set = not ready yet, but could be made ready.
-- Which units are listed is set on the Snow equipment admin page.
CREATE TABLE IF NOT EXISTS wb_snow_units (
    equipment_id INTEGER PRIMARY KEY REFERENCES equipment(id) ON DELETE CASCADE,
    kind TEXT NOT NULL DEFAULT 'truck',
    gear TEXT NOT NULL DEFAULT '[]',
    ready INTEGER NOT NULL DEFAULT 0,
    broken INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT,
    updated_by TEXT
);

-- Small board-wide switches, e.g. snow_panel = '1' while it's winter.
CREATE TABLE IF NOT EXISTS wb_settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

-- Whiteboard live updates (stage 5): one number that goes up whenever
-- anything the board shows changes. Screens check it every few seconds and
-- only reload the board when it moved. Bumped by triggers (see db.py), so
-- changes made anywhere in EsoFleet count, not just ones from the board.
CREATE TABLE IF NOT EXISTS wb_revision (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    rev INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO wb_revision (id, rev) VALUES (1, 0);

-- Departments a unit belongs to (Fire, Public Works, ...). A department can
-- sit inside another (Water inside Public Works): filtering the Equipment
-- Table on Public Works also shows units in Water. A unit picks its most
-- specific department (equipment.department_id, added by db.py). Removing
-- a department moves its sub-departments up a level and leaves its units
-- with no department; nothing else is deleted.
CREATE TABLE IF NOT EXISTS departments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    parent_id INTEGER REFERENCES departments(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Claude connector (app/mcp_server.py, app/oauth.py). Claude signs in with
-- OAuth: an app (Claude) registers itself, a person approves it on
-- EsoFleet's own sign-in and "Allow" pages, and from then on Claude acts as
-- that person, with that person's permissions, checked on every request.
-- Codes and tokens are only ever stored as SHA-256 hashes, so a copy of the
-- database can't be used to sign in as anyone.
CREATE TABLE IF NOT EXISTS oauth_clients (
    client_id TEXT PRIMARY KEY,
    client_name TEXT,
    redirect_uris TEXT NOT NULL,          -- JSON list, matched exactly
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS oauth_codes (
    code_hash TEXT PRIMARY KEY,
    client_id TEXT NOT NULL REFERENCES oauth_clients(client_id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    redirect_uri TEXT NOT NULL,
    code_challenge TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

-- One row per approved connection (a "grant"). Revoking it ends both the
-- access token and the refresh token, so Claude has to be approved again.
CREATE TABLE IF NOT EXISTS oauth_grants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id TEXT NOT NULL REFERENCES oauth_clients(client_id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    access_token_hash TEXT UNIQUE,
    access_expires_at TEXT,
    refresh_token_hash TEXT UNIQUE,
    refresh_expires_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    last_used_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_oauth_grants_user ON oauth_grants(user_id);

-- Changes Claude has previewed but not applied yet. Applying needs the id
-- from the preview, so nothing is saved that the person didn't see first.
-- `expect` holds what the affected rows looked like at preview time; if
-- they changed since, the apply is refused and a new preview is needed.
CREATE TABLE IF NOT EXISTS mcp_pending_changes (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    operations TEXT NOT NULL,             -- JSON
    expect TEXT NOT NULL,                 -- JSON
    summary TEXT NOT NULL,                -- JSON list of lines
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT NOT NULL
);

-- Every change saved through the Claude connector: who, when, what, and
-- the backup snapshot taken just before it.
CREATE TABLE IF NOT EXISTS mcp_change_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    change_id TEXT NOT NULL,
    username TEXT NOT NULL,
    summary TEXT NOT NULL,                -- JSON list of lines
    backup_name TEXT,
    applied_at TEXT NOT NULL DEFAULT (datetime('now'))
);
