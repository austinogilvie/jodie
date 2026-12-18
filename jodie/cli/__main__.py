#!/usr/bin/env python3
# jodie/cli/__main__.py
"""Command line entry point for ``jodie new``.

Every input mode resolves contact fields through one path:

1. Read the text, if any: positional TEXT, the clipboard (``--paste``) or
   stdin (``--stdin``).
2. Interpret that text with ``parse_contact``; the field flags that are set
   are passed to it as constraints, so each one sets its own field and the
   text is read around it.
3. Preview (``--dry-run``), or validate and save.

``--explicit`` keeps its strict positional behaviour and skips steps 1 and 2.

Before any of this, command-line tokens that are options in the wrong place
(``--`` or ``--dry-run`` in the text, ``--last --dry-run``) are rejected.
"""
import sys
from typing import Any, Dict, Iterable, List, Optional, Tuple

from docopt import docopt

import jodie
from jodie.parsers.interpreter import Constraints, ParseOutcome
from jodie.cli.__doc__ import __version__, __description__, __url__, __doc__

COMMANDS = ('new',)

FIELD_KEYS = (
    'first_name', 'last_name', 'email', 'phone',
    'job_title', 'company', 'websites', 'note',
)

# Flags (with their aliases) that set a single scalar field.
FIRST_NAME_FLAGS = ('--first', '--first-name', '--firstname')
LAST_NAME_FLAGS = ('--last', '--last-name', '--lastname')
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


def _normalize(fields: Dict[str, Any]) -> Dict[str, Any]:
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
        return _normalize(_resolve_explicit(args)), None

    outcome = jodie.parsers.parse_contact(list(text or []), flag_constraints(args))
    return _normalize(outcome.best.fields), outcome


def resolve_fields(args: Dict[str, Any], text: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """Resolve the contact fields for one invocation: ``resolve_outcome(...)[0]``."""
    return resolve_outcome(args, text)[0]


def format_missing(missing: List[str]) -> str:
    """Join missing field names: 'a', 'a and b', 'a, b, and c'."""
    if len(missing) <= 1:
        return ''.join(missing)
    if len(missing) == 2:
        return f"{missing[0]} and {missing[1]}"
    return f"{', '.join(missing[:-1])}, and {missing[-1]}"


def _one_line(error: BaseException) -> str:
    message = ' '.join(str(error).split())
    return message or type(error).__name__


def _fail(message: str) -> int:
    sys.stderr.write(f"jodie: {message}\n")
    return 1


def save_contact(fields: Dict[str, Any]) -> int:
    """Validate the resolved fields, then save. Returns the exit status."""
    c = jodie.contact.Contact(**fields)

    missing = c.missing_required_fields()
    if missing:
        return _fail(f"cannot save: missing {format_missing(missing)}")

    sys.stdout.write(f'Saving...\n{c}\n')
    try:
        saved = c.save()
    except Exception as e:
        return _fail(f"cannot save: {_one_line(e)}")
    if not saved:
        return _fail("cannot save: the Contacts store did not save the contact")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    args = docopt(__doc__, argv=argv, version=__version__)

    try:
        check_option_tokens(args)
        text = None if args.get('--explicit') else read_text(args)
        fields, _outcome = resolve_outcome(args, text)
    except CliError as e:
        return _fail(str(e))

    if args.get('--dry-run'):
        from jodie.cli.preview import format_preview
        sys.stdout.write(format_preview(fields) + "\n")
        return 0

    return save_contact(fields)


if __name__ == "__main__":
    sys.exit(main())
