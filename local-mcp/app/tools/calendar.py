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
# The Orthodox Easter and Pentecost, by their days from Easter Sunday.
_EASTER_DAYS: Final = {
    -2: "Велики Петок",
    -1: "Велика Сабота",
    0: "Велигден",
}
_EASTER_MONDAY: Final = 1
_PENTECOST_FRIDAY: Final = 47
_PENTECOST: Final = 49
# By the Islamic calendar, whose days are announced and not computed.
_BAYRAMS: Final = {"2026-03-20", "2026-03-21", "2027-03-09", "2027-03-10"}
_BAYRAM: Final = "Рамазан Бајрам"
_DAY_OFF: Final = "неработ"
_CLASSES: Final = "настава"
# Classes are not held in it, though the calendar lets the two periods overlap.
_MIDTERMS: Final = ("колоквиумска", "парцијални")
_NO_CLASSES: Final = "Во колоквиумската недела нема настава"
# How far apart days off are still asked about together ("божиќен распуст").
_NEAR_DAYS: Final = 7
# FINKI has no longer break, so "зимски распуст" asks for the days off.
_BREAK: Final = ("распуст", "празник", "празници")
_SEASONS: Final = ("зимск", "летн", "летен", "пролет")
_SATURDAY: Final = 5
_WEEKEND_DAYS: Final = 2
_WEEKDAYS_ONLY: Final = (
    "Настава има само од понеделник до петок; во сабота и недела нема"
)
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


def _easter(year: int) -> date:
    """The Orthodox Easter Sunday (Meeus), in the Gregorian calendar until 2099."""
    d = (19 * (year % 19) + 15) % 30
    e = (2 * (year % 4) + 4 * (year % 7) - d + 34) % 7
    month, day = divmod(d + e + 114, 31)
    return date(year, month, day + 1) + timedelta(days=13)


def _day_month(day: date) -> str:
    return f"{day.day}.{day.month}."


def _movable_holiday(day: date) -> str | None:
    if day.isoformat() in _BAYRAMS:
        return _BAYRAM
    easter = _easter(day.year)
    after = (day - easter).days
    # The non-working day is not the holiday itself, which was told as its date.
    if after == _EASTER_MONDAY:
        return f"Понеделник по Велигден, {_day_month(easter)}"
    if after == _PENTECOST_FRIDAY:
        pentecost = easter + timedelta(days=_PENTECOST)
        return f"Петок пред Духовден, {_day_month(pentecost)}"
    return _EASTER_DAYS.get(after)


def _named_holiday(day: date) -> str | None:
    """The holiday of a day, or of the Sunday whose Monday is non-working."""
    found = _HOLIDAYS.get(f"{day:%m-%d}") or _movable_holiday(day)
    if found is None and day.weekday() == 0:
        before = day - timedelta(days=1)
        if sunday := _HOLIDAYS.get(f"{before:%m-%d}"):
            return f"{sunday}, {_day_month(before)}"
    return found


def _holiday(name: str, starts: str, ends: str) -> str | None:
    if not name.casefold().startswith(_DAY_OFF):
        return None
    names: list[str] = []
    for day in _days(starts, ends):
        found = _named_holiday(day)
        if found is None and day.weekday() < _SATURDAY:
            return None
        # Of days off that have the Sunday too, its Monday adds nothing.
        sunday = f", {_day_month(day - timedelta(days=1))}"
        if found and day.isoformat() != starts and found.endswith(sunday):
            continue
        if found is not None and found not in names:
            names.append(found)
    return ", ".join(names) or None


def _is_day_off(event: CalendarEvent) -> bool:
    return event.name.casefold().startswith(_DAY_OFF)


def is_midterms(name: str) -> bool:
    return any(word in name.casefold() for word in _MIDTERMS)


def _days_off(cycle: CalendarCycle, known: list[CalendarEvent]) -> set[date]:
    """The days without classes: the non-working ones and the midterm weeks."""
    return {
        day
        for event in known
        if event.cycle == cycle
        for day in _days(event.starts, event.ends)
        if _is_day_off(event) or (is_midterms(event.name) and day.weekday() < _SATURDAY)
    }


def _last_class_day(days: list[date], off: set[date]) -> date | None:
    return next(
        (day for day in reversed(days) if day.weekday() < _SATURDAY and day not in off),
        None,
    )


def _ends_before_midterms(
    event: CalendarEvent, known: list[CalendarEvent], today: str
) -> CalendarEvent:
    """A period of classes without the midterm week the calendar ends it in."""
    if not event.name.casefold().startswith(_CLASSES) or not any(
        other.cycle == event.cycle
        and is_midterms(other.name)
        and other.starts <= event.ends <= other.ends
        for other in known
    ):
        return event
    last = _last_class_day(
        _days(event.starts, event.ends), _days_off(event.cycle, known)
    )
    if last is None:
        return event
    ends = last.isoformat()
    return event.model_copy(
        update={
            "ends": ends,
            "status": _status(event.starts, ends, today),
            "classes": f"{_NO_CLASSES}; последниот ден со настава пред неа е {ends}",
        }
    )


