#!/usr/bin/env python3
# jodie/cli/outcome.py
"""What ``jodie new`` makes of a parse outcome before it saves anything.

``build_report`` turns the resolved fields and the interpreter's
``ParseOutcome`` into a ``Report``: whether the contact can be saved, and if
not, exactly why (missing required fields, or two equally supported readings),
the flags that would settle it, and the source of every field. The preview,
the ``--json`` output, the error messages and the interactive question all
read from one ``Report``, so they never disagree.
"""
import re
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from jodie.parsers.interpreter import Constraints, Evidence, ParseOutcome, Reading

FIELD_KEYS = (
    'first_name', 'last_name', 'email', 'phone',
    'job_title', 'company', 'websites', 'note',
)

# Fields a selecting flag can fix, in the order they are tried.
SELECTABLE = ('first_name', 'last_name', 'company', 'job_title')

# The flag that sets each selectable field, as printed in messages.
SELECT_FLAGS = {
    'first_name': '--given-name',
    'last_name': '--family-name',
    'company': '--company',
    'job_title': '--title',
}

# "<value> could be a family name or a company".
FIELD_NOUNS = {
    'first_name': 'given name',
    'last_name': 'family name',
    'company': 'company',
    'job_title': 'title',
}

# Labels for one-line descriptions of a reading, in display order.
DESCRIBE_LABELS = (
    ('first_name', 'given name'),
    ('last_name', 'family name'),
    ('job_title', 'title'),
    ('company', 'company'),
    ('email', 'email'),
    ('phone', 'phone'),
    ('websites', 'websites'),
)

# Contact.missing_required_fields() names, as stable keys for --json.
MISSING_KEYS = {
    'first name': 'first_name',
    'last name': 'last_name',
    'an email or phone': 'email_or_phone',
}

_NUMBER_WORDS = {2: 'two', 3: 'three', 4: 'four'}
_BARE_WORD = re.compile(r"[\w.@+:/,=-]+")

Flags = List[Tuple[str, str]]   # (field key, value) pairs; see format_flags
Reparse = Callable[[Constraints], ParseOutcome]


# --------------------------------------------------------------------------
# Small formatting helpers
# --------------------------------------------------------------------------

def shell_word(value: str) -> str:
    """Quote a flag value so it can be pasted into a shell as one word."""
    if _BARE_WORD.fullmatch(value):
        return value
    if not set(value) & set('"$`\\!'):
        return f'"{value}"'
    return "'" + value.replace("'", "'\"'\"'") + "'"


def format_flags(flags: Flags) -> str:
    """``[('last_name', 'Ruiz')]`` -> ``--family-name Ruiz``."""
    return ' '.join(f"{SELECT_FLAGS[key]} {shell_word(value)}" for key, value in flags)


def join_or(items: Sequence[str]) -> str:
    """'a', 'a or b', 'a, b or c'."""
    items = list(items)
    if len(items) <= 2:
        return ' or '.join(items)
    return f"{', '.join(items[:-1])} or {items[-1]}"


def format_missing(missing: List[str]) -> str:
    """Join missing field names: 'a', 'a and b', 'a, b, and c'."""
    if len(missing) <= 1:
        return ''.join(missing)
    if len(missing) == 2:
        return f"{missing[0]} and {missing[1]}"
    return f"{', '.join(missing[:-1])}, and {missing[-1]}"


def unique_evidence(evidence: Sequence[Evidence]) -> List[Evidence]:
    """Evidence in order, each (field, kind, detail) once."""
    seen = set()
    result = []
    for item in evidence:
        key = (item.field, item.kind, item.detail)
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def evidence_text(item: Evidence) -> str:
    """How one piece of evidence reads in the preview's Source column."""
    if item.kind == 'flag':
        return 'set by flag'
    if item.kind == 'domain_inferred':
        domain = item.detail.split(' from ', 1)[-1]
        return f"inferred from {domain}"
    if item.kind == 'title_phrase':
        return 'recognised title phrase'
    if item.kind == 'default':
        return f"default: {item.detail}"
    if item.kind in ('handle_full', 'handle_word'):
        return f"handle {item.detail}"
    return item.detail


def normalize(fields: Dict[str, Any]) -> Dict[str, Any]:
    """Turn blank strings and empty lists into None so every mode looks alike."""
    normalized: Dict[str, Any] = {}
    for key in FIELD_KEYS:
        value = fields.get(key)
        if isinstance(value, str):
            value = value.strip() or None
        elif isinstance(value, list):
            value = value or None
        normalized[key] = value
    return normalized


def describe(fields: Dict[str, Any], evidence: Sequence[Evidence] = ()) -> str:
    """One line naming every field of a contact: 'given name Jane, family name Doe, ...'."""
    inferred = any(item.field == 'company' and item.kind == 'domain_inferred' for item in evidence)
    parts = []
    for key, label in DESCRIBE_LABELS:
        value = fields.get(key)
        if not value:
            continue
        if isinstance(value, list):
            value = ', '.join(value)
        if key == 'company' and inferred:
            value = f"{value} (inferred)"
        parts.append(f"{label} {value}")
    return ', '.join(parts) or 'no fields'


