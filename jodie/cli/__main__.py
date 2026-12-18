#!/usr/bin/env python3
# jodie/cli/__main__.py
"""Command line entry point for ``jodie new``.

Every input mode resolves contact fields through one path:

1. Read the text, if any: positional TEXT, the clipboard (``--paste``) or
   stdin (``--stdin``).
2. Interpret that text with ``parse_contact``; the field flags that are set
   are passed to it as constraints, so each one sets its own field and the
   text is read around it.
3. Assess the outcome (``jodie.cli.outcome.build_report``): required fields,
   and whether two readings of the text are equally supported.
4. Preview (``--dry-run``, ``--dry-run --json``), or save. An ambiguous
   contact is never saved as a guess: at a terminal jodie asks which reading
   to save; anywhere else it saves nothing and exits 2.

``--explicit`` keeps its strict positional behaviour and skips steps 1 and 2.

Before any of this, command-line tokens that are options in the wrong place
(``--`` or ``--dry-run`` in the text, ``--last --dry-run``) are rejected, and
so are flag combinations that cannot be honoured (``--explicit`` with a field
flag, ``--json`` without ``--dry-run``, two spellings of a name flag with
different values).

Exit status: 0 saved (or previewed), 1 an error, 2 ambiguous and nothing saved.
"""
import json
import sys
from typing import Any, Dict, Iterable, List, Optional, Tuple

from docopt import docopt

import jodie
from jodie.parsers.interpreter import Constraints, ParseOutcome
from jodie.cli.__doc__ import __version__, __description__, __url__, __doc__
from jodie.cli.outcome import Report, build_report, format_flags, format_missing, normalize

COMMANDS = ('new',)

FIELD_KEYS = (
    'first_name', 'last_name', 'email', 'phone',
    'job_title', 'company', 'websites', 'note',
)

# Flags (with their aliases) that set a single scalar field.
FIRST_NAME_FLAGS = ('--first', '--given-name', '--first-name', '--firstname')
LAST_NAME_FLAGS = ('--last', '--family-name', '--last-name', '--lastname')
FULL_NAME_FLAGS = ('--full-name', '--name')
WEBSITE_FLAGS = ('--websites', '--website')
SCALAR_FLAGS = {
    'email': ('--email',),
    'phone': ('--phone',),
    'job_title': ('--title',),
    'company': ('--company',),
}

# Every flag that takes a value, in usage-text order.
VALUE_FLAGS = (
    '--email', *FIRST_NAME_FLAGS, *LAST_NAME_FLAGS, *FULL_NAME_FLAGS,
    '--phone', '--title', '--company', *WEBSITE_FLAGS, '--linkedin',
)

# Positional arguments that hold contact text from the command line.
POSITIONAL_KEYS = ('EMAIL', 'NAME', 'COMPANY', 'TITLE', 'TEXT')

NOTHING_SAVED = "nothing was saved"

EXIT_ERROR = 1
EXIT_AMBIGUOUS = 2


class CliError(Exception):
    """A user-facing error, reported as one line on stderr with exit status 1."""


def looks_like_option(token: str) -> bool:
    """True for ``--``, ``--word``, ``--word=value`` and ``-x`` style tokens.

    A dash followed by a digit (``-555``) or a lone ``-`` is not option-like,
    and dashes inside a word (``Jean-Luc``, ``555-123-4567``) never are.
    """
    return len(token) >= 2 and token[0] == '-' and (token[1] == '-' or token[1].isalpha())


def check_option_tokens(args: Dict[str, Any]) -> None:
    """Reject command-line tokens that are options landing in the wrong place.

    docopt treats ``--`` as the end of options, so every later token, including
    ``--dry-run``, becomes contact text. A value flag given no value takes the
    next option as its value (``--last --dry-run``). Either way the user's
    intent is lost, so refuse rather than save. Text read from the clipboard
    or stdin is not checked: signatures legitimately contain ``--`` lines.

    Raises:
        CliError: naming the first offending token.
    """
    for flag in VALUE_FLAGS:
        value = args.get(flag)
        if isinstance(value, str) and looks_like_option(value.strip()):
            raise CliError(f"{flag} needs a value but got the option '{value.strip()}'; {NOTHING_SAVED}")

    for key in POSITIONAL_KEYS:
        value = args.get(key)
        tokens = value if isinstance(value, list) else [value]
        for token in tokens:
            if not isinstance(token, str):
                continue
            token = token.strip()
            if token == '--':
                raise CliError(f"'--' is not allowed in contact text; {NOTHING_SAVED}")
            if looks_like_option(token):
                raise CliError(f"'{token}' looks like an option, not contact text; {NOTHING_SAVED}")


