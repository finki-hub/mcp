"""Whose cabinet a room is, theses by topic and coming defences."""

import pytest

from app.schemas.thesis_search import ThesisKind
from app.tools import room, thesis_search
from app.tools.room import cabinet_place, get_room_data
from app.tools.thesis_search import find_theses
from app.utils import theses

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


@pytest.fixture
def _rooms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(room, "get_rooms", lambda: _ROOMS)
    monkeypatch.setattr(room, "get_staff", lambda: _STAFF)


@pytest.mark.usefixtures("_rooms")
def test_a_room_names_the_active_staff_whose_cabinet_it_is() -> None:
    assert [r.staff for r in get_room_data("26").rooms or []] == [["Панче Рибарски"]]
    assert [r.name for r in get_room_data("канцеларија 26").rooms or []] == ["26"]
    by_location = {r.location: r.staff for r in get_room_data("224").rooms or []}
    assert by_location == {"ТМФ": ["Ана Мадевска Богданова"], "МФ": None}
    by_type = {r.type: r.staff for r in get_room_data("СОЦД").rooms or []}
    assert by_type == {"Лабораторија": None, "Кабинет": ["Невена Ацковска"]}


def test_a_cabinet_is_placed_by_its_building_and_floor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rooms = [
        {"name": "224", "type": "Кабинет", "location": "ТМФ", "floor": 1},
        {"name": "224", "type": "Предавална", "location": "МФ", "floor": 2},
        {"name": "10", "type": "Кабинет", "location": "ФИНКИ", "floor": 0},
        {"name": "26", "type": "Кабинет", "location": "ТМФ", "floor": None},
        {"name": "117", "type": "Предавална", "location": "ТМФ", "floor": 0},
        {"name": "Ф10", "type": "Кабинет", "location": "Анекс на ФЕИТ", "floor": 1},
        {"name": "Ф14", "type": "Кабинет", "location": "Анекс на ФЕИТ", "floor": 1},
    ]
    monkeypatch.setattr(room, "get_rooms", lambda: rooms)

    assert cabinet_place("224") == "ТМФ, кат 1"
    assert cabinet_place("10") == "ФИНКИ, приземје"
    assert cabinet_place("26") == "ТМФ"
    assert cabinet_place("Ф10 - Ф14") == "Анекс на ФЕИТ, кат 1"
    # A lecture hall of that name is not the cabinet; a range in two places has
    # none.
    assert [cabinet_place(name) for name in ("117", "10 - Ф14", None)] == [None] * 3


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
    for module in (thesis_search, theses):
        monkeypatch.setattr(
            module, "get_directus_items", lambda name, _params: _THESES.get(name, [])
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
    assert [item.coming_defence for item in found.items or []] == [
        "2026-12-28",
        "2026-12-29",
    ]
    today = find_theses(upcoming=True, today="2026-12-28").items or []
    assert today[0].coming_defence == "2026-12-28"
    assert find_theses(kind=ThesisKind.BACHELOR, upcoming=True).error
