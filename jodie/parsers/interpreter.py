#!/usr/bin/env python3
# jodie/parsers/interpreter.py
"""One interpreter for contact text (spec #15).

``parse_contact`` reads arguments, pasted text and piped text the same way:

1. **Atoms.** Postal address lines are set aside; emails, URLs and the phone
   number are cut out first.
2. **Fragments.** What is left is split at argument boundaries, line breaks,
   quoted spans inside an argument, commas, ``|``, dashes and `` at ``. Each
   ``Fragment`` remembers the argument or line it came from and the separator
   in front of it.
3. **Readings.** A reading assigns the fragments to a title, the person's
   name, a company, or nothing. Hard filters keep the set small: sign-offs,
   field labels, address lines and credentials after a name are never
   assigned, a name must be plausible as a name, a title must be a phrase
   the vocabulary recognises or a single role word. Flags are constraints: a
   flagged field is closed, and a fragment that restates a flagged value is
   consumed before readings are built. Unquoted words around a lowercase
   surname particle (``Jan`` ``de`` ``Vries``) are one given name and one
   family name; see ``_join_particles`` for where the family name ends.
4. **Tiers.** Readings are compared by ``Tiers``, a tuple with one element
   per tier of the spec (1a, 1b, 2 ... 8), compared element by element. There
   are no weights and nothing is added up across tiers. Tier 8 (a stated
   company over one inferred from the domain) compares only readings that
   give the person the same name.
5. **Outcome.** The best reading, the readings level with it when the input
   is ambiguous, and proposals that are never applied.

Among readings level on every tier, two cases are told apart:

* The readings give one fragment different roles while using the same
  fragments (``"Maria del Carmen" Ruiz``: family name or company). That is an
  ambiguity and the readings are returned as alternatives.
* The readings fill the same roles with different fragments (two leftover
  arguments that could each be the company). That is settled by the typed
  order: an argument of its own before a part of one, then the earlier one.
"""

import functools
import re
from dataclasses import dataclass, fields as dataclass_fields
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Tuple, Union

from . import evidence as ev
from .evidence import Alignment
from .extractor import (
    AMBIGUOUS_IN_COMPANY,
    BARE_DOMAIN,
    BUSINESS_TERMS,
    EDGE_CONNECTORS,
    EMAIL_PATTERN,
    FIELD_LABELS,
    FRAGMENT_EDGE_CHARS,
    INSTITUTION_TERMS,
    MAX_TITLE_WORDS,
    LEADING_SENIORITY,
    NAME_PARTICLES,
    PART_SEPARATOR,
    WEBSITE_PATTERN,
    _absorb_title_parts,
    _all_title_words,
    _clean_fragment,
    _clean_text,
    _drop_stray_quotes,
    _find_phone_match,
    _find_title_match,
    _is_signoff,
    _is_surname_not_title,
    _looks_like_company,
    _normalize_arguments,
    _normalize_word,
    _part_spans,
    _plausible_name,
    _split_name_company,
    _title_span_in_company,
    _title_span_in_part,
    _usable_company_text,
    is_building_line,
    is_credentials,
    role_word_grade,
    strip_address,
)
from .parsers import EmailParser, NameParser, PhoneParser, TitleParser, WebsiteParser

__all__ = [
    "Constraints",
    "Evidence",
    "Fragment",
    "ParseOutcome",
    "Reading",
    "ScoredReading",
    "TIER_NAMES",
    "Tiers",
    "deciding_tier",
    "fragments",
    "parse_contact",
    "rank_readings",
]

FIELD_KEYS = (
    "first_name", "last_name", "email", "phone", "job_title", "company",
    "websites", "note",
)

TWO_WORD_DEFAULT = "two-word text read as a complete name"
_QUOTE_CHARS = frozenset("\"'`\u201c\u201d\u2018\u2019\u00ab\u00bb")

# Fragments considered for the name and the company. A pasted signature can
# hold many lines; the ones past this limit are left unassigned.
MAX_FRAGMENTS = 12
# Title phrases tried per input, best first.
MAX_TITLE_OPTIONS = 6
# A name built from two fragments holds at most this many name words
# (particles such as "de" and "la" do not count).
MAX_PAIR_NAME_WORDS = 3


# --------------------------------------------------------------------------
# What the parser returns (spec #15, section 7)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Evidence:
    """One reason behind a field of a reading."""

    field: str    # the field this supports
    kind: str     # flag | handle_full | handle_word | domain | domain_inferred | title_phrase | grouping | shape | names_list | default
    detail: str   # "jdoe = J + Doe"

    def __str__(self) -> str:
        return f"{self.field}: {self.kind}: {self.detail}"


@dataclass
class Reading:
    """A complete contact read from the input."""

    fields: Dict[str, Any]     # a complete contact, same keys as parse_contact_fields
    evidence: List[Evidence]
    ignored: List[str]

    def __str__(self) -> str:
        shown = ", ".join(f"{key}={value!r}" for key, value in self.fields.items() if value)
        return f"Reading({shown})"


@dataclass
class ParseOutcome:
    """The result of ``parse_contact``."""

    best: Reading
    alternatives: List[Reading]   # level with best; empty when unambiguous
    candidates: Dict[str, str]    # proposals never applied, e.g. {"first_name": "Maria"}

    @property
    def is_ambiguous(self) -> bool:
        """True when another reading is level with ``best`` on every tier."""
        return bool(self.alternatives)

    @property
    def choices(self) -> List[Reading]:
        """``best`` followed by ``alternatives``: the contacts to choose between."""
        return [self.best] + list(self.alternatives)

    def __str__(self) -> str:
        suffix = f" (+{len(self.alternatives)} level)" if self.alternatives else ""
        return f"ParseOutcome({self.best}{suffix})"


@dataclass(frozen=True)
class Constraints:
    """Field values the caller states outright (the field flags of ``jodie new``).

    A constrained field is closed: no fragment of the text is assigned to it,
    and a fragment that restates its value is consumed. ``full_name`` is split
    like any full name and sets both name fields; ``first_name`` and
    ``last_name`` win over it. ``websites`` are added after the ones found in
    the text.
    """

    first_name: Optional[str] = None
    last_name: Optional[str] = None
    full_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    job_title: Optional[str] = None
    company: Optional[str] = None
    websites: Tuple[str, ...] = ()
    note: Optional[str] = None

    @classmethod
    def coerce(cls, value: Union[None, "Constraints", Mapping[str, Any]]) -> "Constraints":
        """Accept None, a ``Constraints`` or a mapping keyed by its field names.

        In a mapping, ``title`` is accepted for ``job_title``, blank strings
        count as unset, and ``websites`` may be any sequence of strings.
        """
        if value is None:
            return cls()
        if isinstance(value, cls):
            return value
        names = {f.name for f in dataclass_fields(cls)}
        cleaned: Dict[str, Any] = {}
        for key, item in dict(value).items():
            key = "job_title" if key == "title" else key
            if key not in names:
                raise TypeError(f"unknown constraint: {key!r}")
            if key == "websites":
                if isinstance(item, str):
                    item = [item]
                cleaned[key] = tuple(str(url).strip() for url in (item or ()) if str(url).strip())
            elif item is not None and str(item).strip():
                cleaned[key] = str(item).strip()
        return cls(**cleaned)

    @property
    def names(self) -> Tuple[Optional[str], Optional[str]]:
        """The constrained ``(first, last)``, with ``full_name`` split in."""
        first, last = self.first_name, self.last_name
        if self.full_name:
            full_first, full_last = NameParser.parse(self.full_name)
            first = first or full_first or None
            last = last or full_last or None
        return first, last


class Tiers(NamedTuple):
    """How well the input supports a reading: one element per tier of spec #15.

    Tuples compare element by element, so a lower tier matters only when every
    higher tier is level. Each element is an ordinal grade, never a weight.
    """

    handle_full: int    # 1a  the email handle is explained by the whole name
    handle_word: int    # 1b  the email handle equals one word of the name
    domain: int         # 2   the company fragment matches the email or website domain
    title_phrase: int   # 3   2 a whole recognised title phrase, 1 part of one, 0 no title
    grouping: int       # 4   1 one-word fragment then name fragment read as given, family
                        #     (0 when the family name stops short of unquoted words it could hold);
                        #     -1 two one-word arguments read as the name after a two-word name argument
    shape: int          # 5   name shape (complete two-word > given and family > one part), then business term
    names_list: int     # 6   the name's first word is in the given-names list
    kept: int           # 7   minus the number of fragments left unassigned
    stated: int         # 8   0 when the company is inferred from the domain alone although a
                        #     reading with the same name, level on tiers 1a-7, states one


