import httpx
import pytest

from app.schemas.course import (
    AccreditationYear,
    CourseStatus,
    SemesterType,
    StudyProgram,
)
from app.tools import course as course_tools
from app.tools import directus_lookup
from app.tools.course import list_courses


def _course(
    name: str,
    abbreviation: str,
    semester: int,
    participants: dict[str, int],
    states: dict[str, str],
) -> dict:
    record: dict = {
        "name": name,
        "abbreviation": abbreviation,
        "2023-available": "TRUE",
        "2023-name": name,
        "2023-semester": str(semester),
    }
    record.update({year: str(count) for year, count in participants.items()})
    record.update({f"2023-state-{program}": state for program, state in states.items()})
    return record


_COURSES = [
    _course(
        "Бази на податоци",
        "БнП",
        5,
        {"2025/2026": 900, "2026/2027": 0},
        {"kn": "задолжителен", "siis": "задолжителен (4 г.)", "pit": "изборен"},
    ),
    _course(
        "Веб програмирање",
        "ВебП",
        5,
        {"2025/2026": 800, "2026/2027": 12},
        {"kn": "изборен", "siis": "задолжителен"},
    ),
    _course(
        "Напредно програмирање",
        "НП",
        4,
        {"2025/2026": 700, "2026/2027": 0},
        {"kn": "задолжителен", "ssp": "нема"},
    ),
    _course(
        "Вовед во паметни градови",
        "ВвПГ",
        7,
        {"2025/2026": 9, "2026/2027": 6},
        {"kn": "изборен", "ie": "изборен"},
    ),
]


@pytest.fixture(autouse=True)
def _courses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(course_tools, "get_courses", lambda: _COURSES)
    monkeypatch.setattr(
        course_tools,
        "former_course_names",
        lambda: {"Веб програмирање": ["Интернет програмирање", "Веб програмирање"]},
    )


def _names(
    *,
    query: str | None = None,
    semester_type: SemesterType | None = None,
) -> list[str]:
    result = list_courses(query=query, semester_type=semester_type)
    return [match.name for match in result.items]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("програмирање", ["Веб програмирање", "Напредно програмирање"]),
        ("programiranje", ["Веб програмирање", "Напредно програмирање"]),
        ("БП", ["Бази на податоци"]),
        ("np", ["Напредно програмирање"]),
        ("паметни", ["Вовед во паметни градови"]),
        ("internet programiranje", ["Веб програмирање"]),
    ],
)
def test_query_matches_name_and_abbreviation(query: str, expected: list[str]) -> None:
    assert _names(query=query) == expected


def test_semester_type_selects_odd_or_even_semesters() -> None:
    assert _names(semester_type=SemesterType.WINTER) == [
        "Бази на податоци",
        "Веб програмирање",
        "Вовед во паметни градови",
    ]
    assert _names(semester_type=SemesterType.SUMMER) == ["Напредно програмирање"]


def test_participant_range_defaults_to_latest_year_with_data() -> None:
    result = list_courses(
        semester_type=SemesterType.WINTER,
        min_participants=5,
        max_participants=15,
    )

    assert result.participants_year == "2026/2027"
    assert [(m.name, m.participants) for m in result.items] == [
        ("Веб програмирање", 12),
        ("Вовед во паметни градови", 6),
    ]


def test_participant_range_for_explicit_year() -> None:
    result = list_courses(participants_year="2025/2026", max_participants=10)

    assert result.participants_year == "2025/2026"
    assert [(m.name, m.participants) for m in result.items] == [
        ("Вовед во паметни градови", 9),
    ]


def test_sort_by_participants() -> None:
    result = list_courses(participants_year="2025/2026", sort_by_participants=True)

    assert [m.participants for m in result.items] == [900, 800, 700, 9]


def test_participants_are_omitted_without_participant_filters() -> None:
    result = list_courses()

    assert result.participants_year is None
    assert all(match.participants is None for match in result.items)


