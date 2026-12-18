#!/usr/bin/env python3
# jodie/parsers/extractor.py
"""Vocabulary and patterns for reading contact text.

The title and company vocabulary, the separators, and the pattern helpers that
find a phone number or a title phrase live here. The interpreter that turns
text into a contact is ``jodie.parsers.interpreter``; ``parse_contact_fields``
is kept here as a thin wrapper around it.
"""

import functools
import re
from typing import Any, Dict, List, Optional, Tuple

from nameparser import HumanName

from .parsers import NameParser, PhoneParser, TitleParser


EMAIL_PATTERN = re.compile(
    r'<(\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b)>'
    r'|(\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b)'
)
WEBSITE_PATTERN = re.compile(r'https?://[^\s]+|www\.[^\s]+', re.IGNORECASE)
PHONE_PATTERNS = [
    re.compile(r'\+?1?[-.\s]?\(?[0-9]{3}\)?[-.\s]?[0-9]{3}[-.\s]?[0-9]{4}\b'),
    re.compile(r'\b[0-9]{10}\b'),
    re.compile(r'\+?[0-9]{1,3}[-.\s]?[0-9]{3,4}[-.\s]?[0-9]{3,4}[-.\s]?[0-9]{3,4}\b'),
]

BUSINESS_TERMS = {
    "inc", "inc.", "llc", "ltd", "ltd.", "corp", "corp.", "corporation",
    "co", "co.", "company", "technologies", "technology", "systems", "labs",
    "studio", "studios", "group", "partners", "ventures", "capital"
}
# Words that mark an institution. They count like a business term when
# readings are compared, but, unlike one, they do not stop text from being a
# name or a title ("Head of School", a person called Bank).
INSTITUTION_TERMS = {
    "university", "college", "institute", "school", "academy", "hospital",
    "clinic", "foundation",
}

# Seniority words that open a "<seniority> <function>" title such as
# "VP Engineering". Longer alternatives come first so they win the match.
SENIORITY = (
    r"(?:senior\s+vice\s+president|executive\s+vice\s+president|vice\s+president"
    r"|managing\s+director|president|director|head|svp|evp|avp|vp)"
)
SENIORITY_PREFIX = (
    r"(?:senior|sr\.?|junior|associate|assistant|deputy|executive|global"
    r"|regional|interim|acting)"
)

# Business functions accepted after a seniority word without "of". Kept short
# and explicit on purpose: in single-string input this list decides where the
# title ends.
FUNCTION_WORDS = {
    "engineering", "product", "products", "sales", "marketing", "design",
    "operations", "ops", "finance", "data", "people", "growth", "security",
    "legal", "research", "strategy", "partnerships", "revenue", "platform",
    "infrastructure", "analytics", "communications", "content", "brand",
    "talent", "recruiting", "customer", "success", "support", "business",
    "development", "hr", "ux", "software",
}
_FUNCTION_ALT = "|".join(sorted(FUNCTION_WORDS, key=len, reverse=True))
_FUNCTION_JOIN = r"(?:\s*(?:&|/|\+)\s*|\s+and\s+|\s+)"

SENIORITY_FUNCTION_PATTERN = re.compile(
    rf"\b(?:{SENIORITY_PREFIX}\s+)?{SENIORITY}\s*,?\s+"
    rf"(?:{_FUNCTION_ALT})(?:{_FUNCTION_JOIN}(?:{_FUNCTION_ALT}))*\b",
    re.IGNORECASE,
)
# A part of a multi-segment argument that starts with a seniority word.
LEADING_SENIORITY = re.compile(
    rf"(?:{SENIORITY_PREFIX}\s+)?(?:{SENIORITY}|chief)\b", re.IGNORECASE
)