def _midterms_without_classes(
    event: CalendarEvent, known: list[CalendarEvent]
) -> CalendarEvent:
    before = [
        date.fromisoformat(event.starts) - timedelta(days=n)
        for n in range(_NEAR_DAYS, 0, -1)
    ]
    held = {
        day
        for other in known
        if other.cycle == event.cycle and other.name.casefold().startswith(_CLASSES)
        for day in _days(other.starts, other.ends)
    }
    last = _last_class_day(
        [day for day in before if day in held], _days_off(event.cycle, known)
    )
    note = f"; последниот ден со настава пред неа е {last}" if last else ""
    return event.model_copy(update={"classes": f"{_NO_CLASSES}{note}"})


def _with_days_off_near(
    events: list[CalendarEvent], period: list[CalendarEvent]
) -> list[CalendarEvent]:
    """The events with the days off around those that are days off.

    Only one of them is called by the holiday asked about: Бадник and Божиќ are
    listed apart.
    """
    asked = [event for event in events if _is_day_off(event)]
    near = timedelta(days=_NEAR_DAYS)
    return [
        event
        for event in period
        if event in events
        or (
            _is_day_off(event)
            and any(
                event.cycle == other.cycle
                and date.fromisoformat(event.starts) - near
                <= date.fromisoformat(other.ends)
                and date.fromisoformat(other.starts)
                <= date.fromisoformat(event.ends) + near
                for other in asked
            )
        )
    ]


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


def _with_weekend(
    event: CalendarEvent, known: list[CalendarEvent], start: str, end: str | None
) -> CalendarEvent:
    """Say that the asked days are a weekend, without classes.

    The period of classes covers its weekends, so "дали има настава утре" on a
    Friday was answered with yes.
    """
    # An academic year can be asked for without a start.
    if not start or not end or not event.name.casefold().startswith(_CLASSES):
        return event
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    if not 0 <= (last - first).days < _WEEKEND_DAYS or any(
        day.weekday() < _SATURDAY for day in (first, last)
    ):
        return event
    asked = start if first == last else f"{start} и {end}"
    later = _next_class_day(last, event, _days_off(event.cycle, known))
    return event.model_copy(
        update={
            "classes": f"На {asked} нема настава, викенд е",
            "next_class_day": later,
        }
    )


def _with_class_days(event: CalendarEvent, known: list[CalendarEvent]) -> CalendarEvent:
    """When there are no classes and when they resume, which are listed apart.

    On both the period of classes and its non-working days, since a query may
    leave only one of them.
    """
    name = event.name.casefold()
    if is_midterms(name):
        return _midterms_without_classes(event, known)
    off = _days_off(event.cycle, known)
    if name.startswith(_CLASSES):
        days = sorted(off.intersection(_days(event.starts, event.ends)))
        holidays = {
            day
            for other in known
            if other.cycle == event.cycle and _is_day_off(other)
            for day in _days(other.starts, other.ends)
        }
        resume = {
            _named_day(day): later
            for day in days
            if day in holidays and (later := _next_class_day(day, event, off))
        }
        return event.model_copy(
            update={
                "days_without_classes": [day.isoformat() for day in days] or None,
                "classes_resume": resume or None,
                "classes": _WEEKDAYS_ONLY,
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
    asked_words = normalized_words(query)
    if any(word.startswith(_BREAK) for word in asked_words):
        if not _is_day_off(event):
            return False
        asked_words = [
            word for word in asked_words if not word.startswith(_BREAK + _SEASONS)
        ]
    words = _search_words(event)
    return all(
        any(word.startswith(asked[:_STEM_LENGTH]) for word in words)
        for asked in asked_words
        if len(asked) >= _STEM_LENGTH and not any(char.isdigit() for char in asked)
    )


def _empty_note(events: list[CalendarEvent], start: str, end: str | None) -> str:
    if not events:
        return (
            "Календарот за овој циклус е празен: погледни го првиот циклус или "
            "страницата."
        )
    first = min(event.starts for event in events)
    last = max(event.ends for event in events)
    if first <= start and end is not None and start <= end <= last:
        coming = min(
            (event for event in events if event.starts > end),
            key=lambda event: event.starts,
            default=None,
        )
        following = f" Следен е „{coming.name}“ од {coming.starts}." if coming else ""
        return (
            "Во тој период календарот нема ништо: нема ни настава, ни колоквиумска "
            f"недела, ни испитна сесија.{following}"
        )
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
        elif name.startswith(_DAY_OFF) or is_midterms(name):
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
    listed = [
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
    known = [_ends_before_midterms(event, listed, day) for event in listed]
    period = [
        event
        for event in known
        if event.ends >= start
        and (end is None or event.starts <= end)
        and (academic_year is None or _academic_year(event) == academic_year)
    ]
    events = [event for event in period if _matches(event, query)] if query else period
    events = _with_days_off_near(events, period)
    note = None
    if not period:
        note = _empty_note(known, start, None if academic_year else end)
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
        events=_with_sessions(
            [
                _with_weekend(_with_class_days(event, known), known, start, end)
                for event in events
            ]
        ),
    )
