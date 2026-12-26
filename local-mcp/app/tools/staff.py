from app.schemas.staff import (
    StaffMatch,
    StaffTitle,
)
from app.utils.http_client import get_staff


def _is_active(record: dict) -> bool:
    return record.get("active") is True


def _position(record: dict) -> str:
    return (record.get("position") or "").strip().casefold()


def list_staff(
    active: bool | None = None,
    title: StaffTitle | None = None,
    position: str | None = None,
) -> list[StaffMatch]:
    needle = position.strip().casefold() if position else ""
    records = get_staff()
    # A whole rank is only itself: "Доцент" is not also "Насловен доцент". A
    # department has its advisers too ("Советник во одделение за ИКТ").
    rank = not needle.startswith("одделение") and any(
        _position(record) == needle for record in records
    )
    matches: list[StaffMatch] = []
    for record in records:
        if active is not None and _is_active(record) != active:
            continue
        if title is not None and record.get("title") != title:
            continue
        held = _position(record)
        if needle and (held != needle if rank else needle not in held):
            continue

        matches.append(
            StaffMatch(
                name=record.get("name", ""),
                title=record.get("title") or None,
                position=record.get("position") or None,
                active=_is_active(record),
            ),
        )

    return matches