def test_limit_truncates_with_note() -> None:
    result = list_courses(limit=2)

    assert result.total == 4
    assert result.truncated is True
    assert result.note is not None
    assert "`offset`=2" in result.note
    assert len(result.items) == 2

    rest = list_courses(limit=2, offset=2)
    assert rest.truncated is False
    assert rest.note is None
    assert [m.name for m in rest.items] == [
        "Напредно програмирање",
        "Вовед во паметни градови",
    ]


def test_status_without_program_lists_programs_compactly() -> None:
    (match, *_) = list_courses(status=CourseStatus.MANDATORY, query="бази").items

    assert match.accreditations is not None
    entry = match.accreditations["2023"]
    assert entry.programs == "КН, СИИС (4 г.)"
    assert entry.offered_in is None
    assert entry.semester == 5


def test_filtered_semester_is_not_repeated() -> None:
    (match, *_) = list_courses(program=StudyProgram.KN, semester=4).items

    assert match.name == "Напредно програмирање"
    assert match.accreditations is not None
    assert match.accreditations["2023"].semester is None
    assert match.accreditations["2023"].offered_in == {"КН": "задолжителен"}


def test_parsed_courses_are_reused_until_upstream_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    build = course_tools._build_course  # noqa: SLF001

    def counting_build(record: dict) -> object:
        calls.append(record["name"])
        return build(record)

    monkeypatch.setattr(course_tools, "_build_course", counting_build)
    monkeypatch.setattr(course_tools, "get_courses", lambda: list(_COURSES[:2]))
    list_courses()
    list_courses()
    assert len(calls) == 4  # a new list object per call means a new snapshot

    snapshot = list(_COURSES)
    monkeypatch.setattr(course_tools, "get_courses", lambda: snapshot)
    calls.clear()
    list_courses()
    list_courses(query="веб")
    assert len(calls) == len(_COURSES)


def test_max_only_filter_skips_courses_with_no_enrollment() -> None:
    result = list_courses(participants_year="2026/2027", max_participants=15)

    assert result.participants_year == "2026/2027"
    assert [(m.name, m.participants) for m in result.items] == [
        ("Веб програмирање", 12),
        ("Вовед во паметни градови", 6),
    ]


def test_explicit_zero_minimum_includes_courses_with_no_enrollment() -> None:
    result = list_courses(
        participants_year="2026/2027", min_participants=0, max_participants=15
    )

    assert [m.participants for m in result.items] == [0, 12, 0, 6]


def test_sort_ranks_courses_with_no_enrollment_last() -> None:
    result = list_courses(participants_year="2026/2027", sort_by_participants=True)

    assert [m.participants for m in result.items] == [12, 6, 0, 0]


def test_masters_courses_are_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    master = {**_COURSES[0], "name": "Data Science", "cycle": "second"}
    monkeypatch.setattr(course_tools, "get_courses", lambda: [*_COURSES, master])

    names = {match.name for match in list_courses(limit=500).items}

    assert "Data Science" not in names
    assert _COURSES[0]["name"] in names


def test_credits_filter_matches_fractional_credits_within_accreditation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [
        {**_COURSES[0], "2023-credits": "5.5"},
        {**_COURSES[1], "2023-credits": "6"},
        {**_COURSES[2], "2023-credits": "7.5"},
    ]
    monkeypatch.setattr(course_tools, "get_courses", lambda: records)
    result = list_courses(credits=5.5, accreditation=AccreditationYear("2023"))

    assert [m.name for m in result.items] == ["Бази на податоци"]


def test_credits_filter_works_without_other_filters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [
        {**_COURSES[0], "2023-credits": "5.5"},
        {**_COURSES[1], "2023-credits": "6"},
    ]
    monkeypatch.setattr(course_tools, "get_courses", lambda: records)

    assert [m.name for m in list_courses(credits=5.5).items] == [records[0]["name"]]
    assert list_courses(credits=4).items == []


