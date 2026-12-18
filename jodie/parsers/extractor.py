#!/usr/bin/env python3
# jodie/parsers/extractor.py
"""Contact field extraction shared by CLI auto mode and parser pipeline."""

import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

from nameparser import HumanName

from jodie.constants import WEBMAIL_DOMAINS
from .parsers import EmailParser, NameParser, PhoneParser, TitleParser, WebsiteParser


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


def parse_contact_fields(arguments: Any) -> Dict[str, Any]:
    """Extract contact fields from one or more text segments.

    Each argument (and each line within an argument) is a segment. When the
    input has several segments, a field is taken from inside a single segment
    and the company comes from exactly one leftover segment. A single free-text
    segment has no boundaries to respect and is parsed as one string.
    """
    segments = _normalize_arguments(arguments)
    fields: Dict[str, Any] = {
        "first_name": None,
        "last_name": None,
        "email": None,
        "phone": None,
        "job_title": None,
        "company": None,
        "websites": [],
        "note": None,
    }

    pieces = _build_pieces(segments)
    if len(pieces) > 1:
        _parse_segmented(pieces, fields)
    else:
        _parse_free_text(segments, fields)

    if not fields["company"] and fields["email"]:
        fields["company"] = _company_from_email(fields["email"])

    return fields


def _parse_free_text(segments: List[str], fields: Dict[str, Any]) -> None:
    """Parse input with no usable argument boundaries as one joined string."""
    working = _join_segments(segments)
    consumed_texts: List[str] = []

    email_match = EMAIL_PATTERN.search(working)
    if email_match:
        email_text = next((part for part in email_match.groups() if part), email_match.group(0))
        fields["email"] = EmailParser.parse(email_match.group(0)) or email_text

        name_candidate = _name_before_email(working[:email_match.start()])
        if name_candidate:
            first_name, last_name, consumed_name = name_candidate
            fields["first_name"] = first_name
            fields["last_name"] = last_name
            working = _remove_first(working, consumed_name)
            consumed_texts.append(consumed_name)

        working = _remove_first(working, email_match.group(0))
        consumed_texts.append(email_match.group(0))

    while True:
        website_match = WEBSITE_PATTERN.search(working)
        if not website_match:
            break
        website = WebsiteParser.parse(website_match.group(0))
        if website:
            fields["websites"].append(website)
        working = _remove_first(working, website_match.group(0))
        consumed_texts.append(website_match.group(0))

    if not fields["phone"]:
        phone_match = _find_phone_match(working)
        if phone_match:
            phone = PhoneParser.parse(phone_match.group(0))
            if phone:
                fields["phone"] = phone
                working = _remove_first(working, phone_match.group(0))
                consumed_texts.append(phone_match.group(0))

    if not fields["job_title"]:
        title_match = _find_title_match(working)
        if title_match:
            title, consumed_title = title_match
            fields["job_title"] = title
            working = _remove_first(working, consumed_title)
            consumed_texts.append(consumed_title)

    residual_segments = _residual_segments(segments, consumed_texts)

    if not fields["first_name"]:
        name_candidate = _pick_name_segment(residual_segments)
        if name_candidate:
            first_name, last_name, consumed_name = name_candidate
            fields["first_name"] = first_name
            fields["last_name"] = last_name
            working = _remove_first(working, consumed_name)
            consumed_texts.append(consumed_name)

    if not fields["first_name"]:
        split_fields = _split_name_company(_clean_text(working))
        if split_fields:
            first_name, last_name, company_name = split_fields
            fields["first_name"] = first_name
            fields["last_name"] = last_name
            fields["company"] = company_name

    company = _company_from_residual(working, fields["websites"])
    if not fields["company"] and company:
        fields["company"] = company


@dataclass
class _Piece:
    """Text left in one segment, or in a fragment of it, during extraction.

    ``touched`` is True once any field has been cut out of the segment, so an
    untouched piece is exactly what the caller passed.
    """

    text: str
    segment: int
    touched: bool = False


