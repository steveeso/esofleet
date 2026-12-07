"""Hand-drawn sketches on Whiteboard notes (job notes and shop notes).

A sketch is stored as its pen strokes, not as a picture, so it stays sharp
at any size (phone, PC, TV) and anyone can open it again to add to it:

    {"w": 1200, "h": 900,            # drawing area: landscape or portrait
     "g": 1,                         # faint graph lines on (optional)
     "s": [{"c": "#1B2430",          # pen colour
            "z": 6,                  # pen width
            "e": 1,                  # eraser stroke (optional)
            "p": [x, y, x, y, ...]}  # points, whole numbers
           ...]}
"""
import json
import re

SIZES = {(1200, 900), (900, 1200)}
COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
MAX_STROKES = 4000
MAX_POINTS = 150_000        # x,y pairs across the whole sketch
MAX_BYTES = 800_000


def clean_sketch(value):
    """A sketch as sent by a browser -> compact JSON to store, or None for
    "no sketch" (nothing drawn). Raises ValueError for anything malformed."""
    if value in (None, "", {}):
        return None
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise ValueError("not a sketch")
    w, h = value.get("w"), value.get("h")
    if (w, h) not in SIZES:
        raise ValueError("bad sketch size")
    strokes = value.get("s") or []
    if not isinstance(strokes, list) or len(strokes) > MAX_STROKES:
        raise ValueError("too many strokes")
    out, points = [], 0
    for s in strokes:
        if not isinstance(s, dict):
            raise ValueError("bad stroke")
        p = s.get("p")
        if not isinstance(p, list) or len(p) < 2 or len(p) % 2:
            continue
        try:
            p = [max(-50, min(int(round(v)), 1300)) for v in p]
            z = max(1, min(int(s.get("z") or 6), 80))
        except (TypeError, ValueError):
            raise ValueError("bad stroke")
        points += len(p) // 2
        stroke = {"z": z, "p": p}
        if s.get("e"):
            stroke["e"] = 1
        else:
            c = str(s.get("c") or "#1B2430")
            if not COLOR.match(c):
                raise ValueError("bad colour")
            stroke["c"] = c.upper()
        out.append(stroke)
    if points > MAX_POINTS:
        raise ValueError("sketch too big")
    if not any("e" not in s for s in out):
        return None   # nothing but eraser (or nothing at all): no sketch
    text = json.dumps({"w": w, "h": h, "g": 1 if value.get("g") else 0, "s": out}, separators=(",", ":"))
    if len(text) > MAX_BYTES:
        raise ValueError("sketch too big")
    return text


def sketch_json(stored):
    """Stored text -> object for the browser (None stays None)."""
    return json.loads(stored) if stored else None