@pytest.mark.parametrize(
    ("query", "former_name"),
    [
        ("internet programiranje", "Интернет програмирање"),
        ("програмирање за", "Програмирање за интернет"),
        ("веб-програмирање", None),
        ("бази на податоци", None),
        ("веб", None),
        (None, None),
    ],
)
def test_course_found_by_an_old_name_carries_it(
    monkeypatch: pytest.MonkeyPatch,
    query: str | None,
    former_name: str | None,
) -> None:
    old_names = [
        "Интернет програмирање",
        "Напредно програмирање за интернет",
        "Програмирање за интернет",
        "Веб-програмирање",
        "Бази на податоци",
    ]
    monkeypatch.setattr(
        course_tools,
        "former_course_names",
        lambda: {"Веб програмирање": old_names},
    )
    found = {m.name: m.former_name for m in list_courses(query=query).items}

    assert found["Веб програмирање"] == former_name


def test_query_works_without_former_names(monkeypatch: pytest.MonkeyPatch) -> None:
    def unreachable(_collection: str, _params: dict[str, str | int]) -> list[dict]:
        raise httpx.ConnectError("down")

    monkeypatch.undo()
    monkeypatch.setattr(course_tools, "get_courses", lambda: _COURSES)
    monkeypatch.setattr(directus_lookup, "get_directus_items", unreachable)

    assert _names(query="веб") == ["Веб програмирање"]


def test_lists_what_each_course_requires(monkeypatch: pytest.MonkeyPatch) -> None:
    first, second = _COURSES[0], _COURSES[1]
    records = [first | {"2023-prerequisite": "Структурно програмирање"}, second]
    monkeypatch.setattr(course_tools, "get_courses", lambda: records)

    result = list_courses(program=StudyProgram.KN, semester=5)

    assert [
        (item.accreditations or {})["2023"].prerequisite for item in result.items
    ] == ["Структурно програмирање", "нема"]


def test_leaves_requirements_out_of_a_plain_search() -> None:
    result = list_courses(query="Веб програмирање")

    assert result.items[0].accreditations is None


def test_filters_to_courses_without_a_prerequisite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [_COURSES[0] | {"2023-prerequisite": "150 кредити"}, *_COURSES[1:]]
    monkeypatch.setattr(course_tools, "get_courses", lambda: records)

    result = list_courses(semester=5, without_prerequisite=True)

    assert [item.name for item in result.items] == ["Веб програмирање"]


def test_marks_only_courses_that_are_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    records = [_COURSES[0] | {"2023-available": "FALSE"}, _COURSES[1]]
    monkeypatch.setattr(course_tools, "get_courses", lambda: records)

    result = list_courses(semester=5)

    assert [(item.accreditations or {})["2023"].active for item in result.items] == [
        False,
        None,
    ]


def _requires(name: str, abbreviation: str, text: str) -> dict:
    return _course(name, abbreviation, 5, {}, {}) | {"2023-prerequisite": text}


@pytest.mark.parametrize(
    ("prerequisite", "expected"),
    [
        ("Мрежи", ["Рутирање"]),
        # Its 2018 name, which other prerequisites still use.
        ("Стари мрежи", ["Облак", "Протоколи"]),
        ("НМ", ["Облак", "Протоколи"]),
        ("150 krediti", ["Пракса"]),
        ("150 кредити", ["Пракса"]),
        ("Нешто друго", []),
    ],
)
def test_finds_the_courses_that_require_one(
    monkeypatch: pytest.MonkeyPatch,
    prerequisite: str,
    expected: list[str],
) -> None:
    advanced = _course("Напредни мрежи", "НМ", 5, {}, {}) | {
        "2018-available": "TRUE",
        "2018-name": "Стари мрежи",
    }
    records = [
        advanced,
        _requires("Облак", "Об", "Напредни мрежи или 150"),
        _requires("Протоколи", "Пр", "Стари мрежи"),
        _requires("Пракса", "Пкс", "150 кредити"),
        # Its name is inside the longer ones, but it is another course.
        _course("Мрежи", "М", 5, {}, {}),
        _requires("Рутирање", "Р", "Мрежи"),
    ]
    monkeypatch.setattr(course_tools, "get_courses", lambda: records)

    result = list_courses(prerequisite=prerequisite)

    assert [item.name for item in result.items] == expected


def test_reports_only_the_accreditation_that_requires_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    course = _requires("Облак", "Об", "Бази на податоци") | {
        "2018-available": "TRUE",
        "2018-name": "Облак",
        "2018-prerequisite": "Виртуелизација",
    }
    monkeypatch.setattr(course_tools, "get_courses", lambda: [*_COURSES, course])

    result = list_courses(prerequisite="Бази на податоци")

    assert [list(item.accreditations or {}) for item in result.items] == [["2023"]]