def _build_pieces(segments: List[str]) -> List[_Piece]:
    """Turn normalized segments into pieces, one per segment.

    Unquoted shell input arrives one word per argument. When every segment is a
    single word the input has no boundaries at all and is treated as one
    string, exactly as before. Otherwise every segment is its own piece; the
    only place one-word segments are rejoined is the name fallback
    (``_name_from_word_run``).
    """
    if len(segments) > 1:
        segments = [segment for segment in segments if not _is_signoff(segment)]
    if len(segments) > 1 and all(len(segment.split()) == 1 for segment in segments):
        return [_Piece(_join_segments(segments), 0)]
    return [_Piece(segment, index) for index, segment in enumerate(segments)]


def _is_signoff(text: str) -> bool:
    return bool(SIGNOFF_PATTERN.match(text.strip()))


def _parse_segmented(pieces: List[_Piece], fields: Dict[str, Any]) -> None:
    """Parse multi-segment input; every field stays inside its own segment."""
    for index, piece in enumerate(pieces):
        email_match = EMAIL_PATTERN.search(piece.text)
        if not email_match:
            continue
        email_text = next((part for part in email_match.groups() if part), email_match.group(0))
        fields["email"] = EmailParser.parse(email_match.group(0)) or email_text

        prefix = piece.text[:email_match.start()]
        name_candidate = _name_before_email(prefix)
        if name_candidate:
            first_name, last_name, consumed_name = name_candidate
            fields["first_name"] = first_name
            fields["last_name"] = last_name
            cut = prefix.lower().rfind(consumed_name.lower())
            if cut != -1:
                prefix = prefix[:cut] + prefix[cut + len(consumed_name):]

        pieces[index:index + 1] = _fragments(piece, [prefix, piece.text[email_match.end():]])
        break

    index = 0
    while index < len(pieces):
        piece = pieces[index]
        website_match = WEBSITE_PATTERN.search(piece.text)
        if not website_match:
            index += 1
            continue
        website = WebsiteParser.parse(website_match.group(0))
        if website:
            fields["websites"].append(website)
        pieces[index:index + 1] = _split_piece(piece, website_match.start(), website_match.end())

    for index, piece in enumerate(pieces):
        phone_match = _find_phone_match(piece.text)
        if not phone_match:
            continue
        fields["phone"] = PhoneParser.parse(phone_match.group(0))
        pieces[index:index + 1] = _split_piece(piece, phone_match.start(), phone_match.end())
        break

    title_hit = _find_title_in_pieces(pieces)
    if title_hit:
        index, start, end, title = title_hit
        fields["job_title"] = title
        pieces[index:index + 1] = _split_piece(pieces[index], start, end)

    if not fields["first_name"]:
        name_candidate = _pick_name_segment(
            [piece.text for piece in pieces if _normalize_word(piece.text) not in FIELD_LABELS]
        )
        word_run = None
        if not name_candidate or not name_candidate[1]:
            word_run = _name_from_word_run(pieces)
        if word_run:
            first_name, last_name, run = word_run
            fields["first_name"] = first_name
            fields["last_name"] = last_name
            pieces[run[0]:run[-1] + 1] = []
        elif name_candidate:
            first_name, last_name, consumed_name = name_candidate
            fields["first_name"] = first_name
            fields["last_name"] = last_name
            for index, piece in enumerate(pieces):
                if piece.text == consumed_name:
                    del pieces[index]
                    break

    fields["company"] = _pick_company_piece(pieces, fields["email"], fields["websites"])