TIER_NAMES = ("1a", "1b", "2", "3", "4", "5", "6", "7", "8")


class ScoredReading(NamedTuple):
    """A reading with its tiers, as returned by ``rank_readings``."""

    tiers: Tiers
    reading: Reading


# --------------------------------------------------------------------------
# Fragments
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Fragment:
    """A piece of the input that a reading assigns as a unit.

    Attributes:
        text: The fragment as typed, trimmed of separators.
        source: Index of the argument or line it came from.
        separator: What stood in front of it: ``argument``, ``line``, ``cut``
            (an email, URL or phone number was removed there), ``comma``,
            ``pipe``, ``dash``, ``at`` or ``title`` (the rest of an argument a
            title was taken from).
        whole: True when the fragment is one whole argument or line, exactly
            as the caller passed it.
    """

    text: str
    source: int
    separator: str
    whole: bool = False


@dataclass
class _Piece:
    """The text of one argument or line between two removed atoms."""

    text: str
    source: int
    boundary: str
    touched: bool


def _separator_kind(separator: str) -> str:
    if "," in separator or ";" in separator:
        return "comma"
    lowered = separator.strip().lower()
    if lowered in ("at", "@"):
        return "at"
    if lowered in ("|", "•", "·"):
        return "pipe"
    return "dash"


_LEADING_SEPARATOR = re.compile(rf"\s*(?:{PART_SEPARATOR.pattern})", re.IGNORECASE)
_LEGAL_TAIL_WORDS = BUSINESS_TERMS | ev.LEGAL_SUFFIXES


def _bare_word(text: str) -> bool:
    word = text.strip()
    return (
        len(word.split()) == 1
        and word.replace("-", "").replace("'", "").isalpha()
        and _normalize_word(word) not in BUSINESS_TERMS
        and not _all_title_words(word)
    )


def _is_campus(institution: str, part: str) -> bool:
    """True for ``University of California`` followed by ``Riverside``."""
    head = [_normalize_word(word) for word in institution.split()]
    words = part.split()
    return (
        "of" in head
        and bool(set(head) & INSTITUTION_TERMS)
        and 1 <= len(words) <= 2
        and all(word[:1].isupper() and word.replace("-", "").isalpha() for word in words)
        and not _all_title_words(part)
        and not _find_title_match(part)
    )


def _split_parts(text: str, pair: bool = True) -> List[Tuple[str, str]]:
    """Split one piece into ``(part, separator before it)`` at soft separators.

    Three exceptions keep text together: a legal form after a comma stays
    with the company in front of it (``Rivers Services, LLC``), a campus stays
    with its institution (``University of California, Riverside``), and an
    argument that is exactly two plain words around a comma stays whole
    (``Doe, Jane``). The last one is off with ``pair=False``: what follows a
    title in its argument is a list (``CEO, Acme, Berlin``), not a name.
    """
    spans: List[Tuple[int, int, str]] = []
    position, kind = 0, ""
    for separator in PART_SEPARATOR.finditer(text):
        if separator.start() > position:
            spans.append((position, separator.start(), kind))
        kind = _separator_kind(separator.group(0))
        position = separator.end()
    if position < len(text):
        spans.append((position, len(text), kind))

    merged: List[Tuple[int, int, str]] = []
    for start, end, kind in spans:
        words = [_normalize_word(word) for word in text[start:end].split()]
        if merged and kind == "comma" and words and all(word in _LEGAL_TAIL_WORDS for word in words):
            merged[-1] = (merged[-1][0], end, merged[-1][2])
        elif merged and kind == "comma" and _is_campus(text[merged[-1][0]:merged[-1][1]], text[start:end]):
            merged[-1] = (merged[-1][0], end, merged[-1][2])
        else:
            merged.append((start, end, kind))

    if (
        pair
        and len(merged) == 2
        and merged[1][2] == "comma"
        and "," in text[merged[0][1]:merged[1][0]]
        and all(_bare_word(text[start:end]) for start, end, _ in merged)
    ):
        merged = [(merged[0][0], merged[1][1], merged[0][2])]

    parts = []
    for start, end, kind in merged:
        cleaned = _clean_text(text[start:end]).strip(FRAGMENT_EDGE_CHARS)
        if cleaned:
            parts.append((cleaned, kind))
    return parts


def _cut_all(chunks: List[str], pattern: "re.Pattern[str]", found: List[str]) -> List[str]:
    """Cut every match of ``pattern`` out of ``chunks``; the matches go to ``found``."""
    result: List[str] = []
    for chunk in chunks:
        position = 0
        for match in pattern.finditer(chunk):
            found.append(match.group(0))
            result.append(chunk[position:match.start()])
            position = match.end()
        result.append(chunk[position:])
    return result


def _extract_atoms(
    segments: List[Tuple[str, str, bool]]
) -> Tuple[List[str], List[str], Optional[str], List[_Piece]]:
    """Cut emails, URLs and the first phone number out of the segments.

    Returns ``(emails, websites, phone, pieces)``; ``pieces`` is the text left
    over, one piece per stretch between two cuts.
    """
    emails: List[str] = []
    websites: List[str] = []
    phone: Optional[str] = None
    pieces: List[_Piece] = []

    for source, (text, boundary, partial) in enumerate(segments):
        chunks = [text]

        raw_emails: List[str] = []
        chunks = _cut_all(chunks, EMAIL_PATTERN, raw_emails)
        for raw in raw_emails:
            emails.append(EmailParser.parse(raw) or raw.strip("<>"))

        raw_urls: List[str] = []
        chunks = _cut_all(chunks, WEBSITE_PATTERN, raw_urls)
        for raw in raw_urls:
            website = WebsiteParser.parse(raw)
            if website:
                websites.append(website)

        if phone is None:
            for index, chunk in enumerate(chunks):
                match = _find_phone_match(chunk)
                if match:
                    phone = PhoneParser.parse(match.group(0))
                    chunks[index:index + 1] = [chunk[:match.start()], chunk[match.end():]]
                    break

        touched = len(chunks) > 1 or partial
        for index, chunk in enumerate(chunks):
            cleaned = _clean_fragment(chunk) if touched else _clean_text(chunk)
            if cleaned:
                pieces.append(_Piece(cleaned, source, boundary if index == 0 else "cut", touched))

    return emails, websites, phone, pieces


# --------------------------------------------------------------------------
# Titles
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class _TitleOption:
    """A title phrase a reading may take: its text and the text it covers."""

    title: str
    cover: Tuple[Tuple[int, int, int], ...]   # (piece index, start, end)
    grade: int = 2                            # 2 whole phrase, 1 inside a longer one or a weak role word
    joined: str = ""                          # a title with the comma parts after it: "at" when
                                              # `` at `` ends it, "open" when nothing does

    def covers(self, other: "_TitleOption") -> bool:
        """True when ``other`` lies inside this option and is shorter."""
        if self.cover == other.cover:
            return False
        mine = {index: (start, end) for index, start, end in self.cover}
        for index, start, end in other.cover:
            if index not in mine or mine[index][0] > start or mine[index][1] < end:
                return False
        return True


def _separator_after(text: str, end: int) -> str:
    match = _LEADING_SEPARATOR.match(text, end)
    return _separator_kind(match.group(0)) if match else ""


