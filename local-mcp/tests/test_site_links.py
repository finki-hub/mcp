import pytest

from app.tools import room, thesis_search
from app.utils import site_links

_TIMETABLE = {
    "teachers": [{"id": "-80", "name": "Игор  Мишковски"}],
    "classrooms": [
        {"id": "1", "name": "ЛАБ 117"},
        {"id": "2", "name": "112 МФ"},
        {"id": "3", "name": "112 МФС"},
        {"id": "4", "name": "223"},
        {"id": "5", "name": "Б 2.1"},
    ],
}


@pytest.fixture
def timetable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        site_links,
        "get_timetables",
        lambda: [
            {"id": 30, "dateFrom": "2026-02-01"},
            {"id": 31, "dateFrom": "2026-10-01"},
            {"id": 32, "dateFrom": "2027-01-01", "hidden": True},
        ],
    )
    monkeypatch.setattr(
        site_links,
        "get_timetable_detail",
        lambda id: _TIMETABLE if id == "31" else {},
    )


@pytest.mark.usefixtures("timetable")
def test_links_a_teacher_in_the_latest_timetable_by_its_name_there() -> None:
    assert site_links.timetable_url("teacher", "игор мишковски") == (
        "https://timetables.finki-hub.com/?view=teacher&entity="
        "%D0%98%D0%B3%D0%BE%D1%80%20%D0%9C%D0%B8%D1%88%D0%BA%D0%BE%D0%B2%D1%81%D0%BA%D0%B8"
    )
    assert site_links.timetable_url("teacher", "Деканат") is None


@pytest.mark.usefixtures("timetable")
def test_links_a_room_by_its_name_or_its_number_when_one_room_has_it() -> None:
    assert site_links.timetable_url("classroom", "117") == (
        "https://timetables.finki-hub.com/?view=classroom&entity=%D0%9B%D0%90%D0%91%20117"
    )
    assert site_links.timetable_url("classroom", "223") is not None
    assert site_links.timetable_url("classroom", "112") is None
    assert site_links.timetable_url("classroom", "2") is None
    assert site_links.timetable_url("teacher", "117") is None


def test_gives_no_timetable_link_when_the_timetables_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail() -> list[dict]:
        raise RuntimeError("down")

    monkeypatch.setattr(site_links, "get_timetables", fail)

    assert site_links.timetable_url("teacher", "Игор Мишковски") is None


def test_thesis_links_match_the_site_keys() -> None:
    # Keys from the site's getThesisKey for the same theses.
    assert site_links.thesis_url(
        "bachelor",
        title="Path planning",
        student="Иван  Стојанов",
        student_index=None,
        mentor="Ана Петровска",
    ) == "https://theses.finki-hub.com/?thesis=" + site_links._thesis_key(  # noqa: SLF001
        "Иван Стојанов", "Path planning", "Ана Петровска"
    )
    assert site_links._thesis_key("a", "b", "c") == "1ncs92v"  # noqa: SLF001
    assert (
        site_links.thesis_url(
            "master",
            title="T",
            student="Савиќ Ана",
            student_index="249026",
            mentor="M",
        )
        == "https://theses.finki-hub.com/masters?thesis="
        + site_links._thesis_key("249026 - Савиќ Ана", "T", "M")  # noqa: SLF001
    )
    assert (
        site_links.thesis_url(
            "bachelor", title="T", student=None, student_index=None, mentor="M"
        )
        is None
    )


@pytest.mark.usefixtures("timetable")
def test_tools_carry_the_links(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        room, "get_rooms", lambda: [{"name": "117", "type": "Лабораторија"}]
    )
    monkeypatch.setattr(room, "get_staff", list)
    assert room.get_room_data("117").rooms[0].timetable_url is not None  # type: ignore[index]

    match = thesis_search._match(  # noqa: SLF001
        thesis_search.ThesisKind.BACHELOR,
        {"title": "T", "student_name": "S", "student_index": "1", "mentor": "M"},
        None,
        "2026-12-26",
    )
    assert match.url is not None
    assert match.url.startswith("https://theses.finki-hub.com/?thesis=")


def test_a_thesis_with_odd_fields_still_gets_a_link() -> None:
    assert site_links.thesis_url(
        "bachelor", title="T", student="S", student_index=203233, mentor="M"
    ) == "https://theses.finki-hub.com/?thesis=" + site_links._thesis_key(  # noqa: SLF001
        "203233 - S", "T", "M"
    )
    assert (
        site_links.thesis_url(
            "bachelor", title="T", student="S", student_index=None, mentor={"id": 1}
        )
        is None
    )
