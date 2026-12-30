from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time
from typing import Final, NamedTuple
from zoneinfo import ZoneInfo

import httpx

from app.tools.calendar import is_midterms
from app.tools.schedule import class_times, room_key
from app.utils.http_client import EXAMS_CACHE_TTL, get_directus_items
from app.utils.mrbs_client import (
    MRBS_URL,
    Bookings,
    MrbsUnavailableError,
    Period,
    get_bookings,
    mrbs_room,
)
from app.utils.weekdays import weekday_name

# A room is free when it has neither a booking in MRBS nor a class or an exam. All
# are needed: the timetable lacks most lab classes, some classes are not booked,
# and the exams of a session are booked late or not at all.

_SKOPJE: Final = ZoneInfo("Europe/Skopje")
_OPENS: Final = "08:00"
_CLOSES: Final = "20:00"
# A shorter break between two classes is not worth offering.
_MIN_PERIOD_MINUTES: Final = 30
# So few rooms are asked about one by one, even when by type and building.
_MAX_EXPLAINED: Final = 10
_SATURDAY: Final = 5


class FreeRooms(NamedTuple):
    rooms: list[tuple[dict, list[Period]]]
    note: str


def _day_kind(day: date) -> tuple[bool, bool]:
    """Whether the academic calendar has a day as non-working, and in a midterm
    week or an exam session, when there are no classes.

    Without the calendar a day counts as a working one, with its classes.
    """
    try:
        events = get_directus_items(
            "academic_calendar",
            {
                "fields": "cycle,name,starts,ends",
                "sort": "starts,ends,sort",
                "limit": -1,
                "filter[cycle][_eq]": "first",
            },
        )
    except httpx.HTTPError, ValueError:
        return False, False
    names = [
        event["name"].casefold()
        for event in events
        if event["starts"] <= day.isoformat() <= event["ends"]
    ]
    return (
        any(name.startswith("неработ") for name in names),
        any(is_midterms(name) or "сесија" in name for name in names),
    )


def _exam_times(day: date) -> dict[tuple[str, str], list[Period]] | None:
    """When each room has an exam or another entry of the exam schedules, or None
    when they cannot be read. One without its times is taken to fill the day."""
    try:
        rows = get_directus_items(
            "exams",
            {
                "fields": "date,starts,ends,room_links.room.name,"
                "room_links.room.location",
                "limit": -1,
            },
            ttl=EXAMS_CACHE_TTL,
        )
    except httpx.HTTPError, ValueError:
        return None
    times: dict[tuple[str, str], list[Period]] = {}
    for row in rows:
        if row.get("date") != day.isoformat():
            continue
        for link in row.get("room_links") or []:
            if isinstance(link, dict) and isinstance(link.get("room"), dict):
                times.setdefault(room_key(link["room"]), []).append(
                    (row.get("starts") or "00:00", row.get("ends") or "24:00")
                )
    return times


def _window(day: date, starts: time | None, ends: time | None, now: datetime) -> Period:
    """The asked hours; a missing one is when the day starts or ends.

    Today starts now: a room that was free this morning is of no use.
    """
    begins = starts.strftime("%H:%M") if starts else _OPENS
    stops = ends.strftime("%H:%M") if ends else _CLOSES
    clock = now.strftime("%H:%M")
    # An asked end that has passed asks about earlier today.
    if starts is None and day == now.date() and (ends is None or clock < stops):
        begins = max(begins, clock)
    if begins < stops:
        return begins, stops
    return (begins, "24:00") if ends is None else ("00:00", stops)


def _minutes(clock: str) -> int:
    hours, minutes = clock.split(":")
    return int(hours) * 60 + int(minutes)


def _gaps(busy: list[Period], starts: str, ends: str) -> list[Period]:
    """The parts of a period that no busy one covers."""
    gaps: list[Period] = []
    at = starts
    for begins, stops in sorted(busy):
        if begins >= ends:
            break
        if begins > at:
            gaps.append((at, begins))
        at = max(at, stops)
    if at < ends:
        gaps.append((at, ends))
    return gaps


def _bookings(areas: set[int], day: date) -> dict[int, Bookings | None]:
    """Each area's bookings, or None for one that could not be read."""

    def read(area: int) -> Bookings | None:
        try:
            return get_bookings(area, day)
        except MrbsUnavailableError:
            return None

    if not areas:
        return {}
    ordered = sorted(areas)
    with ThreadPoolExecutor(max_workers=len(ordered)) as pool:
        return dict(zip(ordered, pool.map(read, ordered), strict=True))


def _label(record: dict) -> str:
    return " ".join(part for part in room_key(record) if part)


def _taken(record: dict, busy: list[Period]) -> str:
    periods = ", ".join(f"{starts}–{ends}" for starts, ends in sorted(set(busy)))
    return f"{_label(record)} (зафатена {periods})"