def _title_options(pieces: List[_Piece]) -> List[_TitleOption]:
    """Every title phrase the vocabulary recognises in the input, best first.

    Each piece is split into parts at separators; a title is looked for
    inside one part and may absorb neighbouring parts made only of title
    words (``VP, Engineering``). A part with a business term is a company
    first and gives up only an unambiguous title at its edge (``CEO Acme
    Inc``). Besides that:

    * a part in front of `` at `` that is one word and then a title is a
      title as a whole (``Tax Associate at Acme``);
    * a phrase that runs across a comma is found in the piece as a whole;
    * adjacent one-word arguments are joined (``VP`` ``Engineering``).

    * a part that is one role word is a title (``Investor``), with grade 1
      when only its ending says so (``Dermatologist``);
    * an argument that starts with a title may give the comma parts after it
      to the title as well (``Director, Theatre, Broadcast Entertainment at
      One Foot Productions``).

    An option that lies inside a longer one gets grade 1: taking it breaks a
    recognised phrase. A title also takes the comma parts next to it that
    are roles themselves (``Owner, President``). A joined option does not demote the title it extends;
    tier 7 prefers it when the parts would otherwise be left over.
    """
    found: Dict[Tuple[Tuple[int, int, int], ...], Tuple[str, int, str]] = {}

    def add(cover: Tuple[Tuple[int, int, int], ...], raw: str, grade: int = 2,
            joined: str = "") -> None:
        raw = raw.strip()
        if raw and cover not in found:
            found[cover] = (TitleParser.parse(raw) or raw, grade, joined)

    for index, piece in enumerate(pieces):
        text = piece.text
        spans = _part_spans(text)
        for part_index, (part_start, part_end) in enumerate(spans):
            part = text[part_start:part_end]
            core = None
            if _looks_like_company(part):
                span = _title_span_in_company(part) or _title_after_name(part)
                company_like = True
            else:
                company_like = False
                located = _title_span_in_part(part, extend=not piece.touched)
                span, core = located if located else (None, None)
                if span and _is_surname_not_title(part, *span):
                    span = core = None
                if (
                    span
                    and span[1] == len(part.rstrip())
                    and len(part[:span[0]].split()) == 1
                    and _separator_after(text, part_end) == "at"
                ):
                    core, span = span, (0, span[1])
            if not span:
                role = 0 if company_like else role_word_grade(part)
                if role:
                    add(((index, part_start, part_end),), part, grade=role)
                    start, end = _absorb_role_parts(text, spans, part_index, part_start, part_end)
                    if (start, end) != (part_start, part_end):
                        add(((index, start, end),), text[start:end])
                continue
            start, end = span[0] + part_start, span[1] + part_start
            if not company_like:
                start, end = _absorb_role_parts(text, spans, part_index, start, end)
            add(((index, start, end),), text[start:end])
            if not company_like and start == 0:
                joined_end, closed = _joined_title_end(text, spans, end)
                if joined_end > end:
                    add(((index, 0, joined_end),), text[:joined_end], joined="at" if closed else "open")
            if core and core != span:
                add(((index, core[0] + part_start, core[1] + part_start),),
                    text[core[0] + part_start:core[1] + part_start])

        if len(spans) > 1 and not _looks_like_company(text):
            match = _find_title_match(text)
            if match:
                start = text.lower().find(match[1].lower())
                end = start + len(match[1])
                crosses = any(start < part_end < end for _, part_end in spans)
                if start != -1 and crosses:
                    add(((index, start, end),), text[start:end])

    # Adjacent one-word arguments, joined.
    run: List[int] = []
    for index in range(len(pieces) + 1):
        piece = pieces[index] if index < len(pieces) else None
        if piece is not None and not piece.touched and len(piece.text.split()) == 1:
            run.append(index)
            continue
        if len(run) >= 2:
            words = [pieces[i].text for i in run]
            match = _find_title_match(" ".join(words))
            if match:
                matched = match[1].split()
                for offset in range(len(words) - len(matched) + 1):
                    window = words[offset:offset + len(matched)]
                    if len(matched) >= 2 and [w.lower() for w in window] == [w.lower() for w in matched]:
                        cover = tuple((run[offset + k], 0, len(window[k])) for k in range(len(matched)))
                        add(cover, " ".join(window))
                        break
        run = []

    options = [_TitleOption(title, cover, grade, joined) for cover, (title, grade, joined) in found.items()]
    whole = [option for option in options if not option.joined]
    graded = [
        option if option.joined or not any(other.covers(option) for other in whole)
        else _TitleOption(option.title, option.cover, 1)
        for option in options
    ]
    graded.sort(key=lambda option: (-option.grade, -len(option.title.split()), option.cover))
    return graded[:MAX_TITLE_OPTIONS]


def _is_role_part(part: str) -> bool:
    """A comma part that is title vocabulary or one role word (``President``, ``Owner``)."""
    if _all_title_words(part) or role_word_grade(part) == 2:
        return True
    match = _find_title_match(part)
    return match is not None and match[1].lower() == part.strip().lower()


def _absorb_role_parts(
    text: str, spans: List[Tuple[int, int]], part_index: int, start: int, end: int
) -> Tuple[int, int]:
    """Extend a title over neighbouring comma parts that are roles themselves.

    ``Owner, President`` and ``Founder, CEO`` are one title, like
    ``VP, Engineering``. Only parts joined by a comma are taken.
    """
    start, end = _absorb_title_parts(text, spans, part_index, start, end)
    last = next((k for k, span in enumerate(spans) if span[1] == end), None)
    while last is not None and last + 1 < len(spans):
        part = text[spans[last + 1][0]:spans[last + 1][1]]
        if _separator_after(text, spans[last][1]) != "comma" or not _is_role_part(part):
            break
        last += 1
        end = spans[last][1]
    first = next((k for k, span in enumerate(spans) if span[0] == start), None)
    while first is not None and first > 0:
        part = text[spans[first - 1][0]:spans[first - 1][1]]
        if _separator_after(text, spans[first - 1][1]) != "comma" or not _is_role_part(part):
            break
        first -= 1
        start = spans[first][0]
    return start, end


def _joined_title_end(text: str, spans: List[Tuple[int, int]], end: int) -> Tuple[int, bool]:
    """Where a title ending at ``end`` stops once the comma parts after it join it.

    Returns ``(end, closed)``. Parts join up to `` at ``, another separator
    or the end of the text; a part with a business term, a digit or only
    credentials ends the title. ``closed`` is True when `` at `` follows:
    the company is then named after it and everything in front is the
    title. Otherwise one of the parts may be the company itself (``CEO,
    Acme, Berlin``), and the joined title is used only by a reading that
    finds its company somewhere else.
    """
    current = next((k for k, (_, part_end) in enumerate(spans) if part_end == end), None)
    if current is None:
        return end, False
    joined_end = end
    for k in range(current + 1, len(spans)):
        part = text[spans[k][0]:spans[k][1]]
        if _separator_after(text, spans[k - 1][1]) != "comma":
            break
        if _looks_like_company(part) or is_credentials(part) or any(char.isdigit() for char in part):
            break
        joined_end = spans[k][1]
    if len(text[:joined_end].split()) > MAX_TITLE_WORDS:
        return end, False
    return joined_end, _separator_after(text, joined_end) == "at"


def _title_after_name(part: str) -> Optional[Tuple[int, int]]:
    """An unambiguous title between a name and a company in unseparated text.

    ``Jane Doe Founder Acme Labs`` gives ``Founder``. Nothing is taken unless
    the text in front of the title reads as a full name.
    """
    match = _find_title_match(part)
    if not match:
        return None
    start = part.lower().find(match[1].lower())
    if start <= 0:
        return None
    end = start + len(match[1])
    words = [_normalize_word(word) for word in match[1].split()]
    if all(word in AMBIGUOUS_IN_COMPANY or word in EDGE_CONNECTORS for word in words):
        return None
    shape = _name_shape(part[:start].strip())
    if shape is None or len(shape.words) < 2 or not part[end:].strip():
        return None
    return start, end


def _layout(pieces: List[_Piece], option: Optional[_TitleOption]) -> List[Optional[Fragment]]:
    """The fragments left once ``option`` is taken; None marks where the title stood."""
    cover = {index: (start, end) for index, start, end in option.cover} if option else {}
    items: List[Optional[Fragment]] = []
    marked = False

    def add(text: str, source: int, boundary: str, whole: bool, pair: bool = True) -> None:
        parts = _split_parts(text, pair)
        whole = whole and len(parts) == 1
        for part, kind in parts:
            items.append(Fragment(part, source, kind or boundary, whole))

    for index, piece in enumerate(pieces):
        if index not in cover:
            add(piece.text, piece.source, piece.boundary, not piece.touched)
            continue
        start, end = cover[index]
        left = _clean_fragment(piece.text[:start])
        right = _clean_fragment(piece.text[end:])
        if left:
            add(left, piece.source, piece.boundary, False)
        if not marked:
            items.append(None)
            marked = True
        if right:
            add(right, piece.source, _separator_after(piece.text, end) or "title", False, pair=False)
    return items


def fragments(arguments: Any) -> List[Fragment]:
    """The fragments of the input once emails, URLs and the phone number are cut out.

    This is the split before any title is taken: argument boundaries, line
    breaks, commas, ``|``, dashes and `` at ``.
    """
    _, _, _, pieces = _extract_atoms(_normalize_arguments(arguments))
    return [item for item in _layout(pieces, None) if item is not None]


