import pytest

from app.tools import recordings
from app.tools.recordings import list_recordings

_PAGES = [
    {
        "course": "Бази на податоци",
        "semester": 5,
        "sections": [
            {"groups": [{"label": "проф. Анчев, 2020/2021", "recordings": 12}]},
            {"groups": [{"recordings": 4, "from": "2022-02-15", "to": "2022-05-20"}]},
        ],
    },
    {
        "course": "Маркетинг",
        "semester": 4,
        "sections": [{"groups": [{"label": "2021", "recordings": 21}]}],
    },
    {"course": "Физика", "semester": 1, "sections": []},
]


@pytest.fixture(autouse=True)
def _data(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(recordings, "get_recordings", lambda: _PAGES)


def test_lists_every_course_with_recordings_by_semester() -> None:
    result = list_recordings()

    assert result.total == 2
    assert [
        (c.course, c.semester, c.recordings, c.years) for c in result.courses or []
    ] == [
        ("Маркетинг", 4, 21, "2021"),
        ("Бази на податоци", 5, 16, "2020-2022"),
    ]


def test_keeps_only_the_asked_semester() -> None:
    result = list_recordings(5)

    assert [c.course for c in result.courses or []] == ["Бази на податоци"]


def test_an_unreadable_index_is_reported_not_read_as_no_recordings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(recordings, "get_recordings", lambda: [{"semester": 1}])
    result = list_recordings()

    assert result.error == "Снимките не се достапни"
    assert result.total is None
