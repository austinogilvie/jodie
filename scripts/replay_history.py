#!/usr/bin/env python3
"""Replay past ``jodie new`` invocations through two parsers and print where they differ.

Developer tool for spec #15. It reads the shell-history file named by the
environment variable ``JODIE_REPLAY_FILE``; when the variable is unset or the
file does not exist it prints one line and exits 0. The history file is
private and is never committed: keep it outside the repository.

Each history line may carry a history index (``  42  jodie new ...`` or zsh's
``: 1700000000:0;jodie new ...``). Lines are split with ``shlex``; a line that
does not split is skipped. An invocation is a command name from
``--command-names`` (default ``jodie``) followed by its arguments; ``new``
after the command is dropped, and ``jodie`` itself counts only with ``new``.
Known flags and their values (read from ``jodie/cli/__doc__.py``) are set
aside; the rest is the positional text, which is what the parsers receive.
Invocations are deduplicated on their text and field flags. Inside an
argument, a literal backslash-n or backslash-t (how history files show a
multi-line argument) becomes a real line break or tab before either parser
sees it.

The parsers are given as ``module:function`` (``--old`` and ``--new``); both
default to ``jodie.parsers.extractor:parse_contact_fields``. Each is called
with the list of positional arguments and must return a fields dict.

To compare against an earlier release, check that release out somewhere else
(``git worktree add ../jodie-0.2.0 v0.2.0``) and pass its directory as
``--old-root``: the old parser is then imported and run in a child process
from that source tree, so the two versions of the package never mix.

The script only reads the history file and prints. It writes no files and
never calls anything that saves a contact.

Usage:
    JODIE_REPLAY_FILE=~/somewhere/history.txt \\
        python3 scripts/replay_history.py [--command-names jodie,addcontact] \\
        [--old module:function] [--new module:function] [--old-root DIR]
"""

import argparse
import importlib
import json
import os
import re
import shlex
import subprocess
import sys
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

# The parsers under comparison come from this checkout, not from an installed
# copy of the package: the repository root goes first on the import path.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ENV_VAR = "JODIE_REPLAY_FILE"
DEFAULT_PARSER = "jodie.parsers.extractor:parse_contact_fields"
COMPARED_FIELDS = (
    "first_name", "last_name", "email", "phone", "job_title", "company", "websites",
)
# Flags that set a contact field; they are part of the deduplication key and
# are printed with each difference. Every other known flag is a mode flag.
FIELD_FLAG_PREFIXES = (
    "--email", "--first", "--last", "--full-name", "--name", "--phone",
    "--title", "--company", "--website", "--linkedin",
)
_HISTORY_PREFIX = re.compile(r"^\s*(?::\s*\d+:\d+;|\d+\*?\s+)")
_CONTROL = {";", "|", "||", "&", "&&", ">", ">>", "<", "<<", "|&", "(", ")"}


def known_flags() -> Tuple[Dict[str, str], set]:
    """Read the option table of ``jodie/cli/__doc__.py``.

    Returns ``(aliases, takes_value)``: every spelling of every flag mapped to
    its long name, and the set of long names that take a value.
    """
    doc = importlib.import_module("jodie.cli.__doc__").__doc__ or ""
    aliases: Dict[str, str] = {}
    takes_value = set()
    for line in doc.splitlines():
        stripped = line.strip()
        if not stripped.startswith("-"):
            continue
        spec = re.split(r"\s{2,}", stripped)[0]
        names = re.findall(r"(--?[A-Za-z][\w-]*)(=\w+|\s+[A-Z]+\b)?", spec)
        long_names = [name for name, _ in names if name.startswith("--")]
        if not long_names:
            continue
        canonical = long_names[0]
        for name, value in names:
            aliases[name] = canonical
            if value:
                takes_value.add(canonical)
    return aliases, takes_value


def _tokens(line: str) -> Optional[List[str]]:
    line = _HISTORY_PREFIX.sub("", line, count=1)
    lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        return None


