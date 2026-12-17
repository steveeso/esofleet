# Project notes

Not a changelog — the *why* behind decisions that aren't obvious just from
reading the code, kept here so a fresh session (different machine, different
assistant, or just future-you) can get oriented quickly. Update this when a
decision is made that a future reader would otherwise have to guess at.

## Scope and direction

- This started as a vehicle fleet tracker and was deliberately generalized
  to **Equipment** — anything from hand tools to heavy machinery — because
  the fleet isn't just road vehicles. Fields that only make sense for
  vehicles (VIN, mileage) were renamed/generalized accordingly (serial
  number, meter reading).
- **Required/scheduled maintenance (due dates, overdue tracking) is
  intentionally on hold.** The current focus is *persistent* maintenance
  reference info instead. The underlying `maintenance_records` table,
  `next_due_date`/`next_due_meter_reading` columns, and the due-soon
  calculation logic in `app/routers/dashboard.py` (`_status_for`,
  `DUE_SOON_DAYS`, `DUE_SOON_METER`) all still exist and work — they're
  just not called from the dashboard route anymore. Wiring them back in
  later should be straightforward; the logic wasn't deleted, just unhooked.
- **Only Unit number, Equipment type, Make, Model, Status, and Meter are
  required** on an equipment item. Everything else (Year, Serial number,
  License plate, Fuel type, Assigned to, Notes) is opt-in per unit, added
  and removed the same way custom fields are — because a chainsaw doesn't
  have a license plate and a trailer doesn't have a fuel type, and forcing
  every field onto every item made the edit screen useless noise.
  - Meter stayed mandatory (not opt-in) specifically because it drives the
    Meter History chart/table — making it optional would mean handling a
    "no meter" state throughout the app. If an item genuinely isn't
    metered, the convention is to just leave the reading at 0.
  - Equipment type is genuinely required (no "Unspecified" option) — the
    dashboard and equipment list both sort/group by it.