# --------------------------------------------------------------------------
# The report
# --------------------------------------------------------------------------

@dataclass
class Choice:
    """One of two or more equally supported readings, and the flags that select it."""

    fields: Dict[str, Any]    # normalized, ready for Contact(**fields)
    reading: Reading
    flags: Flags

    @property
    def summary(self) -> str:
        return describe(self.fields, self.reading.evidence)


@dataclass
class Report:
    """Everything the CLI says about one resolved contact."""

    fields: Dict[str, Any]                  # the best reading, normalized
    outcome: Optional[ParseOutcome]         # None in --explicit mode
    missing: List[str]                      # Contact.missing_required_fields() of fields
    choices: List[Choice] = field(default_factory=list)   # empty unless ambiguous
    sources: Dict[str, List[str]] = field(default_factory=dict)
    always_missing: List[str] = field(default_factory=list)  # missing in every choice

    @property
    def ambiguous(self) -> bool:
        return bool(self.choices)

    @property
    def can_save(self) -> bool:
        return not self.ambiguous and not self.missing

    @property
    def candidates(self) -> Dict[str, str]:
        return dict(self.outcome.candidates) if self.outcome else {}

    @property
    def ignored(self) -> List[str]:
        return list(self.outcome.best.ignored) if self.outcome else []

    # ---- messages ---------------------------------------------------------

    def ambiguity_message(self) -> str:
        """``"Ruiz" could be a family name or a company; pass --family-name Ruiz or --company Ruiz``."""
        flags = [choice.flags for choice in self.choices]
        options = join_or(format_flags(f) for f in flags)
        values = {f[0][1] for f in flags if len(f) == 1}
        fields_ = [f[0][0] for f in flags if len(f) == 1]
        if (
            all(len(f) == 1 for f in flags) and len(values) == 1
            and len(set(fields_)) == len(fields_)
        ):
            nouns = join_or(f"a {FIELD_NOUNS[key]}" for key in fields_)
            return f'"{values.pop()}" could be {nouns}; pass {options}'
        count = _NUMBER_WORDS.get(len(self.choices), str(len(self.choices)))
        names_only = all(key in ('first_name', 'last_name') for f in flags for key, _ in f)
        what = f"the name can be read {count} ways" if names_only else \
            f"the text can be read as {count} different contacts"
        return f"{what}; pass {options}"

    def missing_message(self, missing: Optional[List[str]] = None) -> str:
        """``missing first name and last name``, plus any name candidate and its flags."""
        missing = self.missing if missing is None else missing
        message = f"missing {format_missing(missing)}"
        candidates = self.candidates
        needed = [key for key, name in (('first_name', 'first name'), ('last_name', 'last name'))
                  if name in missing]
        offered = [key for key in needed if candidates.get(key)]
        if not offered:
            return message
        hints = ' and '.join(f'"{candidates[key]}" may be the {FIELD_NOUNS[key]}' for key in offered)
        flags = ' '.join(
            f"{SELECT_FLAGS[key]} {shell_word(candidates[key])}" if candidates.get(key)
            else f"{SELECT_FLAGS[key]} <{FIELD_NOUNS[key]}>"
            for key in needed
        )
        return f"{message}; {hints}: pass {flags}"

    def problem(self) -> Optional[str]:
        """Why this contact cannot be saved as given, or None when it can."""
        if self.ambiguous:
            message = self.ambiguity_message()
            if self.always_missing:
                message += f"; every reading is also {self.missing_message(self.always_missing)}"
            return message
        if self.missing:
            return self.missing_message()
        return None

    def choice_lines(self, indent: str = '  ') -> List[str]:
        """``1. given name ..., family name ...  (--family-name Ruiz)`` for each choice."""
        return [
            f"{indent}{number}. {choice.summary}  ({format_flags(choice.flags)})"
            for number, choice in enumerate(self.choices, 1)
        ]

    # ---- --json ---------------------------------------------------------------

    def to_json(self) -> Dict[str, Any]:
        """The ``--dry-run --json`` object. Key names are stable."""
        outcome = self.outcome
        return {
            'fields': _json_fields(self.fields),
            'evidence': _json_evidence(outcome.best.evidence) if outcome else [],
            'ignored': self.ignored,
            'alternatives': [
                {
                    'fields': _json_fields(normalize(reading.fields)),
                    'evidence': _json_evidence(reading.evidence),
                    'ignored': list(reading.ignored),
                }
                for reading in (outcome.alternatives if outcome else [])
            ],
            'candidates': self.candidates,
            'ambiguous': self.ambiguous,
            'can_save': self.can_save,
            'missing': [MISSING_KEYS.get(name, name) for name in self.missing],
        }


