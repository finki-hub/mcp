from app.utils.availability import skopje_today

_FINISHED_MASTER = "24."


def is_defended_master(thesis: dict) -> bool:
    """Whether a master's thesis is finished or its defense date has come.

    Some finished ones have no date, and some past defenses never got the
    finished status, so neither alone is enough.
    """
    presented = thesis.get("presented")
    if presented:
        return presented <= skopje_today()
    return (thesis.get("status") or "").startswith(_FINISHED_MASTER)
