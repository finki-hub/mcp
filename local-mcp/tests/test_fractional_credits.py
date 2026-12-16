import pytest

from app.schemas.course_details import CourseCurriculum
from app.tools.course import _build_course, _to_credits


def test_list_courses_keeps_fractional_credits() -> None:
    course = _build_course(
        {
            "name": "Математика 1",
            "professors": "",
            "2023-available": "true",
            "2023-credits": "7.5",
            "2018-available": "true",
            "2018-credits": "6",
        },
    )
    assert course.accreditations["2023"].credits == 7.5
    assert course.accreditations["2018"].credits == 6
    assert isinstance(course.accreditations["2018"].credits, int)


def test_course_curriculum_accepts_fractional_credits() -> None:
    row = CourseCurriculum(accreditation="2023", credits=7.5)
    assert row.credits == 7.5
    assert (
        CourseCurriculum(accreditation="2023", credits=6).model_dump()["credits"] == 6
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("7.5", 7.5),
        ("6", 6),
        ("6.0", 6),
        (5.5, 5.5),
        ("", 0),
        (None, 0),
        ("нема", 0),
        ("nan", 0),
        ("inf", 0),
        ("1e999", 0),
        ("-3", 0),
    ],
)
def test_to_credits(value: object, expected: float) -> None:
    result = _to_credits(value)
    assert result == expected
    assert type(result) is type(expected)