def find_invocation(tokens: List[str], command_names: Sequence[str]) -> Optional[List[str]]:
    """Return the arguments after ``<command> [new]``, or None."""
    for index, token in enumerate(tokens):
        name = os.path.basename(token)
        if token == "jodie.cli" and index > 0 and tokens[index - 1] == "-m":
            name = "jodie"
        if name not in command_names:
            continue
        rest = tokens[index + 1:]
        for cut, item in enumerate(rest):
            if item in _CONTROL:
                rest = rest[:cut]
                break
        if rest and rest[0] == "new":
            return rest[1:]
        if name in ("jodie", "jodie-cli"):
            return None
        return rest
    return None


def split_flags(arguments: List[str], aliases: Dict[str, str],
                takes_value: set) -> Tuple[List[str], Dict[str, str], List[str]]:
    """Separate ``arguments`` into positional text, field flags and mode flags."""
    positional: List[str] = []
    field_flags: Dict[str, str] = {}
    mode_flags: List[str] = []
    index = 0
    while index < len(arguments):
        token = arguments[index]
        index += 1
        if not token.startswith("-") or token == "-":
            positional.append(token)
            continue
        name, _, inline = token.partition("=")
        canonical = aliases.get(name)
        if canonical is None:
            mode_flags.append(token)       # unknown option: not text
            continue
        if canonical in takes_value:
            value = inline
            if not inline and index < len(arguments):
                value = arguments[index]
                index += 1
            if canonical.startswith(FIELD_FLAG_PREFIXES):
                field_flags[canonical] = value
            else:
                mode_flags.append(f"{canonical}={value}")
        else:
            mode_flags.append(canonical)
    return positional, field_flags, mode_flags


_ESCAPES = {"\\n": "\n", "\\r": "\n", "\\t": "\t"}
_ESCAPE = re.compile(r"\\[nrt]")


def unescape(text: str) -> str:
    """Turn the two characters backslash-n (and backslash-t) into a real line break (tab).

    Shell history shows a multi-line argument on one line, with each line
    break written as a backslash and an ``n``. Replayed as typed, a pasted
    signature would reach the parsers as one long line.
    """
    return _ESCAPE.sub(lambda match: _ESCAPES[match.group(0)], text)


def read_invocations(lines: Iterable[str], command_names: Sequence[str]) -> Tuple[int, List[Tuple[List[str], Dict[str, str]]]]:
    """Return ``(invocations seen, distinct (text, field flags) pairs)``."""
    aliases, takes_value = known_flags()
    seen = 0
    distinct: Dict[Tuple, Tuple[List[str], Dict[str, str]]] = {}
    for line in lines:
        tokens = _tokens(line)
        if not tokens:
            continue
        arguments = find_invocation(tokens, command_names)
        if arguments is None:
            continue
        positional, field_flags, mode_flags = split_flags(arguments, aliases, takes_value)
        if not positional or {"--explicit", "--paste", "--stdin"} & set(mode_flags):
            continue
        positional = [unescape(argument) for argument in positional]
        field_flags = {name: unescape(value) for name, value in field_flags.items()}
        seen += 1
        key = (tuple(positional), tuple(sorted(field_flags.items())))
        distinct.setdefault(key, (positional, field_flags))
    return seen, list(distinct.values())


def load_parser(path: str) -> Callable[[List[str]], Dict[str, Any]]:
    module_name, _, function_name = path.partition(":")
    if not module_name or not function_name:
        raise SystemExit(f"replay_history: expected module:function, got {path!r}")
    return getattr(importlib.import_module(module_name), function_name)


def _run(parser: Callable, positional: List[str]) -> Dict[str, Any]:
    try:
        result = parser(list(positional))
    except Exception as error:  # report, keep replaying
        return {"error": f"{type(error).__name__}: {error}"}
    if isinstance(result, tuple):
        result = result[0]
    return {key: result.get(key) or None for key in COMPARED_FIELDS}