def _free_periods(
    busy: list[Period], window: Period, *, starts: bool, ends: bool
) -> list[Period]:
    """When a room is free: any part of a whole day, or all of the asked hours.

    With only a start, from then until its next booking or class.
    """
    gaps = _gaps(busy, *window)
    if ends:
        return gaps if gaps == [window] else []
    if starts:
        gaps = [gap for gap in gaps if gap[0] == window[0]]
    return [
        (begins, stops)
        for begins, stops in gaps
        if (begins, stops) == window
        or _minutes(stops) - _minutes(begins) >= _MIN_PERIOD_MINUTES
    ]


class _Checked:
    """The rooms sorted by what is known about them on the day."""

    def __init__(self) -> None:
        self.free: list[tuple[dict, list[Period]]] = []
        self.taken: list[str] = []
        self.unlisted: list[str] = []
        self.unread: list[str] = []

    def add(
        self,
        record: dict,
        classes: list[Period],
        bookings: list[Period] | None,
        window: Period,
        *,
        starts: bool,
        ends: bool,
        readable: bool,
    ) -> None:
        busy = classes + (bookings or [])
        periods = _free_periods(busy, window, starts=starts, ends=ends)
        if bookings is not None and periods:
            self.free.append((record, periods))
        # A class or an exam alone is enough to know that a room is taken.
        elif not periods:
            self.taken.append(_taken(record, busy))
        elif readable:
            self.unlisted.append(_label(record))
        else:
            self.unread.append(_label(record))

    def notes(self, *, named: bool) -> list[str]:
        notes = []
        if self.unread:
            notes.append(
                f"MRBS ({MRBS_URL}) моментално не може да се прочита, па не се знае "
                f"дали се слободни: {', '.join(self.unread)}."
            )
        if named and self.taken:
            notes.append(f"Не се слободни: {', '.join(self.taken)}.")
        if self.unlisted:
            notes.append(
                "Не се знае дали се слободни, бидејќи ги нема во MRBS: "
                f"{', '.join(self.unlisted)}."
                if named
                else "Просториите што ги нема во MRBS не се вклучени."
            )
        return notes


def find_free_rooms(
    records: list[dict],
    day: date,
    starts: time | None,
    ends: time | None,
    *,
    named: bool,
    now: datetime | None = None,
) -> FreeRooms:
    """The rooms free on a day, with their free periods.

    With hours, only the rooms free all through them; with only a start, the rooms
    free then, each until its next booking or class. For `named` rooms, asked
    for by name, and for a few, the note also says why one of them is missing.
    """
    if not records:
        return FreeRooms([], "Нема таква просторија, па ништо не е проверено.")
    named = named or len(records) <= _MAX_EXPLAINED
    window = _window(day, starts, ends, now or datetime.now(_SKOPJE))
    links = [mrbs_room(record.get("mrbs")) for record in records]
    booked = _bookings({link[0] for link in links if link}, day)
    day_off, exam_period = _day_kind(day)
    without_classes = day_off or exam_period
    # No classes are held on such a day, whatever the weekly timetable has.
    classes = {} if without_classes else class_times(day)

    exams = _exam_times(day)

    checked = _Checked()
    for record, link in zip(records, links, strict=True):
        area = booked[link[0]] if link else {}
        checked.add(
            record,
            [
                *(classes or {}).get(room_key(record), []),
                *(exams or {}).get(room_key(record), []),
            ],
            area.get(link[1]) if area and link else None,
            window,
            starts=starts is not None,
            ends=ends is not None,
            readable=area is not None,
        )

    when = f"{weekday_name(day)}, {day:%d.%m.%Y}, {window[0]}–{window[1]}"
    checked_too = "" if exams is None else " и испитите"
    if without_classes:
        intro = (
            f"Проверени се резервациите{checked_too} за {when}. Тој ден нема настава."
        )
    elif classes is None:
        intro = (
            f"Проверени се резервациите{checked_too} за {when}. За тој ден нема распоред на "
            "часови, па часовите не се проверени."
        )
    else:
        checked_all = (
            "резервациите и часовите"
            if exams is None
            else "резервациите, часовите и испитите"
        )
        intro = f"Проверени се {checked_all} за {when}."
    if exams is None:
        intro += " Распоредот на испити не може да се прочита, па можеби има испит."
    closed = (
        ["Денот е неработен или викенд, па зградата може да е затворена."]
        if day_off or day.weekday() >= _SATURDAY
        else []
    )
    # An empty list alone was once read as "it is free".
    none = (
        ["Од проверените простории ниту една не е слободна."]
        if checked.taken and not checked.free
        else []
    )
    notes = [intro, *closed, *none, *checked.notes(named=named)]
    return FreeRooms(checked.free, " ".join(notes))
