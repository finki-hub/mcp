import re
from collections.abc import Callable, Iterable
from itertools import chain, combinations, product
from typing import NamedTuple

from app.schemas.timetable import TimetableDay
from app.schemas.timetable_plan import TimetablePlan, TimetablePlans
from app.tools.directus_lookup import course_labeller, find_course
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
_JOINED_KINDS = frozenset({"п", "ав"})
_KIND_NAMES = {
    "п": "предавање",
    "ав": "аудиториски вежби",
    "лв": "лабораториски вежби",
    _JOINT_KIND: "предавање со вежби",
}


class _Bundle(NamedTuple):
    """The classes of one kind that the same groups attend."""

    slots: tuple[dict, ...]
    groups: set[str]


class _Option(NamedTuple):
    """One way to attend a course."""

    slots: tuple[dict, ...]
    # The minutes of the week it takes, as bits.
    time: int
    # Outside the asked group, in English unasked, lecture and exercises apart.
    misfit: tuple[int, int, int]


class _Search:
    """The best plans of a depth-first search that skips what cannot win."""

    def __init__(self, options: list[list[_Option]]) -> None:
        # The courses with the fewest options first, so clashes show early.
        self._options = sorted(options, key=len)
        self._steps = 0
        self.cut_short = False
        self.best: list[tuple[tuple[int, ...], list[_Option]]] = []

    def run(self) -> None:
        self._extend([], 0)

    def _extend(self, chosen: list[_Option], time: int) -> None:
        if self._steps >= _MAX_STEPS:
            self.cut_short = True
            return
        self._steps += 1
        cost = _cost(chosen, time)
        # Another course never lowers the misfits or the days.
        if len(self.best) == _PLANS and cost[:-1] > self.best[-1][0][:-1]:
            return
        if len(chosen) == len(self._options):
            self._keep(cost, chosen)
            return
        for option in self._options[len(chosen)]:
            if _fits(option, chosen, time):
                self._extend([*chosen, option], time | option.time)

    def _keep(self, cost: tuple[int, ...], chosen: list[_Option]) -> None:
        # Courses that share classes can give the same week in more than one way.
        week = _slot_ids(chosen)
        for plan in self.best:
            if _slot_ids(plan[1]) == week:
                if plan[0] <= cost:
                    return
                self.best.remove(plan)
                break
        self.best.append((cost, list(chosen)))
        self.best.sort(key=lambda plan: plan[0])
        del self.best[_PLANS:]


def _slot_ids(chosen: list[_Option]) -> set[int]:
    return {id(slot) for option in chosen for slot in option.slots}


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


def _bundles(slots: list[dict]) -> list[_Bundle]:
    """What each group attends of these classes, each set of classes once."""
    bundles: dict[tuple[int, ...], _Bundle] = {}
    for group in sorted(set().union(*map(_groups, slots))):
        attended = tuple(slot for slot in slots if group in _groups(slot))
        key = tuple(map(id, attended))
        bundles.setdefault(key, _Bundle(attended, set())).groups.add(group)
    return list(bundles.values())


def _asked(bundle: _Bundle, group: str | None) -> bool:
    return group is not None and in_group({"groups": ",".join(bundle.groups)}, group)


def _placed(slot: dict) -> bool:
    if slot.get("day") not in DAYS or not slot.get("starts") or not slot.get("ends"):
        return False
    return _minutes(slot["starts"]) < _minutes(slot["ends"])


def _option(parts: tuple[_Bundle, ...], group: str | None) -> _Option | None:
    slots = tuple(slot for part in parts for slot in part.slots)
    # Without the time of one class nobody can tell that the rest fit.
    if not all(map(_placed, slots)) or any(
        _time([one]) & _time([other]) for one, other in combinations(slots, 2)
    ):
        return None
    others = [part for part in parts if not _asked(part, group)]
    english = sum(all(map(_ENGLISH_GROUP_RE.match, part.groups)) for part in others)
    apart = not set.intersection(*(part.groups for part in parts))
    misfit = (len(others) if group else 0, english, int(apart))
    return _Option(slots, _time(slots), misfit)


def _options(slots: list[dict], group: str | None) -> list[_Option]:
    """Every way to attend a course: one group's classes of each kind."""
    kinds: dict[str, list[dict]] = {}
    for slot in slots:
        kinds.setdefault(slot.get("kind") or "", []).append(slot)
    joint = kinds.pop(_JOINT_KIND, [])
    others = [_bundles(kinds[kind]) for kind in kinds if kind not in _JOINED_KINDS]
    joined = [kinds[kind] for kind in kinds if kind in _JOINED_KINDS]
    ways = []
    if joint:
        # A group with a joint class attends its other ones too.
        whole = [
            bundle
            for bundle in _bundles([*joint, *chain.from_iterable(joined)])
            if any(slot.get("kind") == _JOINT_KIND for slot in bundle.slots)
        ]
        ways.append([whole, *others])
    # Next to joint classes, a lecture alone is only a part of the course.
    if not joint or len(joined) == len(_JOINED_KINDS):
        whole_groups = set().union(*map(_groups, joint))
        parts = [
            [
                _Bundle(bundle.slots, bundle.groups - whole_groups)
                for bundle in _bundles(classes)
                if bundle.groups - whole_groups
            ]
            for classes in joined
        ]
        ways.append([*parts, *others])
    options = [
        option
        for way in ways
        for parts in product(*way)
        if (option := _option(parts, group))
    ]
    return sorted(options, key=lambda option: option.misfit)


