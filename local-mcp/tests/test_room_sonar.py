import pytest

from app.schemas.room import RoomLocation, RoomType
from app.tools import room


def test_room_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    records = [
        {
            "name": "first",
            "type": " Сала ",
            "location": " МФ ",
            "floor": " 1 ",
            "capacity": "40",
        },
        {
            "name": "second",
            "type": "Сала",
            "location": "МФ",
            "floor": "1",
            "capacity": "bad",
        },
        {
            "name": "third",
            "type": "Кабинет",
            "location": "ФЕИТ",
            "floor": None,
            "capacity": 0,
        },
        {"name": "empty"},
    ]
    monkeypatch.setattr(room, "get_rooms", lambda: records)
    assert [match.name for match in room.list_rooms().items] == [
        "first",
        "second",
        "third",
        "empty",
    ]
    assert [
        match.name
        for match in room.list_rooms(
            room_type=RoomType.HALL,
            location=RoomLocation.MF,
            floor=" 1 ",
            min_capacity=40,
        ).items
    ] == ["first"]
    assert room.list_rooms(min_capacity=41).items == []
    assert [match.name for match in room.list_rooms(min_capacity=0).items] == [
        "first",
        "third",
    ]
    assert [match.name for match in room.list_rooms(floor=" ").items] == [
        "third",
        "empty",
    ]
    assert [
        match.name for match in room.list_rooms(room_type=RoomType.CABINET).items
    ] == ["third"]
    assert [
        match.name for match in room.list_rooms(location=RoomLocation.FEIT).items
    ] == ["third"]
    monkeypatch.setattr(room, "get_rooms", list)
    assert room.list_rooms().items == []


@pytest.fixture(autouse=True)
def _no_staff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(room, "get_staff", list)


_PREFIX_ROOMS = [
    {"name": "12", "type": "Лабораторија", "location": "ТМФ", "floor": "-1"},
    {"name": "13", "type": "Лабораторија", "location": "ТМФ", "floor": "-1"},
    {"name": "114", "type": "Кабинет", "location": "ТМФ", "floor": "1"},
    {"name": "114", "type": "Предавална", "location": "ТМФ", "floor": "1"},
    {"name": "М3", "type": "Кабинет", "location": "Анекс на МФ", "floor": "1"},
    {"name": "Голем Амфитеатар", "type": "Амфитеатар", "location": "ФИНКИ"},
]


@pytest.mark.parametrize(
    "query",
    ["Лаб 12", "лаб. 12", "Lab 12", "lab12", "лабораторија 12", "laboratorija 12"],
)
def test_room_data_strips_type_word(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
) -> None:
    monkeypatch.setattr(room, "get_rooms", lambda: _PREFIX_ROOMS)
    data = room.get_room_data(query)
    assert data.error is None
    assert [r.name for r in data.rooms or []] == ["12"]


@pytest.mark.parametrize(
    ("query", "name"),
    [
        ("salla 12", "12"),
        ("room 12", "12"),
        ("oda 12", "12"),
        ("laboratori 12", "12"),
        ("classroom 114", "114"),
        ("114 numaralı oda", "114"),
        ("барака 12", None),
        ("room 115", None),
        ("114 или 115", None),
    ],
)
def test_a_room_is_found_with_words_of_other_languages(
    monkeypatch: pytest.MonkeyPatch, query: str, name: str | None
) -> None:
    monkeypatch.setattr(room, "get_rooms", lambda: _PREFIX_ROOMS)
    found = room.get_room_data(query).rooms or []
    assert {r.name for r in found} == ({name} if name else set())


def test_room_data_type_word_picks_between_same_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(room, "get_rooms", lambda: _PREFIX_ROOMS)
    assert [r.type for r in room.get_room_data("114").rooms or []] == [
        "Кабинет",
        "Предавална",
    ]
    assert [r.type for r in room.get_room_data("кабинет 114").rooms or []] == [
        "Кабинет",
    ]
    # A type word that doesn't fit the data still finds the room.
    assert [r.name for r in room.get_room_data("лаб М3").rooms or []] == ["М3"]


def test_room_data_type_word_beats_fuzzy_full_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rooms = [
        {"name": "СОЦД", "type": "Лабораторија", "location": "ТМФ"},
        {"name": "СОЦД", "type": "Кабинет", "location": "ТМФ"},
    ]
    monkeypatch.setattr(room, "get_rooms", lambda: rooms)
    assert [r.type for r in room.get_room_data("кабинет СОЦД").rooms or []] == [
        "Кабинет",
    ]


