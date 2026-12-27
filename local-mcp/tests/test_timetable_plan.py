import json

import anyio
import pytest

from app.main import app
from app.schemas.timetable import TimetableDay
from app.tools import directus_lookup, schedule, timetable_plan
from app.tools.calendar import ClassDays
from app.tools.timetable_plan import plan_timetable

_NAMES = {1: "Алгебра", 2: "Бази", 3: "Вовед", 4: "Графови", 5: "Дизајн"}
_COURSES = [
    {"id": key, "name": name, "name_en": None, "abbreviation": None}
    for key, name in _NAMES.items()
]


def _slot(
    course: int, kind: str, day: int, hours: str, groups: str, **values: object
) -> dict:
    starts, ends = hours.split("-")
    return {
        "subject": _NAMES[course],
        "kind": kind,
        "day": day,
        "starts": starts,
        "ends": ends,
        "groups": groups,
        "course": {"id": course, "name": _NAMES[course]},
        **values,
    }


_SLOTS = [
    # Group A of Алгебра clashes with the only class of Бази; B does not.
    _slot(1, "п", 1, "08:10-09:45", "1г-А"),
    _slot(1, "ав", 2, "08:10-09:45", "1г-А"),
    _slot(1, "п", 3, "08:10-09:45", "1г-Б"),
    _slot(1, "ав", 1, "10:00-11:45", "1г-Б"),
    _slot(2, "п", 1, "09:00-10:00", "2г-А"),
    # Always over the class of Бази.
    _slot(3, "п", 1, "09:30-11:00", "3г-А"),
    # In English, though earlier in the list.
    _slot(4, "п", 1, "11:00-11:45", "1y-SEIS"),
    _slot(4, "п", 5, "15:00-16:45", "1г-А"),
]


@pytest.fixture(autouse=True)
def _directus(monkeypatch: pytest.MonkeyPatch) -> None:
    tables: dict[str, list[dict]] = {
        "courses": _COURSES,
        "timetables": [{"id": 1, "title": "raspored (10/10/2026 - 15/1/2027)"}],
        "timetable_slots": _SLOTS,
        "course_curricula": [{"entry": {"semester": 2}}],
    }

    def read(collection: str, params: object = None) -> list[dict]:
        del params
        return tables.get(collection, [])

    monkeypatch.setattr(directus_lookup, "get_directus_items", read)
    monkeypatch.setattr(schedule, "get_directus_items", read)
    monkeypatch.setattr(
        timetable_plan,
        "coming_class_days",
        lambda _: ClassDays("2027-01-12", ["2027-01-07"], {}),
    )


def _hours(plan: timetable_plan.TimetablePlan) -> list[tuple[str, str | None]]:
    return [(entry.day.value, entry.starts) for entry in plan.entries]


def test_takes_the_group_that_does_not_clash() -> None:
    result = plan_timetable(["Алгебра", "Бази"])

    assert result.plans
    # Group A has its lecture over the one of Бази.
    assert _hours(result.plans[0]) == [
        ("Понеделник", "09:00"),
        ("Понеделник", "10:00"),
        ("Среда", "08:10"),
    ]
    assert result.plans[0].days == 2
    assert result.classes_until == "2027-01-12"
    assert result.days_without_classes == ["2027-01-07"]
    assert result.clashes is None


def test_names_the_courses_that_always_clash() -> None:
    result = plan_timetable(["Алгебра", "Бази", "Вовед"])

    assert result.plans is None
    assert result.clashes == ["Бази и Вовед"]


def test_says_when_only_all_courses_together_do_not_fit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slots = [
        _slot(1, "п", 1, "08:00-09:00", "А"),
        _slot(1, "п", 1, "09:00-10:00", "Б"),
        _slot(2, "п", 1, "08:00-09:00", "А"),
        _slot(2, "п", 1, "09:00-10:00", "Б"),
        _slot(4, "п", 1, "08:00-09:00", "А"),
        _slot(4, "п", 1, "09:00-10:00", "Б"),
    ]
    monkeypatch.setattr(timetable_plan, "timetable_slots", lambda _: slots)

    result = plan_timetable(["Алгебра", "Бази", "Графови"])

    assert result.plans is None
    assert result.clashes is None
    assert result.note == "Секои два предмета се вклопуваат, но сите заедно не."