def check_flag_combinations(args: Dict[str, Any]) -> None:
    """Reject flag combinations that cannot all be honoured.

    * ``--json`` describes a preview, so it needs ``--dry-run``.
    * ``--explicit`` reads only its positional fields; a field flag next to
      it would be silently dropped.
    * Two spellings of one name flag (``--first`` and ``--given-name``) with
      different values leave no way to tell which was meant.

    Raises:
        CliError: naming the flags.
    """
    if args.get('--json') and not args.get('--dry-run'):
        raise CliError("--json works only with --dry-run")

    if args.get('--explicit'):
        for flag in VALUE_FLAGS:
            if args.get(flag) is not None:
                raise CliError(
                    f"--explicit cannot be combined with {flag}; use one or the other")

    for group in (FIRST_NAME_FLAGS, LAST_NAME_FLAGS, FULL_NAME_FLAGS):
        given = [(flag, args[flag].strip()) for flag in group
                 if isinstance(args.get(flag), str) and args[flag].strip()]
        for flag, value in given[1:]:
            if value != given[0][1]:
                raise CliError(
                    f"{given[0][0]} '{given[0][1]}' and {flag} '{value}' set the same field; "
                    f"pass one of them")


def parse_auto(arguments):
    return jodie.parsers.parse_contact_fields(arguments)


def _flag(args: Dict[str, Any], *names: str) -> Optional[str]:
    """Return the first non-blank value among the given flag aliases."""
    for name in names:
        value = args.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _split_websites(value: Optional[str]) -> List[str]:
    if not value:
        return []
    return [url.strip() for url in value.split(',') if url.strip()]


def _dedupe(items: Iterable[str]) -> List[str]:
    seen = set()
    result = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def read_text(args: Dict[str, Any]) -> Optional[List[str]]:
    """Return the contact text segments for this invocation, or None.

    docopt's usage patterns already make TEXT, ``--paste`` and ``--stdin``
    mutually exclusive, so at most one source is present.
    """
    if args.get('--paste') or args.get('--stdin'):
        from jodie.input import read_clipboard, read_stdin, SignaturePreprocessor
        reader = read_clipboard if args.get('--paste') else read_stdin
        try:
            raw = reader()
        except RuntimeError as e:
            raise CliError(str(e).lower()) from e
        return SignaturePreprocessor.preprocess(raw)
    return args.get('TEXT') or None


def _resolve_explicit(args: Dict[str, Any]) -> Dict[str, Any]:
    """Strict positional mode: EMAIL NAME [COMPANY] [TITLE]. Flags are not read."""
    fields: Dict[str, Any] = dict.fromkeys(FIELD_KEYS)
    try:
        fields['first_name'], fields['last_name'] = jodie.parsers.NameParser.parse(args['NAME'])
        fields['email'] = jodie.parsers.EmailParser.parse(args['EMAIL'])
    except Exception as e:
        raise CliError(f"error processing positional arguments: {e}") from e
    fields['company'] = args.get('COMPANY')
    fields['job_title'] = args.get('TITLE')
    return fields


def flag_constraints(args: Dict[str, Any]) -> Constraints:
    """Collect the field flags that are set as parser constraints.

    Websites keep their order: ``--websites``/``--website``, then
    ``--linkedin`` (``get_label_for_website`` labels any linkedin.com URL).
    """
    websites: List[str] = []
    for name in WEBSITE_FLAGS:
        websites.extend(_split_websites(_flag(args, name)))
    linkedin = _flag(args, '--linkedin')
    if linkedin:
        websites.append(linkedin)

    return Constraints(
        first_name=_flag(args, *FIRST_NAME_FLAGS),
        last_name=_flag(args, *LAST_NAME_FLAGS),
        full_name=_flag(args, *FULL_NAME_FLAGS),
        websites=tuple(_dedupe(websites)),
        **{key: _flag(args, *names) for key, names in SCALAR_FLAGS.items()},
    )


def resolve_outcome(
    args: Dict[str, Any], text: Optional[Iterable[str]] = None
) -> Tuple[Dict[str, Any], Optional[ParseOutcome]]:
    """Resolve one invocation of ``jodie new`` to its fields and parse outcome.

    Args:
        args: The docopt argument dict.
        text: Contact text segments (from TEXT, the clipboard or stdin), or None.

    Returns:
        ``(fields, outcome)``. ``fields`` is a dict keyed by FIELD_KEYS, used
        both for the dry-run preview and for building the Contact: the best
        reading, normalized. ``outcome`` is the ``ParseOutcome`` behind it
        (evidence, ignored fragments, alternatives, candidates), or None in
        ``--explicit`` mode, which does not use the parser.
    """
    if args.get('--explicit'):
        return normalize(_resolve_explicit(args)), None

    outcome = jodie.parsers.parse_contact(list(text or []), flag_constraints(args))
    return normalize(outcome.best.fields), outcome


