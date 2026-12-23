import re
from typing import Final

from app.schemas.partner import Partner, PartnerTier
from app.utils.http_client import get_directus_items
from app.utils.query_matcher import transliterate_and_normalize

_NOT_LETTERS: Final = re.compile(r"[\W_]+")
_HOST: Final = re.compile(r"^(?:\w+://)?(?P<host>[^/:?#\s]+)")
_COMMON_LABELS: Final = frozenset({"www", "com", "co", "org", "net", "edu", "gov"})


def _joined(text: str) -> str:
    """One script and only letters: "Endava" is „Ендава“, "CrazyLabs" "crazy labs"."""
    return transliterate_and_normalize(_NOT_LETTERS.sub("", text))


def _names(row: dict) -> list[str]:
    # The site has the Latin name of „Валтек“: valtech.com.
    site = _HOST.match(row.get("website") or "")
    labels = site["host"].casefold().split(".")[:-1] if site else []
    return [row["name"], *(label for label in labels if label not in _COMMON_LABELS)]


def _is_named(row: dict, query: str) -> bool:
    return any(
        query.casefold() in name.casefold() or _joined(query) in _joined(name)
        for name in _names(row)
    )


def list_partners(
    tier: PartnerTier | None = None,
    query: str | None = None,
) -> list[Partner]:
    """FINKI's current partners in page order, by tier and part of the name or site."""
    params: dict[str, str | int] = {
        "fields": "name,tier,website",
        "sort": "sort",
        "limit": -1,
    }
    if tier is not None:
        params["filter[tier][_eq]"] = tier.value
    needle = query.strip() if query else ""
    return [
        Partner(name=row["name"], tier=row["tier"], website=row.get("website") or None)
        for row in get_directus_items("partners", params)
        if _is_named(row, needle)
    ]
