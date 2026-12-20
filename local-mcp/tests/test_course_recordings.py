import pytest

from app.schemas.course_details import CourseInclude
from app.tools import course_details, directus_lookup
from app.tools.course_details import get_course

_COURSES = [
    {"id": 51, "name": "Алгоритми и податочни структури", "abbreviation": "АПС"},
    {
        "id": 60,
        "name": "Бизнис и менаџмент",
        "abbreviation": None,
        "equivalencies": [{"members": [{"label": "Бизнис и менаџмент 1"}]}],
    },
    {"id": 70, "name": "Физика", "abbreviation": None},
]
_PAGES = [
    {
        "course": "Алгоритми и податочни структури",
        "url": "https://recordings.finki-hub.com/courses/semester-3/aps",
        "extras": 3,
        "sections": [
            {
                "section": "Предавања",
                "groups": [
                    {
                        "label": "проф. Мишев, 2021",
                        "recordings": 12,
                        "from": "2021-02-15",
                        "to": "2021-05-20",
                    },
                ],
            },
            {"section": "Аудиториски вежби", "groups": [{"recordings": 4}]},
        ],
    },
    {
        "course": "Бизнис и менаџмент 1",
        "url": "https://recordings.finki-hub.com/courses/semester-1/bim",
        "extras": 0,
        "sections": [],
    },
]


def _items(collection: str, params: dict[str, str | int]) -> list[dict]:
    assert collection == "courses"
    course_id = params.get("filter[id][_eq]")
    return [c for c in _COURSES if c["id"] == course_id] or _COURSES


@pytest.fixture(autouse=True)
def _data(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in (course_details, directus_lookup):
        monkeypatch.setattr(module, "get_directus_items", _items)
    monkeypatch.setattr(course_details, "get_recordings", lambda: _PAGES)


def test_a_course_lists_its_recordings_by_teacher_and_year() -> None:
    recordings = get_course("АПС", [CourseInclude.RECORDINGS]).recordings

    assert recordings is not None
    assert recordings.available
    assert recordings.url == "https://recordings.finki-hub.com/courses/semester-3/aps"
    assert recordings.extras == 3
    assert recordings.groups is not None
    lectures, exercises = recordings.groups
    assert (lectures.section, lectures.label, lectures.recordings) == (
        "Предавања",
        "проф. Мишев, 2021",
        12,
    )
    assert (lectures.first, lectures.last) == ("2021-02-15", "2021-05-20")
    assert (exercises.section, exercises.label) == ("Аудиториски вежби", None)


def test_a_page_under_a_former_name_still_matches() -> None:
    recordings = get_course("Бизнис и менаџмент", [CourseInclude.RECORDINGS]).recordings

    assert recordings is not None
    assert recordings.available
    assert recordings.url == "https://recordings.finki-hub.com/courses/semester-1/bim"


def test_a_course_without_a_page_says_so() -> None:
    recordings = get_course("Физика", [CourseInclude.RECORDINGS]).recordings

    assert recordings is not None
    assert not recordings.available
    assert recordings.url is None


def test_an_unreachable_site_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail() -> list[dict]:
        raise RuntimeError

    monkeypatch.setattr(course_details, "get_recordings", fail)
    recordings = get_course("АПС", [CourseInclude.RECORDINGS]).recordings

    assert recordings is not None
    assert recordings.error == "Снимките не се достапни"


def test_a_malformed_index_is_reported_not_read_as_no_recordings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        course_details, "get_recordings", lambda: [{"course": "Физика"}]
    )
    course = get_course("Физика", [CourseInclude.RECORDINGS, CourseInclude.DISCORD])

    assert course.name == "Физика"
    assert course.recordings is not None
    assert course.recordings.error == "Снимките не се достапни"


def test_recordings_are_left_out_unless_asked_for() -> None:
    assert get_course("АПС").recordings is None
