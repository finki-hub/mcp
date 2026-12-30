import re
from datetime import date

import httpx

from app.schemas.schedule import Schedule, ScheduleEntry
from app.schemas.timetable import TimetableDay
from app.tools.calendar import ClassDays, class_days
from app.tools.directus_lookup import (
    Found,
    find_course,
    find_room,
    find_staff,
    room_label,
)
from app.utils.availability import skopje_today
from app.utils.http_client import get_directus_items
from app.utils.query_matcher import transliterate_and_normalize

# The classes of the latest main timetable, from Directus: each slot with
# the course, room and staff its timetable names were matched to.

# Directus numbers the days 1 (Monday) to 5 (Friday).
DAYS = {
    1: TimetableDay.MONDAY,
    2: TimetableDay.TUESDAY,
    3: TimetableDay.WEDNESDAY,
    4: TimetableDay.THURSDAY,
    5: TimetableDay.FRIDAY,
}

_MAX_GROUPS = 25
_WHOLE_DAY = ("00:00", "24:00")
# The days of a timetable, as its title ends: (10/10/2026 - 15/1/2027).
_FIRST_DAY_RE = re.compile(r"\((\d+)/(\d+)/(\d{4})\s*-[^()]*\)\s*$")
_LAST_DAY_RE = re.compile(r"-\s*(\d+)/(\d+)/(\d{4})\)\s*$")
_WINTER_MONTHS = range(8, 13)

_SLOT_FIELDS = (
    "subject",
    "kind",
    "day",
    "starts",
    "ends",
    "groups",
    "classroom",
    "teachers",
    "course.id",
    "course.name",
    "courses.course.id",
    "courses.course.name",
    "room.id",
    "room.name",
    "room.location",
    "staff.staff.id",
    "staff.staff.name",
    "staff.teacher",
)


def current_timetable() -> dict | None:
    timetables = get_directus_items(
        "timetables",
        {
            "fields": "id,title",
            "filter[main][_eq]": "true",
            "sort": "-date_from",
            "limit": 1,
        },
    )
    return timetables[0] if timetables else None


def timetable_slots(timetable_id: int) -> list[dict]:
    return get_directus_items(
        "timetable_slots",
        {
            "fields": ",".join(_SLOT_FIELDS),
            "filter[timetable][_eq]": timetable_id,
            "limit": -1,
        },
    )


def _related_id(slot: dict, key: str) -> int | None:
    related = slot.get(key)
    return related.get("id") if isinstance(related, dict) else None


def staff_ids(slot: dict) -> set[int]:
    return {
        link["staff"]["id"]
        for link in slot.get("staff") or []
        if isinstance(link.get("staff"), dict)
    }


def _staff_names(slot: dict) -> list[str] | None:
    # The linked staff by their names, then every teacher the timetable
    # names that no link stands for (such as "Демонстратор 4").
    links = [
        link for link in slot.get("staff") or [] if isinstance(link.get("staff"), dict)
    ]
    linked_teachers = {link.get("teacher") for link in links}
    unlinked = [
        name
        for name in (part.strip() for part in (slot.get("teachers") or "").split(","))
        if name and name not in linked_teachers
    ]
    names = sorted({link["staff"]["name"] for link in links}) + unlinked
    return names or None


def _courses(slot: dict) -> dict[int, str]:
    # Every course the slot is held for: both parts of a joint class
    # ("A / B"), else its one course.
    linked = {
        link["course"]["id"]: link["course"]["name"]
        for link in slot.get("courses") or []
        if isinstance(link.get("course"), dict)
    }
    course = slot.get("course")
    if isinstance(course, dict):
        linked.setdefault(course["id"], course["name"])
    return linked


def course_ids(slot: dict) -> set[int]:
    return set(_courses(slot))


def to_entry(slot: dict) -> ScheduleEntry:
    names = sorted(_courses(slot).values())
    room = slot.get("room")
    return ScheduleEntry(
        course=" / ".join(names) if names else slot.get("subject") or "",
        kind=slot.get("kind") or None,
        day=DAYS[slot["day"]],
        starts=slot.get("starts"),
        ends=slot.get("ends"),
        room=room_label(room) if isinstance(room, dict) else slot.get("classroom"),
        staff=_staff_names(slot),
        groups=slot.get("groups"),
    )


