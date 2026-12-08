"""Print a parts-room binder: one letter-size page per unit, in unit-number
order, with the unit number huge in the corners and the unit's filters
(part number, shelf location, alternate numbers) as the main content.

    python scripts/filter_binder.py path/to/fleet.sqlite -o binder.html
    python scripts/filter_binder.py path/to/fleet.sqlite -o test.html --units 027

Writes one self-contained HTML file. Open it in Chrome/Edge and print
(Letter, portrait, margins "Default", headers and footers off), or turn it
into a PDF with any headless Chromium. Standard library only, so it runs
with the app's Python or any other. Reads the database read-only.

Which parts count as filters: every part linked to the unit whose catalog
category is not in NON_FILTER_CATEGORIES (so Air, Air Inner, Fuel, Oil,
Hydraulic, Cabin, DEF, Breather, Transmission, Coolant, ...). Those
other categories (Fluids) go in the smaller "Service info" box instead.
Quantities are left out on purpose. Units with no filters linked are
skipped, as are retired units (unless --include-retired).
"""
import argparse
import html
import re
import sqlite3
import sys
from datetime import date

NON_FILTER_CATEGORIES = {"fluids"}
# Filter categories in the order a mechanic usually works through them;
# anything not listed follows, alphabetically.
CATEGORY_ORDER = [
    "oil", "fuel", "air", "air inner", "air, pre", "cabin", "hydraulic",
    "hydraulic pilot", "transmission", "coolant", "def", "breather", "axle", "water",
]
OEM_INFO_LABEL = "oem part number"
# "Engine oil", plus the older spellings still in some databases.
ENGINE_OIL_LABEL = re.compile(r"^(engine )?oil( capac\w*)?$", re.I)

STATUS_LABELS = {
    "active": "Active", "repair_required": "Repair required",
    "urgent_repair_required": "Urgent repair", "out_of_service": "Out of service",
    "retired": "Retired",
}


def esc(s):
    return html.escape("" if s is None else str(s))


def unit_sort_key(unit_number):
    """'027' < '27A' < '100' < 'SHOP': numbers by value, text after."""
    m = re.match(r"\s*(\d+)(.*)", unit_number or "")
    if m:
        return (0, int(m.group(1)), m.group(2).strip().lower())
    return (1, 0, (unit_number or "").lower())


def columns(db, table):
    return {r[1] for r in db.execute(f"PRAGMA table_info({table})")}


def table_exists(db, name):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def load_units(db, only_units, include_retired):
    eq_cols = columns(db, "equipment")
    rows = db.execute("SELECT * FROM equipment").fetchall()
    units = []
    for e in rows:
        if only_units and e["unit_number"] not in only_units:
            continue
        if e["status"] == "retired" and not include_retired and not only_units:
            continue
        units.append(e)
    units.sort(key=lambda e: unit_sort_key(e["unit_number"]))
    return units, eq_cols


def category_key(name):
    n = (name or "").strip().lower()
    return (CATEGORY_ORDER.index(n) if n in CATEGORY_ORDER else len(CATEGORY_ORDER), n)


def unit_data(db, e, has_comments):
    parts = db.execute(
        """SELECT ci.*, cc.name AS category
           FROM equipment_catalog_items x
           JOIN catalog_items ci ON ci.id = x.catalog_item_id
           JOIN catalog_categories cc ON cc.id = ci.category_id
           WHERE x.equipment_id = ?""",
        (e["id"],),
    ).fetchall()
    filters, fluids = [], []
    for p in parts:
        alts = db.execute(
            "SELECT value, notes FROM catalog_item_alternates WHERE catalog_item_id = ? "
            "ORDER BY sort_order, notes, value",
            (p["id"],),
        ).fetchall()
        target = fluids if (p["category"] or "").strip().lower() in NON_FILTER_CATEGORIES else filters
        target.append((p, alts))
    filters.sort(key=lambda pa: (category_key(pa[0]["category"]), pa[0]["sort_order"], pa[0]["value"] or ""))

    info = db.execute(
        "SELECT label, value, quantity, quantity_unit FROM equipment_info_items WHERE equipment_id = ? ORDER BY sort_order, id",
        (e["id"],),
    ).fetchall()
    info = [i for i in info if (i["label"] or "").strip().lower() != OEM_INFO_LABEL]
    custom = db.execute(
        "SELECT label, value FROM equipment_custom_fields WHERE equipment_id = ? ORDER BY sort_order, id",
        (e["id"],),
    ).fetchall()
    comments = []
    if has_comments:
        comments = db.execute(
            "SELECT body, created_by, created_at FROM comments WHERE equipment_id = ? ORDER BY created_at",
            (e["id"],),
        ).fetchall()
    return filters, fluids, info, custom, comments


def multiline(s):
    return "<br>".join(esc(line) for line in (s or "").replace("\r\n", "\n").split("\n"))


def alt_html(alts):
    if not alts:
        return '<div class="alts none">no alternates on file</div>'
    bits = []
    for a in alts:
        brand = (a["notes"] or "").strip()
        bits.append(
            f'<span class="alt">{f"<b>{esc(brand)}</b> " if brand else ""}{esc(a["value"])}</span>'
        )
    return f'<div class="alts">{"".join(bits)}</div>'


