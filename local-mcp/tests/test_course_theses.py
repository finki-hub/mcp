import sys

import anyio
import pytest
from mcp.types import CallToolResult

from app.main import app
from app.schemas.course_details import CourseInclude
from app.schemas.thesis_search import ThesisKind, ThesisRole
from app.tools import course_details, directus_lookup, schedule, thesis_search
from app.tools.course_details import get_course
from app.tools.thesis_search import find_theses
from app.utils import theses

_STAFF = [
    {"id": 24, "name": "Весна Димитрова"},
    {"id": 97, "name": "Ристе Стојанов"},
]
_COURSES = [
    {
        "id": 9,
        "name": "Алгоритми и податочни структури",
        "name_en": "Algorithms and Data Structures",
        "abbreviation": "АПС",
        "equivalencies": [
            {
                "members": [
                    {"label": "Алгоритми"},
                    {"label": "Алгоритми и податочни структури"},
                ],
            },
        ],
    },
]


def _state(program: str, state: str) -> dict:
    return {"state": state, "program": {"name": program}}


_COURSE = {
    "id": 9,
    "name": "Алгоритми и податочни структури",
    "name_en": "Algorithms and Data Structures",
    "abbreviation": "АПС",
    "status": "active",
    "tags": "coding",
    "objectives": "Цели.",
    "content": "Предавања:\n1. Вовед.",
    "objectives_en": None,
    "content_en": "",
    "curricula": [
        {
            "credits": 6,
            "available": True,
            "generation": {"code": "2018", "published": True},
            "entry": {
                "name": "Алгоритми и податочни структури",
                "code": "F18L2W001",
                "semester": 3,
                "prerequisites": "Објектно-ориентирано програмирање",
                "program_states": [_state("КН", "задолжителен"), _state("ПИТ", "нема")],
            },
        },
        {
            "credits": 6,
            "available": True,
            "generation": {"code": "2023", "published": True},
            "entry": {
                "name": "Алгоритми и податочни структури",
                "code": "F23L2W001",
                "semester": 3,
                "prerequisites": "",
                "program_states": [_state("КН", "задолжителен")],
            },
        },
        {
            "credits": 6,
            "available": False,
            "generation": {"code": "2013", "published": False},
            "entry": {"name": "Алгоритми", "code": None},
        },
    ],
    "equivalencies": [
        {
            "members": [
                {
                    "label": "Алгоритми и податочни структури",
                    "generation": {"code": "2023"},
                },
                {"label": "Алгоритми", "generation": {"code": "2013"}},
            ],
        },
        {"members": [{"label": "Сам", "generation": {"code": "2023"}}]},
    ],
    "enrollments": [
        {"count": 877, "academic_year": {"label": "2025/2026"}},
        {"count": 0, "academic_year": {"label": "2015/2016"}},
        {"count": 468, "academic_year": {"label": "2026/2027"}},
    ],
}

_DEFENDED = "2026-01-15"
_BACHELOR = [
    {
        "id": 1,
        "title": "Блокчејн и паметни договори",
        "student_index": "0201010",
        "student_name": "Ана Анова",
        "mentor": "Весна Димитрова",
        "year": 2025,
        "status": "Одбрана",
        "submitted": "2025-06-01",
    },
    {
        "id": 2,
        "title": "Веб апликација",
        "student_name": "Борис Боров",
        "mentor": "Ристе Стојанов",
        "year": 2026,
        "status": "Одбрана",
        "submitted": "2026-02-01",
    },
]
_MASTER = [
    {
        "id": 7,
        "title": "Криптографски хеш функции",
        "student_name": "Ристо Стојанов",
        "mentor": "Весна Димитрова",
        "year": 2026,
        "status": "Завршена",
        "presented": "2026-03-01",
    },
]

_DOCTORAL = [
    {
        "id": 4,
        "title": "Квантно отпорна криптографија",
        "student_name": "Петар Петровски",
        "mentor": {"id": 24, "name": "Весна Димитрова"},
        "mentor_name": "Весна Димитрова",
        "year": 2024,
        "presented": "2024-05-10",
    },
    {
        "id": 5,
        "title": "Паралелни алгоритми",
        "student_name": "Марија Маркова",
        "mentor": None,
        "mentor_name": "Надворешен Ментор",
        "year": 2013,
        "presented": "2013-03-15",
    },
]


