from app.tools.similar_exams import MAX_SIMILAR_EXAMS, similar_exams

_FORMER = {"Дискретни структури 1": ["Дискретна математика 1"]}


def _row(day: str | None, *courses: tuple[int, str]) -> dict:
    return {
        "session": {"name": "2026/2027 Зимски - Втор Колоквиум"},
        "date": day,
        "starts": "10:00",
        "ends": "12:00",
        "courses": [{"course": {"id": i, "name": name}} for i, name in courses],
    }


def _names(asked: str, rows: list[dict]) -> list[str]:
    return [exam.course for exam in similar_exams(rows, asked, 1, _FORMER) or []]


def test_a_numbered_course_is_similar_to_its_bare_name() -> None:
    rows = [
        _row("2027-01-16", (2, "Калкулус 1")),
        _row("2027-01-11", (3, "Веб програмирање")),
    ]

    assert _names("Калкулус", rows) == ["Калкулус 1"]


def test_a_former_name_counts() -> None:
    rows = [_row("2027-01-09", (2, "Дискретни структури 1"))]

    assert _names("Дискретна математика", rows) == ["Дискретни структури 1"]


def test_one_word_is_found_in_longer_names_and_a_full_name_is_not() -> None:
    rows = [_row("2027-01-14", (2, "Компјутерски мрежи и безбедност"))]

    assert _names("Мрежи", rows) == ["Компјутерски мрежи и безбедност"]
    assert _names("Компјутерски мрежи", rows) == []


def test_the_exams_of_the_course_itself_and_by_arrangement_are_left_out() -> None:
    rows = [
        _row("2027-01-28", (1, "Математика"), (2, "Математика 2")),
        _row(None, (3, "Математика 3")),
    ]

    assert _names("Математика", rows) == []


def test_the_list_is_by_date_and_short() -> None:
    rows = [_row(f"2027-01-{day:02d}", (2, "Калкулус 1")) for day in range(31, 0, -1)]

    exams = similar_exams(rows, "Калкулус", 1, {}) or []

    assert len(exams) == MAX_SIMILAR_EXAMS
    assert exams[0].date == "2027-01-01"
