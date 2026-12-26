"""Free rooms, whose cabinet a room is, theses by topic and coming defences."""

from datetime import time

import pytest

from app.schemas.room import RoomType
from app.schemas.thesis_search import ThesisKind
from app.schemas.timetable import TimetableDay
from app.tools import room, schedule, thesis_search
from app.tools.room import get_room_data, list_rooms
from app.tools.thesis_search import find_theses

_LAB = "Лабораторија"
_ROOMS = [
    {"name": "138", "type": _LAB, "location": "ТМФ"},
    {"name": "117", "type": _LAB, "location": "ТМФ"},
    {"name": "26", "type": "Кабинет", "location": "ТМФ"},
    {"name": "224", "type": "Кабинет", "location": "ТМФ"},
    {"name": "224", "type": "Предавална", "location": "МФ"},
    {"name": "СОЦД", "type": _LAB, "location": "ТМФ"},
    {"name": "СОЦД", "type": "Кабинет", "location": "ТМФ"},
]
_STAFF = [
    {"name": "Панче Рибарски", "active": True, "cabinet": "26"},
    {"name": "Живко Атанаскоски", "active": True, "cabinet": "26A"},
    {"name": "Стар Вработен", "active": False, "cabinet": "26"},
    {"name": "Ана Мадевска Богданова", "active": True, "cabinet": "224"},
    {"name": "Невена Ацковска", "active": True, "cabinet": "СОЦД"},
]


def _slot(name: str, location: str, starts: str | None, ends: str | None) -> dict:
    return {
        "day": 1,
        "starts": starts,
        "ends": ends,
        "room": {"id": 1, "name": name, "location": location},
    }


@pytest.fixture
def _rooms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(room, "get_rooms", lambda: _ROOMS)
    monkeypatch.setattr(room, "get_staff", lambda: _STAFF)
    monkeypatch.setattr(schedule, "current_timetable", lambda: {"id": 1})
    monkeypatch.setattr(
        schedule,
        "timetable_slots",
        lambda _id: [
            _slot("138", " ТМФ", "12:00", "14:45"),
            _slot("СОЦД", "ТМФ", None, None),
            _slot("224", "МФ", None, None),
            {"day": 1, "starts": "12:00", "ends": "14:00", "room": None},
        ],
    )


def _free_labs(starts: time | None, ends: time | None) -> list[str]:
    page = list_rooms(
        RoomType.LABORATORY,
        free_day=TimetableDay.MONDAY,
        free_from=starts,
        free_to=ends,
    )
    return [item.name for item in page.items]


@pytest.mark.usefixtures("_rooms")
@pytest.mark.parametrize(
    ("starts", "ends", "free"),
    [
        (time(12), time(18), ["117"]),
        (time(14), time(16), ["117"]),
        (None, None, ["117"]),
        (time(14, 45), time(18), ["138", "117"]),
        (time(8), time(12), ["138", "117"]),
    ],
)
def test_a_lab_with_a_class_in_the_period_is_not_free(
    starts: time | None, ends: time | None, free: list[str]
) -> None:
    assert _free_labs(starts, ends) == free


@pytest.mark.usefixtures("_rooms")
def test_free_rooms_tell_same_names_apart_by_building_and_say_what_is_unknown() -> None:
    page = list_rooms(query="224", free_day=TimetableDay.MONDAY)

    assert [item.location for item in page.items] == ["ТМФ"]
    assert "MRBS" in (page.note or "")
    assert "имаат час во тој период: 224 МФ." in (page.note or "")


@pytest.mark.usefixtures("_rooms")
def test_offices_are_not_offered_as_free_rooms_unless_asked_for() -> None:
    def free(room_type: RoomType | None) -> list[str]:
        page = list_rooms(room_type, free_day=TimetableDay.MONDAY)
        return [item.name for item in page.items]

    assert free(None) == ["117"]
    assert free(RoomType.CABINET) == ["26", "224"]