def _name_from_word_run(pieces: List[_Piece]) -> Optional[Tuple[str, str, List[int]]]:
    """Rejoin consecutive one-word arguments into the person's name.

    Used only when no single argument holds a full name: ``jodie new Jane Doe
    jane@example.com ...`` typed without quotes passes "Jane" and "Doe" as two
    arguments. Returns ``(first, last, piece indices)`` for the first run of
    two or more untouched one-word arguments that reads as a name.
    """
    runs: List[List[int]] = []
    run: List[int] = []
    for index, piece in enumerate(pieces):
        single = (
            not piece.touched
            and len(piece.text.split()) == 1
            and _normalize_word(piece.text) not in FIELD_LABELS
        )
        if single and run and pieces[run[-1]].segment == piece.segment - 1:
            run.append(index)
            continue
        if len(run) >= 2:
            runs.append(run)
        run = [index] if single else []
    if len(run) >= 2:
        runs.append(run)

    for run in runs:
        text = " ".join(pieces[index].text for index in run)
        if _looks_like_company(text):
            continue
        first_name, last_name = NameParser.parse(text)
        if last_name and _plausible_name(text, first_name, last_name):
            return first_name, last_name, run
    return None


def _split_piece(piece: _Piece, start: int, end: int) -> List[_Piece]:
    """Cut ``piece.text[start:end]`` out, keeping both sides as fragments."""
    return _fragments(piece, [piece.text[:start], piece.text[end:]])


def _fragments(piece: _Piece, texts: List[str]) -> List[_Piece]:
    fragments = []
    for text in texts:
        cleaned = _clean_fragment(text)
        if cleaned:
            fragments.append(_Piece(cleaned, piece.segment, touched=True))
    return fragments


def _clean_fragment(text: str) -> str:
    """Trim separators and dangling connector words left by a removal."""
    words = _clean_text(text).strip(FRAGMENT_EDGE_CHARS).split()
    while words and words[0].lower() in EDGE_CONNECTORS:
        words.pop(0)
    while words and words[-1].lower() in EDGE_CONNECTORS:
        words.pop()
    return " ".join(words).strip(FRAGMENT_EDGE_CHARS)


def _find_title_in_pieces(pieces: List[_Piece]) -> Optional[Tuple[int, int, int, str]]:
    """Find the best title across pieces.

    Returns ``(piece index, start, end, title)`` with offsets into the piece
    text. Each piece is split into parts at separators (comma, ``|``, ``at``,
    dashes); a title is looked for inside one part and may then absorb
    neighbouring parts that are made only of title words (``VP, Engineering``).

    A part with a business term is a company first: it gives up a title only
    as a last resort, and only an unambiguous one at its edge
    (``CEO Acme Inc``). Among the rest, preference goes to a title made only of
    title vocabulary (``Analyst`` over ``President Foods``), then one covering
    its whole part, then a longer title, then an earlier argument.
    """
    best = None
    best_key = None
    order = 0
    for index, piece in enumerate(pieces):
        spans = _part_spans(piece.text)
        for part_index, (part_start, part_end) in enumerate(spans):
            order += 1
            part = piece.text[part_start:part_end]
            company_like = _looks_like_company(part)
            if company_like:
                span = _title_span_in_company(part)
            else:
                span = _title_span_in_part(part)
                if span and _is_surname_not_title(part, *span):
                    span = None
            if not span:
                continue
            start, end = span[0] + part_start, span[1] + part_start
            if not company_like:
                start, end = _absorb_title_parts(piece.text, spans, part_index, start, end)
            raw = piece.text[start:end]
            title = TitleParser.parse(raw) or raw
            covers_part = start <= part_start and end >= part_end
            key = (
                not company_like,
                _all_title_words(raw),
                covers_part,
                len(raw.split()),
                -order,
            )
            if best_key is None or key > best_key:
                best = (index, start, end, title)
                best_key = key
    return best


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