def test_keeps_the_wishes() -> None:
    result = plan_timetable(["Алгебра"], days_off=[TimetableDay.MONDAY])
    assert result.plans
    assert _hours(result.plans[0]) == [("Вторник", "08:10"), ("Среда", "08:10")]

    late = plan_timetable(["Алгебра", "Бази"], not_before="12:00")
    assert late.plans is None
    assert late.unavailable == ["Алгебра", "Бази"]
    assert late.note == (
        "Нема план. „Алгебра“ има предавање само во понеделник 08:10-09:45, среда 08:10-09:45"
        " и аудиториски вежби само во понеделник 10:00-11:45, вторник 08:10-09:45."
        " „Бази“ има предавање само во понеделник 09:00-10:00."
    )


def test_names_only_the_class_against_the_wishes() -> None:
    lecture = plan_timetable(["Алгебра"], not_before="10:00")
    assert lecture.note == (
        "Нема план. „Алгебра“ има предавање само во понеделник 08:10-09:45, "
        "среда 08:10-09:45, а другите часови одговараат."
    )


def test_prefers_the_asked_group_and_classes_in_macedonian() -> None:
    result = plan_timetable(["Алгебра"], group="1г-Б")
    assert result.plans
    assert {entry.groups for entry in result.plans[0].entries} == {"1г-Б"}

    macedonian = plan_timetable(["Графови"])
    assert macedonian.plans
    assert [entry.groups for entry in macedonian.plans[0].entries] == ["1г-А"]
    english = plan_timetable(["Графови"], group="1y-SEIS")
    assert english.plans
    assert [entry.groups for entry in english.plans[0].entries] == ["1y-SEIS"]


def test_attends_every_class_of_a_group(monkeypatch: pytest.MonkeyPatch) -> None:
    slots = [
        _slot(1, "п", 2, "18:00-19:45", "А"),
        _slot(1, "п", 4, "18:00-19:45", "А"),
        _slot(1, "ав", 4, "20:00-20:45", "А"),
        _slot(1, "п+ав", 4, "18:00-20:45", "Б"),
        _slot(2, "п", 4, "19:00-19:45", "А"),
    ]
    monkeypatch.setattr(timetable_plan, "timetable_slots", lambda _: slots)

    alone = plan_timetable(["Алгебра"])
    assert alone.plans
    assert [plan.days for plan in alone.plans] == [1, 2]
    assert plan_timetable(["Алгебра", "Бази"]).clashes == ["Алгебра и Бази"]


def test_a_class_two_courses_share_is_no_clash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shared = _slot(
        1,
        "п",
        1,
        "08:00-09:45",
        "А",
        courses=[{"course": {"id": 2, "name": "Бази"}}],
    )
    monkeypatch.setattr(timetable_plan, "timetable_slots", lambda _: [shared])

    result = plan_timetable(["Алгебра", "Бази"])

    assert result.plans
    assert len(result.plans[0].entries) == 1


def test_plans_the_rest_without_a_course_of_the_other_semester() -> None:
    result = plan_timetable(["Дизајн", "Алгебра", "Бази"])

    assert result.not_held == ["„Дизајн“ се слуша во летен семестар."]
    assert result.courses == ["Алгебра", "Бази"]
    assert result.plans


def test_has_no_plan_when_one_of_several_courses_is_left() -> None:
    result = plan_timetable(["Дизајн", "Бази"])

    assert result.not_held
    assert result.courses == ["Бази"]
    assert result.plans is None


def test_reports_an_unknown_course() -> None:
    result = plan_timetable(["Непостоечки предмет", "Бази"])
    assert result.error
    assert result.plans is None


def test_the_tool_answers() -> None:
    async def main() -> dict:
        result = await app.call_tool("plan_timetable", {"courses": ["Бази"]})
        return json.loads(result.content[0].text)  # type: ignore[union-attr]

    payload = anyio.run(main)
    assert payload["plans"][0]["days"] == 1


def _use(monkeypatch: pytest.MonkeyPatch, *slots: dict) -> None:
    monkeypatch.setattr(timetable_plan, "timetable_slots", lambda _: list(slots))


