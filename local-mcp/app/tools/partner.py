from urllib.parse import urlsplit

from app.schemas.partner import Partner, PartnerTier
from app.utils.http_client import get_directus_items
from app.utils.query_matcher import transliterate_and_normalize


def _joined(text: str) -> str:
    """One script and no spaces: "Endava" is „Ендава“, "CrazyLabs" "crazy labs"."""
    return "".join(transliterate_and_normalize(text).split())


def _is_named(row: dict, needle: str) -> bool:
    # The site has the Latin name of „Валтек“: valtech.com.
    host = urlsplit(row.get("website") or "").hostname or ""
    return needle in _joined(row["name"]) or needle in _joined(host)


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
    needle = _joined(query) if query else ""
    return [
        Partner(name=row["name"], tier=row["tier"], website=row.get("website") or None)
        for row in get_directus_items("partners", params)
        if _is_named(row, needle)
    ]