# Separators that split one argument into parts ("Jane Doe, VP Engineering",
# "VP Engineering at Acme"). "&" and "/" are not here: they join compound
# titles such as "CEO & Co-founder".
PART_SEPARATOR = re.compile(
    r"\s*[,;|•·]\s*|\s+(?:at|@)\s+|\s+[-–—]\s+|\s*[–—]\s*", re.IGNORECASE
)
EDGE_CONNECTORS = {"of", "and", "&", "/", "+", "-", "at", "@"}
FRAGMENT_EDGE_CHARS = " ,;|-–—:•·<>"

# Words that may be part of a title: a title grows over these when they sit
# next to a matched title inside the same argument.
TITLE_WORDS = (
    FUNCTION_WORDS
    | {word for title in TitleParser.COMMON_TITLES for word in title.split()}
    | {word for prefix in TitleParser.PREFIXES for word in prefix.split()}
    | {"svp", "evp", "avp", "chief", "officer", "sr", "junior", "deputy",
       "executive", "global", "regional", "interim", "acting", "managing"}
    | {"of", "and", "&", "/", "+", "-"}
) - BUSINESS_TERMS

# Labels left behind when a field is cut out of a signature line ("Phone: ...").
FIELD_LABELS = {
    "phone", "tel", "telephone", "mobile", "cell", "fax", "email", "e-mail",
    "mail", "web", "website", "site", "url", "contact", "office", "direct",
    "m", "t", "e", "w", "p", "o", "c", "f",
}
SIGNOFF_PATTERN = re.compile(
    r"^(?:best|thanks|thank you|many thanks|regards|best regards|kind regards"
    r"|warm regards|cheers|sincerely|warmly|all the best)[,.!]?$",
    re.IGNORECASE,
)
BARE_DOMAIN = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+$", re.IGNORECASE)

# Lowercase name particles that do not count toward the name-length limit.
NAME_PARTICLES = {
    "de", "la", "las", "los", "del", "della", "van", "von", "der", "den",
    "di", "da", "do", "dos", "das", "du", "le", "bin", "bint", "binti", "ibn",
    "al", "el", "y", "e", "ter", "ten", "zu",
}
MAX_NAME_WORDS = 5
MAX_NAME_TEXT_WORDS = 8
# A seniority-led argument longer than this is not taken whole as a title.
MAX_TITLE_WORDS = 10

# One-word titles that are also common surnames or given names. At the end of
# an otherwise plausible name ("Daniel Lead") they are read as part of the name.
AMBIGUOUS_NAME_TITLES = {
    "head", "lead", "principal", "partner", "fellow", "scholar", "writer",
    "artist", "editor", "producer", "director", "president",
}

# Title words that also name companies or functions ("Head Start Labs",
# "Growth Marketing Partners"). A title made only of these is never taken out
# of an argument that contains a business term.
AMBIGUOUS_IN_COMPANY = FUNCTION_WORDS | AMBIGUOUS_NAME_TITLES | {
    "associate", "advisor", "consultant", "specialist", "coordinator",
    "representative",
}


# Nouns that name a role when they stand alone as one fragment ("Investor",
# "Captain"). Unlike ``TitleParser.COMMON_TITLES`` they are not searched for
# inside longer text, so a company such as "Captain Cook Foods" stays whole.
ROLE_NOUNS = {
    "investor", "advisor", "adviser", "consultant", "professor", "lecturer",
    "captain", "attorney", "lawyer", "doctor", "physician", "surgeon", "nurse",
    "dentist", "architect", "designer", "developer", "engineer", "analyst",
    "recruiter", "broker", "agent", "realtor", "journalist", "editor",
    "writer", "producer", "photographer", "teacher", "coach", "owner",
    "operator", "partner", "principal", "associate", "fellow", "student",
    "intern", "volunteer", "freelancer", "contractor", "author", "researcher",
    "scientist", "therapist", "accountant", "trader", "banker", "chef",
    "pilot", "pharmacist", "veterinarian", "entrepreneur", "chairman",
    "chairwoman", "chair", "trustee", "treasurer", "organizer", "organiser",
}
# A capitalised word with one of these endings reads as a profession
# ("Dermatologist", "Electrician", "Cinematographer", "Psychiatrist"). Weaker
# than the vocabulary: see ``role_word_grade``.
PROFESSION_SUFFIXES = ("ologist", "ician", "ographer", "iatrist")

