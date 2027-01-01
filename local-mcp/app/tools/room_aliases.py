import re
from functools import lru_cache
from typing import Final

import httpx

from app.utils.http_client import get_directus_items
from app.utils.query_matcher import transliterate_and_normalize

# The schedules of exams and classes write some rooms unlike their doors: "лаб.
# 200a" is 200аб and "200ц" is 200в. Students ask by what the schedule says.
_PREFIX_RE: Final = re.compile(r"^(?:лабораторија|лаб)[\s.]*(?=[\W\d])")
# "200ц ТМФ" or "200ц (во ТМФ)": the building only confirms the room.
_BUILDING_RE: Final = re.compile(
    r"[\s(]+(?:(?:во|на|од)\s+)?(тмф|феит|мф|пф|финки)\)?$"
)
_LAB_RE: Final = re.compile(r"лаб\.", re.IGNORECASE)
_SEPARATORS_RE: Final = re.compile(r"[\s._-]+")


@lru_cache(maxsize=2048)
def _key(name: str) -> str:
    bare = _PREFIX_RE.sub("", transliterate_and_normalize(name))
    return _SEPARATORS_RE.sub("", bare)


def _aliases() -> list[dict]:
    try:
        return get_directus_items(
            "room_aliases", {"fields": "name,room.name,room.location", "limit": -1}
        )
    except httpx.HTTPError, ValueError:
        return []


def door_names(rooms: str | None) -> str | None:
    """The rooms of a schedule by the names on their doors.

    "лаб. 200a, 200ц, АМФ МФ" is "лаб. 200аб, 200в, Амфитеатар (МФ)". A name that
    is not known, such as "online", stays as it is.
    """
    if not rooms:
        return rooms
    known: dict[str, set[tuple[str, str]]] = {}
    places: dict[str, set[str]] = {}
    for row in _aliases():
        if isinstance(room := row.get("room"), dict):
            name, place = room["name"].strip(), (room.get("location") or "").strip()
            known.setdefault(_key(row["name"]), set()).add((name, place))
            places.setdefault(name, set()).add(place)

    def named(written: str) -> str:
        found = known.get(_key(written), set())
        if len(found) != 1:
            return written
        name, place = next(iter(found))
        if _key(name) == _key(written):
            return written
        # A number is read with its building; "Амфитеатар" alone is no place.
        shared = len(places[name]) > 1 and not any(map(str.isdigit, name))
        lab = "лаб. " if _LAB_RE.match(written) else ""
        return f"{lab}{name} ({place})" if shared and place else f"{lab}{name}"

    return ", ".join(named(written.strip()) for written in rooms.split(","))


def room_of_alias(query: str) -> tuple[str, str] | None:
    """The name and building of the one room that schedules call so."""
    rows = _aliases()
    text = transliterate_and_normalize(query)
    building = _BUILDING_RE.search(text)
    return _named(rows, text) or (
        _named(rows, text[: building.start()], building.group(1)) if building else None
    )


def _named(
    rows: list[dict], query: str, building: str | None = None
) -> tuple[str, str] | None:
    asked = _key(query)
    rooms = {
        (row["room"]["name"].strip(), (row["room"].get("location") or "").strip())
        for row in rows
        if asked and isinstance(row.get("room"), dict) and _key(row["name"]) == asked
    }
    if len(rooms) != 1:
        return None
    room = rooms.pop()
    in_building = building is None or building in room[1].casefold().split()
    return room if in_building else None