# --------------------------------------------------------------------------
# Hard filters
# --------------------------------------------------------------------------

def _is_label(text: str) -> bool:
    return _normalize_word(text) in FIELD_LABELS


def _is_noise(text: str) -> bool:
    """True for a fragment no reading may assign: a label, a sign-off, no letters."""
    return (
        not any(char.isalpha() for char in text)
        or _is_label(text)
        or _is_signoff(text)
        or bool(BARE_DOMAIN.match(text))
    )


def _is_particle(word: str) -> bool:
    return word.islower() and word in NAME_PARTICLES


def _fold_words(text: str) -> List[str]:
    return [word for word in (re.sub(r"[^\w]", "", part.casefold()) for part in text.split()) if word]


class _Shape(NamedTuple):
    """How one fragment reads as a person's name on its own."""

    given: Optional[str]
    family: Optional[str]
    words: Tuple[str, ...]   # the name words, honorifics and suffixes removed
    particle_led: bool


@functools.lru_cache(maxsize=4096)
def _name_shape(text: str) -> Optional[_Shape]:
    """Read ``text`` as a person's name, or None when it is not plausible as one.

    One given name, the rest is the family name. Text that starts with a
    surname particle (``de la Cruz Silva``) is a family name only.
    """
    if _looks_like_company(text) or any(char.isdigit() for char in text):
        return None
    if _all_title_words(text) or LEADING_SENIORITY.match(text):
        return None
    match = _find_title_match(text)
    if match:
        start = text.lower().find(match[1].lower())
        if start == -1 or not _is_surname_not_title(text, start, start + len(match[1])):
            return None

    words = text.split()
    if not words or _is_label(text) or _is_signoff(text):
        return None
    if len(words) >= 3 and {_normalize_word(word) for word in words} & INSTITUTION_TERMS:
        return None   # "University of California, Riverside"
    if _is_particle(words[0]):
        if len(words) < 2 or not _plausible_name(text, "", text):
            return None
        return _Shape(None, text, tuple(words), True)

    given, family = NameParser.parse(text)
    if not _plausible_name(text, given, family):
        return None
    name_words = tuple(f"{given} {family}".split())
    if not name_words:
        return None
    return _Shape(given or None, family or None, name_words, False)


def _name_word_total(*texts: str) -> int:
    return sum(1 for text in texts for word in text.split() if not _is_particle(word))


def _core_words(text: str) -> List[str]:
    words = _fold_words(text)
    core = [word for word in words if word not in ev.LEGAL_SUFFIXES]
    return core or words


def _contains_run(haystack: List[str], needle: List[str]) -> bool:
    size = len(needle)
    return bool(size) and any(haystack[i:i + size] == needle for i in range(len(haystack) - size + 1))


def _restates(text: str, value: Optional[str]) -> bool:
    """True when ``text`` restates a flagged ``value``.

    The same words once legal forms are dropped (``Acme`` restates ``Acme
    Corp``), the value inside the text as whole words (``Acme Corp HQ``), or
    one word that is the first word of the value (``Acme`` restates ``Acme
    Rockets``).
    """
    if not value:
        return False
    mine, theirs = _core_words(text), _core_words(value)
    if not mine or not theirs:
        return False
    return _contains_run(mine, theirs) or (len(mine) == 1 and mine[0] == theirs[0])


def _same_words(text: str, value: Optional[str]) -> bool:
    return bool(value) and _fold_words(text) == _fold_words(value)


def _particles_then(text: str, value: Optional[str]) -> bool:
    """True when ``text`` is surname particles followed by exactly ``value``."""
    words = text.split()
    size = len(_fold_words(value or ""))
    return (
        0 < size < len(words)
        and _same_words(" ".join(words[-size:]), value)
        and all(_is_particle(word) for word in words[:-size])
    )


# --------------------------------------------------------------------------
# Name candidates
# --------------------------------------------------------------------------

@dataclass
class _Frag:
    fragment: Fragment
    slot: int                 # position among fragments and the title marker
    shape: Optional[_Shape]   # None when the fragment cannot be a name
    company_ok: bool
    unit: str = ""            # "unit" for a family name joined at a surname particle
                              # (see ``_join_particles``), "short" when it stops early

    @property
    def particle_unit(self) -> bool:
        """A joined family name that starts with its particle (``de Vries``)."""
        return bool(self.unit) and _is_particle(_first_word(self.fragment.text))

    @property
    def text(self) -> str:
        return self.fragment.text

    @property
    def single(self) -> bool:
        return len(self.fragment.text.split()) == 1


@dataclass
class _Name:
    """One way the text names the person."""

    frags: Tuple[int, ...]
    given: Optional[str]
    family: Optional[str]
    words: Tuple[str, ...]          # every word of the text name, in name order
    complete: bool                  # the given/family split is known
    by_default: bool = False        # ... only by the two-word default
    grouping: int = 0               # tier 4
    reasons: Tuple[Evidence, ...] = ()
    between: Optional[Tuple[int, ...]] = None   # fragments that must be the company
    full: Optional[Alignment] = None
    word: Optional[Alignment] = None


def _first_word(text: str) -> str:
    words = text.split()
    return words[0] if words else ""


def _handle_is(handles: List[str], word: str) -> bool:
    """True when one of the handles, as one unbroken word, equals ``word``."""
    for handle in handles:
        letters, separators = ev.normalize_handle(handle)
        if word and letters and not separators and any(
            a.kind == "word" for a in ev.align_handle(handle, [word])
        ):
            return True
    return False


def _aligned(name: _Name, handles: List[str]) -> _Name:
    """Record how the email handles explain the name; every address is tried."""
    for handle in handles:
        if not name.words:
            break
        fits = ev.align_handle(handle, list(name.words))
        name.full = name.full or next((a for a in fits if a.kind == "full"), None)
        name.word = name.word or next((a for a in fits if a.kind == "word"), None)
    return name


def _single_name(index: int, frag: _Frag, handles: List[str]) -> _Name:
    shape = frag.shape
    assert shape is not None
    given, family = shape.given, shape.family
    words = shape.words
    complete = len(words) == 2 and not shape.particle_led
    by_default = complete
    reasons: Tuple[Evidence, ...] = ()
    if len(words) >= 2 and not shape.particle_led:
        for handle in handles:
            fit = ev.handle_split(handle, list(words), keep_order=True)
            if fit is not None and fit.split is not None:
                (g0, g1), (f0, f1) = fit.split
                given, family = " ".join(words[g0:g1]), " ".join(words[f0:f1])
                complete, by_default = True, False
                reasons = (Evidence("last_name", "handle_full", fit.detail),)
                break
    return _aligned(_Name((index,), given, family, words, complete, by_default, reasons=reasons), handles)


def _pair_ok(given: _Frag, family: _Frag) -> bool:
    """Hard filter for a name built from a given fragment and a family fragment."""
    if given.shape is None or family.shape is None or given.shape.particle_led:
        return False
    if given.unit:
        return False   # joined as a family name
    if _name_word_total(given.text, family.text) > MAX_PAIR_NAME_WORDS:
        return False
    if set(_fold_words(given.text)) & set(_fold_words(family.text)):
        return False
    return True


def _pair_name(
    given_index: int, family_index: int, frags: List[_Frag], handles: List[str],
    grouping: int = 0, reasons: Tuple[Evidence, ...] = (),
    between: Optional[Tuple[int, ...]] = None,
) -> _Name:
    given, family = frags[given_index].text, frags[family_index].text
    words = tuple(given.split() + family.split())
    name = _Name(
        tuple(sorted((given_index, family_index))), given, family, words,
        complete=True, by_default=False, grouping=grouping, reasons=reasons, between=between,
    )
    return _aligned(name, handles)


def _split_by_handle(name: _Name, handles: List[str]) -> None:
    """Move the given/family boundary of unquoted words to where a handle puts it.

    ``Maria`` ``del`` ``Carmen`` ``Ruiz`` with ``mruiz@`` is Maria del Carmen /
    Ruiz, as the same words in one argument are. Without a handle that shows
    one boundary the name stays one given word, then the family name.
    """
    for handle in handles:
        fit = ev.handle_split(handle, list(name.words), keep_order=True)
        if fit is not None and fit.split is not None:
            (g0, g1), (f0, f1) = fit.split
            name.given, name.family = " ".join(name.words[g0:g1]), " ".join(name.words[f0:f1])
            name.reasons = (Evidence("last_name", "handle_full", fit.detail),)
            return


