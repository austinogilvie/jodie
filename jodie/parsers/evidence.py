#!/usr/bin/env python3
# jodie/parsers/evidence.py
"""Evidence functions: what the email address and the names list say about a contact.

These are the building blocks the interpreter (spec #15) ranks readings with.
Every function is pure; the only I/O is reading the system given-names list,
once, in ``given_names``.

Handle alignment
    ``align_handle`` lists every way an email handle (the local part) is
    explained by a person's name words; ``handle_split`` says whether those
    fits agree on exactly one given/family split.

Domains
    ``registrable_label`` reduces a domain to the label a company would
    register (``mail.acme.co.uk`` is ``acme``). ``match_domain`` compares that
    label with a company fragment, ``is_personal_domain`` with the person's
    own name, and ``company_from_domain`` infers a company from it.

Given names
    ``given_names`` and ``is_given_name`` read ``/usr/share/dict/propernames``
    (exact, case-insensitive whole-word membership; never substring search).
"""

import functools
import re
import unicodedata
from dataclasses import dataclass
from typing import FrozenSet, List, Optional, Sequence, Set, Tuple, Union

from jodie.constants import WEBMAIL_DOMAINS

__all__ = [
    "Alignment",
    "PRIMARY_PATTERNS",
    "SHARED_HANDLES",
    "TWO_PART_SUFFIXES",
    "MIN_DOMAIN_PREFIX",
    "LEGAL_SUFFIXES",
    "PROPERNAMES_PATH",
    "align_handle",
    "handle_split",
    "is_shared_handle",
    "normalize_handle",
    "registrable_label",
    "is_webmail",
    "match_domain",
    "is_personal_domain",
    "company_from_domain",
    "given_names",
    "is_given_name",
]

IndexRange = Tuple[int, int]
NameWords = Union[str, Sequence[str]]

# --------------------------------------------------------------------------
# Handles
# --------------------------------------------------------------------------

# Mailboxes shared by a team or a role. They say nothing about a person.
SHARED_HANDLES: FrozenSet[str] = frozenset({
    "info", "sales", "hello", "hi", "team", "support", "admin", "contact",
    "office", "mail", "help", "press", "media", "jobs", "careers", "hr",
    "billing", "accounts", "accounting", "finance", "marketing", "enquiries",
    "inquiries", "general", "reception", "service", "services", "noreply",
    "donotreply", "webmaster", "postmaster", "hostmaster", "abuse", "legal",
    "privacy", "security", "partners", "partnerships", "orders", "booking",
    "bookings", "events", "feedback", "newsletter", "studio",
})

# Alignment patterns that follow the dominant handle conventions. When the
# fits of a handle disagree about the split, a fit with one of these patterns
# outranks the others (see ``handle_split``).
PRIMARY_PATTERNS: FrozenSet[str] = frozenset({
    "given.family", "givenfamily", "initial+family",
})

_HANDLE_SEPARATORS = re.compile(r"[._\-]+")
# Characters inside one name word that may also separate parts of a handle
# ("Garcia-Lopez" may appear as "garcia.lopez").
_WORD_SEPARATORS = set(" .-_'\u2019")


@dataclass(frozen=True)
class Alignment:
    """One way an email handle is explained by a person's name words.

    Attributes:
        kind: ``"full"`` when the handle is explained by the whole name, using
            two or more name words or initials of them; ``"word"`` when the
            handle equals exactly one name word.
        pattern: How the handle is built. ``full`` patterns:
            ``given.family`` (given words then family words, with a separator
            at the boundary), ``givenfamily`` (two words, no separator),
            ``family.given`` (family words then given words),
            ``initial+family``, ``family+initial``, ``given+initial`` and
            ``all_words`` (three or more words in the order supplied, with no
            single boundary marked by a separator). ``word`` has pattern
            ``word``.
        given: Half-open index range ``(start, stop)`` into ``name_words`` of
            the given name this fit implies, or None when it implies no split.
        family: Index range of the family name this fit implies, or None.
            ``given`` and ``family`` are both set or both None; together they
            cover every name word. ``given`` may come after ``family`` when the
            fit reads the supplied words as family-first.
        detail: Human-readable explanation, e.g. ``"jdoe = J + Doe"``.
        word: For a ``word`` fit, the index of the matched word; else None.
    """

    kind: str
    pattern: str
    given: Optional[IndexRange]
    family: Optional[IndexRange]
    detail: str
    word: Optional[int] = None

    @property
    def implies_split(self) -> bool:
        """True when this fit says which words are given and which family."""
        return self.given is not None

    @property
    def primary(self) -> bool:
        """True when the pattern is one of the dominant conventions."""
        return self.pattern in PRIMARY_PATTERNS

    @property
    def split(self) -> Optional[Tuple[IndexRange, IndexRange]]:
        """``(given, family)`` index ranges, or None."""
        if self.given is None or self.family is None:
            return None
        return self.given, self.family

    def __str__(self) -> str:
        return f"{self.kind}/{self.pattern}: {self.detail}"


