"""Rooms by the names the schedules of exams and classes give them."""

import httpx
import pytest

from app.tools import directus_lookup, room, room_aliases
from app.tools.directus_lookup import find_room
from app.tools.room import get_room_data, list_rooms

_ROOMS = [
    {"id": 1, "name": "2", "type": "Лабораторија", "location": "ТМФ"},
    {"id": 2, "name": "200аб", "type": "Лабораторија", "location": "ТМФ"},
    {"id": 3, "name": "200в", "type": "Лабораторија", "location": "ТМФ"},
    {"id": 4, "name": "Мал Амфитеатар", "type": "Амфитеатар", "location": "ФИНКИ"},
    {"id": 5, "name": "Голем Амфитеатар", "type": "Амфитеатар", "location": "МФ"},
]
_ALIASES = [
    {"name": "лаб. 200a", "room": {"name": "200аб", "location": "ТМФ"}},
    {"name": "200ц", "room": {"name": "200в", "location": "ТМФ"}},
    {"name": "АМФ ФИНКИ Г", "room": {"name": "Голем Амфитеатар", "location": "МФ"}},
    {"name": "online", "room": None},
]


@pytest.fixture(autouse=True)
def _data(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(room, "get_rooms", lambda: _ROOMS)
    monkeypatch.setattr(
        room, "timetable_urls", lambda _kind, names: [None] * len(names)
    )
    monkeypatch.setattr(room, "get_staff", list)
    monkeypatch.setattr(room_aliases, "get_directus_items", lambda *_args: _ALIASES)
    monkeypatch.setattr(directus_lookup, "get_directus_items", lambda *_args: _ROOMS)


@pytest.mark.parametrize(
    ("query", "name"),
    [
        ("200a", "200аб"),
        ("200а", "200аб"),
        ("лаб. 200a", "200аб"),
        ("lab 200c", "200в"),
        ("laboratorija 200a", "200аб"),
        ("АМФ ФИНКИ Г", "Голем Амфитеатар"),
        ("200ц", "200в"),
        ("200ц ТМФ", "200в"),
        ("200в", "200в"),
    ],
)
def test_a_room_is_found_by_its_name_in_the_schedules(query: str, name: str) -> None:
    assert get_room_data(query).name == name
    assert [item.name for item in list_rooms(query=query).items] == [name]
    found = find_room(query)
    assert found.record is not None
    assert found.record["name"] == name


@pytest.mark.parametrize("query", ["online", "200ц ФЕИТ", "999"])
def test_other_names_stay_unknown(query: str) -> None:
    assert get_room_data(query).error is not None
    assert find_room(query).record is None


def test_without_the_aliases_a_room_is_still_searched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*_args: object) -> list[dict]:
        raise httpx.ConnectError("down")

    monkeypatch.setattr(room_aliases, "get_directus_items", fail)
    assert get_room_data("200в").error is None
    assert get_room_data("200ц").error is not None
