"""Separator-insensitive search for server-side (SQL) filters.

Same rule as app/static/js/search.js: stored values keep their dashes and
spaces exactly as typed, but a search ignores anything that isn't a letter
or digit, so "BD103SS", "BD103-SS" and "bd103 ss" all find the same rows.
"""
import re

_SEPARATORS = re.compile(r"[\W_]+")


def fold(text):
    """Lowercase and strip everything but letters and digits."""
    if text is None:
        return ""
    return _SEPARATORS.sub("", str(text).lower())


def register(db):
    """Make fold() callable from SQL as search_fold(x)."""
    db.create_function("search_fold", 1, fold, deterministic=True)


def match(expr, q):
    """SQL condition + params: `expr` contains `q`, literally or ignoring
    separators. `expr` must be a trusted column expression, never user input."""
    params = [f"%{q}%"]
    sql = f"{expr} LIKE ?"
    folded = fold(q)
    if folded:
        sql = f"({sql} OR search_fold({expr}) LIKE ?)"
        params.append(f"%{folded}%")
    return sql, params


def match_any(exprs, q):
    """OR of match() over several column expressions."""
    parts, params = [], []
    for expr in exprs:
        sql, p = match(expr, q)
        parts.append(sql)
        params += p
    return "(" + " OR ".join(parts) + ")", params


def part_number_matches(db, value, exclude_item_id=None, exclude_alternate_id=None):
    """Catalog part numbers (primary values and alternates) that are the same
    as `value` once separators are ignored -- e.g. "BD103SS" vs "BD103-SS".

    Used to warn before a near-duplicate gets saved. `exclude_item_id` skips
    that item's own primary value (editing it); `exclude_alternate_id` skips
    that alternate row (editing it). Returns dicts, primaries first."""
    key = fold(value)
    if not key:
        return []
    rows = db.execute(
        """SELECT i.id AS item_id, i.label AS label, c.name AS category,
                  i.value AS matched, 'primary' AS kind, NULL AS brand
           FROM catalog_items i JOIN catalog_categories c ON c.id = i.category_id
           WHERE search_fold(i.value) = ? AND i.id IS NOT ?
           UNION ALL
           SELECT i.id, i.label, c.name, a.value, 'alternate', a.notes
           FROM catalog_item_alternates a
           JOIN catalog_items i ON i.id = a.catalog_item_id
           JOIN catalog_categories c ON c.id = i.category_id
           WHERE search_fold(a.value) = ? AND a.id IS NOT ?
           ORDER BY 5 DESC, 3, 2""",
        (key, exclude_item_id, key, exclude_alternate_id),
    ).fetchall()
    return [dict(r) for r in rows]


def describe_match(match, context_item_id=None):
    """One-line, human description of a part_number_matches() entry."""
    if context_item_id is not None and match["item_id"] == context_item_id:
        where = "this item"
    else:
        where = f"{match['label']} ({match['category']})"
    if match["kind"] == "primary":
        return f"{match['matched']} — main part number of {where}"
    brand = f"{match['brand']} " if match["brand"] else ""
    return f"{match['matched']} — {brand}alternate on {where}"


def duplicate_warning(db, value, context_item_id=None, **exclude):
    """Flash-ready warning text if `value` looks like an existing part
    number, else None. Saving still goes ahead -- this is a heads-up."""
    matches = part_number_matches(db, value, **exclude)
    if not matches:
        return None
    listed = "; ".join(describe_match(m, context_item_id) for m in matches[:5])
    more = f" (and {len(matches) - 5} more)" if len(matches) > 5 else ""
    return (
        f"Heads up: “{value}” looks like a part number already in the catalog, "
        f"ignoring dashes/spaces: {listed}{more}. If it's the same part, "
        "consider merging instead of keeping both."
    )
