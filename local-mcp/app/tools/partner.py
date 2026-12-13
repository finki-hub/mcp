from app.schemas.partner import Partner, PartnerTier
from app.utils.http_client import get_directus_items


def list_partners(
    tier: PartnerTier | None = None,
    query: str | None = None,
) -> list[Partner]:
    """FINKI's current partners in page order, by tier and part of the name."""
    params: dict[str, str | int] = {
        "fields": "name,tier,website",
        "sort": "sort",
        "limit": -1,
    }
    if tier is not None:
        params["filter[tier][_eq]"] = tier.value
    needle = query.strip().casefold() if query else ""
    return [
        Partner(name=row["name"], tier=row["tier"], website=row.get("website") or None)
        for row in get_directus_items("partners", params)
        if needle in row["name"].casefold()
    ]
