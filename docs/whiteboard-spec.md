# The Whiteboard — Shop Job Board (EsoFleet feature spec)

Status: ready for prototype, 2026-12-07. Prototype to be built in local Claude Code in the EsoFleet repo (steveeso/esofleet).

## DRIVING PHILOSOPHY — speed and usability over permanence
Set by Steve 2026-12-07, stands until he says otherwise.
The Whiteboard only works if people actually use it, so it has to be as quick as grabbing a marker. Detailed record keeping already lives elsewhere (email, filing cabinets, other software) — this is not a records system. The UX should be as unobtrusive as possible, with as few clicks as possible to get to what you need.
**Don't be a slave to the old wall boards — make it better.** The photos are reference for how the shop works, not a template to copy.
Design rules that follow from it:
- **Five primary fields:** Unit #, Job Description, Status, Mechanic, Date. Everything else is secondary and lives off the main view.
  - **Change (Steve, 2026-12-08):** the Date field and everything overdue (red rows, the TV's overdue count, pinning late jobs to the top of TV pages) are retired. Each job shows a small, muted "5 days open" from when it was added instead (board: in the job's footer line; TV: a narrow "Open" column, "5d"). Dates already typed stay in the database, unseen. Parts ETA is unchanged, including turning red when late. The Date notes below are kept as history.
- **No blocking prompts or confirmation dialogs** on everyday actions. Never make someone fill something in to move on.
- **Fewest taps wins** when a feature trades usability against data quality or history.
- **History is a free by-product, never a chore.** Timestamps/who-changed-it are captured silently; nothing asks the user for extra information for the record's sake.
- **Live, no Save/Submit/Post buttons anywhere** (see Live saving below). Get interrupted mid-sentence and the half-sentence is still posted.
- **Edit in place.** No edit mode.
- **Undo instead of "Are you sure?"** everywhere. Exception (Steve, 2026-12-07, from testing): marking a job Done takes a second tap on the same button ("Done" → "Done?"), because one tap was too easy to hit by accident. Still no dialog, and Undo still follows. The button reads "Complete" ("Complete" → "Complete?"), not "Done" (Steve, 2026-12-08): "Done" read like "I'm done typing this note". Same on shop notes; the sketch pad's button is "Close".
- **Smart defaults** so the common case needs no input.
- **Nothing buried in menus.** Everyday actions live on the row.
- When in doubt, leave it out of v1.

## PROTOTYPE SCOPE (stage 1) — build this first
1. **Board view** — rows with the five primary fields, automatic colour coding, live saving, one-tap Done with Undo, jobs for the same unit grouped
2. **Job detail page** — fields editable in place, checklist items with tap-to-strike, Reported by (+contact), Vendor, notes log, optional "what was done"
3. **Shop notes panel** — single-line notes and titled lists with strikeable items, For: tag, Done/dismiss
4. **Out of Service panel** — driven by unit status, days down, sorted Critical first
5. **TV mode** — kiosk route, auto-fit, page rotation of job rows only, fixed side column, pinned header counts
6. **Phone view** — installable PWA opening to the board, search by unit number / Common Name / alias, big "+"
7. **Status admin screen** — add / rename / reorder / colour / remove statuses (removing moves its jobs; Undo), pick which one new jobs start at and which ask for a Parts ETA
8. **Minimal unit-record additions** (needed by the board): Common Name + aliases, Priority (Critical/High/Standard), unit Status (In Service / In Service - Repair Required / Out of Service / Retired) + date status last changed. Full migration of existing status values is a separate task — not part of the prototype

**Not in the prototype:** scribble pad, handwriting recognition, grid dashboard tie-in, service-history feed, parts/stores tie-in, PIN quick-switch, robust offline queueing beyond basic retry.

**Prototype defaults for open questions** (easy to change later):
- Ambiguous numeric dates (12/10) → read as **month/day**; the inline preview exposes wrong guesses
- Logins → **individual accounts** using EsoFleet's existing users (gives who-changed-what for free); TV uses its own always-signed-in account
- "Tagged out of service" → **EsoFleet unit status = Out of Service**