def resolve_fields(args: Dict[str, Any], text: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """Resolve the contact fields for one invocation: ``resolve_outcome(...)[0]``."""
    return resolve_outcome(args, text)[0]


def _one_line(error: BaseException) -> str:
    message = ' '.join(str(error).split())
    return message or type(error).__name__


def _fail(message: str, status: int = EXIT_ERROR) -> int:
    sys.stderr.write(f"jodie: {message}\n")
    return status


def assess(args: Dict[str, Any], fields: Dict[str, Any], outcome: Optional[ParseOutcome],
           text: Optional[Iterable[str]]) -> Report:
    """Build the ``Report`` for one invocation (see ``jodie.cli.outcome``)."""
    if outcome is None:
        return build_report(fields, None)
    constraints = flag_constraints(args)
    segments = list(text or [])
    return build_report(
        fields, outcome, constraints,
        reparse=lambda changed: jodie.parsers.parse_contact(list(segments), changed),
    )


def save_contact(fields: Dict[str, Any], report: Optional[Report] = None) -> int:
    """Validate the resolved fields, then save. Returns the exit status."""
    c = jodie.contact.Contact(**fields)

    missing = c.missing_required_fields()
    if missing:
        if report is not None and report.fields == fields:
            return _fail(f"cannot save: {report.missing_message(missing)}")
        return _fail(f"cannot save: missing {format_missing(missing)}")

    sys.stdout.write(f'Saving...\n{c}\n')
    try:
        saved = c.save()
    except Exception as e:
        return _fail(f"cannot save: {_one_line(e)}")
    if not saved:
        return _fail("cannot save: the Contacts store did not save the contact")
    return 0


def stdio_is_terminal() -> bool:
    """True when both stdin and stdout are terminals, so jodie may ask a question."""
    try:
        return bool(sys.stdin and sys.stdin.isatty() and sys.stdout and sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


def can_ask(args: Dict[str, Any]) -> bool:
    """Interactive only at a terminal, and never for ``--stdin`` or ``--dry-run``."""
    return not args.get('--stdin') and not args.get('--dry-run') and stdio_is_terminal()


def refuse_ambiguous(report: Report) -> int:
    """Non-interactive: save nothing, print the readings and the flags, exit 2."""
    lines = [f"jodie: cannot save: {report.problem()}"] + report.choice_lines()
    sys.stderr.write('\n'.join(lines) + '\n')
    return EXIT_AMBIGUOUS


def ask_and_save(report: Report) -> int:
    """Interactive: show the readings, ask which to save, save all its fields together."""
    from jodie.cli.preview import FIELD_LABELS

    count = len(report.choices)
    out = [f"This text can be read as {'two' if count == 2 else count} different contacts:", ""]
    for number, choice in enumerate(report.choices, 1):
        rows = [(FIELD_LABELS[key], ', '.join(value) if isinstance(value, list) else value)
                for key, value in choice.fields.items() if value]
        for index, (label, value) in enumerate(rows):
            lead = f"{number}." if index == 0 else ''
            out.append(f"  {lead:<3} {label:<11} {value}")
        out.append(f"      (same as passing {format_flags(choice.flags)})")
        out.append("")
    sys.stdout.write('\n'.join(out) + '\n')

    numbers = [str(n) for n in range(1, count + 1)]
    prompt = f"Save which contact? Enter {', '.join(numbers[:-1])} or {numbers[-1]}, or q to save nothing: "
    while True:
        try:
            answer = input(prompt).strip().lower()
        except (EOFError, KeyboardInterrupt):
            sys.stdout.write('\n')
            answer = 'q'
        if answer in ('', 'q', 'quit'):
            return _fail(NOTHING_SAVED, EXIT_AMBIGUOUS)
        if answer in numbers:
            chosen = report.choices[int(answer) - 1].fields
            return save_contact(chosen)
        sys.stdout.write(f"'{answer}' is not one of the choices.\n")


def main(argv: Optional[List[str]] = None) -> int:
    """Run ``jodie new``. Returns 0 saved or previewed, 1 an error, 2 ambiguous and nothing saved."""
    args = docopt(__doc__, argv=argv, version=__version__)

    try:
        check_option_tokens(args)
        check_flag_combinations(args)
        text = None if args.get('--explicit') else read_text(args)
        fields, outcome = resolve_outcome(args, text)
    except CliError as e:
        return _fail(str(e))

    report = assess(args, fields, outcome, text)

    if args.get('--dry-run'):
        if args.get('--json'):
            sys.stdout.write(json.dumps(report.to_json(), ensure_ascii=False, indent=2) + "\n")
        else:
            from jodie.cli.preview import format_preview
            sys.stdout.write(format_preview(report) + "\n")
        return 0

    if report.ambiguous:
        return ask_and_save(report) if can_ask(args) else refuse_ambiguous(report)

    return save_contact(fields, report)


if __name__ == "__main__":
    sys.exit(main())
