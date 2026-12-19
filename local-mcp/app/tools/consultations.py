from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Final

from app.schemas.consultation import ConsultationsByDate, SlotTime, StaffSlots
from app.utils.consultations_client import (
    SKOPJE,
    VISIBLE_SLOTS,
    get_consultations,
    page_user,
)
from app.utils.http_client import get_staff

# Every active staff member's consultations in a period, read from their
# pages (each cached by get_consultations), so the agent can answer who has
# consultations on a day and who has none.

DEFAULT_DAYS: Final = 7
MAX_DAYS: Final = 14
# More parallel reads than this get HTTP 429 from the consultations site.
_WORKERS: Final = 2


def _today() -> date:
    return datetime.now(SKOPJE).date()


def list_consultations(
    date_from: date | None = None,
    date_to: date | None = None,
    position: str | None = None,
) -> ConsultationsByDate:
    today = _today()
    start = max(date_from or today, today)
    end = date_to or start + timedelta(days=DEFAULT_DAYS - 1)
    result = ConsultationsByDate(date_from=start.isoformat(), date_to=end.isoformat())
    if end < start:
        result.error = "Последниот ден е пред првиот (или пред денес)."
        return result
    if (end - start).days >= MAX_DAYS:
        result.error = f"Периодот може да биде најмногу {MAX_DAYS} дена."
        return result

    needle = position.strip().casefold() if position else ""
    staff = [
        record
        for record in get_staff()
        if record.get("active") is True
        and page_user(record.get("consultations"))
        and needle in (record.get("position") or "").casefold()
    ]
    with ThreadPoolExecutor(_WORKERS) as pool:
        pages = list(
            pool.map(lambda record: get_consultations(record["consultations"]), staff)
        )

    without, unknown, unavailable = [], [], []
    for record, page in zip(staff, pages, strict=True):
        name = record.get("name", "")
        if page is None or page.error:
            unavailable.append(name)
            continue
        listed = page.slots or []
        within = sorted(
            (slot for slot in listed if start <= date.fromisoformat(slot.date) <= end),
            key=lambda slot: (slot.date, slot.start),
        )
        if within:
            result.staff.append(
                StaffSlots(
                    staff=name,
                    slots=[
                        SlotTime(
                            date=slot.date,
                            day=slot.day,
                            start=slot.start,
                            end=slot.end,
                            location=slot.location,
                        )
                        for slot in within
                    ],
                )
            )
            continue
        if len(listed) >= VISIBLE_SLOTS and date.fromisoformat(listed[-1].date) < start:
            unknown.append(name)
        else:
            without.append(name)

    result.staff.sort(
        key=lambda entry: (entry.slots[0].date, entry.slots[0].start, entry.staff)
    )
    result.without_slots = sorted(without) or None
    result.unknown = sorted(unknown) or None
    result.unavailable = sorted(unavailable) or None
    return result
