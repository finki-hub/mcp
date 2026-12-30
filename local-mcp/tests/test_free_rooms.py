"""Rooms with neither a booking in MRBS nor a class at the asked time."""

import json
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.schemas.room import RoomType
from app.tools import free_rooms, room, schedule
from app.tools.free_rooms import find_free_rooms
from app.tools.room import list_rooms
from app.utils import mrbs_client
from app.utils.mrbs_client import Bookings, MrbsUnavailableError, mrbs_room, parse_day

_MONDAY = date(2026, 12, 14)
_LAB = "Лабораторија"
_LINK = "https://mrbs.finki.ukim.mk/index.php?view=week&area={}&room={}"
_ROOMS = [
    {"name": "138", "type": _LAB, "location": "ТМФ", "mrbs": _LINK.format(8, 49)},
    {"name": "215", "type": _LAB, "location": "ТМФ", "mrbs": _LINK.format(8, 23)},
    {"name": "СОЦД", "type": _LAB, "location": "Анекс на ФЕИТ"},
    {"name": "F-Innolab", "type": "Кабинет", "mrbs": _LINK.format(9, 57)},
    {
        "name": "203",
        "type": "Предавална",
        "location": "ТМФ",
        "mrbs": _LINK.format(1, 13),
    },
]
# The next semester's is already published, and has a date nobody can parse.
_TIMETABLES = [
    {"id": 2, "title": "leten (22/2/2027 - 31/6/2027)", "date_from": "2027-02-22"},
    {"id": 1, "title": "zimski (10/10/2026 - 15/1/2027)", "date_from": "2026-10-10"},
]
_CALENDAR = [
    {"name": "Настава", "starts": "2026-11-23", "ends": "2027-01-12"},
    {"name": "Неработен ден", "starts": "2026-12-21", "ends": "2026-12-21"},
]
_EXAMS: list[dict] = []
_BOOKINGS: dict[int, Bookings] = {
    8: {49: [("08:00", "12:00"), ("12:00", "15:00")], 23: [("09:30", "15:30")]},
    9: {57: []},
    1: {13: [("08:00", "16:00")]},
}


def _slot(name: str, starts: str | None, ends: str | None) -> dict:
    return {
        "day": 1,
        "starts": starts,
        "ends": ends,
        "room": {"name": name, "location": " ТМФ"},
    }


def _directus(
    calendar: list[dict], exams: list[dict] = _EXAMS
) -> Callable[..., list[dict]]:
    rows = {"academic_calendar": calendar, "exams": exams}
    return lambda collection, _params, **_kwargs: rows[collection]


@pytest.fixture(autouse=True)
def _data(monkeypatch: pytest.MonkeyPatch) -> None:
    mrbs_client._cache.clear()  # noqa: SLF001
    monkeypatch.setattr(room, "get_rooms", lambda: _ROOMS)
    monkeypatch.setattr(free_rooms, "get_bookings", lambda area, _day: _BOOKINGS[area])
    monkeypatch.setattr(free_rooms, "get_directus_items", _directus(_CALENDAR))
    monkeypatch.setattr(schedule, "get_directus_items", lambda *_args: _TIMETABLES)
    monkeypatch.setattr(
        schedule,
        "timetable_slots",
        lambda timetable: [
            _slot("203", "17:00", "18:45")
            if timetable == 1
            else _slot("215", None, None),
            {"day": 1, "starts": "12:00", "ends": "14:00", "room": None},
        ],
    )


def _free(
    starts: time | None = None,
    ends: time | None = None,
    *,
    day: date = _MONDAY,
    room_type: RoomType | None = None,
) -> dict[str, list[str] | None]:
    page = list_rooms(room_type, free_on=day, free_from=starts, free_to=ends)
    return {item.name: item.free for item in page.items}


@pytest.mark.parametrize(
    ("starts", "ends", "free"),
    [
        (time(12), time(16), []),
        (time(15), time(16), ["138"]),
        (time(15, 30), time(17), ["138", "215"]),
        (time(16), time(17), ["138", "215", "203"]),
        # The class at 17:00 is in the timetable but not booked.
        (time(16), time(18), ["138", "215"]),
        (time(19), None, ["138", "215", "203"]),
        (time(21), None, ["138", "215", "203"]),
    ],
)
def test_a_room_with_a_booking_or_a_class_in_the_period_is_not_free(
    starts: time, ends: time | None, free: list[str]
) -> None:
    assert list(_free(starts, ends)) == free


def test_with_only_a_start_each_room_says_until_when_it_is_free() -> None:
    assert _free(time(16)) == {
        "138": ["16:00–20:00"],
        "215": ["16:00–20:00"],
        "203": ["16:00–17:00"],
    }
    # Taken at 9:30, and free too shortly before it.
    assert _free(time(9)) == {"215": ["09:00–09:30"]}
    assert _free(time(9, 15)) == {}


def test_without_hours_each_room_says_when_it_is_free() -> None:
    assert _free() == {
        "138": ["15:00–20:00"],
        "215": ["08:00–09:30", "15:30–20:00"],
        "203": ["16:00–17:00", "18:45–20:00"],
    }


