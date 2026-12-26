import logging

from app.utils.availability import skopje_today
from app.utils.http_client import get_directus_items

logger = logging.getLogger(__name__)

_FINISHED_MASTER = "24."
DEFENDED_BACHELOR = "Одбрана"


def is_defended_master(thesis: dict) -> bool:
    """Whether a master's thesis is finished or its defense date has come.

    Some finished ones have no date, and some past defenses never got the
    finished status, so neither alone is enough.
    """
    presented = thesis.get("presented")
    if presented:
        return presented <= skopje_today()
    return (thesis.get("status") or "").startswith(_FINISHED_MASTER)


def bachelor_defence_days() -> dict[tuple[str | None, str | None], str]:
    """The day each bachelor's thesis was last seen becoming defended, where known.

    By student index and day of registration. The faculty publishes no such day;
    the thesis import records it since 26 November 2026.
    """
    try:
        rows = get_directus_items(
            "bachelor_thesis_stages",
            {
                "fields": "student_index,submitted,since",
                "filter[status][_eq]": DEFENDED_BACHELOR,
                "filter[since][_nnull]": "true",
                "sort": "id",
                "limit": -1,
            },
        )
    except Exception:
        logger.exception("Could not read the bachelor's defence days")
        return {}
    return {(row["student_index"], row["submitted"]): row["since"] for row in rows}