# Runs a parser from another source tree: argv is the tree, module:function
# and the compared fields; stdin is a JSON list of argument lists.
_CHILD = """
import importlib, json, sys
sys.path.insert(0, sys.argv[1])
module_name, _, function_name = sys.argv[2].partition(":")
parser = getattr(importlib.import_module(module_name), function_name)
compared = json.loads(sys.argv[3])
results = []
for positional in json.load(sys.stdin):
    try:
        result = parser(list(positional))
    except Exception as error:
        results.append({"error": f"{type(error).__name__}: {error}"})
        continue
    if isinstance(result, tuple):
        result = result[0]
    results.append({key: result.get(key) or None for key in compared})
json.dump(results, sys.stdout)
"""


def run_in_tree(root: str, path: str, texts: List[List[str]]) -> List[Dict[str, Any]]:
    """Run parser ``path`` from the source tree ``root`` over ``texts``.

    The parser is imported in a child process whose import path starts at
    ``root``, so it is that tree's code that runs. Nothing is written: the
    texts go in on stdin and the results come back on stdout.
    """
    if not os.path.isdir(root):
        raise SystemExit(f"replay_history: --old-root {root!r} is not a directory")
    done = subprocess.run(
        [sys.executable, "-c", _CHILD, os.path.abspath(root), path, json.dumps(COMPARED_FIELDS)],
        input=json.dumps(texts), capture_output=True, text=True, cwd=root,
    )
    if done.returncode != 0:
        raise SystemExit(f"replay_history: old parser failed:\n{done.stderr.strip()}")
    return json.loads(done.stdout)


def compare(old: Optional[Callable], new: Callable,
            invocations: List[Tuple[List[str], Dict[str, str]]],
            old_results: Optional[List[Dict[str, Any]]] = None) -> List[str]:
    """Return one printable block per invocation where the parsers differ.

    ``old_results``, when given, holds the old parser's result for each
    invocation (see ``run_in_tree``) and ``old`` is not called.
    """
    blocks = []
    for index, (positional, field_flags) in enumerate(invocations):
        before = old_results[index] if old_results is not None else _run(old, positional)
        after = _run(new, positional)
        if before == after:
            continue
        shown = " ".join(shlex.quote(arg) for arg in positional)
        shown += "".join(f" {name} {shlex.quote(value)}" for name, value in field_flags.items())
        lines = [f"jodie new {shown}"]
        for key in sorted(set(before) | set(after)):
            if before.get(key) != after.get(key):
                lines.append(f"    {key}: {before.get(key)!r} -> {after.get(key)!r}")
        blocks.append("\n".join(lines))
    return blocks


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Replay jodie invocations through two parsers.")
    parser.add_argument("--command-names", default="jodie",
                        help="comma-separated command names that start an invocation (default: jodie)")
    parser.add_argument("--old", default=DEFAULT_PARSER, help="module:function (default: %(default)s)")
    parser.add_argument("--new", default=DEFAULT_PARSER, help="module:function (default: %(default)s)")
    parser.add_argument("--old-root", default=None, metavar="DIR",
                        help="source tree to import --old from (a checkout of an earlier release)")
    options = parser.parse_args(argv)

    path = os.environ.get(ENV_VAR)
    if not path or not os.path.isfile(path):
        print(f"replay_history: {ENV_VAR} is not set to an existing file; nothing to replay.")
        return 0

    command_names = [name.strip() for name in options.command_names.split(",") if name.strip()]
    with open(path, encoding="utf-8", errors="replace") as handle:
        seen, invocations = read_invocations(handle, command_names)

    if options.old_root:
        old_results = run_in_tree(options.old_root, options.old, [text for text, _ in invocations])
        blocks = compare(None, load_parser(options.new), invocations, old_results)
    else:
        blocks = compare(load_parser(options.old), load_parser(options.new), invocations)
    for block in blocks:
        print(block)
    print(f"replay_history: {seen} invocations, {len(invocations)} distinct, {len(blocks)} differ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
