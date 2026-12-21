from datetime import date
from typing import Final

import httpx

from app.schemas.calendar import (
    AcademicCalendar,
    CalendarCycle,
    CalendarEvent,
    EventStatus,
)
from app.tools.session import schedule_links, session_name
from app.utils.availability import skopje_today
from app.utils.http_client import get_directus_items

CALENDAR_PAGE: Final = (
    "https://finki.ukim.mk/studii-2/akademski-resursi-i-raspored/akademski-kalendar/"
)


def _status(starts: str, ends: str, today: str) -> EventStatus:
    if ends < today:
        return EventStatus.PAST
    if starts > today:
        return EventStatus.UPCOMING
    return EventStatus.ONGOING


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
        event.model_copy(update={"session": name, "schedule_url": links.get(name)})
        if name
        else event
        for event, name in zip(events, names, strict=True)
    ]


def academic_calendar(
    cycle: CalendarCycle | None = CalendarCycle.FIRST,
    date_from: date | None = None,
    date_to: date | None = None,
    query: str | None = None,
    today: str | None = None,
) -> AcademicCalendar:
    """The faculty's academic calendar events that overlap a period, by first day.

    The period runs from `date_from` (today by default, so past events are
    left out) to `date_to` (open by default); `query` keeps the events whose
    name contains it.
    """
    day = today or skopje_today()
    start = date_from.isoformat() if date_from else day
    end = date_to.isoformat() if date_to else None
    params: dict[str, str | int] = {
        "fields": "cycle,name,starts,ends",
        "sort": "starts,ends,sort",
        "limit": -1,
    }
    if cycle is not None:
        params["filter[cycle][_eq]"] = cycle.value
    needle = " ".join(query.split()).casefold() if query else ""
    events = [
        CalendarEvent(
            name=row["name"],
            cycle=row["cycle"],
            starts=row["starts"],
            ends=row["ends"],
            status=_status(row["starts"], row["ends"], day),
        )
        for row in get_directus_items("academic_calendar", params)
        if row["ends"] >= start
        and (end is None or row["starts"] <= end)
        and needle in row["name"].casefold()
    ]
    note = (
        None
        if events
        else (
            "Нема настани во периодот. Календарот за вториот циклус може да е празен: "
            "погледни го првиот циклус или страницата."
        )
    )
    return AcademicCalendar(
        today=day, source=CALENDAR_PAGE, note=note, events=_with_sessions(events)
    )