def _json_fields(fields: Dict[str, Any]) -> Dict[str, Any]:
    result = {key: fields.get(key) for key in FIELD_KEYS}
    result['websites'] = list(result['websites'] or [])
    return result


def _json_evidence(evidence: Sequence[Evidence]) -> List[Dict[str, str]]:
    return [
        {'field': item.field, 'kind': item.kind, 'detail': item.detail}
        for item in unique_evidence(evidence)
    ]


# --------------------------------------------------------------------------
# Building the report
# --------------------------------------------------------------------------

def missing_fields(fields: Dict[str, Any]) -> List[str]:
    """``Contact.missing_required_fields()`` for these fields."""
    from jodie.contact import Contact
    return Contact(**fields).missing_required_fields()


def _selects(flags: Flags, target: Dict[str, Any], base: Constraints, reparse: Reparse) -> bool:
    """True when adding ``flags`` to the caller's flags gives exactly ``target``, unambiguously."""
    outcome = reparse(replace(base, **dict(flags)))
    return not outcome.is_ambiguous and normalize(outcome.best.fields) == target


def selecting_flags(
    fields: Dict[str, Any], others: List[Dict[str, Any]], base: Constraints, reparse: Reparse
) -> Flags:
    """The fewest flags that select this reading over the others.

    Tried in order, each checked by parsing the input again with the flags
    added: one flag for a value another reading puts in a different field
    (``Ruiz``: family name here, company there); one flag for any field that
    differs; every field that differs. When none of those reproduces the
    reading on its own, every name, company and title value it has.
    """
    differing = [
        (key, fields[key]) for key in SELECTABLE
        if fields.get(key) and any(other.get(key) != fields[key] for other in others)
    ]
    moved = [
        (key, value) for key, value in differing
        if any(value == other.get(elsewhere) for other in others
               for elsewhere in SELECTABLE if elsewhere != key)
    ]
    attempts: List[Flags] = [[pair] for pair in moved]
    attempts += [[pair] for pair in differing if pair not in moved]
    if len(differing) > 1:
        attempts.append(differing)
    for flags in attempts:
        if _selects(flags, fields, base, reparse):
            return flags
    return [(key, fields[key]) for key in SELECTABLE if fields.get(key)]


def _sources(fields: Dict[str, Any], outcome: Optional[ParseOutcome],
             constraints: Optional[Constraints]) -> Dict[str, List[str]]:
    """The Source column: the evidence for each field, or where it came from."""
    sources: Dict[str, List[str]] = {}
    evidence = unique_evidence(outcome.best.evidence) if outcome else []
    for key in FIELD_KEYS:
        if not fields.get(key):
            continue
        if outcome is None:
            sources[key] = ['explicit argument']
            continue
        shown = [evidence_text(item) for item in evidence if item.field == key]
        if not shown and key == 'websites':
            flagged = set(constraints.websites) if constraints else set()
            from_flags = [url for url in fields[key] if url in flagged]
            if from_flags and len(from_flags) < len(fields[key]):
                shown = ['found in the text', 'set by flag']
            else:
                shown = ['set by flag' if from_flags else 'found in the text']
        elif not shown and key in ('email', 'phone'):
            shown = ['found in the text']
        elif not shown:
            shown = ['read from the text']
        sources[key] = list(dict.fromkeys(shown))
    return sources


def build_report(
    fields: Dict[str, Any],
    outcome: Optional[ParseOutcome],
    constraints: Optional[Constraints] = None,
    reparse: Optional[Reparse] = None,
) -> Report:
    """Assess one resolved contact.

    Args:
        fields: The resolved fields (the best reading, normalized).
        outcome: The parse outcome, or None in ``--explicit`` mode.
        constraints: The caller's field flags as parser constraints.
        reparse: Parses the same text with other constraints; used to check
            that the flags printed for each reading really select it. Without
            it the flags are not checked.
    """
    report = Report(
        fields=fields,
        outcome=outcome,
        missing=missing_fields(fields),
        sources=_sources(fields, outcome, constraints),
    )
    if outcome is None or not outcome.is_ambiguous:
        return report

    base = constraints or Constraints()
    readings = outcome.choices
    normalized = [normalize(reading.fields) for reading in readings]
    for index, reading in enumerate(readings):
        others = normalized[:index] + normalized[index + 1:]
        if reparse is None:
            flags = [(key, normalized[index][key]) for key in SELECTABLE if normalized[index].get(key)]
        else:
            flags = selecting_flags(normalized[index], others, base, reparse)
        report.choices.append(Choice(normalized[index], reading, flags))

    missing_each = [missing_fields(choice.fields) for choice in report.choices]
    report.always_missing = [name for name in missing_each[0] if all(name in m for m in missing_each)]
    return report
