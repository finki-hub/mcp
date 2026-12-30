import re
from collections import Counter
from collections.abc import Callable
from functools import lru_cache

from app.schemas.thesis_search import (
    ThesisKind,
    ThesisMatch,
    ThesisRole,
    ThesisSearch,
    TopicMentor,
)
from app.tools.directus_lookup import find_staff, staff_names
from app.utils.availability import skopje_today
from app.utils.http_client import get_directus_items
from app.utils.query_matcher import (
    normalized_words,
    resolve_query,
    transliterate_and_normalize,
)
from app.utils.site_links import thesis_url
from app.utils.theses import DEFENDED_BACHELOR, bachelor_defence_days

# Bachelor's and master's theses and doctoral dissertations from Directus,
# searched by any staff member of the committee (each name matched to staff
# by the thesis import), role, year and title. A dissertation names only its
# mentor, so a staff member is found on one only as its mentor.

DEFAULT_THESIS_LIMIT = 20
# An abstract is up to 4,000 characters, so only a short answer has them.
_MAX_WITH_ABSTRACT = 3
_TOP_MENTORS = 5

_WRITTEN_NOTE = "Нема такви трудови со овој вработен во комисијата. Ова се трудови што ги напишал/а."

# One topic as titles write it, in either language. Each is a list of word
# starts, as many words in a row.
_TOPICS = (
    ("блокчејн", "блокчеин", "блокчейн", "blockchain", "блоковск вериг", "блок вериг"),
    ("машинско учењ", "machine learning"),
    ("длабоко учењ", "deep learning"),
    ("вештачк интелигенциј", "artificial intelligence"),
    ("компјутерск визиј", "computer vision"),
    ("сајбер безбедност", "кибер безбедност", "cyber security", "cybersecurity"),
    ("интернет на нешта", "internet of things", "iot"),
)
# A longer word loses its ending, so that "вештачка" finds "вештачката".
_MIN_INFLECTED_LENGTH = 6
_ENDING_LENGTH = 1
# A short word is matched whole: "за" is not the start of "заштита".
_MAX_WHOLE_LENGTH = 3
# A name such as C++, C# or .NET, which is lost when its words are taken.
_SYMBOL_RE = re.compile(r"[+#.]")
# What may follow a short word in an abstract: an article, or the "js" of
# "ReactJS". Any other ending is another word: "Java" is not "JavaScript".
_SHORT_WORD_ENDING = "(?:от|та|то|те|јс)?"
# More than there are theses, so that each abstract is transliterated once.
_MAX_ABSTRACTS = 8192
# "Go", "C" or "AI", and "Node.js", "NodeJS" or "Node js".
_SHORT_NAME_RE = re.compile(r"[A-Za-z]{1,2}")
_JS_NAME_RE = re.compile(r"(\w+?)[. ]?js", re.IGNORECASE)

_ROLES = {role.value for role in ThesisRole}

# Per kind: the theses, their staff table and the date each one carries.
_KINDS: dict[ThesisKind, tuple[str, str | None, str]] = {
    ThesisKind.BACHELOR: ("bachelor_theses", "bachelor_thesis_staff", "submitted"),
    ThesisKind.MASTER: ("master_theses", "master_thesis_staff", "presented"),
    ThesisKind.DOCTORAL: ("doctoral_dissertations", None, "presented"),
}


def _dissertations() -> list[dict]:
    rows = get_directus_items(
        "doctoral_dissertations",
        {
            "fields": "id,title,student_name,mentor.id,mentor.name,mentor_name,year,"
            "presented,abstract,staff",
            "limit": -1,
        },
    )
    # The mentor's staff name, or the name as written when they are not staff.
    return [
        {
            **row,
            "mentor_id": (row.get("mentor") or {}).get("id"),
            "mentor": (row.get("mentor") or {}).get("name") or row.get("mentor_name"),
        }
        for row in rows
    ]


def _theses(kind: ThesisKind, *, abstracts: bool = False) -> list[dict]:
    if kind == ThesisKind.DOCTORAL:
        return _dissertations()
    collection, _staff, date = _KINDS[kind]
    rows = get_directus_items(
        collection,
        {
            "fields": f"id,title,student_index,student_name,mentor,year,status,{date}"
            + (",staff" if kind == ThesisKind.MASTER else "")
            + (",description" if abstracts else ""),
            "limit": -1,
        },
    )
    if abstracts:
        rows = [{**row, "abstract": row.get("description")} for row in rows]
    if kind != ThesisKind.BACHELOR:
        return rows
    days = bachelor_defence_days()
    return [
        {**row, "defended": days.get((row.get("student_index"), row.get("submitted")))}
        if row.get("status") == DEFENDED_BACHELOR
        else row
        for row in rows
    ]


