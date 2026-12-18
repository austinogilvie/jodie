"""The replay script reads a made-up history file, prints differences and saves nothing."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "replay_history.py"

HISTORY = """\
: 1700000000:0;jodie new "Jane Doe" Acme jane@acme.example.com
  42  jodie new "Jane Doe" Acme jane@acme.example.com --dry-run
jodie new jane.doe@acme.example.com Jane Doe | tee /dev/null
jodie new "John Roe" --company Globex
ls -la
jodie new "unterminated
jodie --version
jodie new --paste
addcontact new "Karen Jacobsen" Acme jacobsenk28@gmail.com
"""

# Run the script as __main__ in a child process and report whether the CLI
# entry point (the save path) was imported along the way.
RUNNER = """
import runpy, sys
sys.argv = [sys.argv[1]] + sys.argv[2:]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
except SystemExit as exit:
    code = exit.code
else:
    code = 0
print("cli-main-imported:", "jodie.cli.__main__" in sys.modules)
sys.exit(code)
"""


def fake_new_parser(arguments):
    """A stand-in 'new' parser that differs from the old one on every input."""
    return {"first_name": "Changed", "last_name": None, "company": " ".join(arguments)}


def _run(env_file, *args):
    env = dict(os.environ)
    env.pop("JODIE_REPLAY_FILE", None)
    if env_file is not None:
        env["JODIE_REPLAY_FILE"] = str(env_file)
    return subprocess.run(
        [sys.executable, "-c", RUNNER, str(SCRIPT), *args],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=60,
    )


def test_replay_history(tmp_path):
    unset = _run(None)
    assert unset.returncode == 0
    assert unset.stdout.splitlines()[0].startswith("replay_history: JODIE_REPLAY_FILE is not set")

    history = tmp_path / "history.txt"
    history.write_text(HISTORY, encoding="utf-8")
    before = sorted(p.name for p in tmp_path.iterdir())

    same = _run(history, "--command-names", "jodie,addcontact")
    assert same.returncode == 0, same.stderr
    assert "5 invocations, 4 distinct, 0 differ" in same.stdout
    assert "cli-main-imported: False" in same.stdout

    changed = _run(history, "--command-names", "jodie,addcontact",
                   "--new", "tests.test_replay_history:fake_new_parser")
    assert changed.returncode == 0, changed.stderr
    out = changed.stdout
    assert "5 invocations, 4 distinct, 4 differ" in out
    assert "jodie new 'Jane Doe' Acme jane@acme.example.com\n" in out
    assert "jodie new jane.doe@acme.example.com Jane Doe\n" in out
    assert "jodie new 'John Roe' --company Globex\n" in out
    assert "jodie new 'Karen Jacobsen' Acme jacobsenk28@gmail.com\n" in out
    assert "first_name: 'Jane' -> 'Changed'" in out
    assert "cli-main-imported: False" in out

    assert sorted(p.name for p in tmp_path.iterdir()) == before


def line_count_parser(arguments):
    """A stand-in parser that reports how many lines its arguments hold."""
    lines = [line for argument in arguments for line in argument.splitlines()]
    return {"first_name": f"{len(arguments)} arguments", "last_name": f"{len(lines)} lines",
            "company": lines[-1]}


def test_backslash_n_in_history_becomes_a_line_break(tmp_path):
    """History shows a multi-line argument with a literal backslash-n; both parsers get real lines."""
    old_tree = tmp_path / "old"
    package = old_tree / "jodie" / "parsers"
    package.mkdir(parents=True)
    (old_tree / "jodie" / "__init__.py").write_text("", encoding="utf-8")
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "extractor.py").write_text(
        "def parse_contact_fields(arguments):\n"
        "    lines = [line for argument in arguments for line in argument.splitlines()]\n"
        "    return {'first_name': 'old', 'last_name': '%d lines' % len(lines), 'company': lines[-1]}\n",
        encoding="utf-8",
    )
    history = tmp_path / "history.txt"
    history.write_text(
        'jodie new "Jane Doe\\nEngineer\\tPlatform\\nAcme Labs\\njane@acme.example.com"\n'
        "jodie new 'Karen Jacobsen\\nGlobex' --company 'Globex\\nInc'\n",
        encoding="utf-8",
    )
    assert "\\n" in history.read_text(encoding="utf-8")      # two characters, as in a history file

    result = _run(history, "--old-root", str(old_tree),
                  "--new", "tests.test_replay_history:line_count_parser")
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "2 invocations, 2 distinct, 2 differ" in out
    # Both parsers saw four lines in one argument, and a real tab.
    assert "first_name: 'old' -> '1 arguments'" in out
    assert "last_name: '4 lines' -> '4 lines'" not in out      # equal values are not printed
    assert "last_name:" not in out
    assert "company:" not in out
    # The current parser reads the lines as a signature.
    parsed = _run(history, "--old-root", str(old_tree))
    assert parsed.returncode == 0, parsed.stderr
    assert "first_name: 'old' -> 'Jane'" in parsed.stdout
    assert "last_name: '4 lines' -> 'Doe'" in parsed.stdout
    assert "company: 'jane@acme.example.com' -> 'Acme Labs'" in parsed.stdout
    assert "last_name: '2 lines' -> 'Jacobsen'" in parsed.stdout


def test_unescape():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import replay_history
    finally:
        sys.path.pop(0)
    assert replay_history.unescape("Jane Doe\\nAcme\\tLabs") == "Jane Doe\nAcme\tLabs"
    assert replay_history.unescape("C:\\new") == "C:\new"       # documented: every backslash-n converts
    assert replay_history.unescape("plain") == "plain"


def test_replay_against_another_source_tree(tmp_path):
    """``--old-root`` runs the old parser from a different checkout, in a child process."""
    old_tree = tmp_path / "old"
    package = old_tree / "jodie" / "parsers"
    package.mkdir(parents=True)
    (old_tree / "jodie" / "__init__.py").write_text("", encoding="utf-8")
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "extractor.py").write_text(
        "def parse_contact_fields(arguments):\n"
        "    return {'first_name': 'Old', 'company': ' '.join(arguments)}\n",
        encoding="utf-8",
    )
    history = tmp_path / "history.txt"
    history.write_text(HISTORY, encoding="utf-8")
    before = sorted(p.name for p in tmp_path.iterdir())

    result = _run(history, "--command-names", "jodie,addcontact", "--old-root", str(old_tree))
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "5 invocations, 4 distinct, 4 differ" in out
    assert "first_name: 'Old' -> 'Jane'" in out
    assert "first_name: 'Old' -> 'Karen'" in out
    assert "cli-main-imported: False" in out
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    assert not list(old_tree.rglob("*.txt"))

    missing = _run(history, "--old-root", str(tmp_path / "absent"))
    assert missing.returncode != 0
    assert "is not a directory" in missing.stderr + missing.stdout
