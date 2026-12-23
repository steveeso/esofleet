# EsoFleet — Equipment & Maintenance Tracker

A small Flask web app for tracking a fleet of equipment — anything from
power tools and mowers to trucks and heavy machinery: equipment records
(equipment type, make, model, serial number, plate, fuel type, meter reading
in kilometers, hours, or miles, status, assignee) linked to a shared Parts
Catalog — reference specs like filters and oil types/capacities, each with
alternate part numbers — so one catalog entry (e.g. "Oil Filter: PN-12345")
can be reused, and updated, across every equipment item that uses it.
Supports multiple logins.

Parts can also be given a real physical location in the parts warehouse —
picked from an Aisle/Bank/Shelf list rather than typed free text — and a
part's detail page then renders an actual floor plan of the warehouse with
that exact shelf highlighted, plus a side view of the shelving unit
highlighting which shelf. See **Where a part lives** under
[What's included](#6-whats-included) below.

> **This is built around one specific site.** The warehouse support isn't
> generic: `app/warehouse.py` hard-codes two real rooms ("GM-Down" and
> "GM-Up" — the downstairs and upstairs parts rooms at one facility), with
> wall outlines, doors, and shelf positions measured from that building's
> actual floor plan, and the Aisle/Bank/Shelf numbering reflects how those
> shelves are physically labeled. The Parts Catalog's stock lookups
> (Bytown Diesel and NAPA ProLink) are likewise specific to the suppliers
> used there. If you want to use EsoFleet for your own shop, expect to
> replace the rooms in `warehouse.py` with your own layout (see
> NOTES.md's *Warehouse layout and floor plan rendering* section for how
> that data is structured), and to swap or drop the supplier lookups. The
> rest of the app — equipment, the shared Parts Catalog, maintenance
> records, multiple logins — is not site-specific. If you'd rather not map
> out a floor plan at all, a part's location can simply be set to
> **Custom** free text and the floor plan features go unused.

Required/scheduled maintenance (due dates, overdue/due-soon tracking) is on
hold for now; the current focus is this persistent reference info. The
underlying maintenance-records log and due-date fields still exist in the
code and database for when that work resumes.

This is a proof-of-concept meant to run locally first. It uses SQLite, so
there's no separate database server to set up.

See [NOTES.md](NOTES.md) for the *why* behind decisions that aren't obvious
from the code alone — read that first if you're picking this project up
fresh, on a new machine or otherwise.

## 1. Requirements

- Python 3.9+ (tested on 3.12)
- pip

## 2. Setup

From the `EsoFleet` folder:

**Windows (PowerShell):**
```powershell
python -m venv venv
venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**Linux / macOS:**
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## 3. Initialize the database

This creates the SQLite database and any tables/indexes that don't exist
yet. It's safe to re-run any time, including against a database you've
already been using — it never drops a table or touches existing rows, so
pulling in a newer version of the app won't wipe your data.

```bash
# Windows
set FLASK_APP=run.py
python -m flask init-db

# Linux/macOS
export FLASK_APP=run.py
python -m flask init-db
```

### Optional: load sample data to try it out
```bash
python -m flask seed-db
```
This creates 3 sample items — a power tool, a pickup truck, and a piece of
heavy equipment — and an admin login:
- **Username:** `admin`
- **Password:** `changeme123`

If you'd rather start empty and add your first admin user yourself, skip
`seed-db` and see step 5 below.

## 4. Run it

```bash
python run.py
```

Then open **http://127.0.0.1:5000** in your browser. If you used `seed-db`,
log in with `admin` / `changeme123` — **change this password immediately**
using the **Password** link at the bottom of the sidebar.

## 5. Creating your first user without sample data

If you skipped `seed-db`, there's no login yet. The quickest way to create
one is a short Python snippet:

```bash
python -c "
from app import create_app
from app.db import get_db
from werkzeug.security import generate_password_hash

app = create_app()
with app.app_context():
    db = get_db()
    db.execute(
        'INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)',
        ('admin', generate_password_hash('CHANGE-THIS-PASSWORD'), 'admin')
    )
    db.commit()
    print('Created admin user.')
"
```

Once you're logged in as an admin, you can add further users from the
**Users** page in the sidebar — no command line needed after that.

## 6. What's included

- **Dashboard** — equipment counts by status, plus a sortable table of all
  equipment (click any column header to sort by it, click again to reverse).
- **Equipment** — searchable, filterable list; add/edit/remove; unit number
  and serial number are checked for duplicates. Only **unit number, equipment
  type, make, model, status, and meter** are required on every item; the
  rest is opt-in per unit, added and removed from the Edit Equipment screen
  the way custom fields work — a field only shows up on the form and detail
  page once you've added it:
  - an **equipment type** (Automotive, Pickup Truck, Heavy Truck, Trailer,
    Heavy Equipment, Light Equipment, Generator, Boat, Small Tool — this
    list is just a starting point and easy to extend in
    `app/routers/equipment.py` since it isn't enforced by the database) —
    required;
  - a **meter type** (kilometers, hours, or miles — kilometers is the
    default) so road vehicles track distance, power tools and heavy
    equipment can track hours, and the occasional item can still use miles —
    required (leave the reading at 0 for anything that isn't really metered);
  - optional built-in fields: **Year, Serial number, License plate, Fuel
    type, Assigned to, Notes** — each is its own on/off toggle per unit
    (an "Additional fields" panel on the Edit Equipment screen lets you add
    one, or remove one — which also clears its value);
  - any number of **custom fields** (label + value, e.g. "Gross Vehicle
    Weight" or "Snowplow Capable") for anything the built-in fields don't
    cover — add, edit, or remove them from the same screen; they show up
    alongside the built-in fields on the item's detail page.
- **Retired Units** — set a unit's status to **Retired** to take it out of
  the dashboard, Equipment list and table, CSV export, and Parts List / Parts
  Catalog unit counts without deleting it. Retired units, with the filters
  they were linked to, are listed on the Retired Units page at the bottom of
  the sidebar; a part's detail page still lists them, marked "(retired)".
- **Equipment detail** — opens with a **Maintenance Summary**: one line per
  linked part or spec, e.g. "Oil filter: PH10890 – Aisle 04, Bank A, Shelf 2"
  or "Engine oil: 15W-40 – 16.1 L" (primary part number plus where it's
  shelved, or the quantity this unit takes). Each linked part has a **hand** icon
  beside it that grabs it for your pick list (in the quantity this unit takes). Below that, a small left-hand
  nav jumps between its three sections:
  - **Equipment Info** — the fields above, plus a meter history chart and
    log (every recorded reading is timestamped; the date defaults to today
    but is editable so a reading can be backdated — the equipment's current
    meter value always reflects whichever logged reading is chronologically
    most recent, regardless of entry order);
  - **Maintenance Info** — catalog items linked to this equipment item,
    grouped by category, shown as collapsible sections you expand in
    place (click the part's name to open its own page; click anywhere
    else on the row to expand or collapse it): each item shows its primary value (e.g. "Oil Filter: PN-12345")
    and, expanded further, an optional **quantity + unit of measure on
    this unit** (decimals allowed — "2" filters, "5.7 liters" of oil,
    "1.25 lb" of refrigerant) plus any alternate part numbers/specs.
    Quantity lives on the link, not the catalog item, so the same "Oil
    Filter" can be ×1 on one truck and ×2 on another. "+ Link item" lets
    you attach an existing catalog item or create a new one on the spot
    (with its own optional quantity/unit); "Unlink" removes it from just
    this equipment item, leaving the catalog entry (and its links to
    other equipment) intact. Right below the catalog links, in the same
    list, you can also add label/value/quantity/unit specs that genuinely
    aren't meant to be shared (e.g. this particular truck's oil capacity) —
    added, edited, and removed the same way custom fields are, but
    scoped to just this one item;
  - **Maintenance History** — the service log below.
- **Parts Catalog** (its own page, in the sidebar) — the shared catalog
  behind Maintenance Info: categories, items, and alternates, independent
  of any one equipment item, so it can be browsed or extended on its own
  and reused across the fleet. Editing an item or its alternates here (or
  from any equipment item's Maintenance Info) applies everywhere it's
  linked. Click a part's name to open its own page; click anywhere else
  on its row to expand or collapse it.
  - **Where a part lives** — a catalog item's Location field is either a
    warehouse shelf position (Aisle → Bank → Shelf, picked from dropdowns)
    or free-form text for anything outside the warehouse (another
    building, a vendor, etc.). A warehouse position is stored two ways: a
    human-readable string ("Aisle 07, Bank B, Shelf 4") and a
    machine-sortable code ("gm_down-07-B-4"). When a part has a warehouse
    position, its detail page renders an actual floor plan of the room
    with that exact bank highlighted, plus a side view of the shelving
    unit highlighting which shelf — click either to expand it full-size.
    The floor plan is generated as plain SVG on the server from the real
    building layout (`app/warehouse.py`, `app/floorplan.py`) — no images,
    nothing to cache, effectively free to render. Only one room
    (`GM-Down`) has a floor plan defined today; `GM-Up` (the upstairs
    floor, aisles numbered from 20) is registered but still empty. Adding
    a room is just an entry in `warehouse.py`'s `ROOMS`, not a rewrite —
    see NOTES.md.
- **Maintenance records** — a service history log (date, type, cost, meter
  reading, next due date/meter reading, performed by). Logging a record
  also feeds its meter reading into the equipment's meter history. The
  next-due fields are captured but not currently used to flag anything —
  see the note above about scheduled maintenance being on hold.
- **Suppliers** — a "Rolodex" of who to call for parts, service and
  support. Each supplier has a company name, one or more categories (Parts,
  Filters, Tires, Dealer, Glass, Hydraulics, Towing, Fuel, Fabrication,
  Other — the list is editable from the **Categories** button), our account
  number with them, main phone, email, website, address, hours, notes, the
  brands/lines they carry (free-text tags like Baldwin, Donaldson,
  Fleetguard) and any number of contacts (name, role, direct phone, cell,
  email, notes). The list is sorted A–Z and searches company, contact name,
  brand and category, with a category filter. Phone numbers and emails are
  tap-to-call / tap-to-email links, and the pages are laid out for a phone.
  Suppliers are never deleted, only marked inactive (hidden from the list
  by default, still on file); each one records who last edited it and
  when. Editing needs the **Add & edit suppliers** permission (given to
  editors by default; viewers are read-only).
- **Meters** — rapid meter entry for a stack of paper trip forms: type the
  unit number, Tab, the reading, Enter, and it's ready for the next one. The
  date starts on yesterday and stays on whatever you change it to. Readings
  that look like a typo (lower than the last one, or an impossible jump) are
  questioned before saving, and each one saved can be undone from the list
  underneath. Needs the **Add & edit equipment** permission.
- **Pick List** — everyone's own "shopping cart" of parts to pull. Add parts
  with the **hand** icon beside each part number on the Parts List, the **+ Pick list**
  button (with a quantity) on a part's page, or **+ All to pick list** on a
  unit's Maintenance Info (that unit's parts, in the quantity it takes).
  The Pick List page shows just part number, location and quantity, sorted
  by shelf so you can walk it in order, and prints cleanly. Every row has a
  checkbox (ticked by default); **Subtract Selected From Inventory** (needs
  the stock-count permission) subtracts each ticked quantity from the part's
  count on hand and takes those parts off the list, while **Clear List**
  empties the whole list without touching stock. Counts never go below zero,
  and parts that were never counted are left alone.
- **Reports** — anyone can send a problem or request to the admins ("this
  filter is wrong", "order more of these") with **Report a problem** on a
  part or unit page, or from the Reports page. Admins get a red count in the
  nav and can mark each one resolved with an optional reply; the sender sees
  the reply under Reports → Resolved.
- **Password** (sidebar footer, everyone) — change your own password; it asks
  for the current one first.
- **Comments** — every part page and unit page has a Comments section where
  anyone signed in can leave a note for everyone else ("use a strap wrench on
  this one", "the filter's behind the battery box"). Newest first, with who
  wrote it and when. You can edit or delete your own; admins can delete
  anyone's. On a unit page, the left-hand nav shows how many there are.
  Each new comment also lands in the admins' **Reports** inbox as a "New
  comment" (counted in the red nav badge) with a link straight to it; an
  admin clears it with **Mark seen**. Admins' own comments don't notify.
- **Users (admin only)** — add/remove logins, reset passwords, and set each
  user's role. A user's role decides what they can do (add/edit/delete/import
  equipment, parts, maintenance, and stock counts), and an admin can tick those
  permissions per role on the **Roles & permissions** tab, add custom roles, or
  give one user an exception (allow or deny) on their own page. Everyone signed
  in can view everything; the built-in `admin` role always has full access.
- **Backup (admin only)** — a tab next to Users and Roles. Download the whole
  database as a `.sqlite` file (a consistent copy, safe to take while people
  are using the app), export every table as CSVs in a ZIP for Excel
  (password hashes left out), or save a snapshot on the server in
  `instance/backups/` before a risky change. Restoring is a manual
  stop-the-server, swap-the-file step on purpose; the page explains how.
- **Claude connector** — add EsoFleet to Claude as a custom connector at
  `https://<your site>/mcp` and look up or change units and parts from any
  Claude chat. Claude signs in as an EsoFleet user (OAuth, with that user's
  permissions), every change is previewed before it saves, and a backup
  snapshot is taken first. The **Claude** link in the header lists and ends
  connections. See [docs/claude-connector.md](docs/claude-connector.md).

## 7. Notes on this being a proof of concept

- **Secret key:** the app uses a default `SECRET_KEY` for local testing.
  Before running this anywhere besides your own machine — including
  sharing it with trusted users over Tailscale — set the
  `FLEET_SECRET_KEY` environment variable to a random value.
- **Debug mode is off by default.** The Werkzeug interactive debugger it
  enables lets anyone who can reach an unhandled exception run arbitrary
  Python, which is fine on localhost but not once anyone else can reach
  the app. Opt in for local development only with `FLASK_DEBUG=1 python
  run.py` (PowerShell: `$env:FLASK_DEBUG=1; python run.py`).
- **Dev server:** `python run.py` runs Flask's built-in development server,
  which is fine for local testing or a handful of trusted users (e.g. over
  Tailscale) but isn't hardened for the open internet. If you ever want it
  properly production-grade, it should run behind a real WSGI server
  (e.g. gunicorn) instead.
- **Database file** lives at `instance/fleet.sqlite`. Back it up before any
  risky changes (Users → Backup does this from the browser) — there's no undo for deletions yet.
- **Schema changes are additive.** `schema.sql` only ever creates tables
  (`CREATE TABLE IF NOT EXISTS`); anything that can't be expressed that way
  (e.g. replacing an old table with a new one) goes through a small,
  one-off migration step in `db.py`'s `_migrate()`, written so it's safe to
  run repeatedly and never discards data that might be real. If a future
  change needs to add a column to an existing table, that'll need its own
  `ALTER TABLE` step there too — `CREATE TABLE IF NOT EXISTS` alone won't
  add columns to a table that already exists.
- **No email/SMS alerts, and no "forgot password" flow yet** — users can
  change their own password, and admins can reset anyone's from the Users
  page, but a locked-out user has to ask an admin. These are natural next
  steps once the core shape feels right.

## 8. Project structure

```
EsoFleet/
  app/
    __init__.py        # app factory
    db.py              # database connection + CLI commands
    schema.sql         # table definitions
    seed.py            # sample data generator
    warehouse.py       # canonical warehouse room/aisle/bank layout + location codes
    floorplan.py       # renders warehouse.py's layout as inline SVG
    oauth.py           # OAuth sign-in for the Claude connector
    mcp_server.py      # /mcp endpoint for the Claude connector
    mcp_tools.py       # the connector's look-up and change tools
    routers/           # route handlers (auth, backup, catalog, comments, dashboard, equipment, maintenance, picklist, reports, suppliers, users)
    templates/         # Jinja2 HTML templates
    static/css/        # stylesheet
  tests/               # pytest suite (pip install -r requirements-dev.txt, then: python -m pytest)
  run.py               # entry point
  requirements.txt
```
