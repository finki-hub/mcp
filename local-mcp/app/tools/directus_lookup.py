from collections import Counter
from collections.abc import Callable
from typing import NamedTuple

import httpx

from app.tools.room_aliases import room_of_alias
from app.utils.abbreviation_matcher import (
    build_abbreviation_index,
    names_by_initials,
    resolve_abbreviation,
)
from app.utils.http_client import get_directus_items
from app.utils.query_matcher import (
    resolve_query,
    room_number,
    transliterate_and_normalize,
)

# Names looked up in Directus: staff, courses and rooms, each read whole
# (a few hundred rows) and cached for an hour.

MIN_QUERY_LENGTH = 3

_STAFF_PARAMS: dict[str, str | int] = {"fields": "id,name", "limit": -1}
_COURSE_PARAMS: dict[str, str | int] = {
    "fields": ("id,name,name_en,abbreviation,degree_cycle,equivalencies.members.label"),
    "limit": -1,
}
_ROOM_PARAMS: dict[str, str | int] = {"fields": "id,name,location", "limit": -1}


class Found(NamedTuple):
    record: dict | None
    error: str | None = None
    suggestions: list[str] | None = None
    former_name: str | None = None
    # Several records fit the query, rather than none.
    ambiguous: bool = False


def _by_label(
    query: str,
    records: list[dict],
    label: Callable[[dict], str],
    noun: str,
) -> Found:
    if len(query.strip()) < MIN_QUERY_LENGTH:
        return Found(
            None,
            f"Барањето „{query}“ е прекратко; внесете барем {MIN_QUERY_LENGTH} знаци.",
        )
    labels: dict[str, list[dict]] = {}
    for record in records:
        labels.setdefault(label(record), []).append(record)
    resolution = resolve_query(query, list(labels))
    if resolution["status"] == "matched" and resolution["match"] in labels:
        matches = labels[resolution["match"]]
        if len(matches) == 1:
            return Found(matches[0])
        # Two records with the same name: neither is chosen.
        return Found(
            None,
            f"Повеќе {noun} се викаат „{resolution['match']}“",
            [resolution["match"]],
            ambiguous=True,
        )
    if resolution["status"] == "ambiguous":
        return Found(
            None,
            f"Повеќе {noun} одговараат на „{query}“",
            resolution["candidates"],
            ambiguous=True,
        )
    return Found(
        None,
        f"„{query}“ не е пронајден ({noun})",
        resolution["candidates"] or None,
    )


def staff_names() -> set[str]:
    records = get_directus_items("staff", _STAFF_PARAMS)
    return {record["name"] for record in records if record.get("name")}


# "Bakeva" is sometimes written back into Cyrillic as „Баќева“.
_PLAIN_LETTERS = str.maketrans("ќѓ", "кг")


def find_staff(query: str) -> Found:
    def look_up(name: str) -> Found:
        return _by_label(
            name,
            get_directus_items("staff", _STAFF_PARAMS),
            lambda record: record["name"],
            "вработени",
        )

    found = look_up(query)
    written = transliterate_and_normalize(query)
    plain = written.translate(_PLAIN_LETTERS)
    if found.record is not None or found.ambiguous or plain == written:
        return found
    retried = look_up(plain)
    return found if retried.record is None else retried


_CYCLE_LABELS = {"first": "прв циклус", "second": "втор циклус", "third": "трет циклус"}


def course_labeller(courses: list[dict]) -> Callable[[dict], str]:
    # A name two courses share (an undergraduate and a master's course)
    # carries its cycle, so each can be named apart.
    shared = Counter(transliterate_and_normalize(record["name"]) for record in courses)

    def label(record: dict) -> str:
        cycle = _CYCLE_LABELS.get(record.get("degree_cycle") or "")
        if shared[transliterate_and_normalize(record["name"])] > 1 and cycle:
            return f"{record['name']} ({cycle})"
        return record["name"]

    return label


def _former_names(record: dict) -> list[str]:
    """The names a course had in earlier accreditations (and its own)."""
    return [
        member["label"]
        for group in record.get("equivalencies") or []
        for member in group.get("members") or []
        if isinstance(member, dict) and member.get("label")
    ]


def former_course_names() -> dict[str, list[str]]:
    """
    Each course's names in earlier accreditations, by its current name; none
    when Directus cannot be read, so a course search still works.
    """
    try:
        courses = get_directus_items("courses", _COURSE_PARAMS)
    except httpx.HTTPError, ValueError:
        return {}
    return {record["name"]: _former_names(record) for record in courses}