def test_a_class_counts_only_on_its_weekday_and_while_the_timetable_is_in_force() -> (
    None
):
    evening = time(17), time(18)
    assert "203" not in _free(*evening)
    assert "203" in _free(*evening, day=_MONDAY + timedelta(1))
    assert "203" in _free(*evening, day=date(2027, 1, 25))
    assert "215" not in _free(*evening, day=date(2027, 3, 1))


def test_a_day_off_has_no_classes_and_the_building_may_be_closed() -> None:
    holiday = list_rooms(
        free_on=date(2026, 12, 21), free_from=time(17), free_to=time(18)
    )
    assert "203" in {item.name for item in holiday.items}
    assert "затворена" in (holiday.note or "")
    assert "затворена" in (list_rooms(free_on=date(2026, 12, 19)).note or "")
    assert "затворена" not in (list_rooms(free_on=_MONDAY).note or "")


def test_a_room_with_an_exam_is_not_free(monkeypatch: pytest.MonkeyPatch) -> None:
    exam = {
        "date": _MONDAY.isoformat(),
        "starts": "16:00",
        "ends": "18:00",
        "room_links": [{"room": {"name": "138", "location": "ТМФ"}}],
    }
    other_day = exam | {"date": "2026-12-15", "starts": "18:00", "ends": "20:00"}
    monkeypatch.setattr(
        free_rooms, "get_directus_items", _directus(_CALENDAR, [exam, other_day])
    )
    assert _free()["138"] == ["15:00–16:00", "18:00–20:00"]
    assert "138" not in _free(time(16), time(17))


def test_an_unread_exam_schedule_is_told(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(collection: str, _params: dict, **_kwargs: int) -> list[dict]:
        if collection == "exams":
            raise httpx.ConnectError("down")
        return _CALENDAR

    monkeypatch.setattr(free_rooms, "get_directus_items", fake)
    assert "можеби има испит" in (list_rooms(free_on=_MONDAY).note or "")


def test_the_midterm_week_has_no_classes_but_the_building_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    day = _MONDAY.isoformat()
    week = {"name": "Колоквиумска недела", "starts": day, "ends": day}
    monkeypatch.setattr(free_rooms, "get_directus_items", _directus([week]))
    page = list_rooms(free_on=_MONDAY, free_from=time(17), free_to=time(18))
    assert "203" in {item.name for item in page.items}
    assert "нема настава" in (page.note or "")
    assert "затворена" not in (page.note or "")


@pytest.mark.parametrize(
    ("day", "clock", "ends", "free"),
    [
        (_MONDAY, time(16, 10), None, [("16:10", "20:00")]),
        (_MONDAY, time(19, 45), None, [("19:45", "20:00")]),
        (_MONDAY, time(21, 0), None, [("21:00", "24:00")]),
        (_MONDAY, time(16, 10), time(18), [("16:10", "18:00")]),
        (_MONDAY, time(16, 10), time(9), [("08:00", "09:00")]),
        (_MONDAY + timedelta(1), time(16, 10), time(9), [("08:00", "09:00")]),
        (
            _MONDAY + timedelta(1),
            time(16, 10),
            None,
            [("08:00", "09:30"), ("15:30", "20:00")],
        ),
    ],
)
def test_today_starts_now(
    day: date, clock: time, ends: time | None, free: list[tuple[str, str]]
) -> None:
    now = datetime.combine(_MONDAY, clock, ZoneInfo("Europe/Skopje"))
    found = find_free_rooms([_ROOMS[1]], day, None, ends, named=True, now=now)
    assert [periods for _, periods in found.rooms] == [free]


def test_without_the_calendar_classes_still_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*_args: object, **_kwargs: object) -> list[dict]:
        raise httpx.ConnectError("down")

    monkeypatch.setattr(free_rooms, "get_directus_items", fail)
    assert "203" not in _free(time(17), time(18))


def test_the_note_says_when_no_timetable_was_checked() -> None:
    checked = list_rooms(free_on=_MONDAY).note or ""
    unchecked = list_rooms(free_on=date(2027, 1, 25)).note or ""
    assert "нема распоред на часови" not in checked
    assert "нема распоред на часови" in unchecked


def test_offices_are_offered_only_when_asked_for() -> None:
    assert "F-Innolab" not in _free()
    assert list(_free(room_type=RoomType.CABINET)) == ["F-Innolab"]


def test_a_named_room_says_why_it_is_not_free() -> None:
    taken = list_rooms(
        query="138", free_on=_MONDAY, free_from=time(12), free_to=time(14)
    )
    assert taken.items == []
    assert "138 ТМФ (зафатена 08:00–12:00, 12:00–15:00)" in (taken.note or "")
    assert "понеделник, 14.12.2026" in (taken.note or "")

    unlisted = list_rooms(query="СОЦД", free_on=_MONDAY)
    assert unlisted.items == []
    assert "ги нема во MRBS: СОЦД" in (unlisted.note or "")


