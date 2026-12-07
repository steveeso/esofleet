"""Short initials for each user, shown on the Whiteboard (mechanic chips, TV).

Everyone can pick their own 2-3 letters ("Eso", "Seb", "AB"); until they do,
they're made from the username."""
import re

ALLOWED = re.compile(r"^[A-Za-z0-9]{2,3}$")


def auto_initials(username):
    """"steve.eso" -> "SE", "Mike" -> "MI": first letter of each part if the
    name has separators, else its first two letters."""
    parts = [p for p in re.split(r"[\s._\-]+", username or "") if p]
    if len(parts) >= 2:
        return (parts[0][0] + parts[1][0]).upper()
    return (parts[0][:2] if parts else "?").upper()


def initials_for(user):
    """What the board shows for a users row (needs username and initials)."""
    try:
        chosen = user["initials"]
    except (IndexError, KeyError):
        chosen = None
    return chosen or auto_initials(user["username"])


def clean_initials(db, value, user_id):
    """Check initials someone typed for user_id. Returns (value, error):
    value is None to go back to the automatic ones. Kept as typed, so
    "Eso" stays "Eso". No two people may share initials."""
    value = (value or "").strip()
    if not value:
        return None, None
    if not ALLOWED.match(value):
        return None, "Initials are 2 or 3 letters or numbers, like AB or Seb."
    for other in db.execute("SELECT id, username, initials FROM users WHERE id != ?", (user_id,)):
        if initials_for(other).lower() == value.lower():
            return None, f"{other['username']} already uses {initials_for(other)}. Pick something else."
    return value, None