# Letters after a name ("Jane Doe, MD"): never a name, a title or a company.
CREDENTIALS = {
    "phd", "md", "mba", "cpa", "esq", "jd", "dds", "dmd", "rn", "pe", "cfa",
    "cfp", "msc", "ms", "ma", "ba", "bs", "bsc", "dvm", "lcsw", "pmp", "od",
    "do", "np", "pharmd", "edd", "dphil", "mph", "msw", "llm", "llb", "facs",
    "aia", "leed", "ap", "cissp", "mfa", "med", "psyd", "dnp", "aprn",
}

_ZIP_TAIL = re.compile(
    r"(?:^|,)[^,]*,?\s*\b[A-Z]{2}\.?,?\s+\d{5}(?:-\d{4})?(?:,?\s*(?:USA|US|U\.S\.A?\.?|United States))?\s*$"
)
_STREET_WORDS = (
    r"street|st|avenue|ave|road|rd|boulevard|blvd|drive|dr|lane|ln|way|place|pl"
    r"|court|ct|parkway|pkwy|highway|hwy|square|sq|terrace|circle|suite|ste|floor|fl"
)
_STREET_LINE = re.compile(
    rf"^(?:\d+[A-Za-z]?(?:-\d+)?\s+\S.*\b(?:{_STREET_WORDS})\b\.?.*"
    r"|(?:p\.?\s*o\.?\s*box|suite|ste\.?|floor|room|rm\.?|bldg\.?|building|unit|apt\.?)\s+#?\w*\d\w*.*)$",
    re.IGNORECASE,
)
# Last word of a line that names a building; such a line is part of the
# address when it sits directly above one.
BUILDING_WORDS = {
    "hall", "building", "bldg", "tower", "towers", "center", "centre", "plaza",
    "campus", "floor", "house", "annex", "pavilion", "complex", "block", "wing",
}


def strip_address(text: str) -> str:
    """Remove a postal address from one line; "" when the line is only that.

    A line that ends in a state and ZIP code loses its last two comma parts
    (``Acme Inc, Austin, TX 78701`` keeps ``Acme Inc``). A street line
    (``100 Main Street``, ``Suite 400``, ``PO Box 12``) is dropped whole.
    """
    tail = _ZIP_TAIL.search(text)
    if tail:
        text = text[:tail.start()].strip(" ,")
    if text and _STREET_LINE.match(text):
        return ""
    return text


def is_building_line(text: str) -> bool:
    """True for a short line that ends in a building word (``Watkins Hall``)."""
    words = text.split()
    return 1 < len(words) <= 5 and _normalize_word(words[-1]) in BUILDING_WORDS


def is_credentials(text: str) -> bool:
    """True when every word of ``text`` is a credential (``Ph.D.``, ``MD MBA``)."""
    words = [re.sub(r"[^a-z]", "", word.lower()) for word in text.split()]
    return bool(words) and all(word in CREDENTIALS for word in words)


def role_word_grade(text: str) -> int:
    """How strongly a one-word fragment reads as a role: 2, 1 or 0.

    2 for a word of ``ROLE_NOUNS``; 1 for a capitalised word with a
    profession ending (weak: any other evidence about the word wins); 0
    otherwise, and for anything longer than one word.
    """
    word = text.strip()
    if len(word.split()) != 1:
        return 0
    lowered = _normalize_word(word)
    if lowered in BUSINESS_TERMS:
        return 0
    if lowered in ROLE_NOUNS:
        return 2
    if word[:1].isupper() and word.isalpha() and len(lowered) >= 8 and lowered.endswith(PROFESSION_SUFFIXES):
        return 1
    return 0


