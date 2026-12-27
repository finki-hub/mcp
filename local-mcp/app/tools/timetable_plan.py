import re
from collections.abc import Iterable
from itertools import combinations, product
from typing import NamedTuple

from app.schemas.timetable import TimetableDay
from app.schemas.timetable_plan import TimetablePlan, TimetablePlans
from app.tools.directus_lookup import find_course
from app.tools.schedule import (
    DAYS,
    coming_class_days,
    course_ids,
    current_timetable,
    in_group,
    semester_note,
    sorted_entries,
    timetable_slots,
)

# Weekly plans without clashes: for each course one group's lecture and one
# group's exercises, from the latest main timetable.

MAX_COURSES = 10
_PLANS = 3
# How many combinations a search tries before it settles for what it found.
_MAX_STEPS = 50_000
_DAY_MINUTES = 24 * 60
# The groups of the programmes in English, such as "3y-SEIS".
_ENGLISH_GROUP_RE = re.compile(r"^\d+y-", re.IGNORECASE)
# A class that is a lecture and exercises in one.
_JOINT_KIND = "п+ав"


class _Option(NamedTuple):
    """One way to attend a course."""

    slots: tuple[dict, ...]
    # The minutes of the week it takes, as bits.
    time: int
    # In English unasked, outside the asked group, lecture and exercises apart.
    misfit: tuple[int, int, int]


class _Search:
    """The best plans of a depth-first search that skips what cannot win."""

    def __init__(self, options: list[list[_Option]]) -> None:
        # The courses with the fewest options first, so clashes show early.
        self._options = sorted(options, key=len)
        self._steps = 0
        self.best: list[tuple[tuple[int, ...], list[_Option]]] = []

    @property
    def cut_short(self) -> bool:
        return self._steps >= _MAX_STEPS

    def run(self) -> None:
        self._extend([], 0)

    def _extend(self, chosen: list[_Option], time: int) -> None:
        if self.cut_short:
            return
        self._steps += 1
        cost = _cost(chosen, time)
        # Another course never lowers the misfits or the days.
        if len(self.best) == _PLANS and cost[:-1] > self.best[-1][0][:-1]:
            return
        if len(chosen) == len(self._options):
            self.best.append((cost, list(chosen)))
            self.best.sort(key=lambda plan: plan[0])
            del self.best[_PLANS:]
            return
        for option in self._options[len(chosen)]:
            if _fits(option, chosen, time):
                self._extend([*chosen, option], time | option.time)


def _minutes(clock: str) -> int:
    hours, minutes = clock.split(":")[:2]
    return int(hours) * 60 + int(minutes)


def _time(slots: Iterable[dict]) -> int:
    time = 0
    for slot in slots:
        starts, ends = _minutes(slot["starts"]), _minutes(slot["ends"])
        time |= ((1 << (ends - starts)) - 1) << (slot["day"] * _DAY_MINUTES + starts)
    return time


def _fits(option: _Option, chosen: list[_Option], time: int) -> bool:
    if not option.time & time:
        return True
    # A class two of the courses share is attended once.
    taken = [slot for other in chosen for slot in other.slots]
    own = [slot for slot in option.slots if all(slot is not one for one in taken)]
    return not _time(own) & time


def _day_times(time: int) -> list[int]:
    whole_day = (1 << _DAY_MINUTES) - 1
    return [busy for day in DAYS if (busy := time >> day * _DAY_MINUTES & whole_day)]


def _cost(chosen: list[_Option], time: int) -> tuple[int, ...]:
    days = _day_times(time)
    gaps = 0
    for busy in days:
        length = busy.bit_length() - ((busy & -busy).bit_length() - 1)
        gaps += length - busy.bit_count()
    misfits = (sum(parts) for parts in zip(*(o.misfit for o in chosen), strict=True))
    return (*(tuple(misfits) or (0, 0, 0)), len(days), gaps)


def _groups(slot: dict) -> set[str]:
    return {name.strip() for name in (slot.get("groups") or "").split(",")}


def _bundles(slots: list[dict]) -> list[tuple[dict, ...]]:
    """What each group attends of these classes, each set of classes once."""
    bundles: dict[tuple[int, ...], tuple[dict, ...]] = {}
    for group in sorted(set().union(*map(_groups, slots))):
        attended = tuple(slot for slot in slots if group in _groups(slot))
        bundles.setdefault(tuple(map(id, attended)), attended)
    return list(bundles.values())