def _fold(text: str) -> str:
    """Lowercase and strip accents (``José`` -> ``jose``)."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def normalize_handle(handle: str) -> Tuple[str, FrozenSet[int]]:
    """Normalise an email handle for alignment.

    Accepts a bare handle or a whole address (the local part is used). The
    handle is lowercased and accent-folded, a ``+tag`` is dropped, digits are
    dropped, and ``.``, ``_`` and ``-`` are treated as separators.

    Returns:
        ``(letters, separators)``: the handle with separators removed, and the
        offsets into it at which a separator stood. ``"jane.doe+news2"`` gives
        ``("janedoe", {4})``.
    """
    local = handle.split("@", 1)[0] if handle else ""
    local = _fold(local.split("+", 1)[0])
    local = re.sub(r"[0-9]", "", local)
    letters: List[str] = []
    separators: Set[int] = set()
    for token in _HANDLE_SEPARATORS.split(local):
        token = "".join(ch for ch in token if ch.isalnum())
        if not token:
            continue
        if letters:
            separators.add(len("".join(letters)))
        letters.append(token)
    return "".join(letters), frozenset(separators)


def is_shared_handle(handle: str) -> bool:
    """True for a team or role mailbox such as ``info@`` or ``sales2@``."""
    letters, _ = normalize_handle(handle)
    return letters in SHARED_HANDLES


@dataclass(frozen=True)
class _Word:
    text: str                 # the word as supplied, for details
    letters: str              # folded letters and digits only
    soft: FrozenSet[int]      # offsets inside ``letters`` where it had a separator


def _prepare_words(name_words: NameWords) -> List[_Word]:
    if isinstance(name_words, str):
        name_words = name_words.split()
    words = []
    for raw in name_words:
        raw = str(raw).strip()
        folded = _fold(raw)
        letters: List[str] = []
        soft: Set[int] = set()
        for ch in folded:
            if ch.isalnum():
                letters.append(ch)
            elif ch in _WORD_SEPARATORS and letters:
                soft.add(len(letters))
        text = "".join(letters)
        words.append(_Word(raw, text, frozenset(o for o in soft if 0 < o < len(text))))
    return words


# A piece of a candidate handle: its letters, the offsets inside it where a
# separator is allowed, and how it reads in a detail string.
_Piece = Tuple[str, FrozenSet[int], str]


def _whole(words: List[_Word], start: int, stop: int) -> List[_Piece]:
    """The words in ``[start, stop)`` as one part; the detail shows them together."""
    part = words[start:stop]
    label = " ".join(w.text for w in part)
    return [(w.letters, w.soft, label if i == 0 else "") for i, w in enumerate(part)]


def _initial_variants(words: List[_Word], start: int, stop: int) -> List[List[_Piece]]:
    """Initials of the words in ``[start, stop)``: of every word, and of the first only."""
    part = [w for w in words[start:stop] if w.letters]
    if not part:
        return []
    every = "".join(w.letters[0] for w in part)
    variants = [[(ch, frozenset(), every.upper() if i == 0 else "") for i, ch in enumerate(every)]]
    if len(part) > 1:
        variants.append([(every[0], frozenset(), every[0].upper())])
    # A hyphenated word may give one initial per part ("Jean-Luc" -> "jl").
    parts = "".join(
        w.letters[0] + "".join(w.letters[offset] for offset in sorted(w.soft)) for w in part
    )
    if parts != every:
        variants.append([(ch, frozenset(), parts.upper() if i == 0 else "") for i, ch in enumerate(parts)])
    return variants


def _matches(pieces: List[_Piece], letters: str, separators: FrozenSet[int]) -> Optional[List[int]]:
    """Check that ``pieces`` spell the handle; return the piece boundary offsets.

    Every separator in the handle must fall at a piece boundary or at a soft
    boundary inside a piece (a hyphen or space in the supplied word).
    """
    if "".join(p[0] for p in pieces) != letters:
        return None
    allowed: Set[int] = set()
    boundaries: List[int] = []
    offset = 0
    for text, soft, _ in pieces:
        allowed.update(offset + s for s in soft)
        offset += len(text)
        boundaries.append(offset)
    allowed.update(boundaries[:-1])
    if not separators <= allowed:
        return None
    return boundaries[:-1]


def _detail(handle: str, pieces: List[_Piece]) -> str:
    return f"{handle} = " + " + ".join(p[2] for p in pieces if p[2])


def align_handle(handle: str, name_words: NameWords) -> List[Alignment]:
    """Return every way ``handle`` is explained by ``name_words``.

    Args:
        handle: The email local part (a whole address is accepted). It is
            normalised by ``normalize_handle``: lowercase, accents folded,
            ``+tag`` and digits dropped, ``. _ -`` as separators.
        name_words: The candidate name, one entry per word in the order the
            caller supplies them, or a string split on whitespace. An entry may
            hold several words (``"de la Cruz Silva"``); it is then one unit
            whose inner spaces are allowed as handle separators.

    Matching is exact: the handle must equal a concatenation of whole name
    words and initials, and every separator in the handle must sit between
    two pieces. One-letter name words (a middle initial, ``Derek A. Fay``) may
    be left out of the handle: the name is also aligned without them, and the
    initial then belongs to the family side of any split (``Derek | A. Fay``).
    There is no substring or nickname search (``bill`` does not
    match ``William``, ``mark`` does not match ``Markham``), and a handle made
    only of initials (``jd``) is not a fit. Shared mailboxes
    (``is_shared_handle``) align with nothing.

    Every given/family split is tried in both orientations: given words first
    as supplied (``given`` before ``family``), and family words first (the
    supplied order reversed). The patterns tried for given part G and family
    part F are G.F / GF, F.G, initial(G)+F, F+initial(G) and G+initial(F).
    The words supplied in order, all of them whole, imply a split only when
    there are two words, or when exactly one word boundary carries a
    separator (``ana.garcialopez``); otherwise the fit is ``all_words`` with
    no split (``ana.garcia.lopez``, ``maria.del.carmen``).

    Returns:
        A list of ``Alignment``, empty when nothing fits. Duplicates are
        removed; order is deterministic (full fits first, then word fits).

    Examples (name ``["Jane", "Doe"]``):
        ``jane.doe``  -> given.family (Jane | Doe), family.given (Doe | Jane)
        ``jdoe``      -> initial+family (Jane | Doe)
        ``doej``      -> family+initial (Jane | Doe), given+initial (Doe | Jane)
        ``jane``      -> word
    """
    letters, separators = normalize_handle(handle)
    if not letters or letters in SHARED_HANDLES:
        return []
    shown = handle.split("@", 1)[0].lower() if handle else ""
    words = _prepare_words(name_words)
    if not words or any(not w.letters for w in words):
        return []

    found = _align(shown, letters, separators, words)

    # Middle initials are usually left out of a handle ("Derek A. Fay" is
    # derek.fay or dfay): align again with one-letter words dropped.
    kept = [index for index, w in enumerate(words) if len(w.letters) > 1]
    if 2 <= len(kept) < len(words):
        total = len(words)
        fits = _align(shown, letters, separators, [words[index] for index in kept])
        if any(fit.kind == "full" for fit in fits):
            # The initial goes with the family name, whatever a fit that
            # spells it out would say.
            found = [fit for fit in found if not fit.implies_split]

        def widen(span: Optional[IndexRange], boundary: int) -> Optional[IndexRange]:
            if span is None:
                return None
            return (0, boundary) if span[0] == 0 else (boundary, total)

        for fit in fits:
            if fit.kind == "word":
                remapped = Alignment(fit.kind, fit.pattern, None, None, fit.detail, kept[fit.word])
            else:
                first = fit.given if fit.given is not None and fit.given[0] == 0 else fit.family
                boundary = kept[first[1] - 1] + 1 if first is not None else 0
                remapped = Alignment(
                    fit.kind, fit.pattern, widen(fit.given, boundary), widen(fit.family, boundary),
                    fit.detail,
                )
            if remapped not in found:
                found.append(remapped)
        found.sort(key=lambda fit: fit.kind != "full")
    return found


def _align(shown: str, letters: str, separators: FrozenSet[int], words: List[_Word]) -> List[Alignment]:
    """Every fit of the normalised handle against ``words``, all of them used."""
    n = len(words)
    found: List[Alignment] = []

    def add(kind: str, pattern: str, given: Optional[IndexRange],
            family: Optional[IndexRange], pieces: List[_Piece], word: Optional[int] = None) -> None:
        alignment = Alignment(kind, pattern, given, family, _detail(shown, pieces), word)
        if alignment not in found:
            found.append(alignment)

    if n >= 2:
        # All words whole, in the order supplied.
        pieces = _whole(words, 0, n)
        bounds = _matches(pieces, letters, separators)
        if bounds is not None:
            # Word boundaries (1..n-1) that carry a separator in the handle.
            marked = [cut for cut, offset in enumerate(bounds, start=1) if offset in separators]
            if n == 2 or len(marked) == 1:
                cut = 1 if n == 2 else marked[0]
                pattern = "given.family" if marked else "givenfamily"
                shown_parts = _whole(words, 0, cut) + _whole(words, cut, n)
                add("full", pattern, (0, cut), (cut, n), shown_parts)
                add("full", "family.given", (cut, n), (0, cut), shown_parts)
            else:
                per_word = [p for i in range(n) for p in _whole(words, i, i + 1)]
                add("full", "all_words", None, None, per_word)

        # All words whole, rotated: the handle puts the trailing words first.
        for cut in range(1, n):
            pieces = _whole(words, cut, n) + _whole(words, 0, cut)
            if _matches(pieces, letters, separators) is None:
                continue
            # Typed order is given-first and the handle is family.given, or
            # typed order is family-first and the handle is given.family.
            add("full", "given.family", (cut, n), (0, cut), pieces)
            add("full", "family.given", (0, cut), (cut, n), pieces)

        # Initial patterns, for every boundary and both orientations.
        for cut in range(1, n):
            for given, family in (((0, cut), (cut, n)), ((cut, n), (0, cut))):
                g_whole = _whole(words, *given)
                f_whole = _whole(words, *family)
                for g_init in _initial_variants(words, *given):
                    for pattern, pieces in (
                        ("initial+family", g_init + f_whole),
                        ("family+initial", f_whole + g_init),
                    ):
                        if _matches(pieces, letters, separators) is not None:
                            add("full", pattern, given, family, pieces)
                for f_init in _initial_variants(words, *family):
                    pieces = g_whole + f_init
                    if _matches(pieces, letters, separators) is not None:
                        add("full", "given+initial", given, family, pieces)

    for index, word in enumerate(words):
        pieces = _whole(words, index, index + 1)
        if _matches(pieces, letters, separators) is not None:
            add("word", "word", None, None, pieces, word=index)

    return found


def handle_split(handle: str, name_words: NameWords, keep_order: bool = False) -> Optional[Alignment]:
    """Return the one given/family split the handle implies, or None.

    Only fits that imply a split count. When any of them uses a primary
    pattern (``given.family``, ``givenfamily``, ``initial+family``), only the
    primary fits count. The split is returned when the counted fits agree on
    exactly one ``(given, family)`` assignment; otherwise None.

    Args:
        handle: The email handle or address.
        name_words: As for ``align_handle``.
        keep_order: When True, only fits that keep the supplied order (given
            words before family words) are considered. Use it when the order
            is already fixed, e.g. for one name fragment the caller grouped.

    Returns:
        The strongest ``Alignment`` carrying that split, or None.

    Examples:
        ``jane.doe`` / ``[Jane, Doe]``          -> Jane | Doe
        ``karen.jacobsen`` / ``[Jacobsen, Karen]`` -> Karen | Jacobsen
        ``jacobsenk28`` / ``[Karen, Jacobsen]`` -> None (family+initial with
        Karen as given and given+initial with Jacobsen as given both fit)
        ``ana.garcia.lopez`` / ``[Ana, Garcia, Lopez]`` -> None
        ``doe.jane`` / ``[Jane, Doe]`` -> Doe | Jane, but with
        ``keep_order=True`` -> Jane | Doe (family.given)
    """
    fits = [a for a in align_handle(handle, name_words) if a.implies_split]
    if keep_order:
        fits = [a for a in fits if a.given[0] < a.family[0]]
    if any(a.primary for a in fits):
        fits = [a for a in fits if a.primary]
    splits = {a.split for a in fits}
    if len(splits) != 1:
        return None
    return fits[0]


# --------------------------------------------------------------------------
# Domains
# --------------------------------------------------------------------------

# Two-part public suffixes under which companies register their name. Not a
# full public-suffix list: an unlisted suffix falls back to the label before
# the last dot. The reserved documentation domains (RFC 2606) are listed too,
# so ``acme.example.com`` reads as ``acme`` and bare ``example.com`` has no
# registrable label.
TWO_PART_SUFFIXES: FrozenSet[str] = frozenset({
    "co.uk", "org.uk", "ac.uk", "gov.uk", "me.uk", "ltd.uk", "plc.uk", "net.uk",
    "com.au", "net.au", "org.au", "edu.au", "gov.au",
    "co.nz", "net.nz", "org.nz",
    "co.jp", "ne.jp", "or.jp", "ac.jp",
    "com.br", "net.br", "org.br",
    "co.in", "net.in", "org.in",
    "com.mx", "org.mx",
    "co.za", "org.za",
    "com.sg", "com.hk", "com.tw", "com.cn", "com.my", "com.ph", "com.ar",
    "com.tr", "co.kr", "co.il", "co.id", "co.th", "com.co", "com.pe",
    "example.com", "example.org", "example.net",
})

# Top-level domains whose second-level label is the registrable label even
# though they are not public ("janedoe.example").
_RESERVED_TLDS = frozenset({"example", "test", "invalid", "localhost"})

# Words that only mark a legal form or a generic company word. Removed before
# a company fragment is compared with a domain label.
LEGAL_SUFFIXES: FrozenSet[str] = frozenset({
    "inc", "incorporated", "llc", "llp", "lp", "pllc", "ltd", "limited",
    "corp", "corporation", "co", "company", "plc", "gmbh", "ag", "kg", "sa",
    "sas", "sarl", "srl", "spa", "bv", "nv", "pty", "pte", "oy", "ab", "as",
    "kk", "the",
})


# A company fragment this long (letters and digits, legal suffixes removed)
# also matches a domain label it is a prefix of.
MIN_DOMAIN_PREFIX = 4


def _domain_of(domain: str) -> str:
    domain = (domain or "").strip().lower().rstrip(".")
    if "@" in domain:
        domain = domain.rsplit("@", 1)[1]
    return domain


def registrable_label(domain: str) -> str:
    """Return the label a company registers for ``domain``.

    Rule: drop the public suffix and every subdomain, keeping the one label
    in front of the suffix. The suffix is the last two labels when they are in
    ``TWO_PART_SUFFIXES`` (``co.uk``, ``com.au``, ``example.com``...), else
    the last label. A whole address is accepted (the part after ``@``).

    Returns:
        The label, lowercased (``mail.acme.co.uk`` -> ``acme``,
        ``acme.example.com`` -> ``acme``, ``janedoe.example`` -> ``janedoe``),
        or ``""`` when the domain is itself a suffix (``example.com``,
        ``co.uk``) or empty.
    """
    labels = [label for label in _domain_of(domain).split(".") if label]
    if len(labels) < 2:
        return ""
    if ".".join(labels[-2:]) in TWO_PART_SUFFIXES:
        return labels[-3] if len(labels) >= 3 else ""
    return labels[-2]


def is_webmail(domain: str) -> bool:
    """True for a free webmail provider (``gmail.com``); uses ``WEBMAIL_DOMAINS``."""
    return _domain_of(domain) in WEBMAIL_DOMAINS


def _collapse(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _fold(text))


def _company_words(fragment: str) -> List[str]:
    return [w for w in (_collapse(part) for part in _fold(fragment).split()) if w]


def match_domain(domain: str, fragment: str, name_words: Optional[NameWords] = None) -> bool:
    """True when the company ``fragment`` names the email ``domain``.

    The domain's registrable label (punctuation removed) must equal one of:

    1. the fragment's words joined, with legal suffixes removed
       (``Acme Inc`` -> ``acme``, ``Northwind Labs`` -> ``northwindlabs``);
    2. the fragment's words joined as they are (``Acme Inc`` -> ``acmeinc``);
    3. the first word of a fragment of at most three words once legal
       suffixes are removed, when that word has three or more letters
       (``Acme Rockets`` -> ``acme``).

    4. a prefix of the label: the fragment's words joined, legal suffixes
       removed, when that is ``MIN_DOMAIN_PREFIX`` (four) letters or digits or
       more (``Delta-V`` and ``deltavcapital``, ``Acme`` and ``acmerockets``).

    Shorter text is compared whole: ``Ac`` does not match ``acme``, and
    ``Rockets`` alone does not match ``acmerockets`` (not at the start). A webmail domain or a domain with no
    registrable label never matches. When ``name_words`` is given and the
    domain is the person's own (``is_personal_domain``), nothing matches.
    """
    label = _collapse(registrable_label(domain))
    if not label or is_webmail(domain):
        return False
    if name_words is not None and is_personal_domain(domain, name_words):
        return False
    words = _company_words(fragment)
    core = [w for w in words if w not in LEGAL_SUFFIXES]
    if not core:
        return False
    joined = "".join(core)
    if label == joined or label == "".join(words):
        return True
    if len(core) <= 3 and len(core[0]) >= 3 and label == core[0]:
        return True
    return len(joined) >= MIN_DOMAIN_PREFIX and label.startswith(joined)


def is_personal_domain(domain: str, name_words: NameWords) -> bool:
    """True when the domain's registrable label is explained by the person's name.

    The label is aligned like a handle (``align_handle``), so
    ``janedoe.example``, ``jdoe.example`` and ``doe.example`` are all
    personal domains of Jane Doe. Webmail and label-less domains are not.
    """
    label = registrable_label(domain)
    if not label or is_webmail(domain):
        return False
    return bool(align_handle(label, name_words))


def company_from_domain(domain: str, name_words: NameWords = ()) -> Optional[str]:
    """Infer a company name from the email domain alone.

    Returns the registrable label title-cased (``mail.acme.co.uk`` ->
    ``Acme``), or None for webmail, a personal domain of ``name_words``, or a
    domain without a registrable label (bare ``example.com``). This is the
    weakest company evidence; any stated company replaces it.
    """
    label = registrable_label(domain)
    if not label or is_webmail(domain):
        return None
    if name_words and is_personal_domain(domain, name_words):
        return None
    return label.title()


# --------------------------------------------------------------------------
# Given names
# --------------------------------------------------------------------------

# The system list of given names. Module-level so tests can point it elsewhere.
PROPERNAMES_PATH = "/usr/share/dict/propernames"


@functools.lru_cache(maxsize=8)
def _load_names(path: str) -> FrozenSet[str]:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return frozenset(line.strip().lower() for line in handle if line.strip())
    except OSError:
        return frozenset()


def given_names() -> FrozenSet[str]:
    """Lowercased entries of the system given-names list, read once per path.

    The path is ``PROPERNAMES_PATH``, read at call time. Returns an empty
    frozenset when the file is missing or unreadable.
    """
    return _load_names(PROPERNAMES_PATH)


def is_given_name(word: str) -> bool:
    """True when ``word`` is an entry of the given-names list.

    Exact, case-insensitive whole-word membership: no substring search and no
    accent folding.
    """
    return bool(word) and word.strip().lower() in given_names()
