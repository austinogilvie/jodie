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