def test_a_joint_class_still_needs_the_lab(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(
        monkeypatch,
        _slot(1, "п+ав", 1, "08:00-10:45", "А"),
        _slot(1, "лв", 2, "08:00-09:45", "А"),
    )
    result = plan_timetable(["Алгебра"])
    assert result.plans
    assert [len(plan.entries) for plan in result.plans] == [2]


def test_a_lecture_next_to_joint_classes_is_not_the_whole_course(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(
        monkeypatch,
        _slot(1, "п", 1, "08:00-09:45", "А, Б"),
        _slot(1, "п+ав", 2, "08:00-10:45", "Б"),
    )
    result = plan_timetable(["Алгебра"])
    assert result.plans
    assert [len(plan.entries) for plan in result.plans] == [2]


def test_plans_no_group_with_a_class_without_a_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    untimed = {**_slot(1, "ав", 1, "10:00-11:45", "А"), "starts": None}
    _use(monkeypatch, _slot(1, "п", 1, "08:00-09:45", "А"), untimed)
    result = plan_timetable(["Алгебра"])
    assert result.plans is None
    assert result.unavailable == ["Алгебра"]


def test_tells_courses_with_the_same_name_apart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    twins = [
        {**_COURSES[0], "abbreviation": "АЛ", "degree_cycle": "first"},
        {**_COURSES[0], "id": 9, "abbreviation": "АЛМ", "degree_cycle": "second"},
    ]
    monkeypatch.setattr(
        directus_lookup, "get_directus_items", lambda *_args, **_kwargs: twins
    )
    second = {
        **_slot(1, "п", 1, "09:00-10:45", "Б"),
        "course": {"id": 9, "name": "Алгебра"},
    }
    _use(monkeypatch, _slot(1, "п", 1, "08:00-09:45", "А"), second)
    result = plan_timetable(["АЛ", "АЛМ"])
    assert result.courses
    assert len(set(result.courses)) == 2
    assert result.clashes


def test_prefers_the_group_that_attends_all_its_classes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(
        monkeypatch,
        _slot(1, "п", 1, "08:00-09:45", "1y-SEIS, 1г-А"),
        _slot(1, "п", 2, "08:00-09:45", "1г-А"),
    )
    for group in (None, "1г-А"):
        result = plan_timetable(["Алгебра"], group=group)
        assert result.plans
        assert len(result.plans[0].entries) == 2


def test_avoids_classes_in_english_when_the_group_has_none() -> None:
    result = plan_timetable(["Графови"], group="2г-Б")
    assert result.plans
    assert result.plans[0].entries[0].groups == "1г-А"


def test_offers_the_same_week_once(monkeypatch: pytest.MonkeyPatch) -> None:
    both = {"courses": [{"course": {"id": 2, "name": "Бази"}}]}
    _use(
        monkeypatch,
        _slot(1, "п", 1, "08:00-09:45", "А", **both),
        _slot(1, "п", 2, "08:00-09:45", "Б", **both),
    )
    result = plan_timetable(["Алгебра", "Бази"])
    assert result.plans
    weeks = [tuple(entry.day for entry in plan.entries) for plan in result.plans]
    assert len(weeks) == len(set(weeks)) == 3


def test_says_when_not_all_was_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(timetable_plan, "_MAX_STEPS", 3)
    result = plan_timetable(["Алгебра", "Бази"])
    assert result.note


def test_a_group_with_a_joint_class_is_not_planned_without_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(
        monkeypatch,
        _slot(1, "п", 1, "08:00-09:45", "А"),
        _slot(1, "ав", 1, "10:00-11:45", "А"),
        _slot(1, "п+ав", 5, "08:00-10:45", "А"),
    )
    result = plan_timetable(["Алгебра"], days_off=[TimetableDay.FRIDAY])
    assert result.plans is None
    assert result.unavailable == ["Алгебра"]


def test_the_asked_group_comes_before_the_language(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(
        monkeypatch,
        _slot(1, "п", 1, "08:00-09:45", "1y-SEIS"),
        _slot(1, "п", 2, "08:00-09:45", "1г-А"),
        _slot(1, "ав", 3, "08:00-09:45", "2y-SEIS"),
        _slot(1, "ав", 4, "08:00-09:45", "1г-А"),
    )
    result = plan_timetable(["Алгебра"], group="1y-SEIS")
    assert result.plans
    assert result.plans[0].entries[0].groups == "1y-SEIS"
