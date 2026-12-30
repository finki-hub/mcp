import re
from datetime import date, time
from typing import NamedTuple

from thefuzz import fuzz  # type: ignore[import-untyped]

from app.schemas.base import ListPage
from app.schemas.room import Room, RoomData, RoomLocation, RoomMatch, RoomType
from app.tools.free_rooms import find_free_rooms
from app.tools.room_aliases import room_of_alias
from app.utils.http_client import get_rooms, get_staff
from app.utils.mrbs_client import Period
from app.utils.pagination import paginate
from app.utils.query_matcher import room_number, transliterate_and_normalize
from app.utils.site_links import timetable_urls

_ROOM_FUZZY_THRESHOLD = 88
_SHORT_ROOM_FUZZY_THRESHOLD = 92
_ROOM_AMBIGUITY_MARGIN = 2
_ROOM_SUGGESTION_FLOOR = 70
_MIN_FUZZY_QUERY_LENGTH = 2
DEFAULT_ROOM_LIMIT = 50
# Where a class can be; nobody looks for a free one among the offices.
_TEACHING_TYPES = {
    RoomType.AMPHITHEATER,
    RoomType.LABORATORY,
    RoomType.LECTURE_HALL,
    RoomType.HALL,
}

_SEPARATORS_RE = re.compile(r"[\s._-]+")
_DIGIT_RE = re.compile(r"\d")

# Students write "Лаб 12" or "lab12" while the data names that room just "12".
# Matched against the Cyrillic-normalized query, so Latin spellings are covered.
_TYPE_PREFIXES: dict[str, RoomType | None] = {
    "лабораторија": RoomType.LABORATORY,
    "лаб": RoomType.LABORATORY,
    "кабинет": RoomType.CABINET,
    "каб": RoomType.CABINET,
    "предавална": RoomType.LECTURE_HALL,
    # What people call any office; most are of the type "Кабинет".
    "канцеларија": None,
    "просторија": None,
    "соба": None,
    # "salla", "sala", "room", "oda", "laboratori" and "laboratory", as normalized.
    "салла": None,
    "сала": None,
    "роом": None,
    "ода": None,
    "лабораторy": RoomType.LABORATORY,
    "лаборатори": RoomType.LABORATORY,
}
_TYPE_PREFIX_RE = re.compile(
    rf"^({'|'.join(sorted(_TYPE_PREFIXES, key=len, reverse=True))})\.?[\s._-]*(?=\w)",
)

# "13 ТМФ", "лаб 13 во ТМФ" and "М3 (Анекс на МФ)" name the building too, which
# also tells apart rooms of one name (224). Matched as the type words are.
_BUILDING_RE = re.compile(
    r"(?:\b(?:во|на|од|кај|ин)\s+)?\(?(?:\bзграда(?:та)?\s+(?:на\s+)?)?"
    r"(?:(?<![^\W\d])(анекс)(?:от)?\s+(?:на\s+)?)?"
    r"(?<![^\W\d])(тмф|феит|мф|пф|финки|бараки(?:те)?)\b\)?",
)

_LATIN_MULTI = (
    ("dzh", "џ"),
    ("dz", "ѕ"),
    ("gj", "ѓ"),
    ("kj", "ќ"),
    ("zh", "ж"),
    ("ch", "ч"),
    ("sh", "ш"),
)
_LATIN_SINGLE = str.maketrans(
    {
        "a": "а",
        "b": "б",
        "c": "ц",
        "d": "д",
        "e": "е",
        "f": "ф",
        "g": "г",
        "h": "х",
        "i": "и",
        "j": "ј",
        "k": "к",
        "l": "л",
        "m": "м",
        "n": "н",
        "o": "о",
        "p": "п",
        "r": "р",
        "s": "с",
        "t": "т",
        "u": "у",
        "v": "в",
        "z": "з",
    },
)


class _RoomResolution(NamedTuple):
    status: str
    match: str | None
    score: int
    match_type: str
    candidates: list[str]