def test_room_data_type_word_keeps_full_names_and_misses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(room, "get_rooms", lambda: _PREFIX_ROOMS)
    assert [r.name for r in room.get_room_data("Голем Амфитеатар").rooms or []] == [
        "Голем Амфитеатар",
    ]
    missing = room.get_room_data("Лаб 99")
    assert missing.rooms is None
    assert missing.error is not None


def test_list_rooms_query_strips_type_word(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(room, "get_rooms", lambda: _PREFIX_ROOMS)
    assert [r.name for r in room.list_rooms(query="Лаб 13").items] == ["13"]
    assert [(r.name, r.type) for r in room.list_rooms(query="кабинет 114").items] == [
        ("114", "Кабинет"),
    ]


def test_list_rooms_query_falls_back_to_fuzzy_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [
        {"name": "Гуштеров", "type": "Кабинет", "location": "ТМФ"},
        {"name": "Голем Амфитеатар", "type": "Амфитеатар", "location": "ТМФ"},
    ]
    monkeypatch.setattr(room, "get_rooms", lambda: records)
    assert [r.name for r in room.list_rooms(query="Густеров").items] == ["Гуштеров"]
    assert [r.name for r in room.list_rooms(query="gushterov").items] == ["Гуштеров"]
    assert room.list_rooms(query="Густеров", location=RoomLocation.FEIT).items == []
    assert room.list_rooms(query="непостоечка").items == []


_BUILDING_ROOMS = [
    {"name": "3", "type": "Лабораторија", "location": "ТМФ"},
    {"name": "13", "type": "Лабораторија", "location": "ТМФ"},
    {"name": "123", "type": "Предавална", "location": "МФ"},
    {"name": "224", "type": "Предавална", "location": "МФ"},
    {"name": "224", "type": "Кабинет", "location": "ТМФ"},
    {"name": "М13", "type": "Кабинет", "location": "Анекс на МФ"},
    {"name": "Ф13", "type": "Кабинет", "location": "Анекс на ФЕИТ"},
    {"name": "Амфитеатар", "type": "Амфитеатар", "location": "ТМФ"},
    {"name": "Амфитеатар", "type": "Амфитеатар", "location": "МФ"},
    {"name": "Конференциска", "type": "Сала", "location": "ТМФ"},
    {"name": "Конференциска", "type": "Сала", "location": "Анекс на МФ"},
    {"name": "Б2.1", "type": "Предавална", "location": "Бараки"},
]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("13 ТМФ", ("13", "ТМФ")),
        ("13 (ТМФ)", ("13", "ТМФ")),
        ("ТМФ 13", ("13", "ТМФ")),
        ("Лабораторија 13 ТМФ", ("13", "ТМФ")),
        ("лаб 13 во ТМФ", ("13", "ТМФ")),
        ("lab 13 tmf", ("13", "ТМФ")),
        ("3 ТМФ", ("3", "ТМФ")),
        ("224 МФ", ("224", "МФ")),
        ("224, ТМФ", ("224", "ТМФ")),
        ("амфитеатар на МФ", ("Амфитеатар", "МФ")),
        ("М13 (Анекс на МФ)", ("М13", "Анекс на МФ")),
        ("13тмф", ("13", "ТМФ")),
        ("13 од ТМФ", ("13", "ТМФ")),
        ("13 во зградата на ТМФ", ("13", "ТМФ")),
        ("Конференциска МФ", ("Конференциска", "Анекс на МФ")),
        ("Б2.1 (Бараки)", ("Б2.1", "Бараки")),
        # The annex is called by its building, or the building is wrong.
        ("Ф13 ФЕИТ", ("Ф13", "Анекс на ФЕИТ")),
        ("123 ТМФ", ("123", "МФ")),
    ],
)
def test_a_room_is_found_with_its_building(
    monkeypatch: pytest.MonkeyPatch, query: str, expected: tuple[str, str]
) -> None:
    monkeypatch.setattr(room, "get_rooms", lambda: _BUILDING_ROOMS)
    monkeypatch.setattr(room, "get_staff", list)
    found = room.get_room_data(query).rooms or []
    assert [(r.name, r.location) for r in found] == [expected]
    listed = room.list_rooms(query=query).items
    assert [(r.name, r.location) for r in listed] == [expected]


def test_a_missing_room_stays_missing_with_a_building(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(room, "get_rooms", lambda: _BUILDING_ROOMS)
    assert room.get_room_data("99 ТМФ").error is not None
    assert room.get_room_data("ТМФ").error is not None
    assert room.get_room_data("бараки 13").error is not None
    assert room.list_rooms(query="99 ТМФ").items == []
