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
