from app.schemas.exam import Exam
from app.tools.similar_exams import MAX_SIMILAR_EXAMS, similar_exams

_FORMER = {"Дискретни структури 1": ["Дискретна математика 1"]}


def _exam(day: str | None, *courses: str, note: str | None = None) -> Exam:
    return Exam(
        session="2026/2027 Зимски - Втор Колоквиум",
        title=" / ".join(courses),
        courses=list(courses),
        date=day,
        starts="10:00",
        ends="12:00",
        by_arrangement=day is None,
        note=note,
    )


def _names(asked: str, exams: list[Exam]) -> list[str]:
    return [e.course for e in similar_exams(exams, asked, asked, _FORMER) or []]


def test_a_numbered_course_is_similar_to_its_bare_name() -> None:
    exams = [
        _exam("2027-01-16", "Калкулус 1"),
        _exam("2027-01-11", "Веб програмирање"),
    ]

    assert _names("Калкулус", exams) == ["Калкулус 1"]


def test_a_former_name_counts() -> None:
    exams = [_exam("2027-01-09", "Дискретни структури 1")]

    assert _names("Дискретна математика", exams) == ["Дискретни структури 1"]


def test_one_word_is_found_in_longer_names_and_a_full_name_is_not() -> None:
    exams = [_exam("2027-01-14", "Компјутерски мрежи и безбедност")]

    assert _names("Мрежи", exams) == ["Компјутерски мрежи и безбедност"]
    assert _names("Компјутерски мрежи", exams) == []


def test_its_own_arranged_and_noted_exams_are_left_out() -> None:
    exams = [
        _exam("2027-01-28", "Математика", "Математика 2"),
        _exam(None, "Математика 3"),
        _exam("2027-01-29", "Математика 1", note="само за една група"),
    ]

    assert _names("Математика", exams) == []


def test_the_list_is_by_date_and_short() -> None:
    exams = [_exam(f"2027-01-{day:02d}", "Калкулус 1") for day in range(31, 0, -1)]

    similar = similar_exams(exams, "Калкулус", "Математика 1", {}) or []

    assert len(similar) == MAX_SIMILAR_EXAMS
    assert (similar[0].date, similar[0].day) == ("2027-01-01", "петок")