## Board row — the five primary fields
| Field | Behaviour |
|---|---|
| Unit # | Type-ahead pick from EsoFleet units. Matches unit number (leading zeros ignored: 046 = 46), Common Name and its aliases ("ladder", "vac", "sweeper" all work — see field-model-decisions.md). Shows unit number + Common Name if set (e.g. "806 · Ladder 6") with year/make/model pulled from EsoFleet — never typed. Free-text label allowed for non-unit jobs ("Shop", "FLO cabinet") |
| Job Description | The problem / work to be done. One line or several; each line can be struck off with a tap (see Job items). First line(s) show on the board |
| Status | One-tap pick from an admin-managed list (see below), colour-coded. Parts progress is tracked here (no separate parts column) |
| Mechanic | Pick from users; shows as initials on the board; may allow more than one |
| Date | One date field: next-update ETA for open problems, or appointment date for booked work (vendor drop-offs, scheduled inspections). Entered and displayed as below; row turns red when overdue |
- Multiple jobs for the same unit are grouped together

## Colour coding — automatic, not hand-picked
The old boards had no colour meaning (whatever markers were handy). In the app, colour is driven by data the app already has, so it always means the same thing and costs zero taps:
- **Status colour** — each status in the admin list carries a colour; the row's status chip uses it
- **Overdue = red** — when a row's Date has passed, the row flags red
- **Unit priority marker** — Critical / High / Standard from the unit record (field-model-decisions.md) shown as its own small marker (e.g. icon or edge bar), deliberately *not* another traffic-light colour, so a down Critical unit stands out
- **Out-of-service marker** — a job row whose unit is tagged Out of Service carries a small OOS tag
- No manual colour picker. If more is needed later, the one allowed manual control is a single one-tap **Urgent** flag

## Job items (lightweight checklist inside the description)
Seen on every wall board: one unit often has a list of things wrong.
- Each line of the description is an item; tap to strike through, tap again to un-strike
- Job stays on the board until marked Done; row can show "3 of 8 done"
- Single-line jobs look and behave like a plain description — no extra UI

