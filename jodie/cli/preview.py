#!/usr/bin/env python3
# jodie/cli/preview.py
"""Dry-run preview: the contact as a table, the evidence for each field, and
an honest closing line.

Each value and each piece of evidence starts a line of its row. Nothing is
truncated: an entry longer than its column wraps onto more lines of the row.
"""
import textwrap
from typing import Any, Dict, List, Union

from jodie.cli.outcome import FIELD_NOUNS, SELECT_FLAGS, Report, build_report, normalize, shell_word

FIELD_LABELS = {
    'first_name': 'First Name',
    'last_name': 'Last Name',
    'email': 'Email',
    'phone': 'Phone',
    'job_title': 'Title',
    'company': 'Company',
    'websites': 'Websites',
    'note': 'Note',
}

# Columns grow to fit their longest entry up to these widths, then wrap.
VALUE_WIDTH = 30
SOURCE_WIDTH = 30
TITLE = 'Contact Preview'


def _wrap(text: str, width: int) -> List[str]:
    return textwrap.wrap(text, width, break_on_hyphens=False) or ['']


def _cells(report: Report) -> List[List[List[str]]]:
    """One row per field: [label lines, value lines, source lines], unwrapped."""
    rows = []
    for key, value in report.fields.items():
        if not value:
            continue
        label = FIELD_LABELS.get(key, key.replace('_', ' ').title())
        values = [str(item) for item in value] if isinstance(value, list) else [str(value)]
        rows.append([[label], values, report.sources.get(key, [])])
    return rows


def _table(report: Report) -> List[str]:
    rows = _cells(report)
    label_w = max([len('Field')] + [len(line) for row in rows for line in row[0]])
    value_w = min(VALUE_WIDTH, max([len('Value')] + [len(line) for row in rows for line in row[1]]))
    source_w = min(SOURCE_WIDTH, max([len('Source')] + [len(line) for row in rows for line in row[2]]))
    inner = label_w + value_w + source_w + 8
    if inner < len(TITLE) + 2:
        source_w += len(TITLE) + 2 - inner
        inner = len(TITLE) + 2

    def rule(left: str, mid: str, right: str) -> str:
        return left + mid.join('─' * (w + 2) for w in (label_w, value_w, source_w)) + right

    def line(a: str, b: str, c: str) -> str:
        return f"│ {a:<{label_w}} │ {b:<{value_w}} │ {c:<{source_w}} │"

    out = ['┌' + '─' * inner + '┐', '│' + TITLE.center(inner) + '│', rule('├', '┬', '┤'),
           line('Field', 'Value', 'Source'), rule('├', '┼', '┤')]
    for label, values, sources in rows:
        value_lines = [part for value in values for part in _wrap(value, value_w)]
        source_lines = [part for source in sources for part in _wrap(source, source_w)]
        for index in range(max(len(value_lines), len(source_lines))):
            out.append(line(
                label[0] if index == 0 else '',
                value_lines[index] if index < len(value_lines) else '',
                source_lines[index] if index < len(source_lines) else '',
            ))
    out.append(rule('└', '┴', '┘'))
    return out


def _notes(report: Report) -> List[str]:
    """Ignored fragments, suggestions and alternatives, listed under the table."""
    lines: List[str] = []
    if report.ignored:
        lines.append('Ignored: ' + ', '.join(f'"{text}"' for text in report.ignored))
    for key, value in report.candidates.items():
        flag = SELECT_FLAGS.get(key, f"--{key.replace('_', '-')}")
        noun = FIELD_NOUNS.get(key, key.replace('_', ' '))
        lines.append(f'Suggestion, not applied: "{value}" may be the {noun}; '
                     f'pass {flag} {shell_word(value)} to use it.')
    if report.ambiguous:
        count = len(report.choices)
        lines.append(f"Ambiguous: {'two' if count == 2 else count} readings are equally supported "
                     "(the table shows the first):")
        lines.extend(report.choice_lines())
    return lines


def closing_line(report: Report) -> str:
    """Says the contact can be saved only when it can; otherwise says why not."""
    problem = report.problem()
    if problem is None:
        return 'Can be saved: run without --dry-run to save this contact.'
    return f'Cannot be saved as given: {problem}.'


def format_preview(report: Union[Report, Dict[str, Any]]) -> str:
    """Format a contact as a preview table with its sources and a closing line.

    Args:
        report: A ``Report`` from ``build_report``, or a plain dict of fields
            (previewed with no parse outcome, like ``--explicit`` mode).

    Returns:
        The preview, without a trailing newline.
    """
    if not isinstance(report, Report):
        report = build_report(normalize(report), None)
    lines: List[str] = []
    if any(report.fields.values()):
        lines.extend(_table(report))
    else:
        lines.append('No fields detected.')
    notes = _notes(report)
    lines.append('')
    if notes:
        lines.extend(notes)
        lines.append('')
    lines.append(closing_line(report))
    return '\n'.join(lines)

