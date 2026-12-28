import pytest

from app.tools import directus_lookup
from app.tools.directus_lookup import find_staff

_STAFF = [
    {"id": 1, "name": "Верица Бакева Смиљкова"},
    {"id": 2, "name": "Дејан Ѓорѓевиќ"},
    {"id": 3, "name": "Зарко Петров"},
]


@pytest.fixture(autouse=True)
def _staff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        directus_lookup, "get_directus_items", lambda *_args, **_kwargs: _STAFF
    )


@pytest.mark.parametrize(
    ("query", "staff_id"),
    [("Баќева", 1), ("Bakeva", 1), ("Ѓорѓевиќ", 2)],
)
def test_a_surname_is_found_with_or_without_the_right_mark(
    query: str,
    staff_id: int,
) -> None:
    record = find_staff(query).record

    assert record is not None
    assert record["id"] == staff_id


def test_an_unknown_name_keeps_its_own_error() -> None:
    found = find_staff("Ќосев")

    assert found.record is None
    assert "Ќосев" in (found.error or "")