def _option(parts: tuple[tuple[dict, ...], ...], group: str | None) -> _Option | None:
    slots = tuple(slot for part in parts for slot in part)
    if any(
        _time([one]) & _time([other])
        for one, other in combinations(slots, 2)
        if one is not other
    ):
        return None
    english = sum(
        all(_ENGLISH_GROUP_RE.match(name) for name in _groups(slot)) for slot in slots
    )
    outside = sum(not in_group(slot, group) for slot in slots) if group else 0
    apart = not set.intersection(*map(_groups, slots))
    return _Option(slots, _time(slots), (0 if group else english, outside, int(apart)))


def _options(slots: list[dict], group: str | None) -> list[_Option]:
    """Every way to attend a course: one group's classes of each kind."""
    kinds: dict[str, list[dict]] = {}
    for slot in slots:
        kinds.setdefault(slot.get("kind") or "", []).append(slot)
    parts: list[tuple[tuple[dict, ...], ...]] = [
        (bundle,) for bundle in _bundles(kinds.pop(_JOINT_KIND, []))
    ]
    if kinds:
        parts.extend(product(*map(_bundles, kinds.values())))
    options = [option for part in parts if (option := _option(part, group))]
    return sorted(options, key=lambda option: option.misfit)


def _always_clash(options: dict[str, list[_Option]]) -> list[str]:
    return [
        f"{one} и {other}"
        for one, other in combinations(options, 2)
        if not any(
            _fits(second, [first], first.time)
            for first in options[one]
            for second in options[other]
        )
    ]


def _failure_note(search: _Search, clashes: list[str]) -> str | None:
    if search.cut_short:
        return "Има премногу комбинации за да се проверат сите; пробај со помалку предмети."
    if clashes:
        return None
    return "Секои два предмета се вклопуваат, но сите заедно не."


def plan_timetable(
    courses: list[str],
    *,
    group: str | None = None,
    days_off: list[TimetableDay] | None = None,
    not_before: str | None = None,
    not_after: str | None = None,
) -> TimetablePlans:
    group = group.strip() if group and group.strip() else None
    wanted: dict[int, str] = {}
    for query in courses:
        found = find_course(query)
        if found.record is None:
            return TimetablePlans(error=found.error, suggestions=found.suggestions)
        wanted[found.record["id"]] = found.record["name"]

    timetable = current_timetable()
    if timetable is None:
        return TimetablePlans(error="Нема главен распоред.")
    placed = [
        slot
        for slot in timetable_slots(timetable["id"])
        if slot.get("day") in DAYS and slot.get("starts") and slot.get("ends")
    ]

    def suits(slot: dict) -> bool:
        return (
            DAYS[slot["day"]] not in (days_off or [])
            and _minutes(slot["starts"]) >= _minutes(not_before or "00:00")
            and _minutes(slot["ends"]) <= _minutes(not_after or "24:00")
        )

    not_held: list[str] = []
    options: dict[str, list[_Option]] = {}
    for course_id, name in wanted.items():
        held = [slot for slot in placed if course_id in course_ids(slot)]
        if not held:
            not_held.append(
                semester_note(timetable, course_id, name)
                or f"„{name}“ го нема во распоредот."
            )
            continue
        options[name] = [
            option for option in _options(held, group) if all(map(suits, option.slots))
        ]

    result = TimetablePlans(
        timetable=timetable["title"],
        courses=list(options) or None,
        not_held=not_held or None,
        unavailable=[name for name, found in options.items() if not found] or None,
    )
    # One course left of several has nothing to clash with, and its plans would
    # read as its whole schedule.
    if not options or result.unavailable or (not_held and len(options) == 1):
        return result

    search = _Search(list(options.values()))
    search.run()
    if search.best:
        result.plans = [_plan(chosen) for _, chosen in search.best]
        if days := coming_class_days(timetable):
            result.classes_until = days.last
            result.days_without_classes = days.without or None
        return result
    result.clashes = _always_clash(options) or None
    result.note = _failure_note(search, result.clashes or [])
    return result


def _plan(chosen: list[_Option]) -> TimetablePlan:
    slots = {id(slot): slot for option in chosen for slot in option.slots}
    return TimetablePlan(
        entries=sorted_entries(list(slots.values())),
        days=len({slot["day"] for slot in slots.values()}),
    )