def sorted_entries(slots: list[dict]) -> list[ScheduleEntry]:
    # A slot without a weekday cannot be placed, so it is left out.
    placed = [slot for slot in slots if slot.get("day") in DAYS]
    ordered = sorted(
        placed,
        key=lambda slot: (
            slot["day"],
            slot.get("starts") or "",
            slot.get("subject") or "",
        ),
    )
    return [to_entry(slot) for slot in ordered]


def in_group(slot: dict, group: str) -> bool:
    query = transliterate_and_normalize(group)
    return any(
        transliterate_and_normalize(name).startswith(query)
        for name in (slot.get("groups") or "").split(",")
    )


_YEAR_WORDS = {"прв": "1", "втор": "2", "трет": "3", "четврт": "4"}


def _group_words(name: str) -> tuple[str | None, set[str]]:
    """The year and the words of a group: "3г-СИИС-2" is of year 3."""
    text = transliterate_and_normalize(name)
    # Transliterated, "1y-SEIS" keeps its "y". A last number is of a subgroup.
    year = re.search(r"(?<!\d)([1-4])\s*[гy]", text)
    return year.group(1) if year else None, set(re.findall(r"[^\W\d_]{2,}", text))


def _unknown_group(slots: list[dict], group: str) -> Schedule | None:
    """What to say of a group the timetable does not have, with the closest ones.

    An empty timetable alone reads as a group without classes.
    """
    if any(in_group(slot, group) for slot in slots):
        return None
    names = sorted(
        {
            name.strip()
            for slot in slots
            for name in (slot.get("groups") or "").split(",")
            if name.strip()
        }
    )
    year, words = _group_words(group)
    # "2 КН" and "КН2", but not the subgroup of "СИИС-2".
    if year is None and (
        digit := re.search(r"(?:^\s*[1-4]\b)|(?:(?<=[^\W\d_])[1-4]$)", group)
    ):
        year = digit.group().strip()
    if year is None:
        asked = transliterate_and_normalize(group)
        named = re.search(r"\b(прв|втор|трет|четврт)а(?:та)?\s+год", asked)
        year = _YEAR_WORDS[named.group(1)] if named else None
    of_words = [name for name in names if words & _group_words(name)[1]]
    of_year = [name for name in names if year and _group_words(name)[0] == year]
    near = [name for name in of_words if year is None or name in of_year]
    return Schedule(
        error=f"Нема група „{group}“ во распоредот",
        suggestions=(near or of_words or of_year or names)[:_MAX_GROUPS],
    )


def room_key(room: dict) -> tuple[str, str]:
    """What tells a room from the others: two buildings can share a name."""
    return (room.get("name") or "").strip(), (room.get("location") or "").strip()


