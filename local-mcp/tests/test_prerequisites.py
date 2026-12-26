import pytest

from app.schemas.course_details import CourseInclude, CourseUnlock
from app.tools import course_details, directus_lookup
from app.tools import prerequisites as prerequisite_tools
from app.tools.course_details import _prerequisite_courses, get_course
from app.tools.directus_lookup import Found
from app.tools.prerequisites import courses_unlocked_by, name_index, named_courses

_NAMES = [
    "Компјутерски мрежи",
    "Компјутерски мрежи и безбедност",
    "Оперативни системи",
    "Бази на податоци",
    "Напредни бази на податоци",
    "Веројатност и статистика",
]


def _entry(
    name: str, prerequisites: str | None, code: str = "2023", *, published: bool = True
) -> dict:
    return {
        "name": name,
        "prerequisites": prerequisites,
        "generation": {"code": code, "published": published},
        "course_links": [{"course": {"name": name}}],
    }


def test_names_with_and_inside_are_matched_whole() -> None:
    found = named_courses(
        "Оперативни системи и (Компјутерски мрежи или Компјутерски мрежи и безбедност)",
        name_index(_NAMES),
    )

    assert found == {
        "оперативни системи",
        "компјутерски мрежи",
        "компјутерски мрежи и безбедност",
    }


def test_a_longer_name_does_not_count_as_its_prefix() -> None:
    assert named_courses("Компјутерски мрежи и безбедност", name_index(_NAMES)) == {
        "компјутерски мрежи и безбедност",
    }
    assert named_courses("Напредни бази на податоци", name_index(_NAMES)) == {
        "напредни бази на податоци",
    }


def test_case_and_spacing_do_not_matter() -> None:
    assert named_courses(
        "компјутерски  мрежи или Бази на податоци", name_index(_NAMES)
    ) == {
        "компјутерски мрежи",
        "бази на податоци",
    }


def test_unlocked_courses_newest_accreditation_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entries = [
        _entry("Компјутерски мрежи", None),
        _entry("Компјутерски мрежи и безбедност", None),
        _entry("Бази на податоци", None),
        _entry(
            "Дистрибуирани системи",
            "Оперативни системи и (Компјутерски мрежи или Компјутерски мрежи и безбедност)",
        ),
        _entry("Етичко хакирање", "Компјутерски мрежи и безбедност"),
        _entry("Дизајн на компјутерски мрежи", "Компјутерски мрежи", "2018"),
        _entry("Скриен предмет", "Компјутерски мрежи", "2026", published=False),
        _entry("Напредни бази на податоци", "Бази на податоци"),
    ]
    monkeypatch.setattr(prerequisite_tools, "get_directus_items", lambda *_: entries)

    unlocked = courses_unlocked_by(["Компјутерски мрежи"])

    assert [(row.accreditation, row.course) for row in unlocked] == [
        ("2023", "Дистрибуирани системи"),
        ("2018", "Дизајн на компјутерски мрежи"),
    ]
    assert unlocked[0].prerequisites.startswith("Оперативни системи и")


def test_the_unlocked_courses_say_how_to_narrow_them_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = {"id": 1, "name": "Бази на податоци"}
    unlock = CourseUnlock(
        course="Администрација на бази на податоци",
        accreditation="2023",
        prerequisites="Бази на податоци",
    )
    unlocked = [unlock]
    monkeypatch.setattr(course_details, "get_directus_items", lambda *_: [record])
    monkeypatch.setattr(
        course_details, "find_course", lambda _: Found(record, None, None)
    )
    monkeypatch.setattr(course_details, "courses_unlocked_by", lambda _: unlocked)

    note = get_course("Бази на податоци", [CourseInclude.UNLOCKS]).unlocks_note

    assert note is not None
    assert "`prerequisite`: „Бази на податоци“" in note
    unlocked.clear()
    empty = get_course("Бази на податоци", [CourseInclude.UNLOCKS])
    assert empty.unlocks_note is None


def test_a_prerequisite_lists_its_courses_with_abbreviations() -> None:
    labels = {
        "Мрежи": "Мрежи (М)",
        "Напредни мрежи": "Напредни мрежи (НМ)",
        "Стари мрежи": "Напредни мрежи (НМ)",
        "Облак": "Облак (Об)",
    }

    def courses(text: str | None) -> list[str] | None:
        return _prerequisite_courses(text, labels)

    assert courses("Напредни мрежи или Облак") == ["Напредни мрежи (НМ)", "Облак (Об)"]
    assert courses("Стари мрежи") == ["Напредни мрежи (НМ)"]
    assert courses("150 кредити") is None
    assert courses(None) is None


def test_course_labels_prefer_undergraduate_and_current_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def course(
        name: str, abbreviation: str | None, cycle: str, *former: str
    ) -> dict[str, object]:
        members = [{"label": label} for label in former]
        return {
            "name": name,
            "abbreviation": abbreviation,
            "degree_cycle": cycle,
            "equivalencies": [{"members": members}],
        }

    courses = [
        course("Мрежи", "ММ", "second"),
        course("Мрежи", "М", "first"),
        course("Напредни мрежи", None, "first", "Мрежи", "Стари мрежи"),
        course("Облак", "Об", "first", "Системи"),
        course("Пракса", "П", "first", "Системи"),
    ]
    monkeypatch.setattr(
        directus_lookup, "get_directus_items", lambda *_args, **_kwargs: courses
    )
    assert directus_lookup.course_labels_by_name() == {
        "Мрежи": "Мрежи (М)",
        "Напредни мрежи": "Напредни мрежи",
        "Стари мрежи": "Стари мрежи, сега Напредни мрежи",
        "Облак": "Облак (Об)",
        "Пракса": "Пракса (П)",
        "Системи": "Системи",
    }