def course_labels_by_name() -> dict[str, str]:
    """Every name a course has or had, with its current name and abbreviation;
    none when Directus cannot be read.

    An undergraduate course wins over a master's one of the same name, and a
    current name over a former one. A former name of several courses stands for
    itself.
    """
    try:
        courses = get_directus_items("courses", _COURSE_PARAMS)
    except httpx.HTTPError, ValueError:
        return {}
    labels: dict[str, str] = {}
    former: dict[str, set[str]] = {}
    for record in sorted(courses, key=lambda r: r.get("degree_cycle") != "first"):
        name, abbreviation = record["name"], record.get("abbreviation")
        label = f"{name} ({abbreviation})" if abbreviation else name
        labels.setdefault(name, label)
        for old_name in _former_names(record):
            former.setdefault(old_name, set()).add(label)
    for name, current in former.items():
        now = f"{name}, сега {next(iter(current))}" if len(current) == 1 else name
        labels.setdefault(name, now)
    return labels


def _by_former_name(normalized: str, courses: list[dict]) -> list[tuple[dict, str]]:
    """The courses an earlier accreditation named so, with that name."""
    matches = []
    for record in courses:
        name = next(
            (
                n
                for n in _former_names(record)
                if transliterate_and_normalize(n) == normalized
            ),
            None,
        )
        if name is not None:
            matches.append((record, name))
    return matches


def find_course(query: str) -> Found:
    courses = get_directus_items("courses", _COURSE_PARAMS)
    label = course_labeller(courses)
    normalized = transliterate_and_normalize(query)
    exact = [
        record
        for record in courses
        if normalized
        and normalized
        in {
            transliterate_and_normalize(value)
            for value in (
                record.get("abbreviation"),
                record.get("name"),
                record.get("name_en"),
                label(record),
            )
            if value
        }
    ]
    if len(exact) > 1:
        # The cycle in the query decides between same-named courses.
        labelled = [
            r for r in exact if transliterate_and_normalize(label(r)) == normalized
        ]
        exact = labelled or exact
    if len(exact) == 1:
        return Found(exact[0])
    if not exact and normalized:
        former = _by_former_name(normalized, courses)
        if len(former) == 1:
            record, former_name = former[0]
            return Found(record, former_name=former_name)
        if former:
            return Found(
                None,
                f"Повеќе предмети одговараат на „{query}“",
                [label(record) for record, _ in former],
            )
    names = resolve_abbreviation(query, build_abbreviation_index(courses))
    if len(names) == 1:
        return Found(next(record for record in courses if record["name"] == names[0]))
    if len(names) > 1 or len(exact) > 1:
        return Found(
            None,
            f"Повеќе предмети одговараат на „{query}“",
            names or [label(record) for record in exact],
        )
    found = _by_label(query, courses, label, "предмети")
    if found.record is not None or found.ambiguous:
        return found
    # Last, since the initials of a name can also be a word of another one.
    matched = names_by_initials(query, [record["name"] for record in courses])
    by_initials = [record for record in courses if record["name"] in matched]
    if len(by_initials) == 1:
        return Found(by_initials[0])
    if by_initials:
        return Found(
            None,
            f"Повеќе предмети одговараат на „{query}“",
            [label(record) for record in by_initials],
            ambiguous=True,
        )
    return found


def room_label(record: dict) -> str:
    location = record.get("location")
    return f"{record['name']} ({location})" if location else record["name"]


def find_room(query: str) -> Found:
    rooms = get_directus_items("rooms", _ROOM_PARAMS)
    normalized = transliterate_and_normalize(query)
    exact = [
        record
        for record in rooms
        if normalized
        and normalized
        in {
            transliterate_and_normalize(record["name"]),
            transliterate_and_normalize(room_label(record)),
        }
    ]
    if len(exact) == 1:
        return Found(exact[0])
    if len(exact) > 1:
        # One name in several buildings, such as a lab in two of them.
        return Found(
            None,
            f"Повеќе простории се викаат „{query}“; наведете ја и локацијата",
            [room_label(record) for record in exact],
        )
    if alias := room_of_alias(query):
        for record in rooms:
            if (record["name"], record.get("location") or "") == alias:
                return Found(record)
    found = _by_label(query, rooms, room_label, "простории")
    number = room_number(query)
    if found.record is None and number is not None and number != normalized:
        numbered = find_room(number)
        # A schedule's name with another building ("200ц ФЕИТ") is no room.
        if numbered.record is not None and room_of_alias(number) is None:
            return numbered
    return found