def _title_day(timetable: dict, pattern: re.Pattern[str]) -> date | None:
    found = pattern.search(timetable.get("title") or "")
    if found is None:
        return None
    day, month, year = map(int, found.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def coming_class_days(timetable: dict, today: str | None = None) -> ClassDays | None:
    """The last day of a timetable's classes and the coming days without any."""
    first = _title_day(timetable, _FIRST_DAY_RE)
    last = _title_day(timetable, _LAST_DAY_RE)
    if first is None or last is None:
        return None
    return class_days(first, last, date.fromisoformat(today or skopje_today()))


def last_dates(days: ClassDays) -> dict[TimetableDay, str]:
    return {
        DAYS[weekday + 1]: day for weekday, day in sorted(days.last_by_weekday.items())
    }


def timetable_of(day: date) -> dict | None:
    """The main timetable in force on a day, which need not be the newest one."""
    timetables = get_directus_items(
        "timetables",
        {
            "fields": "id,title,date_from",
            "filter[main][_eq]": "true",
            "sort": "-date_from",
            "limit": -1,
        },
    )
    for timetable in timetables:
        if (timetable.get("date_from") or "") <= day.isoformat():
            last = _title_day(timetable, _LAST_DAY_RE)
            return timetable if last is None or day <= last else None
    return None


def class_times(day: date) -> dict[tuple[str, str], list[tuple[str, str]]] | None:
    """When each room has classes on a day, or None when no timetable covers it.

    A class without its times is taken to fill the day.
    """
    timetable = timetable_of(day)
    if timetable is None:
        return None
    times: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for slot in timetable_slots(timetable["id"]):
        if isinstance(slot.get("room"), dict) and slot.get("day") == day.isoweekday():
            times.setdefault(room_key(slot["room"]), []).append(
                (
                    slot.get("starts") or _WHOLE_DAY[0],
                    slot.get("ends") or _WHOLE_DAY[1],
                )
            )
    return times


def _failed(found: Found) -> Schedule:
    return Schedule(error=found.error, suggestions=found.suggestions)


def semester_note(timetable: dict, course_id: int, name: str) -> str | None:
    """That a course is only held in the other semester than a timetable's."""
    first = _title_day(timetable, _FIRST_DAY_RE)
    if first is None:
        return None
    try:
        curricula = get_directus_items(
            "course_curricula",
            {"fields": "entry.semester", "filter[course][_eq]": course_id, "limit": -1},
        )
    except httpx.HTTPError, ValueError:
        return None
    semesters = {
        int(entry["semester"]) % 2
        for row in curricula
        if isinstance(entry := row.get("entry"), dict) and entry.get("semester")
    }
    winter = first.month in _WINTER_MONTHS
    if semesters != {0 if winter else 1}:
        return None
    term = "летен" if winter else "зимски"
    return f"„{name}“ се слуша во {term} семестар."


def _slot_wanted(
    slot: dict,
    wanted: dict[str, int],
    group: str | None,
    day: TimetableDay | None,
) -> bool:
    """Whether a slot has every matched staff member, course and room."""
    checks = (
        "staff" not in wanted or wanted["staff"] in staff_ids(slot),
        "course" not in wanted or wanted["course"] in course_ids(slot),
        "room" not in wanted or _related_id(slot, "room") == wanted["room"],
    )
    return (
        all(checks)
        and (group is None or in_group(slot, group))
        and (day is None or DAYS.get(slot.get("day") or 0) == day)
    )


def schedule(
    *,
    staff: str | None = None,
    course: str | None = None,
    room: str | None = None,
    group: str | None = None,
    day: TimetableDay | None = None,
    today: str | None = None,
) -> Schedule:
    staff, course, room, group = (
        value.strip() if value and value.strip() else None
        for value in (staff, course, room, group)
    )
    if not any((staff, course, room, group)):
        return Schedule(error="Внесете вработен, предмет, просторија или група.")

    matched: dict[str, str] = {}
    wanted: dict[str, int] = {}
    for key, query, find in (
        ("staff", staff, find_staff),
        ("course", course, find_course),
        ("room", room, find_room),
    ):
        if query is None:
            continue
        found = find(query)
        if found.record is None:
            return _failed(found)
        wanted[key] = found.record["id"]
        matched[key] = (
            room_label(found.record) if key == "room" else found.record["name"]
        )

    timetable = current_timetable()
    if timetable is None:
        return Schedule(error="Нема главен распоред.")

    all_slots = timetable_slots(timetable["id"])
    if group is not None and (unknown := _unknown_group(all_slots, group)):
        return unknown
    slots = [slot for slot in all_slots if _slot_wanted(slot, wanted, group, day)]
    days = coming_class_days(timetable, today) if slots else None
    return Schedule(
        timetable=timetable["title"],
        matched=matched or None,
        entries=sorted_entries(slots),
        classes_until=days.last if days else None,
        last_dates=last_dates(days) if days else None,
        days_without_classes=(days.without or None) if days else None,
        note=(
            semester_note(timetable, wanted["course"], matched["course"])
            if course and not any(wanted["course"] in course_ids(s) for s in all_slots)
            else None
        ),
    )
