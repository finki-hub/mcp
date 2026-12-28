import pytest

from app.utils.query_matcher import resolve_query

_STAFF = ["Верица Бакева Смиљкова", "Иван Чорбев", "Марија Михова"]


@pytest.mark.parametrize(
    ("query", "name"),
    [
        ("Баќева", "Верица Бакева Смиљкова"),
        ("Bakeva", "Верица Бакева Смиљкова"),
        ("Corbev", "Иван Чорбев"),
    ],
)
def test_a_name_is_found_when_its_letters_lost_or_gained_a_mark(
    query: str,
    name: str,
) -> None:
    assert resolve_query(query, _STAFF)["match"] == name


def test_the_name_as_written_wins_over_a_similar_letter() -> None:
    assert resolve_query("Ќосев", ["Косев", "Ќосев"])["match"] == "Ќосев"


def test_an_unknown_name_is_still_not_found() -> None:
    assert resolve_query("Непознат", _STAFF)["status"] == "not_found"