class _Lookup(NamedTuple):
    records: list[dict] | None
    match_info: dict | None
    error: str | None
    suggestions: list[str] | None


def _clean(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _manual_mk_normalize(text: str) -> str:
    value = text.casefold().strip()
    for latin, cyrillic in _LATIN_MULTI:
        value = value.replace(latin, cyrillic)
    return value.translate(_LATIN_SINGLE)


def _split_type_prefix(query: str) -> tuple[str, RoomType | None] | None:
    normalized = _manual_mk_normalize(query)
    match = _TYPE_PREFIX_RE.match(normalized)
    if match is None:
        return None
    return normalized[match.end() :].strip(), _TYPE_PREFIXES[match.group(1)]


def _split_building(query: str) -> tuple[str, list[RoomLocation]] | None:
    """The query without the building it names, and where that can be: students
    also call an annex by its building ("Ф10 ФЕИТ")."""
    normalized = _manual_mk_normalize(query)
    match = _BUILDING_RE.search(normalized)
    if match is None:
        return None
    rest = f"{normalized[: match.start()]} {normalized[match.end() :]}".strip(" ,-")
    if not rest:
        return None
    if match.group(2).startswith("бараки"):
        return rest, [RoomLocation.BARRACKS]
    name = match.group(2).upper()
    annex = f"Анекс на {name}"
    places = [annex] if match.group(1) else [name, annex]
    # Only МФ and ФЕИТ have an annex.
    return rest, [RoomLocation(p) for p in places if p in RoomLocation]


def _normalized_variants(text: str) -> set[str]:
    return {
        variant
        for variant in {
            transliterate_and_normalize(text),
            _manual_mk_normalize(text),
        }
        if variant
    }


def _compact_variants(text: str) -> set[str]:
    return {
        _SEPARATORS_RE.sub("", variant)
        for variant in _normalized_variants(text)
        if _SEPARATORS_RE.sub("", variant)
    }


def _to_int(value: object) -> int | None:
    try:
        return int(str(value))
    except TypeError, ValueError:
        return None


def _occupants(record: dict) -> list[str] | None:
    """The active staff whose cabinet the room is.

    A cabinet is written as a bare name, which a lecture hall of another
    building can share (224). Of rooms with one name, only a cabinet has them.
    """
    name = _clean(record.get("name"))
    room_type = _clean(record.get("type"))
    if name is None or room_type == RoomType.LECTURE_HALL:
        return None
    shared = sum(_clean(other.get("name")) == name for other in get_rooms()) > 1
    if shared and room_type != RoomType.CABINET:
        return None
    return (
        sorted(
            person["name"]
            for person in get_staff()
            if person.get("active") and _clean(person.get("cabinet")) == name
        )
        or None
    )


def cabinet_place(cabinet: str | None) -> str | None:
    """The building and floor of a staff member's cabinet.

    A range such as "Ф10 - Ф14" has one when both its ends share it.
    """
    places = {_room_place(name) for name in (cabinet or "").split(" - ")}
    return places.pop() if len(places) == 1 else None


def _room_place(cabinet: str) -> str | None:
    """The place of the one room of that name; the rooms `_occupants` gives
    staff to."""
    name = _clean(cabinet)
    named = [room for room in get_rooms() if name and _clean(room.get("name")) == name]
    if len(named) > 1:
        named = [room for room in named if room.get("type") == RoomType.CABINET]
    if len(named) != 1 or named[0].get("type") == RoomType.LECTURE_HALL:
        return None
    floor = _clean(named[0].get("floor"))
    level = "приземје" if floor == "0" else floor and f"кат {floor}"
    return ", ".join(filter(None, (_clean(named[0].get("location")), level))) or None


def _build_room(record: dict) -> Room:
    return Room(
        name=_clean(record.get("name")) or "",
        type=_clean(record.get("type")),
        location=_clean(record.get("location")),
        description=_clean(record.get("description")),
        floor=_clean(record.get("floor")),
        capacity=_clean(record.get("capacity")),
        staff=_occupants(record),
        mrbs=_clean(record.get("mrbs")),
    )


def _with_timetables(rooms: list[Room]) -> list[Room]:
    urls = timetable_urls("classroom", [room.name for room in rooms])
    for room, url in zip(rooms, urls, strict=True):
        room.timetable_url = url
    return rooms


def _build_room_match(record: dict, free: list[Period] | None = None) -> RoomMatch:
    return RoomMatch(
        name=_clean(record.get("name")) or "",
        type=_clean(record.get("type")),
        location=_clean(record.get("location")),
        free=[f"{starts}–{ends}" for starts, ends in free] if free else None,
    )


def _score_name(query: str, candidate: str) -> int:
    return max(
        fuzz.WRatio(query_variant, candidate_variant)
        for query_variant in _normalized_variants(query)
        for candidate_variant in _normalized_variants(candidate)
    )


def _threshold_for(query: str) -> int:
    compact_len = min((len(value) for value in _compact_variants(query)), default=0)
    if compact_len <= 3 or _DIGIT_RE.search(query):
        return _SHORT_ROOM_FUZZY_THRESHOLD
    return _ROOM_FUZZY_THRESHOLD


def _suggestions_from_scored(scored: list[tuple[int, str]]) -> list[str]:
    suggestions: list[str] = []
    for _score, name in scored:
        if name not in suggestions:
            suggestions.append(name)
    return suggestions


def _resolve_room_name(query: str, candidates: list[str]) -> _RoomResolution:
    names = sorted({name for name in candidates if name})
    query_variants = _normalized_variants(query)
    exact = [name for name in names if query_variants & _normalized_variants(name)]
    if len(exact) == 1:
        return _RoomResolution("matched", exact[0], 100, "exact", [])
    if len(exact) > 1:
        return _RoomResolution("ambiguous", None, 100, "ambiguous", exact)

    query_compact = _compact_variants(query)
    compact_exact = [name for name in names if query_compact & _compact_variants(name)]
    if len(compact_exact) == 1:
        return _RoomResolution("matched", compact_exact[0], 100, "compact", [])

    number = room_number(query)
    if number is not None:
        numbered = {
            name for name in names if transliterate_and_normalize(name) == number
        }
        if len(numbered) == 1:
            return _RoomResolution("matched", numbered.pop(), 100, "number", [])

    compact_len = min((len(value) for value in query_compact), default=0)
    if compact_len < _MIN_FUZZY_QUERY_LENGTH:
        return _RoomResolution("too_short", None, 0, "none", [])

    scored = sorted(
        ((_score_name(query, name), name) for name in names),
        key=lambda pair: (-pair[0], pair[1]),
    )
    if not scored:
        return _RoomResolution("not_found", None, 0, "none", [])

    top_score = scored[0][0]
    if top_score < _threshold_for(query):
        suggestions = _suggestions_from_scored(
            [pair for pair in scored if pair[0] >= _ROOM_SUGGESTION_FLOOR],
        )
        return _RoomResolution("not_found", None, top_score, "none", suggestions)

    cluster = [
        name for score, name in scored if score >= top_score - _ROOM_AMBIGUITY_MARGIN
    ]
    if len(cluster) == 1:
        return _RoomResolution("matched", cluster[0], top_score, "fuzzy", [])

    return _RoomResolution("ambiguous", None, top_score, "ambiguous", cluster)


def _not_found(name: str) -> str:
    return f"Просторијата „{name}“ не е пронајдена"


def _typed_retry(
    query: str,
    names: list[str],
    rooms: list[dict],
    resolution: _RoomResolution,
) -> tuple[_RoomResolution, RoomType | None]:
    """
    The resolution of a query that starts with a room type word: the rest
    of it among the rooms of that type, then among every room when the type
    word does not fit the data. A fuzzy full-query match can ignore the type
    word, so only an exact full-name match skips this.
    """
    exact_full = resolution.status == "matched" and resolution.match_type in {
        "exact",
        "compact",
    }
    prefixed = None if exact_full else _split_type_prefix(query)
    if prefixed is None:
        return resolution, None
    rest, prefix_type = prefixed
    typed_names = [
        record_name
        for record_name, record in zip(names, rooms, strict=True)
        if prefix_type is None or _clean(record.get("type")) == prefix_type
    ]
    for candidate_names, candidate_type in ((typed_names, prefix_type), (names, None)):
        retry = _resolve_room_name(rest, candidate_names)
        if retry.status in {"matched", "ambiguous"}:
            return retry, candidate_type
    return resolution, None


def _resolve(query: str, rooms: list[dict]) -> tuple[_RoomResolution, RoomType | None]:
    names = [_clean(record.get("name")) or "" for record in rooms]
    return _typed_retry(query, names, rooms, _resolve_room_name(query, names))


def _resolve_in_building(
    query: str, rooms: list[dict]
) -> tuple[_RoomResolution, RoomType | None, list[dict]]:
    """
    How a query resolves, and the rooms it does so among. A building in it
    narrows the rooms, unless it has no such room: students mix buildings up.
    A number in the barracks ("бараки 2") is a part of them, not a room elsewhere.
    """
    resolution, room_type = _resolve(query, rooms)
    split = _split_building(query)
    if split is None or resolution.match_type in {"exact", "compact"}:
        return resolution, room_type, rooms
    rest, places = split
    scopes = [
        [room for room in rooms if _clean(room.get("location")) == place]
        for place in places
    ]
    if RoomLocation.BARRACKS not in places:
        scopes.append(rooms)
    for scope in scopes:
        found, found_type = _resolve(rest, scope)
        if found.status in {"matched", "ambiguous"}:
            return found, found_type, scope
    return resolution, room_type, rooms


def _aliased(query: str, rooms: list[dict]) -> list[dict]:
    """The room that schedules call so, also with its building ("200ц ТМФ")."""
    split = _split_building(query)
    found = room_of_alias(query)
    if found is None and split is not None:
        found = room_of_alias(split[0])
        if found is not None and found[1] not in split[1]:
            return []
    return [
        room
        for room in rooms
        if found == (_clean(room.get("name")), _clean(room.get("location")) or "")
    ]


def _matched_records(
    rooms: list[dict], match: str, room_type: RoomType | None
) -> list[dict]:
    return [
        record
        for record in rooms
        if (_clean(record.get("name")) or "") == match
        and (room_type is None or _clean(record.get("type")) == room_type)
    ]


def _lookup_room(name: str) -> _Lookup:
    query = name.strip()
    if not query:
        return _Lookup(None, None, "Внесете име на просторијата.", None)

    resolution, room_type, rooms = _resolve_in_building(query, get_rooms())
    if resolution.status == "not_found" and (named := _aliased(query, get_rooms())):
        rooms = named
        room_name = _clean(named[0].get("name"))
        resolution = _RoomResolution("matched", room_name, 100, "alias", [])
        room_type = None

    if resolution.status == "too_short":
        return _Lookup(
            None,
            None,
            f"Барањето е прекратко; внесете барем {_MIN_FUZZY_QUERY_LENGTH} знаци.",
            None,
        )

    if resolution.status == "matched" and resolution.match is not None:
        records = _matched_records(rooms, resolution.match, room_type)
        if records:
            match_info = {
                "original_query": name,
                "matched_room": resolution.match,
                "similarity_score": resolution.score,
                "match_type": resolution.match_type,
            }
            return _Lookup(records, match_info, None, None)

    if resolution.status == "ambiguous":
        return _Lookup(
            None,
            None,
            f"Повеќе простории одговараат на „{name}“",
            resolution.candidates,
        )

    return _Lookup(
        None,
        None,
        _not_found(name),
        resolution.candidates or None,
    )


def _matches_room_filters(
    record: dict,
    type: RoomType | None,
    location: RoomLocation | None,
    floor: str | None,
    min_capacity: int | None,
) -> bool:
    if type is not None and _clean(record.get("type")) != type:
        return False
    if location is not None and _clean(record.get("location")) != location:
        return False
    if floor is not None and (_clean(record.get("floor")) or "") != floor.strip():
        return False
    if min_capacity is None:
        return True
    capacity = _to_int(record.get("capacity"))
    return capacity is not None and capacity >= min_capacity


def _name_contains(name: str, query_variants: set[str]) -> bool:
    if not query_variants:
        return True
    name_variants = _compact_variants(name)
    return any(q in n for q in query_variants for n in name_variants)


def list_rooms(
    room_type: RoomType | None = None,
    location: RoomLocation | None = None,
    floor: str | None = None,
    min_capacity: int | None = None,
    *,
    query: str | None = None,
    free_on: date | None = None,
    free_from: time | None = None,
    free_to: time | None = None,
    limit: int = DEFAULT_ROOM_LIMIT,
    offset: int = 0,
) -> ListPage[RoomMatch]:
    problem = _free_period_problem(free_on, free_from, free_to)
    if problem is not None:
        return ListPage[RoomMatch](total=0, truncated=False, note=problem)
    prefixed = _split_type_prefix(query) if query else None
    if prefixed is not None:
        query = prefixed[0]
        room_type = room_type or prefixed[1]
    query_variants = _compact_variants(query) if query else set()
    rooms = [
        record
        for record in get_rooms()
        if _matches_room_filters(record, room_type, location, floor, min_capacity)
    ]
    matches = [
        record
        for record in rooms
        if _name_contains(_clean(record.get("name")) or "", query_variants)
    ]
    if query and not matches:
        matches = (
            _aliased(query, rooms)
            or _building_matches(query, rooms)
            or _fuzzy_matches(query, rooms)
        )
    free_note: str | None = None
    found: list[tuple[dict, list[Period] | None]] = [
        (record, None) for record in matches
    ]
    if free_on is not None:
        free = find_free_rooms(
            [
                record
                for record in matches
                if room_type or query or _clean(record.get("type")) in _TEACHING_TYPES
            ],
            free_on,
            free_from,
            free_to,
            named=bool(query),
        )
        found = list(free.rooms)
        free_note = free.note
    page = paginate(
        [_build_room_match(record, periods) for record, periods in found],
        limit=limit,
        offset=offset,
    )
    notes = [note for note in (free_note, page.note) if note]
    return page.model_copy(update={"note": " ".join(notes) or None})


def _free_period_problem(
    day: date | None, starts: time | None, ends: time | None
) -> str | None:
    if day is None and (starts is not None or ends is not None):
        return "`free_from` и `free_to` се задаваат заедно со `free_on`."
    if starts is not None and ends is not None and starts >= ends:
        return "`free_from` мора да е пред `free_to`."
    return None


def _building_matches(query: str, rooms: list[dict]) -> list[dict]:
    """The rooms of a query that names their building ("13 ТМФ")."""
    split = _split_building(query)
    if split is None:
        return []
    resolution, _, candidates = _resolve_in_building(query, rooms)
    names = {resolution.match, *resolution.candidates}
    if resolution.status not in {"matched", "ambiguous"}:
        return []
    return [room for room in candidates if _clean(room.get("name")) in names]


def _fuzzy_matches(query: str, rooms: list[dict]) -> list[dict]:
    """The rooms a misspelled name means, as get_room_data would resolve it."""
    resolution = _resolve_room_name(
        query, [_clean(record.get("name")) or "" for record in rooms]
    )
    if resolution.status == "matched":
        names = {resolution.match}
    elif resolution.status == "ambiguous":
        names = set(resolution.candidates)
    else:
        return []
    return [record for record in rooms if (_clean(record.get("name")) or "") in names]


def get_room_data(name: str) -> RoomData:
    found = _lookup_room(name)
    if found.records is None:
        return RoomData(
            name=name,
            error=found.error,
            suggestions=found.suggestions,
        )

    return RoomData(
        name=_clean(found.records[0].get("name")) or name,
        rooms=_with_timetables([_build_room(record) for record in found.records]),
        match_info=found.match_info,
    )