def parse_contact_fields(arguments: Any) -> Dict[str, Any]:
    """Extract contact fields from one or more text segments.

    A thin wrapper kept for callers that only want the fields: it returns
    ``parse_contact(arguments).best.fields`` (see ``jodie.parsers.interpreter``).
    """
    from .interpreter import parse_contact

    return parse_contact(arguments).best.fields


def _is_signoff(text: str) -> bool:
    return bool(SIGNOFF_PATTERN.match(text.strip()))


def _clean_fragment(text: str) -> str:
    """Trim separators and dangling connector words left by a removal."""
    words = _clean_text(text).strip(FRAGMENT_EDGE_CHARS).split()
    while words and words[0].lower() in EDGE_CONNECTORS:
        words.pop(0)
    while words and words[-1].lower() in EDGE_CONNECTORS:
        words.pop()
    return " ".join(words).strip(FRAGMENT_EDGE_CHARS)


def _is_surname_not_title(part: str, start: int, end: int) -> bool:
    """True for "Daniel Lead": a one-word title ending a plausible name.

    Unambiguous titles ("Jane Doe CEO") are still taken as titles.
    """
    title = part[start:end].strip()
    head = part[:start].strip()
    if part[end:].strip() or not head or len(title.split()) != 1:
        return False
    if _normalize_word(title) not in AMBIGUOUS_NAME_TITLES:
        return False
    first_name, last_name = NameParser.parse(head)
    return _plausible_name(head, first_name, last_name)


def _part_spans(text: str) -> List[Tuple[int, int]]:
    spans = []
    position = 0
    for separator in PART_SEPARATOR.finditer(text):
        if separator.start() > position:
            spans.append((position, separator.start()))
        position = separator.end()
    if position < len(text):
        spans.append((position, len(text)))
    return spans


def _title_span_in_company(part: str) -> Optional[Tuple[int, int]]:
    """Take an unambiguous title from the edge of a company-like part.

    "CEO Acme Inc" gives "CEO". Nothing is taken when the match is only
    words that also name companies or functions ("Head Start Labs",
    "Growth Marketing Partners"), sits in the middle, or would leave no real
    company text behind.
    """
    match = _find_title_match(part)
    if not match:
        return None
    raw = match[1]
    start = part.lower().find(raw.lower())
    if start == -1:
        return None
    end = start + len(raw)

    words = [_normalize_word(word) for word in raw.split()]
    if all(word in AMBIGUOUS_IN_COMPANY or word in EDGE_CONNECTORS for word in words):
        return None
    before, after = part[:start].strip(), part[end:].strip()
    if before and after:
        return None
    leftover = [_normalize_word(word) for word in (before or after).split()]
    if not any(word not in BUSINESS_TERMS and word not in EDGE_CONNECTORS for word in leftover):
        return None
    return start, end


def _title_span_in_part(
    part: str, extend: bool = True
) -> Optional[Tuple[Tuple[int, int], Optional[Tuple[int, int]]]]:
    """Locate the title inside one part and grow it over adjacent title words.

    Returns ``(span, core)``. ``span`` is the title; ``core`` is None unless
    the title was extended to the end of the part, in which case it is the
    shorter span the vocabulary recognised on its own.

    With ``extend`` (the part is one the caller passed as its own argument or
    line), a title that starts the part with a seniority word (``VP``,
    ``Head``, ``Director``, ``Chief``...) takes the rest of the part as well,
    so unknown functions such as ``VP Customer Experience`` and long titles
    such as ``Head of Corporate Development & Strategic Partnerships`` stay
    whole. The rest is not taken when it holds a business term or a digit, or
    when the part is longer than ten words.
    """
    match = _find_title_match(part)
    if match:
        raw = match[1]
        start = part.lower().find(raw.lower())
        if start == -1:
            return None
        end = start + len(raw)
    else:
        leading = LEADING_SENIORITY.match(part)
        if not leading:
            return None
        start, end = leading.span()

    tokens = [(token.start(), token.end(), token.group()) for token in re.finditer(r'\S+', part)]
    before = [token for token in tokens if token[1] <= start]
    while before and _is_title_word(before[-1][2]):
        start = before.pop()[0]
    after = [token for token in tokens if token[0] >= end]
    while after and _is_title_word(after[0][2]):
        end = after.pop(0)[1]

    inner = [token for token in tokens if token[0] >= start and token[1] <= end]
    while len(inner) > 1 and inner[-1][2].lower() in EDGE_CONNECTORS:
        inner.pop()
        end = inner[-1][1]
    while len(inner) > 1 and inner[0][2].lower() in EDGE_CONNECTORS:
        inner.pop(0)
        start = inner[0][0]

    core = None
    if extend and inner and start == tokens[0][0] and LEADING_SENIORITY.match(part[start:end]):
        rest = part[end:].split()
        if (
            rest
            and len(tokens) <= MAX_TITLE_WORDS
            and not _looks_like_company(" ".join(rest))
            and not any(char.isdigit() for char in "".join(rest))
        ):
            core = (start, end)
            end = len(part.rstrip())

    return (start, end), core


