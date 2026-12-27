from datetime import date, timedelta
from typing import Final, NamedTuple

import httpx

from app.schemas.calendar import (
    AcademicCalendar,
    CalendarCycle,
    CalendarEvent,
    EventStatus,
)
from app.tools.session import (
    PUBLISHED_NOTE,
    UNPUBLISHED_NOTE,
    schedule_links,
    session_name,
)
from app.utils.availability import skopje_today
from app.utils.http_client import get_directus_items
from app.utils.query_matcher import normalized_words

CALENDAR_PAGE: Final = (
    "https://finki.ukim.mk/studii-2/akademski-resursi-i-raspored/akademski-kalendar/"
)
# The calendar numbers a year's sessions ("Втора испитна сесија") where people name
# them by month.
_SESSION_ADJECTIVES: Final = {
    "Јануари": "јануарска",
    "Јуни": "јунска",
    "Септември": "септемвриска",
}
# Those always on the same day; the calendar only says that a day is non-working.
_HOLIDAYS: Final = {
    "01-01": "Нова година",
    "01-06": "Бадник",
    "01-07": "Божиќ",
    "01-19": "Богојавление (Водици)",
    "05-01": "Ден на трудот",
    "05-24": "Св. Кирил и Методиј",
    "08-02": "Илинден, Ден на Републиката",
    "09-08": "Ден на независноста",
    "10-11": "Ден на народното востание",
    "10-23": "Ден на македонската револуционерна борба",
    "12-08": "Св. Климент Охридски",
}
_DAY_OFF: Final = "неработ"
_CLASSES: Final = "настава"
_SATURDAY: Final = 5
# Short enough for every ending of a word ("ден", "денови"; "летен", "летниот"), and
# still tells the few words of the calendar apart. Shorter words are prepositions.
_STEM_LENGTH: Final = 3
_FIRST_MONTH: Final = 10
_SUMMER_MONTHS: Final = range(2, 7)
# In September these already belong to the academic year about to start.
_YEAR_OPENERS: Final = ("упис", "настава")


def _status(starts: str, ends: str, today: str) -> EventStatus:
    if ends < today:
        return EventStatus.PAST
    if starts > today:
        return EventStatus.UPCOMING
    return EventStatus.ONGOING


def _days(starts: str, ends: str) -> list[date]:
    first, last = date.fromisoformat(starts), date.fromisoformat(ends)
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def _holiday(name: str, starts: str, ends: str) -> str | None:
    if not name.casefold().startswith(_DAY_OFF):
        return None
    names: list[str] = []
    for day in _days(starts, ends):
        # A holiday on a Sunday makes the Monday after it non-working.
        before = day - timedelta(days=1) if day.weekday() == 0 else day
        found = _HOLIDAYS.get(f"{day:%m-%d}") or _HOLIDAYS.get(f"{before:%m-%d}")
        if found is None and day.weekday() < _SATURDAY:
            return None
        if found is not None and found not in names:
            names.append(found)
    return ", ".join(names) or None


def _days_off(cycle: CalendarCycle, known: list[CalendarEvent]) -> set[date]:
    return {
        day
        for event in known
        if event.cycle == cycle and event.name.casefold().startswith(_DAY_OFF)
        for day in _days(event.starts, event.ends)
    }


def _named_day(day: date) -> str:
    """„2027-01-07 (Божиќ)“, or only the day when its holiday is not known."""
    iso = day.isoformat()
    holiday = _holiday(_DAY_OFF, iso, iso)
    return f"{iso} ({holiday})" if holiday else iso


def _next_class_day(day: date, classes: CalendarEvent, off: set[date]) -> str | None:
    """The first weekday of a period of classes after a day, holidays left out."""
    return next(
        (
            later.isoformat()
            for later in _days(day.isoformat(), classes.ends)[1:]
            if later.weekday() < _SATURDAY and later not in off
        ),
        None,
    )


def _with_class_days(event: CalendarEvent, known: list[CalendarEvent]) -> CalendarEvent:
    """When there are no classes and when they resume, which are listed apart.

    On both the period of classes and its non-working days, since a query may
    leave only one of them.
    """
    name = event.name.casefold()
    off = _days_off(event.cycle, known)
    if name.startswith(_CLASSES):
        days = sorted(off.intersection(_days(event.starts, event.ends)))
        resume = {
            _named_day(day): later
            for day in days
            if (later := _next_class_day(day, event, off))
        }
        return event.model_copy(
            update={
                "days_without_classes": [day.isoformat() for day in days] or None,
                "classes_resume": resume or None,
            }
        )
    if name.startswith(_DAY_OFF):
        last = date.fromisoformat(event.ends)
        for other in known:
            if (
                other.cycle == event.cycle
                and other.name.casefold().startswith(_CLASSES)
                and other.starts <= event.ends <= other.ends
            ):
                later = _next_class_day(last, other, off)
                return event.model_copy(update={"next_class_day": later})
    return event


def _with_sessions(events: list[CalendarEvent]) -> list[CalendarEvent]:
    """The events, its exam sessions named and linked to their schedules.

    The published schedules are of the first cycle's sessions. When they cannot
    be read the sessions stay unnamed, since a named one without a link reads as
    not published yet.
    """
    names = [
        session_name(event.name, event.starts)
        if event.cycle == CalendarCycle.FIRST
        else None
        for event in events
    ]
    if not any(names):
        return events
    try:
        links = schedule_links()
    except httpx.HTTPError, ValueError:
        return events
    return [
        event.model_copy(
            update={
                "session": name,
                "schedule_url": links.get(name),
                "note": (
                    None
                    if event.status == EventStatus.PAST
                    else PUBLISHED_NOTE
                    if name in links
                    else UNPUBLISHED_NOTE
                ),
            }
        )
        if name
        else event
        for event, name in zip(events, names, strict=True)
    ]