def _grouped_name_before(frags: List[_Frag], index: int) -> bool:
    """True when a two-word name argument was typed before fragment ``index``.

    ``"Jane Doe" Acme Berlin``: the caller grouped a complete name, so the two
    one-word arguments after it are not the name. Like tier 4, this says
    nothing when the given-names list points the other way (the one-word
    argument is a listed given name and the grouped fragment's first word is
    not).
    """
    word = frags[index].text
    for frag in frags[:index]:
        shape = frag.shape
        if not frag.fragment.whole or shape is None or shape.particle_led:
            continue
        if len([w for w in shape.words if len(w.strip(".")) > 1]) != 2 or not (shape.given and shape.family):
            continue
        if ev.is_given_name(word) and not ev.is_given_name(shape.given):
            continue
        return True
    return False


def _name_candidates(
    frags: List[_Frag], handles: List[str], closed_first: bool, closed_last: bool,
    ungrouped: bool,
) -> List[_Name]:
    """Every way the fragments can name the person.

    * one fragment;
    * two adjacent one-word arguments, given then family as typed (tier 4
      counts against it when a two-word name argument was typed before them);
    * a one-word argument next to a multi-word one: given then family when
      the one-word argument comes first (tier 4), unless the email handle
      equals the first word of the other fragment, which then holds the given
      name. Tier 4 is silent when the given-names list places the given name
      at the start of the multi-word fragment and not in the one-word one,
      and for a family name joined at a surname particle that stops short of
      the words after it (``_join_particles``). A family name joined from
      unquoted words is split where a handle puts the boundary;
    * two fragments anywhere when the email handle is explained by the pair
      and by neither alone; the given name follows the one alignment that
      fits, else the typed order;
    * three or four adjacent one-word arguments when the email handle is
      explained by all of them (``ana.garcia.lopez``);
    * two one-word arguments with the company between them (built only with
      a company that matches the domain; see ``between``).

    With one name flag set, the text name is one fragment or two one-word
    arguments; with both set, a one-word fragment is not read as a name.
    """
    names: List[_Name] = []
    both_closed = closed_first and closed_last
    any_closed = closed_first or closed_last

    for index, frag in enumerate(frags):
        if frag.shape is None or frag.fragment.separator == "at":
            continue
        if both_closed and len(frag.shape.words) < 2:
            continue
        names.append(_single_name(index, frag, handles))

    paired = set()

    def usable(frag: _Frag) -> bool:
        return frag.shape is not None and frag.fragment.whole

    # Pairs a handle explains, anywhere in the input.
    for handle in handles:
        for i in range(len(frags)):
            for j in range(i + 1, len(frags)):
                a, b = frags[i], frags[j]
                if (i, j) in paired or not (usable(a) and usable(b)):
                    continue
                if any_closed and not (a.single and b.single):
                    continue
                fits = ev.align_handle(handle, [a.text, b.text])
                if not any(fit.kind == "full" for fit in fits):
                    continue
                if ev.align_handle(handle, a.text.split()) or ev.align_handle(handle, b.text.split()):
                    continue
                split = ev.handle_split(handle, [a.text, b.text])
                if split is not None and split.given == (1, 2):
                    order, reason = (j, i), Evidence("first_name", "handle_full", split.detail)
                elif split is not None:
                    order, reason = (i, j), Evidence("first_name", "handle_full", split.detail)
                else:
                    shown = handle.split("@", 1)[0]
                    order = (i, j)
                    reason = Evidence(
                        "first_name", "grouping",
                        f"{shown} fits both orders; {a.text} was typed first",
                    )
                if not _pair_ok(frags[order[0]], frags[order[1]]):
                    continue
                names.append(_pair_name(order[0], order[1], frags, handles, reasons=(reason,)))
                paired.add((i, j))

    # Three or four adjacent one-word arguments a handle explains as a whole.
    runs = set()
    for handle in handles if not any_closed else ():
        for size in (4, 3):
            for i in range(len(frags) - size + 1):
                run = frags[i:i + size]
                if (i, size) in runs or not all(usable(frag) and frag.single for frag in run):
                    continue
                if any(run[k + 1].slot - run[k].slot != 1 for k in range(size - 1)):
                    continue
                words = [frag.text for frag in run]
                fits = [fit for fit in ev.align_handle(handle, words) if fit.kind == "full"]
                if not fits or _is_particle(words[0]):
                    continue
                split = ev.handle_split(handle, words, keep_order=True)
                cut = split.given[1] if split is not None and split.given is not None else 1
                names.append(_aligned(_Name(
                    tuple(range(i, i + size)), " ".join(words[:cut]), " ".join(words[cut:]),
                    tuple(words), complete=True,
                ), handles))
                runs.add((i, size))

    # Adjacent fragments.
    for i in range(len(frags) - 1):
        j = i + 1
        a, b = frags[i], frags[j]
        if (i, j) in paired or not (usable(a) and usable(b)):
            continue
        if a.single and b.single:
            if _pair_ok(a, b):
                names.append(_pair_name(
                    i, j, frags, handles, grouping=-1 if _grouped_name_before(frags, i) else 0,
                ))
            continue
        if any_closed or not (a.single or b.single):
            continue
        if _handle_is(handles, _first_word(b.text)) and not _handle_is(handles, _first_word(a.text)):
            # The handle says the second fragment holds the given name.
            if _pair_ok(b, a):
                reason = Evidence(
                    "first_name", "handle_word",
                    f"the email handle is {_first_word(b.text)}",
                )
                names.append(_pair_name(j, i, frags, handles, reasons=(reason,)))
        elif _pair_ok(a, b):
            # The grouping says nothing when the given-names list contradicts
            # it: the name fragment starts with a listed given name and the
            # one-word fragment is not one ("Acme" then "Jane Doe").
            contradicted = ev.is_given_name(_first_word(b.text)) and not ev.is_given_name(a.text)
            # A one-word argument that follows another one is the end of an
            # unquoted name ("Jane" "Doe" "Acme Rockets"), not a given name.
            trails = i > 0 and usable(frags[i - 1]) and frags[i - 1].single and a.slot - frags[i - 1].slot == 1
            # A family name cut short of the unquoted words after it is one
            # guess among several: the grouping does not vouch for it.
            follows = (
                a.single and b.slot - a.slot == 1 and not contradicted and not trails
                and b.unit != "short"
            )
            if not follows:
                detail = "typed after the given name"
            elif b.unit:
                detail = "one-word argument, then a surname particle: given, then family"
            else:
                detail = "one-word argument, then a name argument: given, then family"
            name = _pair_name(
                i, j, frags, handles, grouping=1 if follows else 0,
                reasons=(Evidence("last_name", "grouping", detail),),
            )
            if b.unit:
                _split_by_handle(name, handles)
            names.append(name)

    # Two one-word arguments with the company between them.
    for i in range(len(frags)):
        for j in range(i + 2, len(frags)):
            a, b = frags[i], frags[j]
            if (i, j) in paired or not (usable(a) and usable(b) and a.single and b.single):
                continue
            between = tuple(range(i + 1, j))
            if len(between) > 1 and not ungrouped:
                continue
            if _pair_ok(a, b):
                names.append(_pair_name(i, j, frags, handles, between=between))

    return names


def _apply_name_flags(
    name: Optional[_Name], first_flag: Optional[str], last_flag: Optional[str]
) -> Tuple[Optional[str], Optional[str], List[Evidence]]:
    """Combine the text name with the name flags (spec #15, section 4).

    A flag sets its own field. With one flag, the text name fills the other
    field by the first check that applies: boundary match (the flag's value
    begins or ends the text name: split there), complete name (the text is
    split as usual and the flag overrides its part), completion (the text
    fills the other field whole).
    """
    reasons: List[Evidence] = []
    if first_flag:
        reasons.append(Evidence("first_name", "flag", "set by flag"))
    if last_flag:
        reasons.append(Evidence("last_name", "flag", "set by flag"))
    if first_flag and last_flag:
        return first_flag, last_flag, reasons
    if name is None:
        return first_flag, last_flag, reasons
    if not first_flag and not last_flag:
        return name.given, name.family, list(name.reasons)

    flag = first_flag or last_flag
    other = "last_name" if first_flag else "first_name"
    words = list(name.words)
    folded = [re.sub(r"[^\w]", "", word.casefold()) for word in words]
    flag_words = _fold_words(flag or "")
    size = len(flag_words)

    rest: Optional[List[str]] = None
    if 0 < size < len(words):
        if folded[:size] == flag_words:
            rest = words[size:]
        elif folded[-size:] == flag_words:
            rest = words[:-size]
    if rest is not None:
        value = " ".join(rest)
        reasons.append(Evidence(other, "shape", f"text name split at the flag value {flag!r}"))
    elif name.complete:
        value = name.family if first_flag else name.given
        if name.by_default:
            reasons.append(Evidence(other, "default", TWO_WORD_DEFAULT))
        else:
            reasons.extend(reason for reason in name.reasons if reason.field == other)
    else:
        value = " ".join(words)
        reasons.append(Evidence(other, "shape", "text completes the flagged name"))

    if first_flag:
        return first_flag, value or None, reasons
    return value or None, last_flag, reasons