def _absorb_title_parts(
    text: str, spans: List[Tuple[int, int]], part_index: int, start: int, end: int
) -> Tuple[int, int]:
    """Extend a title over neighbouring parts made only of title words."""
    index = part_index
    while end >= spans[index][1] and index + 1 < len(spans):
        neighbour = text[spans[index + 1][0]:spans[index + 1][1]]
        if not _all_title_words(neighbour):
            break
        index += 1
        end = spans[index][1]
    index = part_index
    while start <= spans[index][0] and index > 0:
        neighbour = text[spans[index - 1][0]:spans[index - 1][1]]
        if not _all_title_words(neighbour):
            break
        index -= 1
        start = spans[index][0]
    return start, end


def _normalize_word(word: str) -> str:
    return word.lower().strip(".,;:()")


def _is_title_word(word: str) -> bool:
    return _normalize_word(word) in TITLE_WORDS


def _all_title_words(text: str) -> bool:
    words = [_normalize_word(word) for word in text.split()]
    return (
        bool(words)
        and all(word in TITLE_WORDS for word in words)
        and any(word not in EDGE_CONNECTORS for word in words)
    )


def _usable_company_text(text: str) -> bool:
    if not text or not any(char.isalpha() for char in text):
        return False
    if _normalize_word(text) in FIELD_LABELS or _is_signoff(text):
        return False
    if all(word.lower() in BUSINESS_TERMS for word in text.split()):
        return False  # a bare "Labs" or "Inc" is not a company name
    return not BARE_DOMAIN.match(text)


_QUOTED_SPAN = re.compile(
    r"(?<!\w)(?:\"([^\"]+)\"|'([^']+)'|\u201c([^\u201d]+)\u201d|\u2018([^\u2019]+)\u2019)(?!\w)"
)
_DOUBLE_QUOTES = re.compile("[\"\u201c\u201d\u00ab\u00bb]")
_STRAY_SINGLE_QUOTE = re.compile(r"(?<![A-Za-z0-9])['\u2018\u2019`]|['\u2018\u2019`](?![A-Za-z0-9])")


def _drop_stray_quotes(text: str) -> str:
    """Remove quote characters; an apostrophe inside a word (``O'Brien``) stays."""
    return _STRAY_SINGLE_QUOTE.sub("", _DOUBLE_QUOTES.sub("", text)).strip()


def _is_nickname_line(line: str) -> bool:
    """True for a name with one quoted nickname inside it: ``Jane "JD" Doe``."""
    spans = list(_QUOTED_SPAN.finditer(line))
    if len(spans) != 1 or spans[0].group(1) is None:
        return False
    span = spans[0]
    before, after = line[:span.start()].split(), line[span.end():].split()
    plain = all(word.replace("-", "").replace(".", "").isalpha() for word in before + after)
    return (
        len(span.group(1).split()) == 1 and bool(before) and bool(after) and plain
        and len(before) + len(after) <= 4
    )


