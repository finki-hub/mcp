import pytest

from app.schemas.defense import (
    DiplomaPayload,
    InvalidUpstreamStudentError,
    MasterPayload,
    parse_upstream_student,
)
from app.tools import diploma
from app.tools.defense import (
    DefenseLookupFailure,
    DefenseLookupSuccess,
    StudentNameFilter,
    collapse_defense_records,
    resolve_defense_lookup,
)


def _master(
    student: str,
    title: str = "Наслов",
    date: str = "01.01.2015",
    mentor: str = "Ментор",
) -> MasterPayload:
    return MasterPayload.model_validate(
        {
            "dateOfPresentation": date,
            "description": "",
            "fileId": None,
            "member": "",
            "mentor": mentor,
            "president": "",
            "status": "24. Магистерската е завршена.",
            "student": student,
            "title": title,
        }
    )


def test_reads_a_student_with_an_index() -> None:
    parsed = parse_upstream_student("0249048 - Петров Марко")
    assert (parsed.canonical_index, parsed.name) == ("249048", "Петров Марко")


def test_reads_a_student_named_without_an_index() -> None:
    parsed = parse_upstream_student(" Марко Петров ")
    assert (parsed.canonical_index, parsed.name) == (None, "Марко Петров")


@pytest.mark.parametrize("raw", ["", "   ", "249048", "249048 -", "(-)"])
def test_refuses_a_student_with_no_name(raw: str) -> None:
    with pytest.raises(InvalidUpstreamStudentError):
        parse_upstream_student(raw)


def test_finds_a_master_by_name_without_an_index() -> None:
    masters = [_master("Марко Петров"), _master("249001 - Ана Анова")]

    outcome = resolve_defense_lookup(masters, StudentNameFilter("Марко Петров"))

    assert isinstance(outcome, DefenseLookupSuccess)
    assert outcome.record.student == "Марко Петров"
    assert outcome.canonical_index is None


def test_keeps_the_latest_thesis_of_a_student_without_an_index() -> None:
    masters = [
        _master("Марко Петров", "Стар", "01.01.2014"),
        _master("Марко Петров", "Нов", "01.01.2016"),
        _master("Ана Анова", "Друг"),
    ]

    titles = [
        m.title
        for m in collapse_defense_records(masters, lambda m: m.date_of_presentation)
    ]

    assert titles == ["Нов", "Друг"]


def test_tells_apart_a_name_with_and_without_an_index() -> None:
    masters = [_master("Марко Петров"), _master("249048 - Марко Петров")]

    outcome = resolve_defense_lookup(masters, StudentNameFilter("Марко Петров"))

    assert isinstance(outcome, DefenseLookupFailure)


def test_tells_apart_two_students_of_one_name_by_their_mentors() -> None:
    masters = [
        _master("Марко Петров", "Прв", "01.01.2012", mentor="Ана Анова"),
        _master("Марко Петров", "Втор", "01.01.2014", mentor="Иван Иванов"),
    ]

    kept = collapse_defense_records(masters, lambda m: m.date_of_presentation)
    outcome = resolve_defense_lookup(kept, StudentNameFilter("Марко Петров"))

    assert [m.title for m in kept] == ["Прв", "Втор"]
    assert isinstance(outcome, DefenseLookupFailure)


def test_a_diploma_tells_the_day_it_was_defended(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = DiplomaPayload.model_validate(
        {
            "dateOfSubmission": "2.11.2026",
            "description": "",
            "fileId": None,
            "member1": "",
            "member2": "",
            "mentor": "М",
            "status": "Одбрана",
            "student": "216022 - Ана Анова",
            "title": "Т",
        }
    )
    monkeypatch.setattr(diploma, "get_diplomas", lambda: [payload.to_public("")])
    monkeypatch.setattr(
        diploma,
        "bachelor_defence_days",
        lambda: {("216022", "2026-11-02"): "2026-12-21"},
    )

    found = diploma.get_diploma("216022").diploma

    assert found is not None
    assert found.defended == "2026-12-21"