def test_a_programmes_own_semester_replaces_the_usual_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    states = {"kn": "изборен", "pit": "задолжителен (сем. 1)"}
    course = _course("Дискретна математика", "ДМ", 2, {}, states)
    monkeypatch.setattr(course_tools, "get_courses", lambda: [course])

    def found(program: StudyProgram, semester: int) -> bool:
        return bool(list_courses(program=program, semester=semester).items)

    assert found(StudyProgram.KN, 2)
    assert found(StudyProgram.PIT, 1)
    assert not found(StudyProgram.PIT, 2)
    listed = list_courses(program=StudyProgram.PIT, semester_type=SemesterType.WINTER)
    assert (listed.items[0].accreditations or {})["2023"].semester == 1


def test_a_programmes_own_semester_decides_whether_the_course_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    states = {"kn": "изборен", "pit": "задолжителен (сем. 2)"}
    course = _course("Дискретна математика", "ДМ", 1, {}, states) | {
        "2023-available": "FALSE",
    }
    monkeypatch.setattr(course_tools, "get_courses", lambda: [course])
    monkeypatch.setattr(course_tools, "is_open", lambda window: window[1] > "2031-12")

    def active(program: StudyProgram) -> bool | None:
        result = list_courses(program=program)
        return (result.items[0].accreditations or {})["2023"].active

    assert active(StudyProgram.KN) is False
    # A summer course can be passed until the January session after its last year.
    assert active(StudyProgram.PIT) is None


@pytest.mark.parametrize(
    ("filters", "year"),
    [
        ({"semester": 4}, "2025/2026"),
        ({"semester_type": SemesterType.SUMMER}, "2025/2026"),
        ({}, "2025/2026"),
        ({"semester": 5}, "2026/2027"),
        ({"semester_type": SemesterType.WINTER}, "2026/2027"),
    ],
)
def test_ranking_skips_a_summer_semester_that_has_not_started(
    monkeypatch: pytest.MonkeyPatch,
    filters: dict,
    year: str,
) -> None:
    early = _course(
        "Компјутерски звук",
        "КЗ",
        6,
        {"2025/2026": 40, "2026/2027": 10},
        {"kn": "изборен"},
    )
    monkeypatch.setattr(course_tools, "get_courses", lambda: [*_COURSES, early])

    result = list_courses(sort_by_participants=True, **filters)

    assert result.participants_year == year


def test_current_year_counts_once_the_summer_semester_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = _course(
        "Нов предмет", "НП2", 6, {"2025/2026": 40, "2026/2027": 600}, {"kn": "изборен"}
    )
    monkeypatch.setattr(course_tools, "get_courses", lambda: [*_COURSES, started])

    assert list_courses(sort_by_participants=True).participants_year == "2026/2027"


def test_electives_say_where_the_course_is_mandatory() -> None:
    result = list_courses(status=CourseStatus.ELECTIVE)

    entries = {
        match.name: match.accreditations["2023"].mandatory_in
        for match in result.items
        if match.accreditations
    }
    assert entries == {
        "Бази на податоци": "КН, СИИС (4 г.)",
        "Веб програмирање": "СИИС",
        "Вовед во паметни градови": None,
    }
    own = list_courses(status=CourseStatus.ELECTIVE, program=StudyProgram.PIT)
    assert own.items[0].accreditations is not None
    assert own.items[0].accreditations["2023"].mandatory_in is None


def test_a_prerequisite_abbreviation_is_named_in_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [
        _course("Напредни мрежи", "НМ", 5, {}, {}),
        _requires("Облак", "Об", "Напредни мрежи"),
    ]
    monkeypatch.setattr(course_tools, "get_courses", lambda: records)

    note = "Кратенката „НМ“ значи: „Напредни мрежи“."
    assert list_courses(prerequisite="НМ").note == note
    assert list_courses(prerequisite="Напредни мрежи").note is None
    assert list_courses().note is None