def _staff_roles(
    kind: ThesisKind, staff_id: int, theses: list[dict]
) -> dict[int, ThesisRole]:
    _collection, staff_collection, _date = _KINDS[kind]
    if staff_collection is None:
        return {
            thesis["id"]: ThesisRole.MENTOR
            for thesis in theses
            if thesis.get("mentor_id") == staff_id
        }
    rows = get_directus_items(
        staff_collection,
        {"fields": "thesis,role", "filter[staff][_eq]": staff_id, "limit": -1},
    )
    # A staff member holds one role on a committee; mentor wins a tie.
    roles: dict[int, ThesisRole] = {}
    for row in rows:
        if row.get("role") not in _ROLES:
            continue
        role = ThesisRole(row["role"])
        if roles.get(row["thesis"]) != ThesisRole.MENTOR:
            roles[row["thesis"]] = role
    return roles


def _day(kind: ThesisKind, thesis: dict) -> str:
    """The day the thesis is ordered by: its defence, or its registration."""
    _collection, _staff, date = _KINDS[kind]
    return thesis.get("defended") or thesis.get(date) or ""


def _days(kind: ThesisKind, thesis: dict, today: str) -> dict[str, str | None]:
    if kind == ThesisKind.BACHELOR:
        return {
            "registered": thesis.get("submitted"),
            "defended": thesis.get("defended"),
        }
    day = _day(kind, thesis) or None
    if day is not None and day >= today:
        return {"coming_defence": day}
    return {"defended": day}


def _match(
    kind: ThesisKind,
    thesis: dict,
    role: ThesisRole | None,
    today: str,
    *,
    only_in_abstract: bool = False,
) -> ThesisMatch:
    return ThesisMatch(
        kind=kind,
        title=thesis["title"],
        student=thesis.get("student_name") or None,
        student_index=thesis.get("student_index") or None,
        mentor=thesis.get("mentor") or None,
        year=thesis.get("year"),
        **_days(kind, thesis, today),
        status=thesis.get("status") or None,
        role=role,
        only_in_abstract=only_in_abstract or None,
        abstract=thesis.get("abstract") or None,
        url=thesis_url(
            kind,
            title=thesis.get("title"),
            student=thesis.get("student_name"),
            student_index=thesis.get("student_index"),
            mentor=thesis.get("mentor"),
        ),
    )


def _names_starting_with(words: list[str], names: set[str]) -> set[str]:
    # Every query word starts a word of the name, in any order: "ana an"
    # finds "Ана Анова" but "ана" does not find "Маријана".
    accepted: set[str] = set()
    for name in names:
        tokens = transliterate_and_normalize(name).split()
        if all(any(token.startswith(word) for token in tokens) for word in words):
            accepted.add(name)
    return accepted


def _student_matcher(
    student: str | None,
    theses: list[dict],
) -> Callable[[dict], bool]:
    if student is None:
        return lambda _thesis: True
    if student.isascii() and student.isdigit():
        # An index number, leading zeros aside.
        index = student.lstrip("0") or "0"
        return lambda thesis: (
            (str(thesis.get("student_index") or "").lstrip("0") or "0") == index
        )
    names = {thesis["student_name"] for thesis in theses if thesis.get("student_name")}
    accepted = _names_starting_with(transliterate_and_normalize(student).split(), names)
    if not accepted:
        # A misspelt name: the closest names, as the old student lookups did.
        resolution = resolve_query(student, sorted(names))
        if resolution["status"] == "matched" and resolution["match"]:
            accepted = {resolution["match"]}
        elif resolution["status"] == "ambiguous":
            accepted = set(resolution["candidates"])
    return lambda thesis: thesis.get("student_name") in accepted


def _starts_run(words: list[str], starts: list[str]) -> bool:
    """Whether consecutive words start with the given word starts."""
    return any(
        all(
            word == start if len(start) <= _MAX_WHOLE_LENGTH else word.startswith(start)
            for word, start in zip(words[at:], starts, strict=False)
        )
        for at in range(len(words) - len(starts) + 1)
    )


def _stem(word: str) -> str:
    return word[:-_ENDING_LENGTH] if len(word) >= _MIN_INFLECTED_LENGTH else word