def _split_quoted(line: str) -> List[Tuple[str, bool]]:
    """Split one line at balanced quoted spans: ``(text, was quoted)`` pairs.

    A quoted span inside an argument is grouping done by the caller (a whole
    command line pasted as one string), so it becomes a piece of its own. A
    single word in straight double quotes inside a short run of plain words
    is a nickname (``Jane "JD" Doe``) and stays where it is.
    """
    spans = list(_QUOTED_SPAN.finditer(line))
    if not spans:
        return [(line, False)]
    if _is_nickname_line(line):
        return [(line, False)]
    pieces: List[Tuple[str, bool]] = []
    position = 0
    for span in spans:
        pieces.append((line[position:span.start()], False))
        pieces.append((next(group for group in span.groups() if group is not None), True))
        position = span.end()
    pieces.append((line[position:], False))
    return [(text.strip(), quoted) for text, quoted in pieces if text.strip()]


def _normalize_arguments(arguments: Any) -> List[Tuple[str, str, bool]]:
    """Split the input into segments: one per argument, and per line inside it.

    Returns ``(text, boundary, partial)`` triples. ``boundary`` is
    ``"argument"`` for the first line of an argument and ``"line"`` for each
    later line of the same argument (a pasted block or a multi-line shell
    string). A balanced quoted span inside a line is a segment of its own,
    with boundary ``"argument"``, exactly as if the caller had passed it
    separately; the text around it is ``partial`` (not a whole argument).
    Quote characters never reach a segment, apart from an apostrophe inside
    a word and the quotes of a nickname.
    """
    if arguments is None:
        return []
    if isinstance(arguments, str):
        arguments = [arguments]

    segments: List[Tuple[str, str, bool]] = []
    for arg in arguments:
        boundary = "argument"
        for line in str(arg).splitlines():
            cleaned = _strip_wrapping_quotes(line.strip())
            if not cleaned:
                continue
            pieces = _split_quoted(cleaned)
            if len(pieces) == 1 and not pieces[0][1]:
                text = cleaned if _is_nickname_line(cleaned) else _drop_stray_quotes(cleaned)
                if text:
                    segments.append((text, boundary, False))
                    boundary = "line"
                continue
            for text, quoted in pieces:
                text = _drop_stray_quotes(text)
                if not text:
                    continue
                segments.append((text, "argument" if quoted else boundary, not quoted))
                boundary = "cut"
            boundary = "line"
    return segments


def _strip_wrapping_quotes(text: str) -> str:
    """Remove matching surrounding quote characters left by the shell/paste."""
    text = text.strip()
    while len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1].strip()
    return text


def _clean_text(text: str) -> str:
    return re.sub(r'\s+', ' ', text or '').strip()


def _find_phone_match(text: str) -> Optional[re.Match]:
    for pattern in PHONE_PATTERNS:
        match = pattern.search(text)
        if match and PhoneParser.parse(match.group(0)):
            return match
    return None


@functools.lru_cache(maxsize=4096)
def _find_title_match(text: str) -> Optional[Tuple[str, str]]:
    """Return ``(title, raw text matched)`` for the first title phrase in ``text``."""
    text = text or ""

    connector_match = re.search(
        r'\b(?:vp|head|director|president|vice president)\s+of\s+'
        r'[A-Za-z][A-Za-z&/-]*(?:\s+[A-Za-z][A-Za-z&/-]*){0,2}\b',
        text,
        re.IGNORECASE,
    )
    if connector_match:
        raw = connector_match.group(0)
        return TitleParser.parse(raw) or raw, raw

    function_match = SENIORITY_FUNCTION_PATTERN.search(text)
    if function_match:
        raw = function_match.group(0)
        return TitleParser.parse(raw) or raw, raw

    for pattern in _title_patterns():
        match = pattern.search(text)
        if match:
            raw = _expand_compound_title(text, match)
            return TitleParser.parse(raw) or raw, raw

    return None


