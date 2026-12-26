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


def _taken(record: dict, busy: list[Period]) -> str:
    periods = ", ".join(f"{starts}–{ends}" for starts, ends in sorted(set(busy)))
    return f"{_label(record)} (зафатена {periods})"


def _free_periods(
    busy: list[Period], window: Period, *, whole_day: bool
) -> list[Period]:
    """When a room is free: any part of a whole day, or all of the asked hours."""
    gaps = _gaps(busy, *window)
    if not whole_day:
        return gaps if gaps == [window] else []
    return [
        (begins, stops)
        for begins, stops in gaps
        if _minutes(stops) - _minutes(begins) >= _MIN_PERIOD_MINUTES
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
        whole_day: bool,
        readable: bool,
    ) -> None:
        busy = classes + (bookings or [])
        periods = _free_periods(busy, window, whole_day=whole_day)
        if bookings is not None and periods:
            self.free.append((record, periods))
        # A class alone is enough to know that a room is taken.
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

    checked = _Checked()
    for record, link in zip(records, links, strict=True):
        area = booked[link[0]] if link else {}
        checked.add(
            record,
            (classes or {}).get(room_key(record), []),
            area.get(link[1]) if area and link else None,
            window,
            whole_day=whole_day,
            readable=area is not None,
        )

    when = f"{_WEEKDAYS[day.weekday()]}, {day:%d.%m.%Y}, {window[0]}–{window[1]}"
    if classes is None:
        intro = (
            f"Проверени се резервациите за {when}. За тој ден нема распоред на "
            "часови, па часовите не се проверени."
        )
    else:
        intro = f"Проверени се резервациите и часовите за {when}."
    return FreeRooms(checked.free, " ".join([intro, *checked.notes(named=named)]))