def _asked_runs(query: str) -> tuple[list[str], list[list[str]]]:
    """The query's words, and the runs of word starts that name its topic:
    its words with other endings, or another common name of the topic."""
    asked = [] if _SYMBOL_RE.search(query) else normalized_words(query)
    runs = [[_stem(word) for word in asked]] if asked else []
    for topic in _TOPICS:
        names = [normalized_words(name) for name in topic]
        if any(len(name) == len(asked) and _starts_run(asked, name) for name in names):
            runs.extend(names)
    return asked, runs


def _name_pattern(query: str) -> re.Pattern[str] | None:
    """How a text writes a name that its transliterated words do not tell."""
    if js := _JS_NAME_RE.fullmatch(query):
        return re.compile(rf"\b{js[1]}[. ]?js\b", re.IGNORECASE)
    if not _SHORT_NAME_RE.fullmatch(query):
        return None
    # In Cyrillic "Go" is "го", and "IT" is an English "it": only capitals count.
    names = {query.upper(), query if query[0].isupper() else query.capitalize()}
    if len(query) > 1:
        names.add(transliterate_and_normalize(query).upper())
    return re.compile(rf"\b(?:{'|'.join(sorted(names))})\b(?![+#])")


def _title_matcher(query: str | None) -> Callable[[str], bool]:
    """Whether a title has the query as written or names its topic."""
    if query is None:
        return lambda _title: True
    if name := _name_pattern(query):
        return lambda title: bool(name.search(title))
    needle = transliterate_and_normalize(query)
    asked, runs = _asked_runs(query)
    # "IoT" is also how "новиот" ends.
    whole_words = any(len(word) <= _MAX_WHOLE_LENGTH for word in asked)

    def matches(title: str) -> bool:
        if not whole_words and needle in transliterate_and_normalize(title):
            return True
        words = normalized_words(title)
        return any(_starts_run(words, run) for run in runs)

    return matches


@lru_cache(maxsize=_MAX_ABSTRACTS)
def _normalized_abstract(abstract: str) -> str:
    return transliterate_and_normalize(abstract)


def _word_pattern(start: str) -> str:
    return re.escape(start) + (r"\w*" if len(start) > _MAX_WHOLE_LENGTH else "")


def _asked_word_pattern(word: str) -> str:
    if _MAX_WHOLE_LENGTH < len(word) < _MIN_INFLECTED_LENGTH:
        return re.escape(word) + _SHORT_WORD_ENDING
    return _word_pattern(_stem(word))


def _abstract_matcher(query: str | None) -> Callable[[str | None], bool]:
    """Whether an abstract names the query's topic. Only whole words count: a
    long text has "community" far more often than "Unity"."""
    if query is None:
        return lambda _abstract: False
    if name := _name_pattern(query):
        return lambda abstract: bool(abstract and name.search(abstract))
    asked, runs = _asked_runs(query)
    if asked:
        names = [[_asked_word_pattern(word) for word in asked]]
        names += [[_word_pattern(start) for start in run] for run in runs[1:]]
        options = "|".join(r"\W+".join(name) for name in names)
        pattern = re.compile(rf"\b(?:{options})\b")
    else:
        # "C#" ends, and ".NET" starts, with no word to bound.
        needle = transliterate_and_normalize(query)
        before = r"\b" if needle[0].isalnum() else ""
        after = r"\b" if needle[-1].isalnum() else r"(?!\w)"
        pattern = re.compile(before + re.escape(needle) + after)
    return lambda abstract: bool(
        abstract and pattern.search(_normalized_abstract(abstract))
    )


def _cleaned(value: str | None) -> str | None:
    return value.strip() if value and value.strip() else None


def _checked_kind(
    kind: ThesisKind | None,
    role: ThesisRole | None,
    *,
    has_filter: bool,
    has_staff: bool,
    upcoming: bool,
) -> tuple[ThesisKind | None, str | None]:
    """The kind to search, or the error the filters make."""
    if not has_filter:
        return None, "Внесете вработен, студент, година, вид или дел од насловот."
    if upcoming and kind == ThesisKind.BACHELOR:
        return None, "За дипломските не е познат датумот на одбрана."
    if role is not None and not has_staff:
        return None, "Улогата се задава заедно со вработен."
    if role == ThesisRole.PRESIDENT:
        # Only a master's committee has a president.
        if kind not in {None, ThesisKind.MASTER}:
            return None, "Само магистерските трудови имаат претседател на комисија."
        return ThesisKind.MASTER, None
    return kind, None