# --------------------------------------------------------------------------
# Readings
# --------------------------------------------------------------------------

@dataclass
class _Context:
    """Everything about the input that every reading shares."""

    constraints: Constraints
    email: Optional[str]
    phone: Optional[str]
    websites: List[str]
    handle: str            # of the contact's address; "" for a shared mailbox
    handles: List[str]     # of every address in the input, the contact's first
    domains: List[str]
    first_flag: Optional[str]
    last_flag: Optional[str]
    ungrouped: bool
    dropped: List[str]


@dataclass
class _Layout:
    option: Optional[_TitleOption]
    frags: List[_Frag]
    extra: List[str]     # fragments past MAX_FRAGMENTS and unassignable text


@dataclass
class _Candidate:
    tiers: Tiers
    prefer: Tuple
    layout_index: int
    name: Optional[_Name]
    company: Optional[Tuple[int, ...]]
    company_text: Optional[str]
    inferred: Optional[str]
    first: Optional[str]
    last: Optional[str]
    name_reasons: List[Evidence]

    @property
    def used(self) -> frozenset:
        return frozenset((self.name.frags if self.name else ()) + (self.company or ()))

    @property
    def identity(self) -> Tuple:
        return (self.first, self.last, self.company_text or self.inferred)


def _company_options(
    frags: List[_Frag], name: Optional[_Name], context: _Context
) -> List[Optional[Tuple[int, ...]]]:
    """The fragments a reading may take as the company; None for no company."""
    if context.constraints.company:
        return [None]
    taken = set(name.frags) if name else set()
    if name is not None and name.between is not None:
        return [name.between]
    free = [index for index in range(len(frags)) if index not in taken]
    options: List[Optional[Tuple[int, ...]]] = [None]
    if context.ungrouped:
        # The caller grouped nothing, so adjacent leftover words are one company.
        runs: List[List[int]] = []
        for index in free:
            if frags[index].particle_unit:
                continue   # a surname particle between name words never starts a company
            last = runs[-1][-1] if runs else None
            if last is not None and index == last + 1 and frags[index].slot - frags[last].slot == 1:
                runs[-1].append(index)
            else:
                runs.append([index])
        options.extend(
            tuple(run) for run in runs
            if _usable_company_text(" ".join(frags[index].text for index in run))
        )
    else:
        options.extend((index,) for index in free if frags[index].company_ok)
    return options


def _lone_word(item: Optional[Fragment]) -> bool:
    return item is not None and item.whole and len(item.text.split()) == 1


def _join_particles(items: List[Optional[Fragment]]) -> List[List[Tuple[Optional[Fragment], str]]]:
    """Read unquoted words around a surname particle as given name, then family name.

    ``Jan`` ``de`` ``Vries``: a lowercase particle typed as an argument of its
    own, after a name word, belongs to a family name. In the run of adjacent
    one-word arguments that holds it, one word in front of the particle is
    the given name and the words after that one, through the particle and at
    least one word behind it, are joined into one family-name fragment, as if
    the caller had typed ``Jan "de Vries"``. The particle is then never a
    fragment of its own.

    Nothing in unquoted words shows where the name starts or ends, so each
    reading is offered as a layout of its own, the one with the most words
    in the name first:

    * every word in front of the particle may be the given name (``Juan``
      ``Ponce`` ``de`` ``Leon``: Juan / Ponce de Leon; ``Globex`` ``Daniel``
      ``van`` ``Horn``: Daniel / van Horn once the domain names Globex);
    * the family name may end at every word behind the particle (``Maria``
      ``del`` ``Carmen`` ``Ruiz``: ``del Carmen Ruiz``, or ``del Carmen``
      with ``Ruiz`` left for the company).

    A name holds at most ``MAX_PAIR_NAME_WORDS`` name words; a word past that
    is never part of the family name (``Daniel van Horn Bell`` ``Globex``).

    A family name that stops before a word it could hold is marked
    ``short``: tier 4 does not vouch for it, so it is chosen only on evidence
    from a higher tier (the email handle is explained by the shorter name;
    the words left over match the domain). It is marked ``unit`` like the
    longest one when the words left over hold a business term (``Jan de
    Vries Acme Labs``), which is evidence of a company in itself. With no
    such evidence every word stays in the name.

    Returns the layouts as ``(item, mark)`` lists, or an empty list when no
    particle stands between name words (a capitalised ``De`` or ``La`` is not
    a particle; a particle in front of the first word joins nothing).
    """
    start = 0
    while start < len(items):
        stop = start
        while stop < len(items) and _lone_word(items[stop]) and (
            _is_particle(items[stop].text) or _name_shape(items[stop].text) is not None
        ):
            stop += 1
        words = [item.text for item in items[start:stop]]
        first = next((index for index, word in enumerate(words) if _is_particle(word)), 0)
        variants = []
        for given in range(first):
            ends: List[int] = []
            for end in range(first + 1, len(words)):
                family = " ".join(words[given + 1:end + 1])
                if _name_word_total(words[given], family) > MAX_PAIR_NAME_WORDS:
                    break
                if not _is_particle(words[end]) and _name_shape(family) is not None:
                    ends.append(end)
            for end in reversed(ends):
                lead, after = start + given + 1, start + end + 1
                rest: List[str] = []
                for item in items[after:]:
                    if not _lone_word(item):
                        break
                    rest.append(item.text)
                short = end < ends[-1] and not _company_shaped(" ".join(rest))
                family = Fragment(
                    " ".join(words[given + 1:end + 1]), items[lead].source, items[lead].separator, True,
                )
                variants.append(
                    [(item, "") for item in items[:lead]]
                    + [(family, "short" if short else "unit")]
                    + [(item, "") for item in items[after:]]
                )
        if variants:
            return variants
        start = max(stop, start + 1)
    return []


def _build_layouts(
    pieces: List[_Piece], option: Optional[_TitleOption], constraints: Constraints,
    first_flag: Optional[str], last_flag: Optional[str],
) -> List[_Layout]:
    """The layouts for one title option: one, or one per family name that
    unquoted words around a surname particle can form (``_join_particles``)."""
    items = _layout(pieces, option)

    # Free text with a business term and no separators: "Jane Doe Acme Labs".
    texts = [item for item in items if item is not None]
    if len(texts) == 1 and option is None and len(pieces) == 1:
        only = texts[0]
        if _name_shape(only.text) is None:
            split = _split_name_company(only.text)
            if split:
                items = [
                    Fragment(split[0], only.source, only.separator, False),
                    Fragment(split[1], only.source, "title", False),
                ]

    variants = _join_particles(items) or [[(item, "") for item in items]]
    return [
        _build_layout(option, variant, constraints, first_flag, last_flag) for variant in variants
    ]


def _build_layout(
    option: Optional[_TitleOption], items: List[Tuple[Optional[Fragment], str]],
    constraints: Constraints, first_flag: Optional[str], last_flag: Optional[str],
) -> _Layout:
    frags: List[_Frag] = []
    extra: List[str] = []
    slot = 0
    for item, mark in items:
        if item is None:
            slot += 1
            continue
        text = item.text
        if _is_noise(text) or (item.separator == "comma" and is_credentials(text)):
            if not _is_label(text) and not _is_signoff(text):
                extra.append(text)
            continue
        if _restates(text, constraints.company) or _same_words(text, constraints.job_title):
            continue
        if _same_words(text, first_flag) or _same_words(text, last_flag):
            continue
        if _same_words(text, constraints.full_name):
            continue
        if first_flag and last_flag and _same_words(text, f"{first_flag} {last_flag}"):
            continue
        if mark and _particles_then(text, last_flag):
            continue   # "de" "Vries" with --last Vries: the flag restates the family name
        if len(frags) >= MAX_FRAGMENTS:
            extra.append(text)
            continue
        frag = _Frag(item, slot, _name_shape(text), _usable_company_text(text), mark)
        frag.company_ok = frag.company_ok and not frag.particle_unit
        frags.append(frag)
        slot += 1
    return _Layout(option, frags, extra)


