import pytest

from app.schemas.course_details import CourseInclude
from app.tools import course_details, directus_lookup
from app.tools.course_details import get_course

_COURSES = [
    {"id": 51, "name": "Алгоритми и податочни структури", "abbreviation": "АПС"},
    {"id": 60, "name": "Физика", "abbreviation": None},
]
_RECORDS = {
    51: {
        "id": 51,
        "name": "Алгоритми и податочни структури",
        "discord_channels": [
            {
                "discord_channel": {
                    "channel": "АПС / ПАПС",
                    "chat_channel_id": "811007810309324861",
                    "materials_channel_id": "811362023043498004",
                },
            },
        ],
    },
    60: {"id": 60, "name": "Физика", "discord_channels": []},
}


def _items(collection: str, params: dict[str, str | int]) -> list[dict]:
    assert collection == "courses"
    course_id = params.get("filter[id][_eq]")
    return [_RECORDS[course_id]] if course_id in _RECORDS else _COURSES


@pytest.fixture(autouse=True)
def _data(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in (course_details, directus_lookup):
        monkeypatch.setattr(module, "get_directus_items", _items)


def test_a_course_links_its_discord_channels() -> None:
    course = get_course("АПС", [CourseInclude.DISCORD])

    assert course.discord is not None
    [channel] = course.discord
    assert channel.role == "АПС / ПАПС"
    assert channel.chat == (
        "https://discord.com/channels/810997107376914444/811007810309324861"
    )
    assert channel.materials == (
        "https://discord.com/channels/810997107376914444/811362023043498004"
    )


def test_a_course_without_channels_has_no_discord_part() -> None:
    assert get_course("Физика", [CourseInclude.DISCORD]).discord is None


def test_discord_channels_are_left_out_unless_asked_for() -> None:
    assert get_course("АПС").discord is None
