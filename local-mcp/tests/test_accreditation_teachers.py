import pytest

from app.schemas.course_details import CourseInclude
from app.schemas.staff_details import StaffInclude
from app.tools import course_details, directus_lookup, room, staff_details
from app.tools.course_details import get_course
from app.tools.staff_details import get_staff

_COURSES = [
    {"id": 51, "name": "Криптографија", "abbreviation": None},
    {"id": 60, "name": "Физика", "abbreviation": None},
]
_STAFF = [{"id": 7, "name": "Весна Димитрова"}, {"id": 8, "name": "Ана Анова"}]


def _link(sort: int, name: str, code: str, *, published: bool = True) -> dict:
    return {
        "sort": sort,
        "staff": {"name": name},
        "generation": {"code": code, "published": published},
    }


_RECORDS = {
    51: {
        "id": 51,
        "name": "Криптографија",
        "accreditation_staff": [
            _link(2, "Александра Поповска Митровиќ", "2023"),
            _link(1, "Весна Димитрова", "2023"),
            _link(1, "Весна Димитрова", "2018"),
            _link(1, "Необјавена Генерација", "2011", published=False),
        ],
    },
    60: {"id": 60, "name": "Физика", "accreditation_staff": []},
}
_ACCREDITATION_ROWS = {
    7: [
        {"course": {"name": "Криптографија"}, "generation": {"code": "2018"}},
        {"course": {"name": "Криптографија"}, "generation": {"code": "2023"}},
        {"course": {"name": "Дискретна математика"}, "generation": {"code": "2023"}},
        {"course": {"name": "Криптографија"}, "generation": {"code": "2023"}},
    ],
    8: [],
}


def _items(collection: str, params: dict[str, str | int]) -> list[dict]:
    if collection == "courses":
        course_id = params.get("filter[id][_eq]")
        return [_RECORDS[course_id]] if course_id in _RECORDS else _COURSES
    if collection == "staff":
        staff_id = params.get("filter[id][_eq]")
        return [s for s in _STAFF if s["id"] == staff_id] if staff_id else _STAFF
    if collection == "course_accreditation_staff":
        assert params["filter[generation][published][_eq]"] == "true"
        return _ACCREDITATION_ROWS[int(params["filter[staff][_eq]"])]
    return []


@pytest.fixture(autouse=True)
def _data(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in (course_details, directus_lookup, staff_details):
        monkeypatch.setattr(module, "get_directus_items", _items)
    monkeypatch.setattr(room, "get_rooms", list)
    monkeypatch.setattr(staff_details, "staff_institute", lambda _id: None)
    monkeypatch.setattr(staff_details, "staff_roles", lambda _id: [])


def test_a_course_lists_the_teachers_of_each_published_accreditation() -> None:
    course = get_course("Криптографија", [CourseInclude.ACCREDITATION_TEACHERS])

    assert course.accreditation_teachers is not None
    assert [
        (row.accreditation, row.staff) for row in course.accreditation_teachers
    ] == [
        ("2023", ["Весна Димитрова", "Александра Поповска Митровиќ"]),
        ("2018", ["Весна Димитрова"]),
    ]


def test_a_course_without_accreditation_teachers_has_none() -> None:
    course = get_course("Физика", [CourseInclude.ACCREDITATION_TEACHERS])

    assert course.accreditation_teachers is None


def test_accreditation_teachers_are_left_out_unless_asked_for() -> None:
    assert get_course("Криптографија").accreditation_teachers is None


def test_a_staff_member_lists_their_courses_per_accreditation() -> None:
    staff = get_staff("Весна Димитрова", [StaffInclude.ACCREDITATION_COURSES])

    assert staff.accreditation_courses is not None
    assert [
        (row.accreditation, row.courses) for row in staff.accreditation_courses
    ] == [
        ("2023", ["Дискретна математика", "Криптографија"]),
        ("2018", ["Криптографија"]),
    ]


def test_a_staff_member_without_accreditation_courses_has_none() -> None:
    staff = get_staff("Ана Анова", [StaffInclude.ACCREDITATION_COURSES])

    assert staff.accreditation_courses is None