def _academic_year(event: CalendarEvent) -> str:
    """The academic year of an event: from October, with what opens it before that."""
    year, month = int(event.starts[:4]), int(event.starts[5:7])
    opens_year = month >= _FIRST_MONTH or (
        month == _FIRST_MONTH - 1 and event.name.casefold().startswith(_YEAR_OPENERS)
    )
    first_year = year if opens_year else year - 1
    return f"{first_year}/{first_year + 1}"


def _search_words(event: CalendarEvent) -> list[str]:
    """The words an event can be asked by, more than those in its name."""
    session = session_name(event.name, event.starts) or ""
    extra = _SESSION_ADJECTIVES.get(session.rpartition(" ")[2], "")
    if event.name.casefold().startswith("настава"):
        summer = int(event.starts[5:7]) in _SUMMER_MONTHS
        extra = "летен семестар" if summer else "зимски семестар"
    return normalized_words(f"{event.name} {event.holiday or ''} {session} {extra}")


def _matches(event: CalendarEvent, query: str) -> bool:
    """Whether the event has every word of the query, whatever their endings.

    Numbers are left out, since the period says the year.
    """
    words = _search_words(event)
    return all(
        any(word.startswith(asked[:_STEM_LENGTH]) for word in words)
        for asked in normalized_words(query)
        if len(asked) >= _STEM_LENGTH and not any(char.isdigit() for char in asked)
    )


def _empty_note(events: list[CalendarEvent]) -> str:
    if not events:
        return (
            "Календарот за овој циклус е празен: погледни го првиот циклус или "
            "страницата."
        )
    first = min(event.starts for event in events)
    last = max(event.ends for event in events)
    return (
        f"Нема настани во периодот. Календарот има податоци од {first} до {last}. "
        "Провери ја годината: испитните сесии на една академска година се во "
        "втората календарска година (септемвриската сесија 2025/26 е во 2026)."
    )


class ClassDays(NamedTuple):
    last: str
    without: list[str]
    # By weekday, from Monday (0).
    last_by_weekday: dict[int, str]


def class_days(first: date, last: date, today: date) -> ClassDays | None:
    """The last day of classes in a period, and the coming weekdays without any.

    None when the calendar has no classes then or cannot be read.
    """
    try:
        rows = get_directus_items(
            "academic_calendar",
            {
                "fields": "name,starts,ends",
                "filter[cycle][_eq]": CalendarCycle.FIRST.value,
                "limit": -1,
            },
        )
    except httpx.HTTPError, ValueError:
        return None
    held: set[date] = set()
    off: set[date] = set()
    for row in rows:
        name = row["name"].casefold()
        if name.startswith(_CLASSES):
            held.update(_days(row["starts"], row["ends"]))
        elif name.startswith(_DAY_OFF):
            off.update(_days(row["starts"], row["ends"]))
    held = {
        day for day in held - off if first <= day <= last and day.weekday() < _SATURDAY
    }
    if not held:
        return None
    end = max(held)
    return ClassDays(
        end.isoformat(),
        [
            day.isoformat()
            for day in _days(max(first, today).isoformat(), end.isoformat())
            if day not in held and day.weekday() < _SATURDAY
        ],
        {day.weekday(): day.isoformat() for day in sorted(held)},
    )


def academic_calendar(
    cycle: CalendarCycle | None = CalendarCycle.FIRST,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    query: str | None = None,
    academic_year: str | None = None,
    today: str | None = None,
) -> AcademicCalendar:
    """The faculty's academic calendar events that overlap a period, by first day.

    The period runs from `date_from` to `date_to` (open by default). It starts
    today by default, so past events are left out, unless an `academic_year`
    is asked for. `query` keeps the events it names; when it names none, all
    events of the period are returned.
    """
    day = today or skopje_today()
    default_start = "" if academic_year else day
    start = date_from.isoformat() if date_from else default_start
    end = date_to.isoformat() if date_to else None
    params: dict[str, str | int] = {
        "fields": "cycle,name,starts,ends",
        "sort": "starts,ends,sort",
        "limit": -1,
    }
    if cycle is not None:
        params["filter[cycle][_eq]"] = cycle.value
    known = [
        CalendarEvent(
            name=row["name"],
            cycle=row["cycle"],
            starts=row["starts"],
            ends=row["ends"],
            status=_status(row["starts"], row["ends"], day),
            holiday=_holiday(row["name"], row["starts"], row["ends"]),
        )
        for row in get_directus_items("academic_calendar", params)
    ]
    period = [
        event
        for event in known
        if event.ends >= start
        and (end is None or event.starts <= end)
        and (academic_year is None or _academic_year(event) == academic_year)
    ]
    events = [event for event in period if _matches(event, query)] if query else period
    note = None
    if not period:
        note = _empty_note(known)
    elif not events:
        events = period
        note = (
            f"Ниту еден настан не се вика „{query}“. Ова се сите настани во "
            "периодот: провери дали бараниот е меѓу нив."
        )
    return AcademicCalendar(
        today=day,
        source=CALENDAR_PAGE,
        note=note,
        events=_with_sessions([_with_class_days(event, known) for event in events]),
    )
