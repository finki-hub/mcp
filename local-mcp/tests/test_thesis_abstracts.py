import pytest

from app.schemas.thesis_search import ThesisKind
from app.tools import thesis_search
from app.tools.thesis_search import find_theses


def _thesis(thesis_id: int, title: str, description: str | None, year: int) -> dict:
    return {
        "id": thesis_id,
        "title": title,
        "description": description,
        "year": year,
        "submitted": f"{year}-01-01",
    }


_ROWS = [
    _thesis(1, "Апликација во React", None, 2020),
    _thesis(2, "Веб апликација", "Изработена со ReactJS и PostgreSQL.", 2026),
    _thesis(3, "Реактивни системи", "For the community, in JavaScript and C#.", 2025),
    _thesis(4, "Нешто друго", "Мрежата користи Docker-контејнери и блокчејн.", 2024),
    _thesis(5, "Без апстракт", None, 2023),
]


@pytest.fixture(autouse=True)
def _theses(monkeypatch: pytest.MonkeyPatch) -> None:
    def items(name: str, params: dict) -> list[dict]:
        if name != "bachelor_theses":
            return []
        fields = params["fields"].split(",")
        return [{key: row.get(key) for key in fields} for row in _ROWS]

    monkeypatch.setattr(thesis_search, "get_directus_items", items)


@pytest.mark.parametrize(
    ("query", "titles"),
    [
        ("PostgreSQL", ["Веб апликација"]),
        ("docker", ["Нешто друго"]),
        ("мрежа", ["Нешто друго"]),
        ("blockchain", ["Нешто друго"]),
        ("C#", ["Реактивни системи"]),
        # Only the start of "JavaScript", and the end of "community".
        ("Java", []),
        ("unity", []),
    ],
)
def test_a_topic_is_found_in_the_abstract(query: str, titles: list[str]) -> None:
    result = find_theses(kind=ThesisKind.BACHELOR, query=query)
    assert [thesis.title for thesis in result.items or []] == titles
    assert result.only_in_abstract == (len(titles) or None)


def test_theses_with_the_topic_in_the_title_come_first() -> None:
    result = find_theses(kind=ThesisKind.BACHELOR, query="React")
    assert [
        (thesis.title, thesis.only_in_abstract) for thesis in result.items or []
    ] == [
        ("Апликација во React", None),
        ("Веб апликација", True),
    ]
    assert (result.total, result.only_in_abstract) == (2, 1)


def test_without_a_topic_nothing_is_said_about_abstracts() -> None:
    result = find_theses(kind=ThesisKind.BACHELOR, year=2026)
    assert [thesis.abstract for thesis in result.items or []] == [None]
    assert result.only_in_abstract is None
