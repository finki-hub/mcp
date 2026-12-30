import pytest

from app.schemas.course_details import CourseInclude, CourseYearTeachers
from app.schemas.staff_details import CourseYears, StaffInclude
from app.tools import (
    course_details,
    directus_lookup,
    room,
    staff_details,
    teaching_history,
)
from app.tools.course_details import get_course
from app.tools.staff_details import get_staff


def _taught(year: str, course: str, staff: str, role: str) -> dict:
    return {
        "role": role,
        "course": {"name": course},
        "staff": {"name": staff},
        "timetable": {"academic_year": {"label": year}},
    }


def _past(year: str, course: str, staff: str) -> dict:
    return {
        "course": {"name": course},
        "staff": {"name": staff},
        "academic_year": {"label": year},
    }


_ROWS = {
    "courses": [{"id": 51, "name": "Криптографија", "abbreviation": None}],
    "staff": [{"id": 7, "name": "Весна Димитрова"}],
    "course_teaching": [
        _taught("2025/2026", "Криптографија", "Ана Анова", "assistant"),
        _taught("2025/2026", "Криптографија", "Весна Димитрова", "professor"),
        # The same course in the other semester's timetable.
        _taught("2025/2026", "Криптографија", "Весна Димитрова", "professor"),
    ],
    "course_past_teaching": [
        _past("2014/2015", "Криптографија", "Весна Димитрова"),
        _past("2015/2016", "Криптографија", "Весна Димитрова"),
        _past("2017/2018", "Криптографија", "Весна Димитрова"),
    ],
}


@pytest.fixture(autouse=True)
def _data(monkeypatch: pytest.MonkeyPatch) -> None:
    def items(collection: str, _params: dict[str, str | int]) -> list[dict]:
        return _ROWS.get(collection, [])

    for module in (course_details, directus_lookup, staff_details, teaching_history):
        monkeypatch.setattr(module, "get_directus_items", items)
    monkeypatch.setattr(room, "get_rooms", list)
    monkeypatch.setattr(staff_details, "staff_institute", lambda _id: None)
    monkeypatch.setattr(staff_details, "staff_roles", lambda _id: [])


def test_a_course_lists_its_teachers_by_year() -> None:
    course = get_course("Криптографија", [CourseInclude.TEACHING_HISTORY])

    assert course.teaching_history == [
        CourseYearTeachers(
            year="2025/2026", professors=["Весна Димитрова"], assistants=["Ана Анова"]
        ),
        CourseYearTeachers(year="2017/2018", probable_teachers=["Весна Димитрова"]),
        CourseYearTeachers(year="2015/2016", probable_teachers=["Весна Димитрова"]),
        CourseYearTeachers(year="2014/2015", probable_teachers=["Весна Димитрова"]),
    ]
    assert course.teaching_history_note == teaching_history.COURSE_NOTE


def test_a_staff_member_lists_the_years_of_each_course() -> None:
    staff = get_staff("Весна Димитрова", [StaffInclude.TEACHING_HISTORY])

    assert staff.teaching_history == [
        CourseYears(
            course="Криптографија",
            years=["2025/2026"],
            probable_years=["2017/2018", "2014/2015 - 2015/2016"],
        )
    ]
    assert staff.teaching_history_note == teaching_history.STAFF_NOTE


def test_the_history_is_left_out_unless_asked_for() -> None:
    assert get_course("Криптографија").teaching_history is None
    assert get_staff("Весна Димитрова").teaching_history is None