def _title_span_in_part(part: str) -> Optional[Tuple[int, int]]:
    """Locate the title inside one part and grow it over adjacent title words.

    The part is one the caller passed as (part of) its own argument, so a
    title that starts the part with a seniority word (``VP``, ``Head``,
    ``Director``, ``Chief``...) takes the rest of the part as well, so unknown
    functions such as ``VP Customer Experience`` stay whole. The rest is not
    taken when it holds a business term, a digit, or more than four words.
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

    if inner and start == tokens[0][0] and LEADING_SENIORITY.match(part[start:end]):
        rest = part[end:].split()
        if (
            0 < len(rest) <= 4
            and len(tokens) <= 6
            and not _looks_like_company(" ".join(rest))
            and not any(char.isdigit() for char in "".join(rest))
        ):
            end = len(part.rstrip())

    return start, end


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


def _pick_company_piece(
    pieces: List[_Piece], email: Optional[str], websites: List[str]
) -> Optional[str]:
    """Choose the company from exactly one leftover piece.

    Preference, in order: a piece that is not pure title vocabulary, one no
    other extraction touched (the argument exactly as passed), one matching the
    email or website domain, one with a business term; ties go to the earliest
    argument. Every other leftover is dropped rather than appended.
    """
    domains = _domain_labels(email, websites)
    best = None
    best_key = None
    for piece in pieces:
        text = _clean_fragment(piece.text)
        if not _usable_company_text(text):
            continue
        key = (
            not _all_title_words(text),
            not piece.touched,
            _matches_domain(text, domains),
            _looks_like_company(text),
        )
        if best_key is None or key > best_key:
            best = text
            best_key = key
    return best


def _usable_company_text(text: str) -> bool:
    if not text or not any(char.isalpha() for char in text):
        return False
    if _normalize_word(text) in FIELD_LABELS or _is_signoff(text):
        return False
    if all(word.lower() in BUSINESS_TERMS for word in text.split()):
        return False  # a bare "Labs" or "Inc" is not a company name
    return not BARE_DOMAIN.match(text)


def _domain_labels(email: Optional[str], websites: List[str]) -> List[str]:
    domains = []
    if email and "@" in email:
        domain = email.split("@", 1)[1].lower()
        if domain not in WEBMAIL_DOMAINS:
            domains.append(domain)
    for url in websites:
        domains.append(url.split("//")[-1].split("/")[0].lower())

    labels = []
    for domain in domains:
        if domain.startswith("www."):
            domain = domain[4:]
        label = domain.split(".")[0]
        if len(label) >= 3:
            labels.append(label)
    return labels


def _matches_domain(text: str, labels: List[str]) -> bool:
    squashed = re.sub(r'[^a-z0-9]', '', text.lower())
    if not squashed:
        return False
    return any(label in squashed or squashed in label for label in labels)


def _normalize_arguments(arguments: Any) -> List[str]:
    if arguments is None:
        return []
    if isinstance(arguments, str):
        arguments = [arguments]

    segments: List[str] = []
    for arg in arguments:
        # A single argument may itself contain several fields separated by
        # newlines (e.g. a pasted block or a multi-line shell string). Treat
        # each line as its own segment so per-field structure is preserved.
        for line in str(arg).splitlines():
            cleaned = _strip_wrapping_quotes(line.strip())
            if cleaned:
                segments.append(cleaned)
    return segments


def _strip_wrapping_quotes(text: str) -> str:
    """Remove matching surrounding quote characters left by the shell/paste."""
    text = text.strip()
    while len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1].strip()
    return text


def _join_segments(segments: Iterable[str]) -> str:
    return _clean_text(" ".join(segments))


def _clean_text(text: str) -> str:
    return re.sub(r'\s+', ' ', text or '').strip()


def _remove_first(text: str, needle: str) -> str:
    if not needle:
        return _clean_text(text)

    index = text.lower().find(needle.lower())
    if index == -1:
        return _clean_text(text)

    return _clean_text(f"{text[:index]} {text[index + len(needle):]}")


def _name_before_email(prefix: str) -> Optional[Tuple[str, str, str]]:
    candidate = prefix.strip().strip("<")
    if not candidate:
        return None

    parts = re.split(r'[\n\r|•·;,:\u2013\u2014]+', candidate)
    candidate = parts[-1].strip()
    if not candidate:
        return None

    first_name, last_name = NameParser.parse(candidate)
    if _plausible_name(candidate, first_name, last_name):
        return first_name, last_name, candidate
    return None


def _find_phone_match(text: str) -> Optional[re.Match]:
    for pattern in PHONE_PATTERNS:
        match = pattern.search(text)
        if match and PhoneParser.parse(match.group(0)):
            return match
    return None


def _find_title_match(text: str) -> Optional[Tuple[str, str]]:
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

    for title in _title_candidates():
        pattern = r'(?<!\w)' + re.escape(title).replace(r'\ ', r'\s+') + r'(?!\w)'
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            raw = _expand_compound_title(text, match)
            return TitleParser.parse(raw) or raw, raw

    return None


def _expand_compound_title(text: str, match: re.Match) -> str:
    """Grow a title match across connectors like ``&``/``and``/``/``.

    Handles roles such as "CEO & Co-founder" so the whole expression is
    treated as the title rather than leaving the other half as company text.
    """
    token_alt = "|".join(
        re.escape(title).replace(r"\ ", r"\s+") for title in _title_candidates()
    )
    connector = r"\s*(?:&|\+|/|,|\band\b)\s*"
    compound = re.compile(
        rf"(?<!\w)(?:{token_alt})(?:{connector}(?:{token_alt}))+(?!\w)",
        re.IGNORECASE,
    )
    for span in compound.finditer(text):
        if span.start() <= match.start() and span.end() >= match.end():
            return span.group(0)
    return match.group(0)


def _title_candidates() -> List[str]:
    candidates = set(TitleParser.COMMON_TITLES)
    for prefix in TitleParser.PREFIXES:
        for title in TitleParser.COMMON_TITLES:
            if not title.startswith(prefix + " "):
                candidates.add(f"{prefix} {title}")
    return sorted(candidates, key=lambda value: (len(value.split()), len(value)), reverse=True)


def _residual_segments(segments: List[str], consumed_texts: List[str]) -> List[str]:
    residuals = []
    for segment in segments:
        residual = segment
        for consumed in sorted(consumed_texts, key=len, reverse=True):
            residual = _remove_first(residual, consumed)
        residual = _clean_text(residual)
        if residual:
            residuals.append(residual)
    return residuals


def _pick_name_segment(segments: List[str]) -> Optional[Tuple[str, str, str]]:
    best_candidate = None
    best_score = 0

    for segment in segments:
        if EmailParser.parse(segment) or WebsiteParser.parse(segment) or PhoneParser.parse(segment):
            continue
        if _looks_like_company(segment):
            continue

        first_name, last_name = NameParser.parse(segment)
        if not _plausible_name(segment, first_name, last_name):
            continue

        score = 1
        if first_name:
            score += 1
        if last_name:
            score += 2
        # Particles, honorifics and suffixes are strong evidence of a person's
        # name, so a long name that has them scores like a short one.
        if len(segment.split()) <= 3 or _name_word_count(segment) < len(segment.split()):
            score += 1

        if score > best_score:
            best_candidate = (first_name, last_name, segment)
            best_score = score

    return best_candidate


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


def _company_from_residual(text: str, websites: List[str]) -> Optional[str]:
    residual = _clean_text(text).strip(" ,;|-")
    if not residual:
        return None

    if websites:
        for url in websites:
            domain = url.split("//")[-1].split("/")[0].lower()
            if residual.lower() in domain or domain in residual.lower():
                return residual

    return residual


def _split_name_company(text: str) -> Optional[Tuple[str, str, str]]:
    words = text.split()
    if len(words) < 3:
        return None

    business_index = None
    for index, word in enumerate(words):
        if word.lower().strip(".,") in BUSINESS_TERMS:
            business_index = index
            break

    if business_index is not None and business_index >= 3:
        company_start = max(2, business_index - 2)
        name_text = " ".join(words[:company_start])
        company_text = " ".join(words[company_start:])
    else:
        return None

    first_name, last_name = NameParser.parse(name_text)
    if _plausible_name(name_text, first_name, last_name) and len(company_text.split()) >= 2:
        return first_name, last_name, company_text
    return None


def _company_from_email(email: str) -> Optional[str]:
    if not email or "@" not in email:
        return None

    domain = email.split("@", 1)[1].lower()
    if domain in WEBMAIL_DOMAINS:
        return None

    return domain.split(".")[0].title()