def _items(collection: str, params: dict[str, str | int]) -> list[dict]:
    if collection == "staff":
        return _STAFF
    if collection == "courses":
        return [_COURSE] if "filter[id][_eq]" in params else _COURSES
    if "filter[role][_eq]" in params:
        theses = _BACHELOR if collection == "bachelor_thesis_staff" else _MASTER
        return [
            {"thesis": thesis["id"], "staff": {"name": thesis["mentor"]}}
            for thesis in theses
        ]
    if collection == "bachelor_thesis_staff":
        rows = {
            24: [{"thesis": 1, "role": "mentor"}, {"thesis": 2, "role": "member"}],
            97: [{"thesis": 2, "role": "mentor"}],
        }
        return rows[int(params["filter[staff][_eq]"])]
    if collection == "master_thesis_staff":
        return (
            [{"thesis": 7, "role": "mentor"}]
            if params["filter[staff][_eq]"] == 24
            else []
        )
    if collection == "course_teaching":
        summer = {"id": 3, "title": "leten-2025-26", "date_from": "2026-02-23"}
        winter = {"id": 5, "title": "zimski-2025-26", "date_from": "2025-10-04"}
        return [
            {
                "role": "assistant",
                "periods": 2,
                "staff": {"name": "Ана Тодоровска"},
                "timetable": summer,
            },
            {
                "role": "professor",
                "periods": 2,
                "staff": {"name": "Ристе Стојанов"},
                "timetable": summer,
            },
            {
                "role": "professor",
                "periods": 2,
                "staff": {"name": "Стар Наставник"},
                "timetable": winter,
            },
        ]
    tables: dict[str, list[dict]] = {
        "bachelor_theses": _BACHELOR,
        "master_theses": _MASTER,
        "doctoral_dissertations": _DOCTORAL,
        "bachelor_thesis_stages": [
            {"student_index": "0201010", "submitted": "2025-06-01", "since": _DEFENDED}
        ],
        "timetables": [{"id": 1, "title": "raspored"}],
        "timetable_slots": [],
    }
    return tables[collection]