def _always_clash(
    options: dict[int, list[_Option]], names: dict[int, str]
) -> list[str]:
    return [
        f"{names[one]} и {names[other]}"
        for one, other in combinations(options, 2)
        if not any(
            _fits(second, [first], first.time)
            for first in options[one]
            for second in options[other]
        )
    ]


def _failure_note(search: _Search, clashes: list[str]) -> str | None:
    if clashes:
        return None
    if search.cut_short:
        return "Има премногу комбинации за да се проверат сите; пробај со помалку предмети."
    return "Секои два предмета се вклопуваат, но сите заедно не."


def _wish_note(name: str, held: list[dict], suits: Callable[[dict], bool]) -> str:
    """Which classes of a course are held only against the wishes."""
    kinds: dict[str, list[dict]] = {}
    for slot in filter(_placed, held):
        kinds.setdefault(slot.get("kind") or "", []).append(slot)
    against = [
        f"{_KIND_NAMES.get(kind, 'часови')} само во {', '.join(_times(classes))}"
        for kind, classes in kinds.items()
        if not any(map(suits, classes))
    ]
    if not against:
        return f"„{name}“ нема група чии часови сите ги исполнуваат желбите."
    rest = ", а другите часови одговараат" if len(against) < len(kinds) else ""
    return f"„{name}“ има {' и '.join(against)}{rest}."


def _times(slots: list[dict]) -> list[str]:
    ordered = sorted(slots, key=lambda slot: (slot["day"], _minutes(slot["starts"])))
    return list(
        dict.fromkeys(
            f"{DAYS[slot['day']].value.lower()} {slot['starts'][:5]}-{slot['ends'][:5]}"
            for slot in ordered
        )
    )


def plan_timetable(
    courses: list[str],
    *,
    group: str | None = None,
    days_off: list[TimetableDay] | None = None,
    not_before: str | None = None,
    not_after: str | None = None,
) -> TimetablePlans:
    group = group.strip() if group and group.strip() else None
    records: dict[int, dict] = {}
    for query in courses:
        found = find_course(query)
        if found.record is None:
            return TimetablePlans(error=found.error, suggestions=found.suggestions)
        records[found.record["id"]] = found.record
    # An undergraduate and a master's course can share a name.
    label = course_labeller(list(records.values()))
    names = {course_id: label(record) for course_id, record in records.items()}

    timetable = current_timetable()
    if timetable is None:
        return TimetablePlans(error="Нема главен распоред.")
    slots = timetable_slots(timetable["id"])

    def suits(slot: dict) -> bool:
        return (
            DAYS[slot["day"]] not in (days_off or [])
            and _minutes(slot["starts"]) >= _minutes(not_before or "00:00")
            and _minutes(slot["ends"]) <= _minutes(not_after or "24:00")
        )

    not_held: list[str] = []
    held: dict[int, list[dict]] = {}
    options: dict[int, list[_Option]] = {}
    for course_id, name in names.items():
        held[course_id] = [slot for slot in slots if course_id in course_ids(slot)]
        if not held[course_id]:
            not_held.append(
                semester_note(timetable, course_id, name)
                or f"„{name}“ го нема во распоредот."
            )
            continue
        options[course_id] = [
            option
            for option in _options(held[course_id], group)
            if all(map(suits, option.slots))
        ]

    result = TimetablePlans(
        timetable=timetable["title"],
        courses=[names[course_id] for course_id in options] or None,
        not_held=not_held or None,
        unavailable=[names[one] for one, found in options.items() if not found] or None,
    )
    if result.unavailable:
        result.note = "Нема план. " + " ".join(
            _wish_note(names[one], held[one], suits)
            for one, found in options.items()
            if not found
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
        if search.cut_short:
            result.note = "Не се проверени сите комбинации; можеби има и подобар план."
        return result
    result.clashes = _always_clash(options, names) or None
    result.note = _failure_note(search, result.clashes or [])
    return result


def _plan(chosen: list[_Option]) -> TimetablePlan:
    slots = {id(slot): slot for option in chosen for slot in option.slots}
    return TimetablePlan(
        entries=sorted_entries(list(slots.values())),
        days=len({slot["day"] for slot in slots.values()}),
    )
