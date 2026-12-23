from datetime import UTC, date, datetime

import pytest

from app.schemas.announcement import Board
from app.schemas.partner import Partner, PartnerTier
from app.tools import internship as internship_tools
from app.tools.internship import list_internships
from app.utils.announcements_client import AnnouncementRecord, AnnouncementSnapshot


def _ad(id: int, published: str, title: str, text: str) -> AnnouncementRecord:
    day = date.fromisoformat(published)
    return AnnouncementRecord(
        id=id,
        title=title,
        text=text,
        published=day,
        modified=day,
        url=f"https://finki.ukim.mk/?p={id}",
        title_words=frozenset(),
        body_words=frozenset(),
    )


_ADS = (
    _ad(1, "2025-01-10", "Java Intern", "Too old."),
    _ad(
        2,
        "2026-04-16",
        "Summer Internship – Full Stack",
        "VASS. Java, React. https://x.com/?c=vass",
    ),
    _ad(3, "2026-05-06", "Web Developer Intern", "Motion Source. ASP.NET, C#."),
    _ad(
        4,
        "2026-08-27",
        "CrazyLabs – Internship program",
        "JavaScript, fullstack. You can go deeper. Client: Ендава.",
    ),
    _ad(5, "2026-11-20", "QA Internship – Endava", "Write test cases."),
    _ad(6, "2026-12-01", "Junior Developer", "Java. Познавање на добри пракси."),
)
_PARTNERS = ("Ендава", "MOTION SOURCE", "Матрикс Глобал (crazy labs)", "VASS")


@pytest.fixture(autouse=True)
def _sources(monkeypatch: pytest.MonkeyPatch) -> None:
    def snapshot(board: Board) -> AnnouncementSnapshot:
        assert board is Board.JOBS
        return AnnouncementSnapshot(_ADS, datetime(2026, 12, 23, tzinfo=UTC), False)

    monkeypatch.setattr(internship_tools, "get_announcement_snapshot", snapshot)
    monkeypatch.setattr(internship_tools, "_today", lambda: date(2026, 12, 23))
    monkeypatch.setattr(
        internship_tools,
        "list_partners",
        lambda: [Partner(name=name, tier=PartnerTier.BASIC) for name in _PARTNERS],
    )


def _ids(*technologies: str) -> list[int]:
    return [item.id for item in list_internships(technologies).internships]


def test_lists_recent_internships_newest_first() -> None:
    result = list_internships()

    assert [item.id for item in result.internships] == [5, 4, 3, 2]
    assert (result.matched, result.total) == (True, 4)


@pytest.mark.parametrize("name", ["full-stack", "Full Stack", "fullstack"])
def test_reads_compounds_and_puts_the_title_match_first(name: str) -> None:
    assert _ids(name) == [2, 4]


@pytest.mark.parametrize(
    ("technology", "ids"),
    [("Java", [2]), ("C#", [3]), (".NET", [3]), ("C", []), ("QA", [5]), ("Go", [])],
)
def test_matches_whole_technology_names(technology: str, ids: list[int]) -> None:
    result = list_internships([technology])

    assert result.matched is bool(ids)
    if ids:
        assert [item.id for item in result.internships] == ids


def test_says_when_the_ads_are_an_older_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        internship_tools,
        "get_announcement_snapshot",
        lambda _board: AnnouncementSnapshot(_ADS, datetime.now(UTC), True),
    )

    assert list_internships().stale is True


def test_puts_a_current_ad_before_an_old_one_for_the_technology(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current = _ad(8, "2026-12-03", "Intern", "Java")
    monkeypatch.setattr(
        internship_tools,
        "get_announcement_snapshot",
        lambda _board: AnnouncementSnapshot(
            (_ad(9, "2026-04-16", "Java Intern", ""), current),
            datetime.now(UTC),
            False,
        ),
    )

    assert _ids("Java") == [8, 9]


def test_falls_back_to_the_newest_when_nothing_matches() -> None:
    result = list_internships(["Rust"], limit=2)

    assert (result.matched, result.total) == (False, 0)
    assert [item.id for item in result.internships] == [5, 4]


def test_names_the_partner_in_either_script_or_by_its_other_name() -> None:
    partners = {item.id: item.partner for item in list_internships().internships}

    assert partners == {
        5: "Ендава",
        4: "Матрикс Глобал (crazy labs)",
        3: "MOTION SOURCE",
        2: "VASS",
    }


def test_marks_ads_older_than_three_months_as_likely_closed() -> None:
    closed = {item.id: item.likely_closed for item in list_internships().internships}

    assert closed == {5: None, 4: True, 3: True, 2: True}


def test_works_without_the_partners(monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable() -> list[Partner]:
        raise RuntimeError

    monkeypatch.setattr(internship_tools, "list_partners", unavailable)

    assert all(item.partner is None for item in list_internships().internships)


def test_keeps_the_start_and_end_of_a_long_ad(monkeypatch: pytest.MonkeyPatch) -> None:
    ad = _ad(8, "2026-12-03", "Intern", "A" * 3000 + " Apply until 31.12.2026.")
    monkeypatch.setattr(
        internship_tools,
        "get_announcement_snapshot",
        lambda _board: AnnouncementSnapshot((ad,), datetime.now(UTC), False),
    )

    [item] = list_internships().internships

    assert "…" in item.text
    assert item.text.endswith("Apply until 31.12.2026.")
