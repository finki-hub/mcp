import pytest

from app.schemas.partner import PartnerTier
from app.tools import partner as partner_tools
from app.tools.partner import list_partners

_ROWS: list[dict[str, str | None]] = [
    {"name": "A1", "tier": "supported_by", "website": "https://a1.mk"},
    {"name": "Валтек", "tier": "gold", "website": None},
    {"name": "Netcetera", "tier": "silver", "website": "https://www.netcetera.com"},
]


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    seen: list[dict] = []

    def fake(collection: str, params: dict) -> list[dict]:
        assert collection == "partners"
        seen.append(params)
        tier = params.get("filter[tier][_eq]")
        return [row for row in _ROWS if tier in (None, row["tier"])]

    monkeypatch.setattr(partner_tools, "get_directus_items", fake)
    return seen


def test_lists_all_partners_in_page_order(calls: list[dict]) -> None:
    partners = list_partners()
    assert [p.name for p in partners] == ["A1", "Валтек", "Netcetera"]
    assert calls[0]["sort"] == "sort"
    assert partners[1].website is None


def test_filters_by_tier_in_directus(calls: list[dict]) -> None:
    assert [p.name for p in list_partners(tier=PartnerTier.GOLD)] == ["Валтек"]
    assert calls[0]["filter[tier][_eq]"] == "gold"


def test_query_matches_part_of_the_name_ignoring_case(calls: list[dict]) -> None:
    assert [p.name for p in list_partners(query=" NETC ")] == ["Netcetera"]


@pytest.mark.parametrize(
    ("query", "name"),
    [
        ("Endava", "Ендава"),
        ("CrazyLabs", "Матрикс Глобал (crazy labs)"),
        ("Crazy-Labs", "Матрикс Глобал (crazy labs)"),
        ("Valtech", "Валтек"),
        ("GreenJobs", "Green Jobs"),
        ("Gree", "Green Jobs"),
    ],
)
def test_finds_a_partner_in_either_script_or_by_its_site(
    monkeypatch: pytest.MonkeyPatch, query: str, name: str
) -> None:
    rows = [
        {"name": "Ендава", "tier": "basic", "website": None},
        {"name": "Матрикс Глобал (crazy labs)", "tier": "industrial", "website": None},
        {"name": "Валтек", "tier": "gold", "website": "www.valtech.com"},
        {"name": "Green Jobs", "tier": "gold", "website": "http://[x"},
    ]
    monkeypatch.setattr(partner_tools, "get_directus_items", lambda *_: rows)

    assert [partner.name for partner in list_partners(query=query)] == [name]


def test_a_common_part_of_an_address_is_not_a_name(calls: list[dict]) -> None:
    assert list_partners(query="www") == []
    assert list_partners(query="ком") == []