def render_unit(e, eq_cols, data):
    filters, fluids, info, custom, comments = data
    unit = esc(e["unit_number"])
    title_bits = [str(e["year"]) if e["year"] else "", e["make"] or "", e["model"] or ""]
    title = esc(" ".join(b for b in title_bits if b).strip())
    common = esc(e["common_name"]) if "common_name" in eq_cols and e["common_name"] else ""
    sub = esc(e["equipment_type"])
    status = e["status"] or ""
    status_tag = (
        f'<span class="status">{esc(STATUS_LABELS.get(status, status))}</span>'
        if status and status != "active" else ""
    )

    rows = []
    last_cat = None
    for p, alts in filters:
        cat = p["category"] or ""
        cat_cell = esc(cat) if cat != last_cat else ""
        last_cat = cat
        label = (p["label"] or "").strip()
        loc = (
            f'<div class="loc">{esc(p["location"])}</div>' if p["location"]
            else '<div class="loc missing">no location</div>'
        )
        note = f'<div class="pnote">{esc(p["notes"])}</div>' if p["notes"] else ""
        rows.append(
            f"""<tr class="{'newcat' if cat_cell else ''}">
              <td class="cat">{cat_cell}</td>
              <td class="pn"><div class="pnum">{esc(p["value"])}</div>
                  <div class="plabel">{esc(label)}</div>{alt_html(alts)}</td>
              <td class="where">{loc}{note}</td>
            </tr>"""
        )
    if not rows:
        rows.append('<tr><td colspan="3" class="nofilters">No filters linked to this unit in EsoFleet.</td></tr>')

    # Service info: unit facts, fluids, info items, custom fields.
    facts = []
    def fact(label, value):
        if value not in (None, ""):
            facts.append((label, value))
    fact("Serial / VIN", e["serial_number"])
    fact("Fuel", (e["fuel_type"] or "").capitalize() or None)
    engine = " ".join(
        x for x in [e["engine_size"] if "engine_size" in eq_cols else None,
                    e["engine_configuration"] if "engine_configuration" in eq_cols else None] if x
    )
    fact("Engine", engine or None)
    for p, _alts in fluids:
        fact(p["label"] or p["category"], p["value"])
    for c in custom:
        fact(c["label"], c["value"])
    for i in info:
        raw = (i["label"] or "").strip()
        label = raw if raw.lower() != "maintenance info" else ""
        qty = ""
        if i["quantity"] is not None:
            q = i["quantity"]
            qty = f"{int(q) if float(q).is_integer() else q}{(' ' + i['quantity_unit']) if i['quantity_unit'] else ''}"
        if ENGINE_OIL_LABEL.match(raw):
            # One "Engine oil" item: value = grade, quantity = capacity.
            fact("Oil type", i["value"] or None)
            fact("Oil capacity", qty or None)
            continue
        fact(label or "Info", " ".join(x for x in (qty, i["value"] or "") if x) or None)
    facts_html = "".join(
        f'<div class="fact"><span class="fl">{esc(l)}</span> {multiline(v)}</div>' for l, v in facts
    )

    notes_html = ""
    if e["notes"]:
        notes_html = f'<div class="box"><h3>Notes</h3><div class="notes">{multiline(e["notes"])}</div></div>'
    comments_html = ""
    if comments:
        items = "".join(
            f'<div class="comment">{multiline(c["body"])} <span class="by">({esc(c["created_by"] or "")}, {esc((c["created_at"] or "")[:10])})</span></div>'
            for c in comments
        )
        comments_html = f'<div class="box"><h3>Shop comments</h3>{items}</div>'

    return f"""
<section class="page">
  <div class="corner tl">{unit}</div>
  <div class="corner tr">{unit}</div>
  <div class="corner br">{unit}</div>
  <header>
    <div class="title">{title or "&nbsp;"}</div>
    <div class="subtitle">{common + " &middot; " if common else ""}{sub}{status_tag}</div>
  </header>
  <div class="body">
    <h2>Filters</h2>
    <table class="filters">
      <thead><tr><th>Type</th><th>Part number &amp; alternates</th><th>Location</th></tr></thead>
      <tbody>{"".join(rows)}</tbody>
    </table>
    <div class="lower">
      {f'<div class="box"><h3>Service info</h3>{facts_html}</div>' if facts_html else ""}
      {notes_html}
      {comments_html}
    </div>
  </div>
  <footer>Unit {unit} &middot; printed {date.today().isoformat()} from EsoFleet</footer>
</section>"""