def test_rooms_asked_for_by_type_that_are_all_taken_say_so() -> None:
    page = list_rooms(
        RoomType.LECTURE_HALL, free_on=_MONDAY, free_from=time(12), free_to=time(14)
    )
    assert page.items == []
    assert "ниту една не е слободна" in (page.note or "")
    assert "Не се слободни: 203 ТМФ" in (page.note or "")
    assert "ниту една" not in (list_rooms(free_on=_MONDAY).note or "")


def test_an_unknown_room_is_not_said_to_be_checked() -> None:
    note = list_rooms(query="999", free_on=_MONDAY).note or ""
    assert "Нема таква просторија" in note
    assert "Проверени" not in note


def test_a_room_whose_bookings_cannot_be_read_is_never_free(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def read(area: int, _day: date) -> Bookings:
        if area == 8:
            raise MrbsUnavailableError
        # The page no longer has the rooms.
        return {}

    monkeypatch.setattr(free_rooms, "get_bookings", read)
    page = list_rooms(free_on=_MONDAY, free_from=time(20), free_to=time(21))

    assert page.items == []
    assert "не може да се прочита" in (page.note or "")
    assert "138 ТМФ, 215 ТМФ." in (page.note or "")
    moved = list_rooms(query="203", free_on=_MONDAY)
    assert "ги нема во MRBS: 203 ТМФ" in (moved.note or "")
    class_time = list_rooms(
        query="203", free_on=_MONDAY, free_from=time(17), free_to=time(18)
    )
    assert "203 ТМФ (зафатена 17:00–18:45)" in (class_time.note or "")


def test_a_free_period_needs_its_date_and_order() -> None:
    assert "free_on" in (list_rooms(free_from=time(12)).note or "")
    backwards = list_rooms(free_on=_MONDAY, free_from=time(14), free_to=time(12))
    assert (backwards.total, "free_from" in (backwards.note or "")) == (0, True)


def _page(day: date = _MONDAY, zone: str = "Europe/Skopje") -> str:
    """Two rooms from 08:00 in half hours: the first booked 08:30-09:30."""
    start = int(datetime.combine(day, time(8), ZoneInfo(zone)).timestamp())
    slots = [[start + 1800 * at, start + 1800 * (at + 1)] for at in range(4)]
    hours = [f'<th data-seconds="{8 * 3600 + 1800 * at}">' for at in range(4)]
    booked = '<td class="booked" rowspan="2"><a>Име Презиме</a></td>'
    new = '<td class="new"></td>'
    return (
        f'<table id="day_main"><thead data-slots="{json.dumps([slots])}"><tr>'
        '<th>Time</th><th data-room="4">А</th><th data-room="5">Б</th></tr></thead>'
        f"<tbody><tr>{hours[0]}</th>{new}{new}</tr>"
        f"<tr>{hours[1]}</th>{booked}{new}</tr>"
        f'<tr>{hours[2]}</th><td class="booked"></td></tr>'
        f"<tr>{hours[3]}</th>{new}{new}</tr></tbody></table>"
    )


@pytest.mark.parametrize("zone", ["Europe/Skopje", "UTC"])
def test_a_booking_has_the_hours_shown_and_does_not_move_the_next_room(
    zone: str,
) -> None:
    assert parse_day(_page(zone=zone), _MONDAY) == {
        4: [("08:30", "09:30")],
        5: [("09:00", "09:30")],
    }


@pytest.mark.parametrize("html", ["<p>Down</p>", _page(_MONDAY + timedelta(1))])
def test_a_page_that_is_not_the_asked_day_is_an_error(html: str) -> None:
    with pytest.raises(ValueError, match="The page"):
        parse_day(html, _MONDAY)


@pytest.mark.parametrize(
    ("answer", "ok"), [(_page, True), (lambda: "<p>Down</p>", False)]
)
def test_a_page_is_read_once_and_a_failure_is_not_free(
    monkeypatch: pytest.MonkeyPatch, answer: Callable[[], str], *, ok: bool
) -> None:
    asked: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200, text=answer())

    client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: client(transport=httpx.MockTransport(respond), **kwargs),
    )
    for _ in range(2):
        if ok:
            assert mrbs_client.get_bookings(8, _MONDAY)[4] == [("08:30", "09:30")]
        else:
            with pytest.raises(MrbsUnavailableError):
                mrbs_client.get_bookings(8, _MONDAY)
    assert asked == [
        "https://mrbs.finki.ukim.mk/index.php?view=day&area=8&year=2026&month=12&day=14"
    ]


@pytest.mark.parametrize(
    ("url", "numbers"),
    [
        (_LINK.format(8, 49), (8, 49)),
        ("https://mrbs.finki.ukim.mk/index.php?area=8", None),
        ("https://example.com/index.php?area=8&room=49", None),
        (None, None),
    ],
)
def test_a_link_gives_the_area_and_room(
    url: str | None, numbers: tuple[int, int] | None
) -> None:
    assert mrbs_room(url) == numbers
