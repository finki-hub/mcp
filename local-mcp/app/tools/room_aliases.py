import re
from typing import Final

import httpx

from app.utils.http_client import get_directus_items
from app.utils.query_matcher import transliterate_and_normalize

# The schedules of exams and classes write some rooms unlike their doors: "лаб.
# 200a" is 200аб and "200ц" is 200в. Students ask by what the schedule says.
_PREFIX_RE: Final = re.compile(r"^(?:лабораторија|лаб|lab)[\s.]*", re.IGNORECASE)
_SEPARATORS_RE: Final = re.compile(r"[\s._-]+")


def _key(name: str) -> str:
    bare = _PREFIX_RE.sub("", name.strip())
    return _SEPARATORS_RE.sub("", transliterate_and_normalize(bare))


def room_of_alias(query: str) -> tuple[str, str] | None:
    """The name and building of the one room that schedules call so."""
    asked = _key(query)
    if not asked:
        return None
    try:
        rows = get_directus_items(
            "room_aliases", {"fields": "name,room.name,room.location", "limit": -1}
        )
    except httpx.HTTPError, ValueError:
        return None
    rooms = {
        (row["room"]["name"].strip(), (row["room"].get("location") or "").strip())
        for row in rows
        if isinstance(row.get("room"), dict) and _key(row["name"]) == asked
    }
    return rooms.pop() if len(rooms) == 1 else None