## Secondary fields (detail page only — never on the board/TV)
| Field | Behaviour |
|---|---|
| Reported by (operator) | Who made the complaint, so a mechanic with questions can track them down. Optional. Free text with type-ahead from previous names (operators generally aren't EsoFleet users). Optional contact (phone/ext/crew). Never prompted |
| Vendor | Optional outside shop/vendor (e.g. Kal Tire), type-ahead from previous entries |
| Notes log | Optional running notes, live, stamped with who + when |
| Scribble pad | Sketches / handwriting saved as ink (see roadmap) — not in prototype |

## Statuses
Admin-editable list (add / rename / reorder / colour) — not hard-coded. Starting list, in workflow order:
1. Needs Diagnosis
2. Waiting on Repair
3. Needs Parts Ordered
4. Waiting on Parts
5. Parts Here

No "In Progress" status — the shop doesn't update the board while wrenching. More statuses will likely be added later.

## Dates — entry and display
**Stored** as ISO (2026-12-07) — always. **Displayed** in a friendly, readable form (decided 2026-12-07: more readable for most people than YYYY-MM-DD).

Display rules (board, TV, phone):
| When | Shows |
|---|---|
| Today / tomorrow | **Today**, **Tomorrow** |
| Within the next 6 days | Weekday: **Thu** |
| Later this year | **Mon Dec 14** |
| Different year | **Tue Jan 5, 2027** (full four-digit year — a two-digit "26" reads like a day of the month) |
| Overdue | **Dec 1 (6 days ago)** in red |
- Tap a date to see the exact ISO date (2026-12-10)
- Per-user preference to show ISO everywhere for those who want it (Steve)
- Same friendly rules apply to "days down" in the Out of Service panel and timestamps on notes ("Mon 7:40am")

Entry:
- Accepts anything typed: "Thu", "tomorrow", "Dec 12", "next week", "2026-12-12"
- Interpreted date shown inline as you type in the friendly form plus ISO ("→ Thu Dec 10 · 2026-12-10") — not a confirmation step; makes a wrong guess on ambiguous input (12/10) obvious immediately
- Ambiguous numeric dates default to month/day
- Unparseable text is kept as-is; that row simply can't flag overdue
- Quick-tap buttons: Today / Tomorrow / +3 days / +1 week

## Out of Service panel (corner of the board)
Requested by Steve 2026-12-07: a spot in the corner listing equipment currently tagged out of service.
- **Driven by the unit record**, not typed on the board: lists every unit whose EsoFleet status is **Out of Service** (field-model-decisions.md). One source of truth — the grid dashboard, unit pages and this panel always agree
- Each entry: unit number + Common Name (e.g. "806 · Ladder 6"), **days down** (counted automatically from when the status was set), and the status of its open Whiteboard job if there is one ("Waiting on Parts") — that's the "why" without anyone writing it twice
- Sorted Critical units first, then longest down
- Tap an entry → the unit's open job (or the unit record if no job)
- Tagging a unit out / back in: one tap from the panel ("+ Tag out" → pick unit; tap an entry → "Back in service") or from the unit record. Never prompted from job actions — opening or finishing a job does not ask about unit status
- Always visible on the TV (does not page), alongside the shop notes panel; on phones, a collapsible strip at the top of the board
- Shows "All units in service" when empty

## Live saving
- Text saves as you type: ~1 s after you stop, and immediately on tap-away, phone lock or app switch
- Half-finished text is posted as-is ("Hyd leak at boo") and can be finished later by anyone
- A brand-new entry that is still completely empty is discarded (no blank rows from an accidental "+"); one character makes it real
- Applies to jobs, items, notes and shop notes alike; a note keeps the timestamp of when it was started
- Offline-tolerant: if signal/wifi drops, edits are held on the device and sent when the connection returns — nothing typed is lost (prototype: basic retry; full offline queue later)
- Simultaneous edits to the same field: last write wins
- Other screens (TV, other phones) update live without refresh

## Login (stays — but out of the way)
- Individual accounts on EsoFleet's existing user system
- Long-lived "remember me" sessions on phones (e.g. ~90 days or until logout)
- Installable to the phone home screen (PWA) — opens straight to the board
- TV: its own account, signed in once, displays indefinitely
- Optional later: quick name + 4-digit PIN switch for a shared shop tablet

## Tap budget (every screen measured against this)
| Action | Target |
|---|---|
| Check the board | 0 taps (TV); phone: tap icon → board is home screen |
| Change status | 2 taps (tap status → pick) |
| Push date | 2 taps (tap date → "+3 days") |
| Strike off one item | 1 tap |
| Mark job done | 2 taps on the same button ("Done" → "Done?"), then a few-seconds Undo toast |
| Add a job | Start typing in the empty row always at the top of the board, like the clear space on a real whiteboard → type/pick unit → type problem. No save step. (Status defaults to Needs Diagnosis, mechanic blank.) "+ Job" just jumps to that row |
| Post a shop note | "+ Note" → type. No post step |
| Tag a unit out of service | "+ Tag out" → pick unit |
| Put a unit back in service | tap its OOS entry → "Back in service" (with Undo) |

## Decision: part of EsoFleet
Built as its own module inside EsoFleet (own tables, own section), not a separate app.
- Most jobs tie to a unit → one tap to the unit's records (filters, fluids, stores locations)
- Reuses existing login, users, hosting
- Kept self-contained so it could be split out later if ever needed
- Depends on unit-record fields from field-model-decisions.md: Common Name + aliases, Priority (criticality), Status (In Service / In Service - Repair Required / Out of Service / Retired) with the date it last changed

## Users
- All mechanics read and update it (phones/tablets + shop TV)
- Big touch targets, pick-lists over typing
- Changes silently stamped with who + when

## Job detail page (tap a row)
- The five primary fields, editable in place
- Items (tap to strike)
- Secondary fields: Reported by, Vendor, notes log (scribble pad later)
- Done button

## Finishing a job
- **Done** (two taps on the same button, see Tap budget), with a brief Undo. Job leaves the board. No required summary, no prompts.
- Optional "what was done" box available but never required.
- Finished jobs drop into a simple searchable list automatically. Not intended as the official service record.
- Feeding unit service history: deferred / optional — only if it can happen with zero extra effort.

## Shop notes panel (generic notes)
For supply reminders ("order more 15W-40"), vendor contacts, follow-ups, ideas, and short lists ("Ventrac parts to order: turbo kit, turn signals (209), ignition key switch").
- Panel on the TV that stays fixed while job pages rotate
- A note is a single line or a titled list; list items strike through with one tap
- Live immediately, auto-stamped with author + time
- Optional "For:" tag — Day Shift / Afternoon Shift / Everyone / a person
- One-tap "Done" / dismiss
- Optional auto-expiry for temporary notices
- Later: convert a note or list item into a job

## Shop TV display
- Read-only, live-updating kiosk view, big text, always signed in
- Layout: job rows (main area) + fixed side column with the **Out of Service panel** (top corner) and **shop notes panel** below it
- Load ranges from ~10 to ~80 jobs
- Auto-fit: everything on one screen with large text when it fits; text shrinks to a readable minimum as the list grows
- Beyond that: paged rotation (~15 s per page, "Page 2 of 5"), not smooth scrolling — only the job rows page; the side column stays put
- Pinned header: per-status counts + overdue count + out-of-service count; overdue rows pinned to the top of every page
- If touch-capable: a tap pauses rotation; resumes after ~1 min idle

## Phone / tablet view
- Board is the home screen when opened from the home-screen icon
- Out of Service strip at the top (collapsible)
- Full scrolling list, no paging
- Search by unit number or Common Name / alias, filter by status / mechanic
- Big "+" for add job / add note

## Touch / dry-erase roadmap
- Design every view touch-first so a touch TV (smartboard or touch-overlay frame) works with no app changes
- Stage 1 (prototype): see Prototype Scope above
- Stage 1.5: per-job scribble pad saved as ink/image (no OCR) — sketching seen on the real board
- Stage 3: handwriting recognition (e.g. AI vision transcription) — only once ink usage proves worthwhile

## Reference: what the old wall boards showed (not a template)
Three photographed layouts (job rows with Unit/Work/Status/Parts In; job rows with Unit/Description/Pt Rec'd/ETA/Notes; per-unit blocks with printed yellow unit cards for the fire apparatus). Useful observations:
- Optional structured columns (Pt Rec'd, ETA) went completely unfilled — status/parts/dates ended up written in the description
- Jobs are often lists of several items per unit
- Notes area used for supplies, contacts, follow-ups, parts-to-order lists
- Sketching happens
- Units identified by number + year/make + call sign ("Ladder 6", "Engine 8", "Med 1") → Common Name field
- Marker colours carried no meaning — just whatever markers were available

## Known Common Names (seed data)
805 Engine 5 · 806 Ladder 6 · 808 Engine 8 · 852 Med 1 · 025 Flusher Truck (alias Vac Truck) · 027 Sweeper

## Future ideas (not v1) — each must pass the speed-over-permanence test
- Parts-to-order lists tie-in with stores / parts data
- Unit-block view / department sections / pinned units (fire apparatus always shown) — parked; revisit only if the row view isn't enough
- One-tap Urgent flag — only if automatic colour coding proves not enough

### Tie-in with the colour-coded grid dashboard (Steve wants this eventually)
Assumes the grid shows unit tiles coloured by unit status (In Service green / In Service - Repair Required yellow / Out of Service red / Retired grey, per field-model-decisions.md) — to confirm with Steve.
- Open-job badge on each unit tile; tap tile → its open job(s)
- Tiles can show Common Name alongside the unit number
- The open job is the "why" behind a yellow/red tile
- The Out of Service panel is effectively the grid's red tiles as a list — same data
- The Whiteboard should not prompt mechanics to update unit status (no extra steps); tagging out/in is a deliberate one-tap action, never a prompt
- Maintenance Due flag could offer a one-tap "add to board" for a due PM