def _expand_compound_title(text: str, match: re.Match) -> str:
    """Grow a title match across connectors like ``&``/``and``/``/``.

    Handles roles such as "CEO & Co-founder" so the whole expression is
    treated as the title rather than leaving the other half as company text.
    """
    compound = _compound_title_pattern()
    for span in compound.finditer(text):
        if span.start() <= match.start() and span.end() >= match.end():
            return span.group(0)
    return match.group(0)


@functools.lru_cache(maxsize=1)
def _compound_title_pattern() -> "re.Pattern[str]":
    token_alt = "|".join(
        re.escape(title).replace(r"\ ", r"\s+") for title in _title_candidates()
    )
    connector = r"\s*(?:&|\+|/|,|\band\b)\s*"
    return re.compile(
        rf"(?<!\w)(?:{token_alt})(?:{connector}(?:{token_alt}))+(?!\w)",
        re.IGNORECASE,
    )


@functools.lru_cache(maxsize=1)
def _title_patterns() -> Tuple["re.Pattern[str]", ...]:
    return tuple(
        re.compile(r'(?<!\w)' + re.escape(title).replace(r'\ ', r'\s+') + r'(?!\w)', re.IGNORECASE)
        for title in _title_candidates()
    )


@functools.lru_cache(maxsize=1)
def _title_candidates() -> Tuple[str, ...]:
    candidates = set(TitleParser.COMMON_TITLES)
    for prefix in TitleParser.PREFIXES:
        for title in TitleParser.COMMON_TITLES:
            if not title.startswith(prefix + " "):
                candidates.add(f"{prefix} {title}")
    return tuple(sorted(candidates, key=lambda value: (len(value.split()), len(value), value), reverse=True))


@functools.lru_cache(maxsize=2048)
def _name_word_count(text: str) -> int:
    """Count the words of a person's name that are names themselves.

    Lowercase particles ("de", "la", "van") and the titles and suffixes that
    ``HumanName`` strips ("Dr.", "Jr.") do not count.
    """
    name = HumanName(text)
    words = f"{name.first} {name.middle} {name.last}".split()
    return sum(1 for word in words if not (word.islower() and word in NAME_PARTICLES))


def _plausible_name(text: str, first_name: str, last_name: str) -> bool:
    if not first_name and not last_name:
        return False

    words = text.split()
    if not words or len(words) > MAX_NAME_TEXT_WORDS:
        return False
    if len(words) > 4:
        # Longer text is a name only if at most five words are names and none
        # of it is title vocabulary (free text such as "John Smith Founder
        # Example AI" must not become a name).
        if _name_word_count(text) > MAX_NAME_WORDS:
            return False
        if any(_is_title_word(word) for word in words) or _find_title_match(text):
            return False

    lowered = {word.lower().strip(".,") for word in words}
    if lowered & BUSINESS_TERMS:
        return False

    if any(char.isdigit() for char in text):
        return False

    return True


def _looks_like_company(text: str) -> bool:
    words = {word.lower().strip(".,") for word in text.split()}
    return bool(words & BUSINESS_TERMS)


def _split_name_company(text: str) -> Optional[Tuple[str, str]]:
    """Split free text with no separators into ``(name, company)``.

    Only text with a business term from the fourth word on is split
    (``Jane Doe Acme Labs``): the company is the business term with up to two
    words in front of it, the name is what comes before.
    """
    words = text.split()
    business_index = next(
        (index for index, word in enumerate(words) if word.lower().strip(".,") in BUSINESS_TERMS),
        None,
    )
    if business_index is None or business_index < 3:
        return None

    company_start = max(2, business_index - 2)
    name_text = " ".join(words[:company_start])
    company_text = " ".join(words[company_start:])
    first_name, last_name = NameParser.parse(name_text)
    if _plausible_name(name_text, first_name, last_name) and len(company_text.split()) >= 2:
        return name_text, company_text
    return None