@pytest.mark.usefixtures("_rooms")
def test_a_free_period_needs_its_day_and_order() -> None:
    assert "free_day" in (list_rooms(free_from=time(12)).note or "")
    backwards = list_rooms(
        free_day=TimetableDay.MONDAY, free_from=time(14), free_to=time(12)
    )
    assert (backwards.total, "free_from" in (backwards.note or "")) == (0, True)


@pytest.mark.usefixtures("_rooms")
def test_free_rooms_need_a_timetable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(schedule, "current_timetable", lambda: None)
    page = list_rooms(free_day=TimetableDay.MONDAY)
    assert (page.total, page.note) == (0, "Нема главен распоред.")


@pytest.mark.usefixtures("_rooms")
def test_a_room_names_the_active_staff_whose_cabinet_it_is() -> None:
    assert [r.staff for r in get_room_data("26").rooms or []] == [["Панче Рибарски"]]
    assert [r.name for r in get_room_data("канцеларија 26").rooms or []] == ["26"]
    by_location = {r.location: r.staff for r in get_room_data("224").rooms or []}
    assert by_location == {"ТМФ": ["Ана Мадевска Богданова"], "МФ": None}
    by_type = {r.type: r.staff for r in get_room_data("СОЦД").rooms or []}
    assert by_type == {"Лабораторија": None, "Кабинет": ["Невена Ацковска"]}


_THESES = {
    "bachelor_theses": [
        {"id": 1, "title": "Обложување на блокчејн", "year": 2025},
        {"id": 2, "title": "Употреба на Blockchain технологијата", "year": 2025},
        {"id": 3, "title": "Технологија на блоковски вериги", "year": 2025},
        {"id": 4, "title": "Примената на вештачката интелигенција", "year": 2025},
        {"id": 5, "title": "Вериги на снабдување", "year": 2025},
        {"id": 11, "title": "Игра во C++ за центар", "year": 2025},
        {"id": 12, "title": "Cloud заштита за новиот тип игри", "year": 2025},
    ],
    "master_theses": [
        {"id": 6, "title": "Б", "year": 2026, "presented": "2026-12-29"},
        {"id": 7, "title": "А", "year": 2026, "presented": "2026-12-28"},
        {"id": 8, "title": "В", "year": 2026, "presented": "2026-12-01"},
        {"id": 9, "title": "Г", "year": None, "presented": None},
    ],
    "doctoral_dissertations": [
        {"id": 10, "title": "Д", "year": 2015, "presented": "2015"},
        {"id": 13, "title": "Ѓ", "year": 2027, "presented": "2027"},
    ],
}


@pytest.fixture
def _theses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        thesis_search, "get_directus_items", lambda name, _params: _THESES[name]
    )


@pytest.mark.usefixtures("_theses")
@pytest.mark.parametrize(
    ("query", "count"),
    [
        ("блокчејн", 3),
        ("blockchain", 3),
        ("блокчейн", 3),
        ("блоковски вериги", 3),
        ("вериги", 2),
        ("вештачка интелигенција", 1),
        ("artificial intelligence", 1),
        ("обложување", 1),
        ("роботика", 0),
        ("C++", 1),
        ("C#", 0),
        (".NET", 0),
        ("IoT", 0),
        ("заштита за", 1),
        ("тит", 0),
    ],
)
def test_a_topic_is_found_however_its_title_writes_it(query: str, count: int) -> None:
    assert find_theses(kind=ThesisKind.BACHELOR, query=query).total == count


@pytest.mark.usefixtures("_theses")
def test_upcoming_defences_are_the_soonest_first() -> None:
    found = find_theses(upcoming=True, today="2026-12-26")
    assert [item.date for item in found.items or []] == ["2026-12-28", "2026-12-29"]
    assert find_theses(kind=ThesisKind.BACHELOR, upcoming=True).error