def _domain_match(text: str, domains: List[str], name_words: Tuple[str, ...]) -> Optional[str]:
    for domain in domains:
        if ev.match_domain(domain, text, list(name_words) if name_words else None):
            return domain
    return None


def _company_shaped(text: str) -> bool:
    """Tier 5, company part: the text holds a business term or names an institution."""
    if _looks_like_company(text):
        return True
    words = {_normalize_word(word) for word in text.split()}
    return bool(words & INSTITUTION_TERMS) and not _find_title_match(text)


def _name_grade(name: Optional[_Name]) -> int:
    """Tier 5, name part: 3 a complete ordinary two-word name, 2 given and
    family, 1 one of them, 0 no name in the text."""
    if name is None:
        return 0
    if not (name.given and name.family):
        return 1
    words = [word for word in name.words if len(word.strip(".")) > 1]   # initials aside
    if len(words) == 2 and not _is_particle(words[0]):
        return 3
    return 2


def _strands_particle(frags: List[_Frag], name: _Name) -> bool:
    """True when the name takes the word in front of a particle and not the
    family name joined at that particle (``Acme`` ``Jan`` with ``de Vries``
    left over): a particle is never left dangling behind its name."""
    return any(
        frag.particle_unit and index not in name.frags and index - 1 in name.frags
        and frag.slot - frags[index - 1].slot == 1
        for index, frag in enumerate(frags) if index
    )


def _candidates(layouts: List[_Layout], context: _Context) -> List[_Candidate]:
    result: List[_Candidate] = []
    closed_first, closed_last = bool(context.first_flag), bool(context.last_flag)
    email_domain = context.email.split("@", 1)[1] if context.email and "@" in context.email else ""

    for layout_index, layout in enumerate(layouts):
        frags = layout.frags
        names: List[Optional[_Name]] = [None]
        names.extend(_name_candidates(frags, context.handles, closed_first, closed_last, context.ungrouped))
        title_grade = layout.option.grade if layout.option else 0
        open_title = bool(layout.option and layout.option.joined == "open")

        for name in names:
            if name is not None and _strands_particle(frags, name):
                continue
            first, last, name_reasons = _apply_name_flags(name, context.first_flag, context.last_flag)
            final_words = tuple(f"{first or ''} {last or ''}".split())
            grade = _name_grade(name)
            listed = int(bool(name and name.given and ev.is_given_name(_first_word(name.given))))
            inferred = None
            if not context.constraints.company and email_domain:
                inferred = ev.company_from_domain(email_domain, list(final_words))

            for company in _company_options(frags, name, context):
                if open_title and company is None and not context.constraints.company:
                    continue   # one of the joined parts may be the company
                company_text = " ".join(frags[index].text for index in company) if company else None
                matched = _domain_match(company_text, context.domains, final_words) if company_text else None
                if matched and grade < 2 and len(company) == 1:
                    # A fragment that reads as a full name and matches the
                    # domain is the person, and the domain their own, unless
                    # the reading already names someone in full.
                    shape = frags[company[0]].shape
                    if shape is not None and len(shape.words) >= 2:
                        matched = None
                if name is not None and name.between is not None and not matched:
                    continue
                used = len(name.frags if name else ()) + len(company or ())
                tiers = Tiers(
                    handle_full=int(bool(name and name.full)),
                    handle_word=int(bool(name and (name.full or name.word))),
                    domain=int(bool(matched)),
                    title_phrase=title_grade,
                    grouping=name.grouping if name else 0,
                    shape=grade * 2 + int(bool(company_text and _company_shaped(company_text))),
                    names_list=listed,
                    kept=used - len(frags),
                    stated=1,
                )
                first_company = frags[company[0]] if company else None
                prefer = (
                    len(name.frags) if name else 0,
                    bool(company_text) and not _all_title_words(company_text),
                    bool(first_company) and (
                        first_company.fragment.whole or first_company.fragment.separator == "at"
                    ),
                    -(frags[name.frags[0]].slot if name else len(frags) + 1),
                    -(first_company.slot if first_company else len(frags) + 1),
                    -layout_index,
                )
                result.append(_Candidate(
                    tiers, prefer, layout_index, name, company, company_text,
                    None if company_text else inferred, first, last, name_reasons,
                ))

    # Tier 8 compares readings that have the same name: an inferred company
    # loses to a stated one only there. Readings that differ in the name stay
    # level (``"Maria del Carmen" Ruiz`` with a work address is ambiguous).
    stated = {
        (candidate.tiers[:-1], candidate.first, candidate.last)
        for candidate in result if candidate.company_text
    }
    for candidate in result:
        key = (candidate.tiers[:-1], candidate.first, candidate.last)
        if candidate.inferred and key in stated:
            candidate.tiers = candidate.tiers._replace(stated=0)
    return result


def _is_alternative(best: _Candidate, other: _Candidate) -> bool:
    """True when ``other`` gives a fragment of ``best`` a different role.

    Both readings are level on every tier, use the same fragments, and one
    reading's name fragments contain the other's: the fragment they disagree
    about is part of the name in one and the company in the other.
    """
    if other.tiers != best.tiers or other.layout_index != best.layout_index:
        return False
    if other.identity == best.identity or other.used != best.used:
        return False
    mine = set(best.name.frags) if best.name else set()
    theirs = set(other.name.frags) if other.name else set()
    return mine < theirs or theirs < mine


def _unquoted(value: Optional[str]) -> Optional[str]:
    if not value or not set(value) & _QUOTE_CHARS:
        return value
    return " ".join(_drop_stray_quotes(value).split()) or None


def _reading(candidate: _Candidate, layout: _Layout, context: _Context) -> Reading:
    constraints = context.constraints
    frags = layout.frags
    evidence: List[Evidence] = []
    name = candidate.name

    title = constraints.job_title or (layout.option.title if layout.option else None)
    company = constraints.company or candidate.company_text or candidate.inferred
    websites: List[str] = []
    for url in list(context.websites) + list(constraints.websites):
        if url and url not in websites:
            websites.append(url)

    # A nickname keeps its quotes while the name is read; none reach a field
    # unless a flag put them there.
    first = candidate.first if context.first_flag else _unquoted(candidate.first)
    last = candidate.last if context.last_flag else _unquoted(candidate.last)
    if not constraints.job_title:
        title = _unquoted(title)
    if not constraints.company:
        company = _unquoted(company)

    fields: Dict[str, Any] = {
        "first_name": first,
        "last_name": last,
        "email": context.email,
        "phone": context.phone,
        "job_title": title,
        "company": company,
        "websites": websites,
        "note": constraints.note,
    }

    # Name
    evidence.extend(candidate.name_reasons)
    if name is not None and (candidate.first or candidate.last):
        shown = [key for key in ("first_name", "last_name") if fields[key]]
        if name.full is not None:
            evidence.extend(Evidence(key, "handle_full", name.full.detail) for key in shown)
        elif name.word is not None:
            word = name.words[name.word.word] if name.word.word is not None else ""
            in_first = bool(candidate.first) and word.casefold() in candidate.first.casefold().split()
            evidence.append(Evidence(
                "first_name" if in_first or not candidate.last else "last_name",
                "handle_word", name.word.detail,
            ))
        if candidate.tiers.shape >= 6 and not (context.first_flag or context.last_flag):
            evidence.append(Evidence("last_name", "shape", "two-word name"))
        if candidate.tiers.names_list:
            evidence.append(Evidence(
                "first_name", "names_list", f"{_first_word(name.given or '')} is a given name"))

    # Title
    if constraints.job_title:
        evidence.append(Evidence("job_title", "flag", "set by flag"))
    elif layout.option is not None:
        evidence.append(Evidence("job_title", "title_phrase", layout.option.title))

    # Company
    if constraints.company:
        evidence.append(Evidence("company", "flag", "set by flag"))
    elif candidate.company_text:
        final_words = tuple(f"{candidate.first or ''} {candidate.last or ''}".split())
        matched = _domain_match(candidate.company_text, context.domains, final_words)
        if matched:
            evidence.append(Evidence("company", "domain", f"{candidate.company_text} matches {matched}"))
        if _company_shaped(candidate.company_text):
            evidence.append(Evidence("company", "shape", "business term"))
        lead = frags[candidate.company[0]].fragment if candidate.company else None
        if lead is not None and lead.separator == "at":
            evidence.append(Evidence("company", "grouping", "introduced by 'at'"))
        elif lead is not None and lead.whole:
            evidence.append(Evidence("company", "grouping", "an argument of its own"))
    elif candidate.inferred:
        domain = context.email.split("@", 1)[1] if context.email else ""
        evidence.append(Evidence(
            "company", "domain_inferred", f"{ev.registrable_label(domain)} from {domain}"))

    for key in ("email", "phone"):
        if getattr(constraints, key):
            evidence.append(Evidence(key, "flag", "set by flag"))

    used = candidate.used
    ignored = [frag.text for index, frag in enumerate(frags) if index not in used]
    ignored.extend(layout.extra)
    ignored.extend(context.dropped)
    return Reading(fields, list(dict.fromkeys(evidence)), ignored)