class _Filters:
    """The filters a thesis must pass, besides its kind."""

    def __init__(
        self,
        *,
        role: ThesisRole | None,
        year: int | None,
        matches_title: Callable[[str], bool],
        matches_abstract: Callable[[str | None], bool],
        matches_student: Callable[[dict], bool],
    ) -> None:
        self.role = role
        self.year = year
        self.matches_title = matches_title
        self.matches_abstract = matches_abstract
        self.matches_student = matches_student

    def keeps(self, thesis: dict, roles: dict | None, held: ThesisRole | None) -> bool:
        if roles is not None and (held is None or (self.role and held != self.role)):
            return False
        if self.year is not None and thesis.get("year") != self.year:
            return False
        return self.matches_student(thesis) and (
            self.matches_title(thesis["title"])
            or self.matches_abstract(thesis.get("abstract"))
        )


# A former staff member is known only by the mentor name on their theses, so
# they are found as mentors only. Up to this many names are taken together.
_MAX_FORMER_MENTORS = 3


def _former_mentors(
    query: str,
    theses: dict[ThesisKind, list[dict]],
    current: set[str],
) -> list[str]:
    """The mentor names, not of current staff, that the query names.

    An exact name alone, else names whose words the query's words start, else
    the closest names to a misspelt query.
    """
    names = {
        thesis["mentor"]
        for rows in theses.values()
        for thesis in rows
        if isinstance(thesis.get("mentor"), str)
        and thesis["mentor"].strip()
        and transliterate_and_normalize(thesis["mentor"]) not in current
    }
    wanted = transliterate_and_normalize(query)
    exact = [name for name in names if transliterate_and_normalize(name) == wanted]
    if exact:
        return exact
    starting = sorted(_names_starting_with(wanted.split(), names))
    if starting:
        return starting
    resolution = resolve_query(query, sorted(names))
    if resolution["status"] == "matched" and resolution["match"]:
        return [resolution["match"]]
    if resolution["status"] == "ambiguous":
        return list(resolution["candidates"])
    return []


def _mentor_roles(rows: list[dict], mentors: set[str]) -> dict[int, ThesisRole]:
    return {
        thesis["id"]: ThesisRole.MENTOR
        for thesis in rows
        if thesis.get("mentor") in mentors
    }


def _matches(
    theses: dict[ThesisKind, list[dict]],
    staff_id: int | None,
    filters: _Filters,
    mentors: set[str] | None = None,
    *,
    today: str,
) -> list[tuple[tuple[int, str], ThesisMatch]]:
    matches: list[tuple[tuple[int, str], ThesisMatch]] = []
    for each, rows in theses.items():
        if mentors is not None:
            roles: dict[int, ThesisRole] | None = _mentor_roles(rows, mentors)
        elif staff_id is not None:
            roles = _staff_roles(each, staff_id, rows)
        else:
            roles = None
        for thesis in rows:
            held = roles.get(thesis["id"]) if roles is not None else None
            if filters.keeps(thesis, roles, held):
                day = _day(each, thesis)
                year = int(day[:4]) if day else thesis.get("year") or 0
                match = _match(
                    each,
                    thesis,
                    held,
                    today,
                    only_in_abstract=not filters.matches_title(thesis["title"]),
                )
                matches.append(((year, day), match))
    return matches


def _mentor_staff_names(theses: dict[ThesisKind, list[dict]]) -> dict[str, str]:
    """The staff name of each mentor name on the theses, because one mentor
    is written in more than one way."""
    names: dict[str, str] = {}
    for kind, rows in theses.items():
        _collection, staff_collection, _date = _KINDS[kind]
        if staff_collection is None:
            continue
        links = get_directus_items(
            staff_collection,
            {"fields": "thesis,staff.name", "filter[role][_eq]": "mentor", "limit": -1},
        )
        linked = {link["thesis"]: link["staff"]["name"] for link in links}
        names |= {
            thesis["mentor"]: linked[thesis["id"]]
            for thesis in rows
            if thesis.get("mentor") and thesis["id"] in linked
        }
    return names


def _top_mentors(
    matches: list[ThesisMatch], theses: dict[ThesisKind, list[dict]]
) -> list[TopicMentor] | None:
    names = _mentor_staff_names(theses)
    counts = Counter(
        names.get(match.mentor, match.mentor) for match in matches if match.mentor
    )
    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    return [
        TopicMentor(name=name, theses=count) for name, count in ranked[:_TOP_MENTORS]
    ] or None