- **Parts location grew from a free-text field into a physical wayfinding
  feature.** It started as a plain `location` string (e.g. "Shop shelf
  A3"). It's now optionally a real warehouse position (Aisle/Bank/Shelf)
  that renders an actual highlighted floor plan on the part's detail page
  — because "where is this thing" kept meaning "physically walk to the
  correct shelf," not just "read a text label." The plain-text option is
  kept and still the default for anything outside the warehouse (another
  building, a vendor) — this was never meant to force every location into
  the warehouse model.

## Data model choices worth knowing

- **Parts Catalog vs. per-equipment info**: `catalog_items` (Filters, Oil
  Types, etc.) are shared and meant to be reused — linking an "Oil Filter"
  catalog item to two different trucks means editing it once updates it
  everywhere it's linked. `equipment_info_items` exist for the opposite
  case: specs that are genuinely specific to one unit (e.g. this
  particular truck's oil capacity) and shouldn't live in the shared
  catalog at all. Both render in the same Maintenance Info panel with the
  same look — that's deliberate, not an oversight.
- **Quantity lives on the link, not the item.** `equipment_catalog_items`
  (the join table between equipment and catalog items) has its own
  `quantity`/`quantity_unit` columns, separate from the catalog item
  itself — because the same "Oil Filter" might be qty 1 on one truck and
  qty 2 on another. Quantity is `REAL` (not `INTEGER`) specifically to
  support fractional amounts like "5.7 liters" or "1.25 lb" of
  refrigerant, not just parts counts.
- **Custom fields vs. optional built-in fields**: both live in the same
  "Additional fields" UI on the Edit Equipment screen and look identical,
  but they're different mechanisms. Built-in optional fields
  (`equipment_enabled_fields` + the real `equipment.year`/`serial_number`/
  etc. columns) are for the fixed, known set with proper typing/validation
  (e.g. fuel type is a dropdown, serial number is unique). Custom fields
  (`equipment_custom_fields`) are fully free-form label/value pairs for
  anything not anticipated. The "+ Add field" picker on that screen offers
  both through one control (pick a known field, or type a new name), but
  they're stored and validated differently under the hood.
- **`location` vs `location_code`**: `catalog_items.location` is always the
  human-readable string shown everywhere (e.g. "Aisle 07, Bank B, Shelf
  4" or free text like "Your dad's house"); `location_code` is a second,
  optional column that's only ever non-NULL when `location` was set via
  the warehouse picker, and holds the compact, uniform, machine-sortable
  form ("gm_down-07-B-4") that `app/warehouse.py`'s `parse_code()` turns
  back into a room/aisle/bank/shelf tuple for rendering the floor plan.
  Editing `location` as plain text (the Inventory Audit page's inline
  editor is the only place this can happen) clears `location_code` rather
  than trying to guess whether the new text still matches — a stale code
  would silently highlight the wrong shelf, which is worse than showing no
  floor plan at all.

- **Suppliers** live in `suppliers`, with categories as a many-to-many
  (`supplier_categories` + `supplier_category_links`) so the category list
  is editable data rather than a hard-coded enum, `supplier_contacts` for
  people, and `supplier_brands` as free-text tags (case-insensitive unique
  per supplier). Suppliers are soft-deleted only (`is_active`) because
  Phase 2 will link them to units and parts, and a hard delete would
  silently break those links. `created_by`/`updated_by` store the username
  as text, not a user id, so the history survives a user being deleted;
  contact changes also bump the supplier's `updated_*`. The existing
  `catalog_items.supplier_stock`/`napa_stock` columns are unrelated stock
  snapshots and were deliberately left alone. The default categories are
  seeded once (`0004_seed_supplier_categories`), so a category someone
  deletes stays deleted.
- **OEM part numbers are alternates, not per-unit info items.** The filter
  import used to save OEM Number/Brand as an "OEM part number" info item on
  the unit, on the theory that the same filter can have a different OEM
  cross-reference on different equipment. That threw away which part the
  number belonged to, and made OEM numbers look different from every other
  cross-reference. They're now ordinary `catalog_item_alternates` on the
  part (note = the OEM brand, or "OEM" if the sheet has none). The trade-off
  is that alternates belong to the shared part, so a part used by several
  units lists every OEM number any of them recorded -- e.g. PH10890 shows
  both FL2124S and FL-2015S (Ford). `scripts/oem_to_alternates.py` converted
  the existing info items by re-pairing them against the spreadsheet row
  (unit + OEM number -> Main P/N -> the part linked to that unit); anything
  it couldn't pair with exactly one part was left as an info item for a
  human to sort out rather than guessed at.
- **New permissions need a grant migration.** `0003_seed_roles` only ran
  once, so a permission added to `permissions.py` later isn't on the
  existing `editor` role automatically. `_grant_new_permission()` in
  `db.py` adds it to `editor` once (see `0005_grant_suppliers_edit`); custom
  roles are left for an admin to decide.

## Warehouse layout and floor plan rendering

- **`app/warehouse.py` is the single source of truth** for which
  Aisle/Bank/Shelf combinations exist, in every room. It's keyed by room
  id (`ROOMS = {"gm_down": {...}, ...}`) specifically so a second room —
  another building, another floor — is just a new entry with its own
  aisle layout and its own building geometry (wall outline, doors, shelf
  rectangles), not a rewrite of the picker, the composer/parser, or the
  renderer. `gm_down` is the only room with a layout; `gm_up` (upstairs,
  same facility) is registered as an empty stub — no outline or
  structures yet, so it has no valid aisles and nothing can be assigned
  to it or rendered for it until it's measured and filled in.
  - **Aisle numbers are unique across floors, by convention**: GM-Down
    uses 01-10 (11-19 reserved for its growth), GM-Up starts at 20. The
    code is already room-qualified, so this isn't needed for the data —
    it's so a bare "Aisle 23" (a felt-pen shelf label, a spreadsheet cell,
    something said out loud) identifies the floor without naming it.
    Aisle numbers are two digits in the code format (max 99).
  - The human-readable `location` string omits the room name while only
    one room has shelving (`compose()` checks `populated_room_ids()`, i.e.
    rooms with at least one structure). An empty room like `gm_up` doesn't
    count, so GM-Down shelves read plain "Aisle 04, Bank A, Shelf 4". The
    moment a second room gets structures, every location starts naming its
    room. Registering `gm_up` originally flipped this on early, which left
    shelves saved before and after with different text; because the code is
    the source of truth, `db._refresh_warehouse_location_text` re-derives
    `location` from `location_code` on every startup (a quiet re-render, not
    a user edit, so it isn't added to location history). That also means
    populating a second room later needs no manual rewrite.
  - Room ids can't contain a hyphen — `location_code` is
    `room-aisle-bank-shelf`, hyphen-delimited, so a hyphen inside the room
    id itself would make the format ambiguous to parse back apart. Use an
    underscore instead (`gm_down`, not `gm-down`) and put the human-facing
    name in that room's `label` (`"GM-Down"`) instead.
  - A structure's `banks` count and `dir` (N-S vs E-W) are the only
    things the Aisle/Bank picker and the floor-plan renderer read — so
    they can never quietly drift out of sync with each other the way two
    separately-maintained lists could.
  - Wall/door geometry for a room is real, hand-measured data (traced from
    a CubiCasa scan of the actual building plus the real shelving unit
    dimensions — 25in deep × 6ft long × 6ft tall, 5 shelves), not
    something the code derives or guesses. Adding a second room means
    supplying that same kind of real measurement, not just picking numbers
    that look reasonable.
- **`app/floorplan.py` renders `warehouse.py`'s data as plain inline SVG**
  — no image libraries, no filesystem or network access, nothing to
  cache. Generating one costs microseconds, same order of magnitude as
  rendering any other template fragment, so it's just called fresh on
  every page load rather than optimized.
  - Design intent: exactly one bank/shelf is ever the reason someone
    opened the page. Everything else is deliberately pushed down in size,
    weight, and opacity (faint gray, small type) so it reads as
    background structure rather than competing information, and the
    target gets a bold, high-contrast "chip" callout instead of blending
    into a grid of equally-loud labels. If this ever needs a "no
    highlight, show everything at full weight" overview mode, that
    hierarchy will need revisiting — it currently assumes there's always
    exactly one target.
  - A structure can override where its aisle-number label is drawn
    (`label_pos`) when the default (north of a north-south run, west of
    an east-west one) would collide with a real neighboring structure —
    see Aisle 08's entry in `warehouse.py`, which sits almost flush under
    Aisle 09. This is deliberately a per-structure data override, not a
    special case in the renderer, so it stays obvious *why* that one
    aisle is different when someone's staring at the room, not the code.
  - Every render takes a `uid` used to namespace its internal `<defs>`
    element ids (e.g. the highlight drop-shadow filter). This exists
    because the item detail page embeds the *same* rendered diagram
    twice — a small thumbnail and a larger copy inside the expand-on-click
    dialog — and two SVGs with identically-`id`'d `<defs>` in the same
    HTML document collide. Any future place that embeds more than one
    instance of a rendered diagram on one page needs to pass distinct
    `uid`s too.

## Migration policy

- `schema.sql` is additive-only: every statement is
  `CREATE TABLE IF NOT EXISTS` / `CREATE INDEX IF NOT EXISTS`. It is never
  safe to add a bare `ALTER TABLE` or `DROP TABLE` there.
- Anything that can't be expressed that way (new column on an existing
  table, one-time data backfill, replacing an old table) goes through
  `db.py`'s `_migrate()`, tracked in a `schema_migrations` table so each
  step runs exactly once. This exists because early in this project's
  life, repeated schema changes via a destructive `init-db` silently wiped
  real test data more than once — `init-db` is now safe to re-run against
  a database with real data in it, and that guarantee should not be
  broken by a future change that reaches for `DROP TABLE` as a shortcut.

## Deployment / access

- Runs locally via `python run.py` (Flask dev server). `FLASK_DEBUG=1` is
  required to opt into debug mode / the auto-reloader — it defaults off
  because the app is sometimes exposed beyond localhost (see below), and
  the Werkzeug interactive debugger is a remote-code-execution risk if
  reachable by anyone but the developer.
- `FLEET_SECRET_KEY` must be set to a real random value before the app is
  reachable by anyone else — the code ships with an obvious placeholder
  default, and Flask session cookies are only as trustworthy as this key.
- Currently made reachable to a small set of trusted users via **Tailscale
  Funnel** (public HTTPS URL, proxied to local port 5000) rather than
  opening any port directly. This machine is meant to be the single
  running instance — SQLite is a local file, so a second independent copy
  running elsewhere would silently diverge into a different dataset, not
  stay in sync. Other workstations should either use the running instance
  directly (browser, or RDP into this machine over Tailscale) or treat
  themselves as pure code-editing clients (`git pull`/`git push`) rather
  than running their own live copy with its own database.

## Users, roles, and permissions

- A user's effective permissions are their role's permissions with any
  per-user override applied on top (explicit allow or deny wins). The fixed
  list of permissions lives in `permissions.py`; routes are protected with
  `@permission_required("equipment.edit")` (see `routers/auth.py`), and
  templates hide the matching buttons with `can('equipment.edit')`. The
  server-side check is the real protection — hiding buttons is just polish.
- Viewing is not a permission: every signed-in user can read everything.
  Only the mutating routes are gated.
- Managing users and roles is admin-only and is deliberately **not** a
  grantable permission, and the `admin` role is locked to "everything". That
  way nobody can configure themselves or the last admin out of access. The
  last remaining admin can't be demoted or deleted, and you can't delete
  your own account.
- `editor` was seeded with every permission, so existing editors behaved
  exactly as before this system existed. `viewer` (read-only) is also
  built in; admins can add their own roles. A role can't be deleted while
  users still have it.
- Roles and overrides live in `roles`, `role_permissions` and
  `user_permissions` (additive, in `schema.sql`; seeded once by the
  `0003_seed_roles` migration). `users.role` names a role but isn't a
  foreign key, to avoid rebuilding the existing users table.
- The app now runs `init_db()` at startup (it's idempotent) so a code update
  can never leave the auth tables missing; before this, new tables only
  appeared after running `flask init-db` by hand.

## Backups

- The Backup page (`routers/backup.py`) is admin-only via
  `@admin_required`, not a grantable permission, for the same reason as
  user management: a backup holds every password hash.
- Copies are made with SQLite's backup API, never by copying the file,
  because a file copy taken mid-write can be corrupt.
- Snapshot filenames must match `SNAPSHOT_RE` before they're served or
  deleted. That's the only thing stopping a crafted name from reaching
  outside `instance/backups/`, so keep the check if this is ever extended.
- There's no restore button, deliberately: one misclick would replace the
  live data. Restoring is documented on the page itself.
- Off-site: `deploy/backup/` holds a nightly systemd timer on the server
  that copies the database (backup API + integrity check), keeps 30 daily
  and 12 monthly copies in `/var/backups/esofleet/`, and uploads them to
  Google Drive with rclone. Its README has setup, restore and removal.

## Pick list and reports

- **Pick lists are per user and stored in the database** (`pick_list_items`),
  not in the browser session, so a list started on the shop PC is there on
  your phone in the yard. Adding a part already on the list adds to its
  quantity rather than making a second row.
- **"Subtract Selected From Inventory" only ever subtracts from a real
  count.** A part whose `quantity_on_hand` is NULL (never counted) is left
  NULL rather than turned into a negative or made-up number, and a count is
  clamped at 0 with a "worth a recount" note. It acts on the ticked rows
  (all ticked by default) and takes just those off the list, so an unticked
  part stays to be picked later and a double-click can't subtract twice.
  It's gated on `inventory.edit`, the same permission as the Inventory
  Audit page's editor; without it the checkboxes and button aren't shown,
  and a direct POST keeps the list. **Clear List** is separate and never
  touches stock counts.
- **Reports are in-app, not email**, on purpose: there's no outgoing email
  set up (it would mean storing mail account credentials on the server),
  and a report is more useful next to the part or unit it's about. Email
  alerts could be added later as a notification *on top of* this, not a
  replacement. The inbox is for the `admin` role (like Users), not a
  grantable permission. A report keeps the sender's username as text and
  uses ON DELETE SET NULL for the part/unit, so it outlives either.

## Comments

- One `comments` table serves both part pages and unit pages: exactly one
  of `catalog_item_id` / `equipment_id` is set (enforced by a CHECK). They
  cascade-delete with their part or unit -- a comment is about that page
  and means nothing without it -- unlike `reports`, which outlive what
  they're about because they're an admin's to-do list.
- Anyone signed in can comment, viewers included: a comment adds a note,
  it doesn't change the fleet's data, which is what the read-only role
  protects. Only the author can edit (so nobody's words get changed under
  their name); the author or an admin can delete.
- New comments notify admins by becoming a `reports` row of kind
  `comment` (with `reports.comment_id` pointing back), rather than through
  a separate unread-tracking system, so they share the one inbox and nav
  badge. Comments by an admin don't notify. Editing a comment updates its
  notification's text; deleting a comment deletes its notification. These
  rows are hidden from non-admins' own Reports list, since the commenter
  didn't file a report. "Mark seen" is just resolve without a reply.

## Search as you type

- Every search box filters as you type; nobody should have to press Enter.
  Two mechanisms, chosen by where the data is:
  - **Client-side** (Parts List, Inventory Audit, Parts Catalog, Equipment
    Table, the link-a-part picker, the Whiteboard filter): the whole list is
    already on the page, so JS hides non-matching rows.
  - **Server-side** (Equipment, Suppliers, Finished jobs): the search matches
    things that aren't on screen (tags, contacts, job notes), so filtering
    the visible rows would give different answers than a real search.
    `static/js/live-search.js` instead re-requests the same URL ~200 ms after
    typing stops and swaps in the page's `data-live-region` elements (the
    header with its count and Export link, the Clear link, the results). The
    server's query is untouched, so typing and pressing Enter always agree.
    To make a new server-side search live: put `data-live-search` on the
    `<form>` (with an `<input name="q">`), mark what the results change with
    `data-live-region`, and re-bind any JS on swapped elements from a
    `live-search:updated` listener (see the copy buttons on the Equipment
    list). The Search button is hidden when JS runs and stays for no-JS use.
- The status/category dropdowns beside those boxes still reload the page
  (keeping the search text) rather than going through live-search.

## Search

- **Searches ignore dashes, spaces and other punctuation; stored values
  don't.** Vendors write the same part number as "BD103-SS" or "BD103SS"
  (and models as "930 M" or "930M"), so every search box compares a
  "folded" form -- lowercase, letters and digits only -- of both the query
  and the text. The values themselves are kept exactly as typed, dashes
  included, because they're easier to read and match what's printed on
  the box/vendor catalog; stripping them at save time would be lossy and
  irreversible. A plain literal match still counts too, so a search for
  "-ss" behaves as it always did.
  - Client-side filters (Parts List, Inventory Audit, Parts Catalog,
    Equipment Table, link-catalog-item picker, the Whiteboard filter) all go through
    `static/js/search.js` (`EsoSearch.matches` / `EsoSearch.highlight`);
    highlighting maps a folded match back onto the original text, so
    "BD103SS" highlights all of "BD103-SS".
  - Server-side searches (Equipment list, its CSV export, Suppliers,
    Finished jobs) use `app/search.py`, which registers a `search_fold()`
    SQL function on every connection (`db.get_db`).
  - The Claude connector's `find_parts` / `find_units` follow the same rule
    (`mcp_tools._norm` is `search.fold`, uppercased), so asking Claude for
    "BD103SS" finds "BD103-SS".
  - Left alone on purpose: the Whiteboard's unit picker, which ranks
    unit-number and name prefixes and doesn't need fuzzier matching.
  - `data-search` attributes join their fields with `|`, and folded
    matching happens per field, so a folded query can't run across two
    fields (unit numbers "12" and "34" must not match "1234").
- **Near-duplicate part numbers get a warning, never a block.** Typing a
  part number (item Value, or an alternate) that folds to the same thing
  as one already in the catalog shows an amber heads-up under the field,
  live (`/catalog/part-number-check`, wired up by any
  `<input data-part-check>`), and saving it flashes the same warning. It's
  a warning rather than an error because the same number can legitimately
  appear twice (e.g. an oil spec shared by two catalog items), and the
  person entering it is best placed to decide. Matching is whole-value
  equality after folding, not substring. Re-saving an unchanged value
  doesn't re-warn.
  - The Claude connector's `preview_changes` adds the same heads-up to its
    warnings for `create_part`, `add_alternate` and a changed part number in
    `update_part` (`mcp_tools._near_duplicate_warning`). A main part number
    repeated inside the same category is still refused there, as before.
  - The spreadsheet filter import dedupes on the folded value too, so an
    import with "BD103SS" reuses an existing "BD103-SS" item/alternate
    instead of creating a second one.

## Wanted (not built yet)

- **Parts List search should cover every alternate part number, not just
  the displayed brand columns.** Today each row's search text
  (`row_search` in `templates/catalog/parts_list.html`) is the part number,
  type, location, unit numbers, and only the alternates whose brand is one
  of the five `PARTS_LIST_BRANDS` columns (Baldwin, Donaldson, Fleetguard,
  NAPA, Fram) -- see `_build_parts_list_rows()` in `routers/catalog.py`.
  Alternates under any other brand (OEM numbers like CAT or Hino, "Other",
  etc.) don't appear as columns and so can't be found by searching. Wanted:
  include every alternate's value (and its brand/notes) in the search
  text, while the columns stay as they are. Inventory Audit builds its rows
  the same way, so it should get the same fix.

## Known gaps (not yet built, on purpose)

- Admins can reset any user's password, but there's no self-service password
  change for users themselves.
- Password *recovery* (forgot-password via email) is deliberately out of
  scope for now — would require setting up outbound email, which hasn't
  been wanted yet. Don't build this without it being explicitly asked for.
- No CSV import, no email/SMS alerts.
- To do: add "Retired Units" as a selection option on the dashboard.
- The warehouse location picker (item form) only ever edits the default
  room — there's no room selector in the UI yet; that's needed once
  `gm_up` gets aisles (until then only `gm_down` has a layout). A location in some other room would
  still save/display fine (via `location`/`location_code`), it just
  wouldn't be reachable from the picker's dropdowns; it'd open in "Custom"
  mode showing the plain text instead.
- The Inventory Audit page's inline Location editor is plain text only —
  no Aisle/Bank/Shelf dropdowns there, by design (a compact table row
  isn't a great place for a 3-dropdown picker). Reassigning a warehouse
  shelf position goes through the full Edit item form.