@pytest.fixture(autouse=True)
def _data(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in (
        course_details,
        directus_lookup,
        schedule,
        thesis_search,
        theses,
    ):
        monkeypatch.setattr(module, "get_directus_items", _items)


def test_course_base_only_by_default() -> None:
    course = get_course("АПС")

    assert course.name == "Алгоритми и податочни структури"
    assert course.curricula is None
    assert course.syllabus is None


def test_course_curricula_newest_first_without_unpublished_or_not_offered() -> None:
    course = get_course("aps", [CourseInclude.CURRICULA])

    assert [c.accreditation for c in course.curricula or []] == ["2023", "2018"]
    assert (course.curricula or [])[1].programs == {"КН": "задолжителен"}
    assert (course.curricula or [])[0].prerequisites is None
    assert (course.curricula or [])[0].name is None
    # Worked out from the accreditation and semester, never stored.
    for curriculum in course.curricula or []:
        if curriculum.semester is not None:
            assert curriculum.available_from is not None
            assert curriculum.available_until is not None
            assert curriculum.available is not None


def test_course_syllabus_equivalencies_and_enrollments() -> None:
    course = get_course(
        "Алгоритми и податочни структури",
        [
            CourseInclude.SYLLABUS,
            CourseInclude.EQUIVALENCIES,
            CourseInclude.ENROLLMENTS,
        ],
    )

    assert course.syllabus is not None
    assert course.syllabus.objectives == "Цели."
    assert course.syllabus.content_en is None
    assert course.equivalencies == [
        ["Алгоритми (2013)", "Алгоритми и податочни структури (2023)"],
    ]
    assert course.enrollments == {"2026/2027": 468, "2025/2026": 877}


def test_course_literature_by_accreditation_each_book_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    book = {
        "title": "Introduction to Algorithms",
        "authors": "Cormen",
        "publisher": None,
        "year": 2022,
        "required": True,
    }

    def link(
        code: str, literature: list[dict] | None, *, published: bool = True
    ) -> dict:
        return {
            "generation": {"code": code, "published": published},
            "entry": {"literature": literature},
        }

    record = {
        **_COURSE,
        "curricula": [
            link("2013", [book]),
            link("2013", [book]),
            link("2018", None),
            link("2023", [{**book, "required": False}]),
            link("2030", [book], published=False),
        ],
    }
    monkeypatch.setattr(
        course_details, "get_directus_items", lambda *_args, **_kwargs: [record]
    )

    literature = get_course("АПС", [CourseInclude.LITERATURE]).literature or []

    assert [(entry.accreditation, len(entry.books)) for entry in literature] == [
        ("2023", 1),
        ("2013", 1),
    ]
    assert literature[0].books[0].required is False
    assert literature[1].books[0].authors == "Cormen"


def test_course_teaching_comes_from_the_latest_timetable_it_is_in() -> None:
    course = get_course("АПС", [CourseInclude.TEACHING])

    assert course.teaching_timetable == "leten-2025-26"
    assert course.timetable is None
    assert [t.staff for t in course.teaching or []] == [
        "Ристе Стојанов",
        "Ана Тодоровска",
    ]


def test_course_found_by_a_former_name() -> None:
    course = get_course("algoritmi")

    assert course.name == "Алгоритми и податочни структури"
    assert course.former_name == "Алгоритми"
    assert get_course("АПС").former_name is None


def test_course_not_found() -> None:
    course = get_course("Непостоечки предмет")

    assert course.error
    assert course.curricula is None


def test_theses_of_a_staff_member_across_kinds_newest_first() -> None:
    result = find_theses(staff="Весна Димитрова")

    assert result.staff == "Весна Димитрова"
    assert [(t.kind, t.title, t.role) for t in result.items or []] == [
        (ThesisKind.MASTER, "Криптографски хеш функции", ThesisRole.MENTOR),
        (ThesisKind.BACHELOR, "Веб апликација", ThesisRole.MEMBER),
        (ThesisKind.BACHELOR, "Блокчејн и паметни договори", ThesisRole.MENTOR),
        (ThesisKind.DOCTORAL, "Квантно отпорна криптографија", ThesisRole.MENTOR),
    ]


def test_dissertations_name_their_mentor_only() -> None:
    mentor = find_theses(staff="Весна Димитрова", kind=ThesisKind.DOCTORAL)
    member = find_theses(staff="Весна Димитрова", role=ThesisRole.MEMBER)
    outside = find_theses(kind=ThesisKind.DOCTORAL, year=2013)

    assert [t.title for t in mentor.items or []] == ["Квантно отпорна криптографија"]
    assert ThesisKind.DOCTORAL not in {t.kind for t in member.items or []}
    assert [(t.mentor, t.defended) for t in outside.items or []] == [
        ("Надворешен Ментор", "2013-03-15"),
    ]
    assert find_theses(
        staff="Весна Димитрова",
        role=ThesisRole.PRESIDENT,
        kind=ThesisKind.DOCTORAL,
    ).error


def test_a_bachelors_registration_is_not_its_defence() -> None:
    result = find_theses(kind=ThesisKind.BACHELOR)

    assert [(t.registered, t.defended) for t in result.items or []] == [
        ("2026-02-01", None),
        ("2025-06-01", _DEFENDED),
    ]


def test_theses_by_role_kind_and_year() -> None:
    result = find_theses(
        staff="Весна Димитрова",
        role=ThesisRole.MENTOR,
        kind=ThesisKind.BACHELOR,
        year=2025,
    )

    assert [t.title for t in result.items or []] == ["Блокчејн и паметни договори"]


def test_theses_by_title_in_latin() -> None:
    result = find_theses(query="pametni dogovori")

    assert [t.title for t in result.items or []] == ["Блокчејн и паметни договори"]
    assert result.items is not None
    assert result.items[0].role is None


def test_theses_limit_reports_truncation() -> None:
    result = find_theses(year=2026, limit=1)

    assert result.total == 2
    assert result.truncated is True
    assert [t.title for t in result.items or []] == ["Криптографски хеш функции"]


def test_theses_by_student_index_or_name() -> None:
    by_index = find_theses(student="201010")
    by_name = find_theses(student="anova ana")

    assert [t.title for t in by_index.items or []] == ["Блокчејн и паметни договори"]
    assert (by_index.items or [])[0].student_index == "0201010"
    assert [t.title for t in by_name.items or []] == ["Блокчејн и паметни договори"]


def test_student_name_words_must_start_name_words() -> None:
    # "ов" is inside "Стојанов" and "Боров" but starts neither name word.
    assert [t.student for t in find_theses(student="ана").items or []] == ["Ана Анова"]
    assert [t.student for t in find_theses(student="бор").items or []] == [
        "Борис Боров"
    ]


def test_misspelt_student_name_falls_back_to_fuzzy() -> None:
    result = find_theses(student="Борис Боорв")

    assert [t.student for t in result.items or []] == ["Борис Боров"]


def test_theses_need_a_filter_and_role_needs_staff() -> None:
    assert find_theses().error
    assert find_theses(role=ThesisRole.MENTOR, year=2025).error


def test_latest_theses_of_one_kind() -> None:
    result = find_theses(kind=ThesisKind.BACHELOR, limit=1)

    assert result.total == 2
    assert [t.title for t in result.items or []] == ["Веб апликација"]


def test_president_searches_master_theses_only() -> None:
    result = find_theses(staff="Весна Димитрова", role=ThesisRole.PRESIDENT)

    assert result.error is None
    assert result.items == []
    assert find_theses(
        staff="Весна Димитрова",
        role=ThesisRole.PRESIDENT,
        kind=ThesisKind.BACHELOR,
    ).error


def test_a_thesis_without_a_date_sorts_by_its_year() -> None:
    _BACHELOR.append(
        {"id": 3, "title": "Без датум", "year": 2027, "status": "Пријава"},
    )
    try:
        result = find_theses(kind=ThesisKind.BACHELOR)
    finally:
        _BACHELOR.pop()

    assert (result.items or [])[0].title == "Без датум"


def test_get_course_tool_returns_structured_content() -> None:
    async def call() -> CallToolResult:
        result = await app.call_tool(
            "get_course",
            {"name": "АПС", "include": ["enrollments"]},
        )
        assert isinstance(result, CallToolResult)
        return result

    structured = anyio.run(call).structured_content

    assert structured is not None
    assert structured["enrollments"] == {"2026/2027": 468, "2025/2026": 877}


_FORMER = {
    "id": 8,
    "title": "Е-влада",
    "student_name": "Сара Сарова",
    "mentor": "Вангел Фуштиќ",
    "year": 2012,
    "status": "Завршена",
    "presented": "2012-05-01",
}


_FORMER_RISTO = {**_FORMER, "id": 9, "title": "Мрежи", "mentor": "Ристо Ристовски"}


@pytest.fixture
def _former_mentor(monkeypatch: pytest.MonkeyPatch) -> None:
    staff = [
        *_STAFF,
        {"id": 50, "name": "Вангел Ајановски"},
        {"id": 51, "name": "Ристо Ристов"},
        {"id": 52, "name": "Ристо Ристески"},
    ]

    def items(collection: str, params: dict[str, str | int]) -> list[dict]:
        if collection == "staff":
            return staff
        if collection == "master_theses":
            return [*_MASTER, _FORMER, _FORMER_RISTO]
        if collection == "bachelor_thesis_staff" and params["filter[staff][_eq]"] == 50:
            return []
        return _items(collection, params)

    for module in (directus_lookup, thesis_search):
        monkeypatch.setattr(module, "get_directus_items", items)


@pytest.mark.usefixtures("_former_mentor")
@pytest.mark.parametrize("query", ["Вангел Фуштиќ", "vangel fustik", "Фуштиќ"])
def test_a_former_staff_member_is_found_as_mentor(query: str) -> None:
    result = find_theses(staff=query)

    assert result.error is None
    assert result.staff == "Вангел Фуштиќ"
    assert [(t.title, t.role) for t in result.items or []] == [
        ("Е-влада", ThesisRole.MENTOR),
    ]


@pytest.mark.usefixtures("_former_mentor")
def test_a_current_staff_member_named_exactly_still_wins() -> None:
    result = find_theses(staff="Вангел Ајановски")

    assert result.staff == "Вангел Ајановски"
    assert result.total == 0


@pytest.mark.usefixtures("_former_mentor")
def test_a_former_mentor_is_never_a_committee_member() -> None:
    assert find_theses(staff="Вангел Фуштиќ", role=ThesisRole.MEMBER).error


@pytest.mark.usefixtures("_former_mentor")
def test_a_current_staff_member_is_never_taken_for_a_former_one() -> None:
    result = find_theses(staff="Весна Димитрова")

    assert result.staff == "Весна Димитрова"
    assert ThesisRole.MEMBER in {t.role for t in result.items or []}


@pytest.mark.usefixtures("_former_mentor")
def test_several_current_staff_stay_a_choice_with_the_former_mentor() -> None:
    result = find_theses(staff="Ристо")

    assert result.error
    assert "Ристо Ристовски" in (result.suggestions or [])


@pytest.mark.parametrize(
    ("today", "note"),
    [
        (
            "2026-12-26",
            (
                "Тековната академска година е 2026/2027: сè уште нема податоци. "
                "Минатата е 2025/2026: 519."
            ),
        ),
        (
            "2026-09-30",
            "Тековната академска година е 2025/2026: 519. Минатата е 2024/2025: 472.",
        ),
        (
            "2026-10-01",
            (
                "Тековната академска година е 2026/2027: сè уште нема податоци. "
                "Минатата е 2025/2026: 519."
            ),
        ),
        (
            "2025-01-15",
            (
                "Тековната академска година е 2024/2025: 472. "
                "Минатата е 2023/2024: нема податоци."
            ),
        ),
    ],
)
def test_enrollments_say_which_year_is_the_last(today: str, note: str) -> None:
    enrollments = {"2025/2026": 519, "2024/2025": 472}
    assert course_details._enrollments_note(enrollments, today) == note  # noqa: SLF001


def test_only_a_few_theses_come_with_their_abstracts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        {"id": n, "title": f"Наслов {n}", "year": year, "abstract": f"Апстракт {n}"}
        for n, year in enumerate((2024, 2024, 2024, 2024, 2025, 2025, 2025))
    ]
    monkeypatch.setattr(
        thesis_search, "get_directus_items", lambda *_args, **_kwargs: rows
    )

    def abstracts(year: int) -> list[str | None]:
        found = find_theses(kind=ThesisKind.DOCTORAL, year=year)
        return [thesis.abstract for thesis in found.items or []]

    assert sorted(filter(None, abstracts(2025))) == [
        "Апстракт 4",
        "Апстракт 5",
        "Апстракт 6",
    ]
    assert abstracts(2024) == [None] * 4


def test_a_staff_member_on_no_committee_is_found_as_the_author(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    own = {
        "id": 9,
        "title": "Поврзани податоци",
        "student_name": "Ристе Стојанов",
        "mentor": {"id": 24, "name": "Весна Димитрова"},
        "staff": 97,
        "year": 2017,
    }
    monkeypatch.setattr(sys.modules[__name__], "_DOCTORAL", [*_DOCTORAL, own])

    def search(staff: str, role: ThesisRole | None = None) -> tuple[list[str], bool]:
        found = find_theses(kind=ThesisKind.DOCTORAL, staff=staff, role=role)
        return [thesis.title for thesis in found.items or []], bool(found.note)

    assert search("Ристе Стојанов") == (["Поврзани податоци"], True)
    # Asked as the mentor, the one they wrote is not an answer.
    assert search("Ристе Стојанов", ThesisRole.MENTOR) == ([], False)
    assert search("Весна Димитрова") == (
        ["Квантно отпорна криптографија", "Поврзани податоци"],
        False,
    )