def _resolve_staff(
    query: str,
    theses: dict[ThesisKind, list[dict]],
    role: ThesisRole | None,
) -> tuple[int | None, str, set[str] | None] | ThesisSearch:
    """The staff member the query names, or a former one by their theses' mentor.

    A current staff member named exactly wins; a former mentor named exactly
    wins over a staff member the name only resembles.
    """
    found = find_staff(query)
    record = found.record
    wanted = transliterate_and_normalize(query)
    if record is not None and transliterate_and_normalize(record["name"]) == wanted:
        return record["id"], record["name"], None
    current = {transliterate_and_normalize(name) for name in staff_names()}
    former = _former_mentors(query, theses, current)
    exact = [name for name in former if transliterate_and_normalize(name) == wanted]
    if record is not None and not exact:
        return record["id"], record["name"], None
    if found.ambiguous and not exact:
        # Several current staff fit; a former mentor is one more choice.
        return ThesisSearch(
            error=found.error,
            suggestions=[*(found.suggestions or []), *former][:10],
        )
    if not former:
        return ThesisSearch(error=found.error, suggestions=found.suggestions)
    if len(former) > _MAX_FORMER_MENTORS:
        return ThesisSearch(
            error=f"Повеќе ментори одговараат на „{query}“",
            suggestions=former[:10],
        )
    if role not in {None, ThesisRole.MENTOR}:
        return ThesisSearch(
            error="Поранешните вработени се наоѓаат само како ментори.",
        )
    return None, ", ".join(former), set(former)


def find_theses(
    *,
    kind: ThesisKind | None = None,
    staff: str | None = None,
    student: str | None = None,
    role: ThesisRole | None = None,
    year: int | None = None,
    query: str | None = None,
    upcoming: bool = False,
    limit: int = DEFAULT_THESIS_LIMIT,
    today: str | None = None,
) -> ThesisSearch:
    staff, query, student = _cleaned(staff), _cleaned(query), _cleaned(student)
    kind, error = _checked_kind(
        kind,
        role,
        has_filter=upcoming
        or any(v is not None for v in (staff, student, query, year, kind)),
        has_staff=staff is not None,
        upcoming=upcoming,
    )
    if error is not None:
        return ThesisSearch(error=error)

    kinds = [kind] if kind else list(ThesisKind)
    if upcoming:
        # A bachelor's thesis carries the day it was submitted, not defended.
        kinds = [each for each in kinds if each != ThesisKind.BACHELOR]
    theses = {each: _theses(each, abstracts=query is not None) for each in kinds}
    staff_id: int | None = None
    staff_name: str | None = None
    mentors: set[str] | None = None
    if staff is not None:
        resolved = _resolve_staff(staff, theses, role)
        if isinstance(resolved, ThesisSearch):
            return resolved
        staff_id, staff_name, mentors = resolved

    filters = _Filters(
        role=role,
        year=year,
        matches_title=_title_matcher(query),
        matches_abstract=_abstract_matcher(query),
        matches_student=_student_matcher(
            student,
            [thesis for rows in theses.values() for thesis in rows],
        ),
    )
    day = today or skopje_today()
    matches = _matches(theses, staff_id, filters, mentors, today=day)
    note: str | None = None
    if not matches and staff_id is not None and role is None:
        # "The dissertation of" a staff member is also the one they wrote.
        written = {
            each: [thesis for thesis in rows if thesis.get("staff") == staff_id]
            for each, rows in theses.items()
        }
        matches = _matches(written, None, filters, today=day)
        note = _WRITTEN_NOTE if matches else None

    if upcoming:
        # The soonest first. Some dissertations carry only a year as the date,
        # which tells no day.
        matches = [
            pair
            for pair in matches
            if pair[0][1] >= day and len(pair[0][1]) >= len(day)
        ]
        matches.sort(key=lambda pair: pair[0][1])
    else:
        # Newest first: by year, then by date within it. Those with the query in
        # the title come before those with it only in the abstract.
        matches.sort(key=lambda pair: pair[0], reverse=True)
        matches.sort(key=lambda pair: bool(pair[1].only_in_abstract))
    items = [thesis for _date, thesis in matches[:limit]]
    if len(items) > _MAX_WITH_ABSTRACT:
        items = [item.model_copy(update={"abstract": None}) for item in items]
    return ThesisSearch(
        total=len(matches),
        only_in_abstract=sum(bool(thesis.only_in_abstract) for _date, thesis in matches)
        or None,
        top_mentors=_top_mentors([thesis for _date, thesis in matches], theses)
        if query is not None and staff is None
        else None,
        truncated=len(matches) > limit,
        staff=staff_name,
        note=note,
        items=items,
    )