def _without_address(
    segments: List[Tuple[str, str, bool]]
) -> Tuple[List[Tuple[str, str, bool]], List[str]]:
    """Take postal address lines out of the segments: ``(segments kept, address text)``.

    A line that ends in a state and ZIP code, a street line, and a building
    line directly above either (``Watkins Hall``) are never a name or a
    company. A line that holds an email address or a URL is left alone, and
    so is the first line.
    """
    kept: List[Optional[Tuple[str, str, bool]]] = []
    removed: Dict[int, str] = {}
    for index, (text, boundary, partial) in enumerate(segments):
        if EMAIL_PATTERN.search(text) or WEBSITE_PATTERN.search(text):
            kept.append((text, boundary, partial))
            continue
        rest = strip_address(text)
        if rest == text:
            kept.append((text, boundary, partial))
            continue
        removed[index] = text if not rest else text[len(rest):].strip(" ,")
        kept.append((rest, boundary, partial) if rest else None)
    for index in sorted(removed, reverse=True):
        above = index - 1
        while (
            above > 0 and kept[above] is not None and segments[above + 1][1] == "line"
            and kept[above + 1] is None and is_building_line(kept[above][0])
        ):
            removed[above] = kept[above][0]
            kept[above] = None
            above -= 1
    address = [removed[index] for index in sorted(removed)]
    return [segment for segment in kept if segment is not None], address


def _interpret(
    arguments: Any, constraints: Constraints
) -> Tuple[List[_Candidate], List[_Layout], _Context]:
    segments = _normalize_arguments(arguments)
    ungrouped = len(segments) > 1 and all(len(segment[0].split()) == 1 for segment in segments)
    if len(segments) > 1:
        segments = [segment for segment in segments if not _is_signoff(segment[0])]
    segments, address = _without_address(segments)

    emails, websites, phone, pieces = _extract_atoms(segments)
    email = constraints.email or (emails[0] if emails else None)
    dropped = [other for other in dict.fromkeys(emails) if other != email]
    first_flag, last_flag = constraints.names

    pieces = [
        piece for piece in pieces
        if not (_same_words(piece.text, constraints.company) or _same_words(piece.text, constraints.job_title))
    ]

    handle = email.split("@", 1)[0] if email and "@" in email else ""
    if handle and ev.is_shared_handle(handle):
        handle = ""
    # Every address in the text is evidence about the name and the company.
    handles: List[str] = [handle] if handle else []
    domains: List[str] = []
    for address_ in ([email] if email else []) + dropped:
        if "@" not in address_:
            continue
        local, domain = address_.split("@", 1)
        if local not in handles and not ev.is_shared_handle(local):
            handles.append(local)
        if domain.lower() not in domains:
            domains.append(domain.lower())
    for url in websites:
        host = url.split("//")[-1].split("/")[0].lower()
        if host and host not in domains:
            domains.append(host)

    context = _Context(
        constraints, email, constraints.phone or phone, websites, handle, handles, domains,
        first_flag, last_flag, ungrouped, address + dropped,
    )

    options: List[Optional[_TitleOption]] = [None]
    options.extend(_title_options(pieces))
    layouts = [
        layout for option in options
        for layout in _build_layouts(pieces, option, constraints, first_flag, last_flag)
    ]
    candidates = _candidates(layouts, context)
    candidates.sort(key=lambda candidate: (candidate.tiers, candidate.prefer), reverse=True)
    return candidates, layouts, context


def _email_only_candidates(best: Reading, context: _Context) -> Dict[str, str]:
    """Spec #15, section 6: a given name the handle suggests, never applied."""
    if best.fields["first_name"] or best.fields["last_name"] or not context.handle:
        return {}
    letters, separators = ev.normalize_handle(context.handle)
    if separators or not ev.is_given_name(letters):
        return {}
    return {"first_name": letters.title()}


def parse_contact(
    arguments: Any, constraints: Union[None, Constraints, Mapping[str, Any]] = None
) -> ParseOutcome:
    """Interpret contact text.

    Args:
        arguments: A string, or a sequence of strings: the arguments of
            ``jodie new``, or the lines of pasted or piped text. A multi-line
            string is split on line breaks.
        constraints: Field values stated outright (the field flags): a
            ``Constraints``, or a mapping with its field names. Constrained
            fields are set from the constraint and closed to the text.

    Returns:
        A ``ParseOutcome``. ``best.fields`` has the keys ``first_name``,
        ``last_name``, ``email``, ``phone``, ``job_title``, ``company``,
        ``websites`` (a list) and ``note``; a field nothing supports is None.
        ``alternatives`` holds the other readings when the input is ambiguous
        (``best`` is not repeated in it; ``choices`` lists them together).
        ``candidates`` holds proposals that are never applied to ``fields``.
    """
    constraints = Constraints.coerce(constraints)
    candidates, layouts, context = _interpret(arguments, constraints)
    top = candidates[0]
    best = _reading(top, layouts[top.layout_index], context)

    alternatives: List[Reading] = []
    seen = {top.identity}
    for other in candidates[1:]:
        if other.tiers != top.tiers:
            break
        if other.identity in seen or not _is_alternative(top, other):
            continue
        seen.add(other.identity)
        alternatives.append(_reading(other, layouts[other.layout_index], context))

    return ParseOutcome(best, alternatives, _email_only_candidates(best, context))


def deciding_tier(
    arguments: Any, constraints: Union[None, Constraints, Mapping[str, Any]] = None
) -> Optional[str]:
    """The tier at which the best reading first beats the runner-up.

    The runner-up is the best reading that contradicts the best one: it
    gives the name, the title or the company a different value. A reading
    that is the best one with a field left empty is the runner-up only when
    nothing contradicts. Returns a name from ``TIER_NAMES``; ``"ambiguous"``
    when the two are level and returned as alternatives; ``"order"`` when
    they are level and the typed order settled it; None when the input has
    only one reading.
    """
    constraints = Constraints.coerce(constraints)
    candidates, layouts, context = _interpret(arguments, constraints)

    def contact(candidate: _Candidate) -> Tuple:
        option = layouts[candidate.layout_index].option
        return candidate.identity + (option.title if option else None,)

    top = candidates[0]
    best = contact(top)
    others = [other for other in candidates[1:] if contact(other) != best]
    runner_up = next(
        (other for other in others
         if any(value not in (None, kept) for value, kept in zip(contact(other), best))),
        others[0] if others else None,
    )
    if runner_up is None:
        return None
    for name, mine, theirs in zip(TIER_NAMES, top.tiers, runner_up.tiers):
        if mine != theirs:
            return name
    return "ambiguous" if _is_alternative(top, runner_up) else "order"


def rank_readings(
    arguments: Any, constraints: Union[None, Constraints, Mapping[str, Any]] = None,
    limit: Optional[int] = None,
) -> List[ScoredReading]:
    """Every reading of the input with its tiers, best first.

    For tests, the evaluation report and debugging: ``parse_contact`` returns
    the first of these as ``best``.
    """
    constraints = Constraints.coerce(constraints)
    candidates, layouts, context = _interpret(arguments, constraints)
    if limit is not None:
        candidates = candidates[:limit]
    return [
        ScoredReading(candidate.tiers, _reading(candidate, layouts[candidate.layout_index], context))
        for candidate in candidates
    ]