CSS = """
@page { size: letter portrait; margin: 0; }
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body { font-family: "Segoe UI", "Helvetica Neue", Arial, sans-serif; color: #111;
       -webkit-print-color-adjust: exact; print-color-adjust: exact; }
.page { position: relative; width: 8.5in; height: 11in; overflow: hidden;
        page-break-after: always; break-after: page; padding: 0.45in 0.5in 0.5in 0.5in; }
.page:last-child { page-break-after: auto; break-after: auto; }
.corner { position: absolute; font-weight: 900; font-size: 64pt; line-height: 1;
          letter-spacing: -2px; font-variant-numeric: tabular-nums; }
.corner.tl { top: 0.35in; left: 0.5in; }
.corner.tr { top: 0.35in; right: 0.5in; }
.corner.br { bottom: 0.3in; right: 0.5in; }
header { margin: 0 auto; text-align: center; padding: 0.12in 1.9in 0; min-height: 1.05in; }
header .title { font-size: 17pt; font-weight: 700; line-height: 1.15; }
header .subtitle { font-size: 11pt; color: #444; margin-top: 3px; }
.status { margin-left: 8px; padding: 1px 6px; border: 1.5px solid #111; border-radius: 3px;
          font-size: 9pt; font-weight: 700; text-transform: uppercase; }
.body { border-top: 3px solid #111; padding-top: 6px; font-size: 10pt; }
h2 { font-size: 11pt; text-transform: uppercase; letter-spacing: 1px; margin: 2px 0 4px; }
h3 { font-size: 9pt; text-transform: uppercase; letter-spacing: 1px; margin: 0 0 3px; color: #333; }
table.filters { width: 100%; border-collapse: collapse; }
table.filters th { text-align: left; font-size: 8pt; text-transform: uppercase; color: #555;
                   border-bottom: 1px solid #999; padding: 2px 6px; }
table.filters td { vertical-align: top; padding: 5px 6px 6px; border-bottom: 1px solid #ddd; }
table.filters tr.newcat td { border-top: 1.5px solid #888; }
td.cat { width: 1.15in; font-weight: 700; font-size: 11pt; text-transform: uppercase; }
td.pn { }
td.where { width: 2.1in; }
.pnum { font-size: 19pt; font-weight: 800; line-height: 1.05; letter-spacing: 0.3px; }
.plabel { font-size: 8.5pt; color: #555; }
.alts { font-size: 9pt; color: #222; margin-top: 2px; line-height: 1.35; }
.alts.none { color: #888; font-style: italic; font-size: 8pt; }
.alt { display: inline-block; margin-right: 12px; white-space: nowrap; }
.alt b { font-weight: 600; color: #666; font-size: 8pt; text-transform: uppercase; }
.loc { font-size: 11pt; font-weight: 700; }
.loc.missing { color: #999; font-weight: 400; font-style: italic; font-size: 9pt; }
.pnote { margin-top: 2px; font-size: 9pt; padding: 0 4px; border: 1px solid #111;
         display: inline-block; border-radius: 2px; font-weight: 600; }
.nofilters { font-style: italic; color: #777; padding: 12px 6px; }
.lower { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
.box { flex: 1 1 3.4in; border: 1px solid #bbb; border-radius: 4px; padding: 6px 8px;
       font-size: 8.5pt; line-height: 1.35; }
.fact { margin-bottom: 2px; }
.fl { font-weight: 700; color: #444; }
.fl::after { content: ":"; }
.comment { margin-bottom: 3px; }
.by { color: #777; }
footer { position: absolute; bottom: 0.38in; left: 0.5in; font-size: 7.5pt; color: #888; }
@media screen { body { background: #888; } .page { background: #fff; margin: 0.3in auto; } }
"""

# Shrinks a page's body text until it fits, so one unit is always one page.
FIT_JS = """
function fitPages() {
  document.querySelectorAll('.page').forEach(function (page) {
    var body = page.querySelector('.body'), zoom = 1;
    body.style.zoom = '';
    function overflows() {
      var pr = page.getBoundingClientRect(), br = body.getBoundingClientRect();
      return br.bottom - pr.top > pr.height - 1.3 * 96;  // keep clear of the bottom-corner number
    }
    while (overflows() && zoom > 0.6) { zoom -= 0.025; body.style.zoom = zoom; }
  });
}
fitPages();
"""


def build(db_path, only_units=None, include_retired=False):
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    units, eq_cols = load_units(db, only_units, include_retired)
    if only_units:
        missing = set(only_units) - {u["unit_number"] for u in units}
        if missing:
            print("Not found: " + ", ".join(sorted(missing)), file=sys.stderr)
    has_comments = table_exists(db, "comments")
    pages = []
    for e in units:
        data = unit_data(db, e, has_comments)
        if not data[0] and not only_units:
            continue  # no filters linked: nothing to hang in the parts room
        pages.append(render_unit(e, eq_cols, data))
    return len(pages), f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>EsoFleet filter binder</title>
<style>{CSS}</style></head>
<body>{"".join(pages)}<script>{FIT_JS}</script></body></html>"""


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("database")
    ap.add_argument("-o", "--output", default="filter-binder.html")
    ap.add_argument("--units", nargs="*", help="only these unit numbers (e.g. 027 094)")
    ap.add_argument("--include-retired", action="store_true")
    args = ap.parse_args()
    n, doc = build(args.database, args.units, args.include_retired)
    with open(args.output, "w", encoding="utf-8") as f:
        f.write(doc)
    print(f"{n} page(s) -> {args.output}")


if __name__ == "__main__":
    main()
