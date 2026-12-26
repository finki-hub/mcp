from unittest.mock import patch

import anyio
from mcp.types import CallToolResult

from app.main import app
from app.tools.staff import list_staff

_RECORDS = [
    {"name": "А", "title": "д-р", "position": "Редовен професор", "active": True},
    {"name": "Б", "title": "", "position": "Одделение за ИКТ", "active": True},
    {
        "name": "В",
        "title": "дипл. инж.",
        "position": "Советник во одделение за ИКТ",
        "active": True,
    },
    {
        "name": "Г",
        "title": "",
        "position": "Одделение за студентски прашања",
        "active": False,
    },
]


def _names(position: str | None, active: bool | None = None) -> list[str]:
    with patch("app.tools.staff.get_staff", return_value=_RECORDS):
        return [m.name for m in list_staff(active=active, position=position)]


def test_position_matches_part_of_department_ignoring_case() -> None:
    assert _names("  икт ") == ["Б", "В"]


def test_position_combines_with_other_filters() -> None:
    assert _names("студентски прашања", active=True) == []
    assert _names("студентски прашања") == ["Г"]


def test_a_whole_rank_leaves_out_the_titular_one() -> None:
    records = [
        {"name": "А", "position": "Доцент", "active": True},
        {"name": "Б", "position": "Насловен доцент", "active": True},
        {"name": "В", "position": "Одделение за ИКТ", "active": True},
        {"name": "Г", "position": "Советник во одделение за ИКТ", "active": True},
    ]
    with patch("app.tools.staff.get_staff", return_value=records):
        assert [m.name for m in list_staff(position="доцент")] == ["А"]
        assert [m.name for m in list_staff(position="доц")] == ["А", "Б"]
        assert [m.name for m in list_staff(position="Одделение за ИКТ")] == ["В", "Г"]


def test_blank_position_does_not_filter() -> None:
    assert len(_names(" ")) == len(_RECORDS)


def test_the_tool_counts_the_staff() -> None:
    with patch("app.tools.staff.get_staff", return_value=_RECORDS):
        result = anyio.run(
            app.call_tool, "list_staff", {"active": True, "position": "икт"}
        )

    assert isinstance(result, CallToolResult)
    page = result.structured_content
    assert page is not None
    assert (page["total"], page["truncated"]) == (2, False)
    assert [item["name"] for item in page["items"]] == ["Б", "В"]
    assert page["by_position"] == {
        "Одделение за ИКТ": 1,
        "Советник во одделение за ИКТ": 1,
    }
