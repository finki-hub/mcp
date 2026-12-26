from concurrent.futures import ThreadPoolExecutor
from datetime import date, time
from typing import Final, NamedTuple

from app.tools.schedule import class_times, room_key
from app.utils.mrbs_client import (
    MRBS_URL,
    Bookings,
    MrbsUnavailableError,
    Period,
    get_bookings,
    mrbs_room,
)

# A room is free when it has neither a booking in MRBS nor a class. Both are
# needed: the timetable lacks most lab classes, and some classes are not booked.

_OPENS: Final = "08:00"
_CLOSES: Final = "20:00"
# A shorter break between two classes is not worth offering.
_MIN_PERIOD_MINUTES: Final = 30
_WEEKDAYS: Final = (
    "понеделник",
    "вторник",
    "среда",
    "четврток",
    "петок",
    "сабота",
    "недела",
)


class FreeRooms(NamedTuple):
    rooms: list[tuple[dict, list[Period]]]
    note: str


def _window(starts: time | None, ends: time | None) -> Period:
    """The asked hours; a missing one is when the day starts or ends."""
    begins = starts.strftime("%H:%M") if starts else _OPENS
    stops = ends.strftime("%H:%M") if ends else _CLOSES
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


def _listed(periods: list[Period]) -> str:
    return ", ".join(f"{starts}–{ends}" for starts, ends in periods)


def find_free_rooms(
    records: list[dict],
    day: date,
    starts: time | None,
    ends: time | None,
    *,
    named: bool,
) -> FreeRooms:
    """The rooms free on a day, with their free periods.

    With hours, only the rooms free all through them. `named` rooms were asked
    for by name, so the note also says why one of them is missing.
    """
    whole_day = starts is None and ends is None
    window = _window(starts, ends)
    links = [mrbs_room(record.get("mrbs")) for record in records]
    booked = _bookings({link[0] for link in links if link}, day)
    classes = class_times(day)

    rooms: list[tuple[dict, list[Period]]] = []
    taken: list[str] = []
    unlisted: list[str] = []
    unread: list[str] = []
    for record, link in zip(records, links, strict=True):
        if link is None:
            unlisted.append(_label(record))
            continue
        area = booked[link[0]]
        if area is None or link[1] not in area:
            unread.append(_label(record))
            continue
        busy = area[link[1]] + classes.get(room_key(record), [])
        periods = _gaps(busy, *window)
        if whole_day:
            periods = [
                (begins, stops)
                for begins, stops in periods
                if _minutes(stops) - _minutes(begins) >= _MIN_PERIOD_MINUTES
            ]
        if periods and (whole_day or periods == [window]):
            rooms.append((record, periods))
        else:
            taken.append(f"{_label(record)} (зафатена {_listed(sorted(set(busy)))})")

    checked = (
        "Проверени се резервациите во MRBS и часовите од распоредот за "
        f"{_WEEKDAYS[day.weekday()]}, {day:%d.%m.%Y}, {window[0]}–{window[1]}."
    )
    notes = [checked]
    if unread:
        notes.append(
            f"MRBS ({MRBS_URL}) моментално не може да се прочита, па не се знае "
            f"дали се слободни: {', '.join(unread)}."
        )
    if named and taken:
        notes.append(f"Не се слободни: {', '.join(taken)}.")
    if named and unlisted:
        notes.append(
            "Не се знае дали се слободни, бидејќи ги нема во MRBS: "
            f"{', '.join(unlisted)}."
        )
    elif unlisted:
        notes.append("Просториите што ги нема во MRBS не се вклучени.")
    return FreeRooms(rooms, " ".join(notes))
