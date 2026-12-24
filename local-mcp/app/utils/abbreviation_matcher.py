import re

import cyrtranslit  # type: ignore[import-untyped]

_SEPARATORS_RE = re.compile(r"[\s.\-]+")
_WORD_RE = re.compile(r"\w+")
# cyrtranslit's Macedonian table expects diacritics (š, č, ž), so ASCII digraphs
# typed by students would otherwise become two letters (sh -> сх).
_ASCII_DIGRAPHS = {
    "dzh": "џ",
    "zh": "ж",
    "sh": "ш",
    "ch": "ч",
    "kj": "ќ",
    "gj": "ѓ",
}
_DIGRAPH_RE = re.compile("|".join(_ASCII_DIGRAPHS), re.IGNORECASE)
_MAX_ABBREVIATION_LENGTH = 10
_MIN_CAPITALS = 2
_MIN_INITIALS = 3
_CONNECTORS = frozenset({"во", "за", "и", "на", "од", "со"})

type AbbreviationIndex = tuple[dict[str, list[str]], dict[str, list[str]]]


def _compact(text: str) -> str:
    return _SEPARATORS_RE.sub("", text.strip())


def _to_cyrillic(text: str) -> str:
    try:
        return cyrtranslit.to_cyrillic(text, "mk")
    except Exception:
        return text


def _replace_digraph(match: re.Match[str]) -> str:
    latin = match.group(0)
    cyrillic = _ASCII_DIGRAPHS[latin.casefold()]
    return cyrillic.upper() if latin[0].isupper() else cyrillic


def _capitals(text: str) -> str:
    return "".join(ch for ch in text if not ch.islower())


def _add(index: dict[str, list[str]], key: str, name: str) -> None:
    names = index.setdefault(key, [])
    if name not in names:
        names.append(name)


def build_abbreviation_index(courses: list[dict]) -> AbbreviationIndex:
    """
    Map normalized abbreviations to course names. The second map is keyed by the
    capitals-only form (БнП -> бп) for abbreviations that contain connector letters.
    """
    full: dict[str, list[str]] = {}
    capitals: dict[str, list[str]] = {}
    for record in courses:
        abbreviation = _compact(record.get("abbreviation") or "")
        name = record.get("name")
        if not abbreviation or not name:
            continue
        cyrillic = _to_cyrillic(abbreviation)
        _add(full, cyrillic.casefold(), name)
        caps = _capitals(cyrillic)
        if caps != cyrillic and sum(ch.isupper() for ch in caps) >= _MIN_CAPITALS:
            _add(capitals, caps.casefold(), name)
    return full, capitals


def _cyrillic_variants(compact: str) -> list[str]:
    variants = [_to_cyrillic(compact)]
    with_digraphs = _to_cyrillic(_DIGRAPH_RE.sub(_replace_digraph, compact))
    if with_digraphs not in variants:
        variants.append(with_digraphs)
    return variants


def _query_forms(query: str) -> list[str]:
    compact = _compact(query)
    if not compact:
        return []

    variants = _cyrillic_variants(compact)
    forms = [variant.casefold() for variant in variants]
    if len(query.split()) == 1 and len(compact) <= _MAX_ABBREVIATION_LENGTH:
        for variant in variants:
            caps = _capitals(variant)
            if caps != variant and sum(ch.isupper() for ch in caps) >= _MIN_CAPITALS:
                forms.append(caps.casefold())
    return list(dict.fromkeys(forms))


def resolve_abbreviation(query: str, index: AbbreviationIndex) -> list[str]:
    """
    Return the course names whose abbreviation matches the query exactly, trying
    full abbreviations before capitals-only forms. Shared abbreviations return
    every course; no match returns an empty list.
    """
    full, capitals = index
    for form in _query_forms(query):
        for table in (full, capitals):
            if form in table:
                return list(table[form])
    return []


def _initials_pattern(name: str, *, skip_connectors: bool) -> str:
    words = [word.casefold() for word in _WORD_RE.findall(name)]
    return "".join(
        f"{word[0]}?" if skip_connectors and word in _CONNECTORS else word[0]
        for word in words
    )


def names_by_initials(query: str, names: list[str]) -> list[str]:
    """
    The names whose words start with the letters of the query (ВВКН for Вовед во
    компјутерските науки), as students shorten a course whose official
    abbreviation is another (ВвКомН). Only if there are none, small words may be
    left out (ВВНП for Вовед во науката за податоци).
    """
    typed = [
        form
        for variant in _cyrillic_variants(_compact(query))
        if len(form := variant.casefold()) >= _MIN_INITIALS
    ]
    for skip_connectors in (False, True):
        found = [
            name
            for name in names
            if any(
                re.fullmatch(
                    _initials_pattern(name, skip_connectors=skip_connectors), form
                )
                for form in typed
            )
        ]
        if found:
            return found
    return []
