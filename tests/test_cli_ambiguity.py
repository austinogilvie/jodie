#!/usr/bin/env python3
"""CLI tests for spec #15 task 3 (#19): ambiguity, preview evidence, --json,
name flag aliases, the email-only candidate (#14) and --explicit with flags.

``Contact.save`` is replaced in every test: by default any call fails the
test, and a test that expects a save opts in with ``save_succeeds``, which
records the contacts it was asked to save. The clipboard reader is replaced
too, and the given-names list points at a small fixture file, never at the
machine's own list.
"""
import json
import shlex
from typing import List
from unittest.mock import MagicMock

import pytest

import jodie.input
from jodie.cli import __main__ as cli
from jodie.cli.outcome import build_report, normalize, selecting_flags
from jodie.contact import Contact
from jodie.parsers import Constraints, Evidence, ParseOutcome, Reading, evidence

AMBIGUOUS = ["Maria del Carmen", "Ruiz", "maria@gmail.com"]
AMBIGUOUS_ERROR = (
    'jodie: cannot save: "Ruiz" could be a family name or a company; '
    'pass --family-name Ruiz or --company Ruiz'
)
READING_1 = "  1. given name Maria del Carmen, family name Ruiz, email maria@gmail.com  (--family-name Ruiz)"
READING_2 = ("  2. given name Maria, family name del Carmen, company Ruiz, email maria@gmail.com"
             "  (--company Ruiz)")
JSON_KEYS = {"fields", "evidence", "ignored", "alternatives", "candidates", "ambiguous", "can_save", "missing"}


class Saves:
    """Records every contact passed to Contact.save once a test allows saving."""

    def __init__(self):
        self.allowed = False
        self.contacts: List[Contact] = []

    def __call__(self, contact):
        if not self.allowed:
            raise AssertionError("save() should not be called")
        self.contacts.append(contact)
        return True

    @property
    def only(self) -> Contact:
        assert len(self.contacts) == 1, self.contacts
        return self.contacts[0]


@pytest.fixture(autouse=True)
def saves(monkeypatch):
    recorder = Saves()
    monkeypatch.setattr(Contact, "save", lambda self: recorder(self))
    monkeypatch.setattr(
        jodie.input, "read_clipboard",
        MagicMock(side_effect=AssertionError("real clipboard read")),
    )
    return recorder


@pytest.fixture
def save_succeeds(saves):
    saves.allowed = True
    return saves


@pytest.fixture(autouse=True)
def names_file(tmp_path, monkeypatch):
    path = tmp_path / "propernames"
    path.write_text("Ana\nJan\nJane\nKaren\nMaria\nMary\nWilliam\n", encoding="utf-8")
    monkeypatch.setattr(evidence, "PROPERNAMES_PATH", str(path))
    return path


@pytest.fixture
def no_names_file(tmp_path, monkeypatch):
    monkeypatch.setattr(evidence, "PROPERNAMES_PATH", str(tmp_path / "absent"))


@pytest.fixture
def terminal(monkeypatch):
    """Make jodie believe stdin and stdout are terminals; feed answers to input()."""
    monkeypatch.setattr(cli, "stdio_is_terminal", lambda: True)
    answers: List[object] = []
    prompts: List[str] = []

    def fake_input(prompt=""):
        prompts.append(prompt)
        if not answers:
            raise AssertionError("input() called with no answer queued")
        answer = answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr("builtins.input", fake_input)
    fake_input.answers = answers
    fake_input.prompts = prompts
    return fake_input


def run(capsys, *argv):
    status = cli.main(["new", *argv])
    captured = capsys.readouterr()
    return status, captured.out, captured.err


def run_json(capsys, *argv):
    status, out, err = run(capsys, *argv, "--dry-run", "--json")
    assert status == 0
    assert err == ""
    return json.loads(out)


def name_of(contact):
    return contact.first_name, contact.last_name


# --- ambiguity, non-interactive (spec section 5) ------------------------------------

def test_ambiguous_input_exits_2_and_saves_nothing(capsys, saves):
    status, out, err = run(capsys, *AMBIGUOUS)
    assert status == 2
    assert out == ""
    assert err.splitlines() == [AMBIGUOUS_ERROR, READING_1, READING_2]
    assert saves.contacts == []


def test_ambiguous_input_is_refused_in_any_argument_order(capsys, saves):
    status, out, err = run(capsys, "maria@gmail.com", "Maria del Carmen", "Ruiz")
    assert status == 2
    assert err.splitlines()[0] == AMBIGUOUS_ERROR
    assert saves.contacts == []


def test_ambiguity_with_an_inferred_company_names_the_same_flags(capsys, saves):
    status, out, err = run(capsys, "Maria del Carmen", "Ruiz", "maria@acme.example.com")
    lines = err.splitlines()
    assert status == 2
    assert lines[0] == AMBIGUOUS_ERROR.replace("maria@gmail.com", "maria@acme.example.com")
    assert "company Acme (inferred)" in lines[1] and lines[1].endswith("(--family-name Ruiz)")
    assert "company Ruiz" in lines[2] and lines[2].endswith("(--company Ruiz)")
    assert saves.contacts == []


@pytest.mark.parametrize("flag", ["--family-name", "--last"])
def test_family_name_flag_settles_it(capsys, save_succeeds, flag):
    status, out, err = run(capsys, *AMBIGUOUS, flag, "Ruiz")
    assert (status, err) == (0, "")
    assert name_of(save_succeeds.only) == ("Maria del Carmen", "Ruiz")
    assert save_succeeds.only.company is None


def test_company_flag_settles_it(capsys, save_succeeds):
    status, out, err = run(capsys, *AMBIGUOUS, "--company", "Ruiz")
    assert (status, err) == (0, "")
    assert save_succeeds.only.company == "Ruiz"
    assert name_of(save_succeeds.only) == ("Maria", "del Carmen")


def test_another_company_makes_ruiz_the_family_name(capsys, save_succeeds):
    status, out, err = run(capsys, *AMBIGUOUS, "--company", "Acme")
    assert (status, err) == (0, "")
    assert name_of(save_succeeds.only) == ("Maria del Carmen", "Ruiz")
    assert save_succeeds.only.company == "Acme"


def test_printed_flags_select_each_reading(capsys, save_succeeds):
    status, out, err = run(capsys, *AMBIGUOUS)
    assert status == 2
    expected = [
        ("Maria del Carmen", "Ruiz", None),
        ("Maria", "del Carmen", "Ruiz"),
    ]
    for line, (first, last, company) in zip(err.splitlines()[1:], expected):
        flags = shlex.split(line[line.rindex("(") + 1:-1])
        status, _, err2 = run(capsys, *AMBIGUOUS, *flags)
        assert (status, err2) == (0, "")
        contact = save_succeeds.contacts[-1]
        assert (contact.first_name, contact.last_name, contact.company) == (first, last, company)


def test_ordinary_name_and_company_save_without_a_question(capsys, save_succeeds, terminal):
    status, out, err = run(capsys, "Jane Doe", "Acme", "jane@gmail.com")
    assert (status, err) == (0, "")
    assert terminal.prompts == []
    assert name_of(save_succeeds.only) == ("Jane", "Doe")
    assert save_succeeds.only.company == "Acme"


def test_stdin_ambiguity_exits_2_even_at_a_terminal(capsys, monkeypatch, saves, terminal):
    monkeypatch.setattr(jodie.input, "read_stdin", lambda: "Maria del Carmen\nRuiz\nmaria@gmail.com\n")
    status, out, err = run(capsys, "--stdin")
    assert status == 2
    assert err.splitlines()[0] == AMBIGUOUS_ERROR
    assert terminal.prompts == []
    assert saves.contacts == []


def test_piped_paste_ambiguity_exits_2(capsys, monkeypatch, saves):
    monkeypatch.setattr(jodie.input, "read_clipboard", lambda: "Maria del Carmen\nRuiz\nmaria@gmail.com\n")
    status, out, err = run(capsys, "--paste")
    assert status == 2
    assert err.splitlines()[0] == AMBIGUOUS_ERROR
    assert saves.contacts == []


@pytest.mark.parametrize("stdin_tty, stdout_tty, expected", [
    (True, True, True), (True, False, False), (False, True, False), (False, False, False),
])
def test_terminal_check_needs_both_streams(monkeypatch, stdin_tty, stdout_tty, expected):
    monkeypatch.setattr("sys.stdin", MagicMock(isatty=lambda: stdin_tty))
    monkeypatch.setattr("sys.stdout", MagicMock(isatty=lambda: stdout_tty))
    assert cli.stdio_is_terminal() is expected


# --- ambiguity, interactive ---------------------------------------------------------

def test_interactive_choice_1_saves_the_first_reading(capsys, save_succeeds, terminal):
    terminal.answers.append("1")
    status, out, err = run(capsys, *AMBIGUOUS)
    assert (status, err) == (0, "")
    assert "1." in out and "2." in out and "Saving..." in out
    assert name_of(save_succeeds.only) == ("Maria del Carmen", "Ruiz")
    assert save_succeeds.only.company is None


def test_interactive_choice_2_saves_every_field_of_the_second_reading(capsys, save_succeeds, terminal):
    terminal.answers.append("2")
    status, out, err = run(capsys, *AMBIGUOUS)
    assert (status, err) == (0, "")
    assert name_of(save_succeeds.only) == ("Maria", "del Carmen")
    assert save_succeeds.only.company == "Ruiz"
    assert save_succeeds.only.email == "maria@gmail.com"


def test_interactive_shows_both_contacts_and_their_flags(capsys, saves, terminal):
    terminal.answers.append("q")
    status, out, err = run(capsys, *AMBIGUOUS)
    assert "This text can be read as two different contacts:" in out
    assert "(same as passing --family-name Ruiz)" in out
    assert "(same as passing --company Ruiz)" in out
    assert out.index("Maria del Carmen") < out.index("del Carmen\n")
    assert terminal.prompts == ["Save which contact? Enter 1 or 2, or q to save nothing: "]


@pytest.mark.parametrize("answer", ["q", "Q", "", "quit", EOFError(), KeyboardInterrupt()],
                         ids=["q", "Q", "enter", "quit", "eof", "ctrl-c"])
def test_interactive_quit_saves_nothing(capsys, saves, terminal, answer):
    terminal.answers.append(answer)
    status, out, err = run(capsys, *AMBIGUOUS)
    assert status == 2
    assert err == "jodie: nothing was saved\n"
    assert saves.contacts == []


def test_interactive_asks_again_after_an_invalid_answer(capsys, save_succeeds, terminal):
    terminal.answers.extend(["3", "ruiz", "2"])
    status, out, err = run(capsys, *AMBIGUOUS)
    assert status == 0
    assert len(terminal.prompts) == 3
    assert "'3' is not one of the choices." in out
    assert save_succeeds.only.company == "Ruiz"


def test_dry_run_never_asks(capsys, saves, terminal):
    status, out, err = run(capsys, *AMBIGUOUS, "--dry-run")
    assert status == 0
    assert terminal.prompts == []
    assert saves.contacts == []


# --- dry run of an ambiguous contact -------------------------------------------------

def test_dry_run_shows_both_readings_and_why_it_cannot_be_saved(capsys, saves):
    status, out, err = run(capsys, *AMBIGUOUS, "--dry-run")
    # A dry run returns 0 whether or not the contact could be saved.
    assert (status, err) == (0, "")
    assert "Ambiguous: two readings are equally supported (the table shows the first):" in out
    assert READING_1 in out and READING_2 in out
    assert out.rstrip().splitlines()[-1] == (
        'Cannot be saved as given: "Ruiz" could be a family name or a company; '
        "pass --family-name Ruiz or --company Ruiz."
    )
    assert "Can be saved" not in out
    assert saves.contacts == []


# --- name flags: the eight rows of spec #15, through the CLI, both spellings ---------

NAME_FLAG_TABLE = [
    ("Jane Doe", "first", "Janet", ("Janet", "Doe")),
    ("Jane Doe", "last", "Smith", ("Jane", "Smith")),
    ("Doe", "first", "Janet", ("Janet", "Doe")),
    ("de la Cruz Silva", "first", "Jan", ("Jan", "de la Cruz Silva")),
    ("Maria del Carmen", "last", "Ruiz", ("Maria del Carmen", "Ruiz")),
    ("de Vries", "first", "Jan", ("Jan", "de Vries")),
    ("Ana Garcia Lopez", "last", "Lopez", ("Ana Garcia", "Lopez")),
    ("Mary Jane", "last", "Watson", ("Mary", "Watson")),
]
SPELLINGS = {"first": ("--first", "--given-name"), "last": ("--last", "--family-name")}


@pytest.mark.parametrize("text, which, value, expected", NAME_FLAG_TABLE,
                         ids=[f"{row[0]}|{row[2]}" for row in NAME_FLAG_TABLE])
@pytest.mark.parametrize("spelling", [0, 1], ids=["short", "spec"])
def test_name_flag_table(capsys, save_succeeds, text, which, value, expected, spelling):
    flag = SPELLINGS[which][spelling]
    status, out, err = run(capsys, text, flag, value, "--phone", "4155550100")
    assert (status, err) == (0, "")
    assert name_of(save_succeeds.only) == expected


def test_two_word_default_is_the_reason_shown(capsys):
    data = run_json(capsys, "Mary Jane", "--family-name", "Watson")
    assert {"field": "first_name", "kind": "default",
            "detail": "two-word text read as a complete name"} in data["evidence"]
    status, out, err = run(capsys, "Mary Jane", "--family-name", "Watson", "--dry-run")
    assert "default: two-word text read as a complete name" in column_text(out, "First Name", SOURCE)


def test_both_name_flags_set_both_names(capsys, save_succeeds):
    status, out, err = run(capsys, "Mary Jane", "--given-name", "Mary Jane", "--family-name", "Watson",
                           "--phone", "4155550100")
    assert status == 0
    assert name_of(save_succeeds.only) == ("Mary Jane", "Watson")


@pytest.mark.parametrize("argv, flags", [
    (["--first", "Jane", "--given-name", "Janet"], ("--first", "--given-name")),
    (["--given-name", "Jane", "--first-name", "Janet"], ("--given-name", "--first-name")),
    (["--last", "Doe", "--family-name", "Smith"], ("--last", "--family-name")),
    (["--family-name", "Doe", "--lastname", "Smith"], ("--family-name", "--lastname")),
])
def test_two_spellings_with_different_values_are_an_error(capsys, saves, argv, flags):
    status, out, err = run(capsys, "jane@example.com", "--phone", "4155550100", *argv)
    assert status == 1
    assert err.count("\n") == 1
    assert err.startswith("jodie: ") and flags[0] in err and flags[1] in err
    assert "set the same field; pass one of them" in err
    assert saves.contacts == []


def test_two_spellings_with_the_same_value_are_fine(capsys, save_succeeds):
    status, out, err = run(capsys, "jane@example.com", "--first", "Jane", "--given-name", "Jane",
                           "--last", "Doe", "--family-name", "Doe")
    assert (status, err) == (0, "")
    assert name_of(save_succeeds.only) == ("Jane", "Doe")


def test_first_and_given_name_flags_conflict_message(capsys):
    status, out, err = run(capsys, "--first", "Jane", "--given-name", "Janet", "--dry-run")
    assert status == 1
    assert err == "jodie: --first 'Jane' and --given-name 'Janet' set the same field; pass one of them\n"
    assert out == ""


@pytest.mark.parametrize("flag", ["--family-name", "--given-name"])
def test_alias_value_that_is_an_option_is_rejected(capsys, saves, flag):
    status, out, err = run(capsys, "Maria del Carmen", "maria@gmail.com", flag, "--dry-run")
    assert status == 1
    assert err == f"jodie: {flag} needs a value but got the option '--dry-run'; nothing was saved\n"
    assert out == ""
    assert saves.contacts == []


def test_aliases_are_value_flags():
    assert "--given-name" in cli.VALUE_FLAGS and "--family-name" in cli.VALUE_FLAGS
    assert "--given-name" in cli.FIRST_NAME_FLAGS and "--family-name" in cli.LAST_NAME_FLAGS


# --- email only (spec section 6, #14) -------------------------------------------------

def test_email_only_names_the_candidate_and_saves_nothing(capsys, saves):
    status, out, err = run(capsys, "maria@gmail.com")
    assert status == 1
    assert err == (
        'jodie: cannot save: missing first name and last name; "Maria" may be the given name: '
        "pass --given-name Maria --family-name <family name>\n"
    )
    assert saves.contacts == []


def test_email_only_without_the_names_list_has_no_candidate(capsys, saves, no_names_file):
    status, out, err = run(capsys, "maria@gmail.com")
    assert status == 1
    assert err == "jodie: cannot save: missing first name and last name\n"
    assert saves.contacts == []


def test_email_only_handle_not_in_the_list_has_no_candidate(capsys, saves):
    status, out, err = run(capsys, "jdoe@gmail.com")
    assert err == "jodie: cannot save: missing first name and last name\n"


def test_email_only_preview_shows_the_candidate_as_a_suggestion(capsys, saves):
    status, out, err = run(capsys, "maria@gmail.com", "--dry-run")
    assert (status, err) == (0, "")
    assert 'Suggestion, not applied: "Maria" may be the given name; pass --given-name Maria to use it.' in out
    assert "First Name" not in out
    assert out.rstrip().splitlines()[-1] == (
        'Cannot be saved as given: missing first name and last name; "Maria" may be the given name: '
        "pass --given-name Maria --family-name <family name>."
    )


def test_email_only_preview_without_the_list(capsys, saves, no_names_file):
    status, out, err = run(capsys, "maria@gmail.com", "--dry-run")
    assert "Suggestion" not in out
    assert out.rstrip().splitlines()[-1] == "Cannot be saved as given: missing first name and last name."


def test_candidate_used_as_suggested_saves(capsys, save_succeeds):
    status, out, err = run(capsys, "maria@gmail.com", "--given-name", "Maria", "--family-name", "Ruiz")
    assert (status, err) == (0, "")
    assert name_of(save_succeeds.only) == ("Maria", "Ruiz")


# --- --dry-run --json ---------------------------------------------------------------

def test_json_unambiguous(capsys, saves):
    data = run_json(capsys, "Jane Doe", "Acme", "jane@gmail.com")
    assert set(data) == JSON_KEYS
    assert data["fields"] == {
        "first_name": "Jane", "last_name": "Doe", "email": "jane@gmail.com", "phone": None,
        "job_title": None, "company": "Acme", "websites": [], "note": None,
    }
    assert data["ambiguous"] is False and data["can_save"] is True
    assert data["missing"] == [] and data["alternatives"] == [] and data["candidates"] == {}
    assert data["ignored"] == []
    assert all(set(item) == {"field", "kind", "detail"} for item in data["evidence"])
    assert {"field": "first_name", "kind": "handle_word", "detail": "jane = Jane"} in data["evidence"]
    assert {"field": "company", "kind": "grouping", "detail": "an argument of its own"} in data["evidence"]
    assert saves.contacts == []


def test_json_ambiguous(capsys, saves):
    data = run_json(capsys, *AMBIGUOUS)
    assert set(data) == JSON_KEYS
    assert data["ambiguous"] is True and data["can_save"] is False
    assert data["missing"] == []
    assert (data["fields"]["first_name"], data["fields"]["last_name"]) == ("Maria del Carmen", "Ruiz")
    [alternative] = data["alternatives"]
    assert set(alternative) == {"fields", "evidence", "ignored"}
    assert alternative["fields"]["company"] == "Ruiz"
    assert (alternative["fields"]["first_name"], alternative["fields"]["last_name"]) == ("Maria", "del Carmen")


def test_json_email_only(capsys, saves):
    data = run_json(capsys, "maria@gmail.com")
    assert data["candidates"] == {"first_name": "Maria"}
    assert data["fields"]["first_name"] is None
    assert data["missing"] == ["first_name", "last_name"]
    assert data["can_save"] is False and data["ambiguous"] is False


def test_json_inferred_company_and_ignored_fragment(capsys):
    data = run_json(capsys, "Jane Doe", "jane@mail.acme.co.uk")
    assert data["fields"]["company"] == "Acme"
    assert {"field": "company", "kind": "domain_inferred", "detail": "acme from mail.acme.co.uk"} in data["evidence"]
    data = run_json(capsys, "Jane Doe", "jane@example.com", "Acme", "Berlin")
    assert data["ignored"] == ["Berlin"]


def test_json_evidence_is_listed_once(capsys):
    data = run_json(capsys, "jdoe@acme.example.com", "Jane Doe")
    keys = [tuple(item.values()) for item in data["evidence"]]
    assert len(keys) == len(set(keys))
    assert {"field": "last_name", "kind": "handle_full", "detail": "jdoe = J + Doe"} in data["evidence"]


def test_json_keeps_non_ascii(capsys):
    status, out, err = run(capsys, "José Núñez", "jose@example.com", "--dry-run", "--json")
    assert "Núñez" in out
    assert json.loads(out)["fields"]["last_name"] == "Núñez"


def test_json_explicit_mode(capsys):
    data = run_json(capsys, "--explicit", "jane@example.com", "Jane Doe", "Acme")
    assert set(data) == JSON_KEYS
    assert data["fields"]["company"] == "Acme"
    assert data["evidence"] == [] and data["can_save"] is True


def test_json_without_dry_run_is_an_error(capsys, saves):
    status, out, err = run(capsys, "Jane Doe", "jane@example.com", "--json")
    assert status == 1
    assert err == "jodie: --json works only with --dry-run\n"
    assert out == ""
    assert saves.contacts == []


# --- preview (spec section 8) ---------------------------------------------------------

VALUE, SOURCE = 1, 2


def column_text(out: str, label: str, column: int) -> str:
    """The text of one column of a field's row, across its wrapped lines."""
    rows = [line for line in out.splitlines() if line.startswith("│ ") and line.count("│") == 4]
    parts, inside = [], False
    for row in rows:
        cells = [cell.strip() for cell in row.split("│")[1:-1]]
        if cells[0] == label:
            inside = True
        elif cells[0]:
            inside = False
        if inside and cells[column]:
            parts.append(cells[column])
    return " ".join(parts)


TITLE_120 = ("Head of Corporate Development and Strategic Partnerships for Europe, "
             "the Middle East, Africa and Latin American Markets.")


def test_preview_truncates_nothing(capsys):
    assert len(TITLE_120) == 120
    url = "https://www.example.com/" + "a" * 60
    status, out, err = run(capsys, "Jane Doe", "jane@example.com", "--title", TITLE_120,
                           "--websites", url, "--dry-run")
    assert status == 0
    assert column_text(out, "Title", VALUE) == TITLE_120
    assert column_text(out, "Websites", VALUE).replace(" ", "") == url
    widths = {len(line) for line in out.splitlines() if line.startswith(("│", "┌", "├", "└"))}
    assert len(widths) == 1 and widths.pop() <= 80


def test_preview_shows_evidence_per_field(capsys):
    status, out, err = run(capsys, "jdoe@acme.example.com", "Jane Doe", "--title", "CEO", "--dry-run")
    assert "jdoe = J + Doe" in column_text(out, "First Name", SOURCE)
    assert "jdoe = J + Doe" in column_text(out, "Last Name", SOURCE)
    assert column_text(out, "Company", SOURCE) == "inferred from acme.example.com"
    assert column_text(out, "Title", SOURCE) == "set by flag"
    assert column_text(out, "Email", SOURCE) == "found in the text"


def test_preview_lists_ignored_fragments(capsys):
    status, out, err = run(capsys, "Jane Doe", "jane@example.com", "Acme", "Berlin", "--dry-run")
    assert 'Ignored: "Berlin"' in out
    assert out.rstrip().splitlines()[-1] == "Can be saved: run without --dry-run to save this contact."


def test_preview_closing_line_for_missing_fields(capsys):
    status, out, err = run(capsys, "Jane Doe", "Acme", "--dry-run")
    assert status == 0
    assert out.rstrip().splitlines()[-1] == "Cannot be saved as given: missing an email or phone."


def test_preview_in_explicit_mode(capsys):
    status, out, err = run(capsys, "--explicit", "jane@example.com", "Jane Doe", "Acme", "--dry-run")
    assert status == 0
    assert column_text(out, "Company", VALUE) == "Acme"
    assert column_text(out, "Company", SOURCE) == "explicit argument"
    assert out.rstrip().splitlines()[-1] == "Can be saved: run without --dry-run to save this contact."


# --- --explicit with a field flag (spec section 9) ------------------------------------

@pytest.mark.parametrize("flag, value", [
    ("--company", "Acme"), ("--first", "Jane"), ("--given-name", "Jane"), ("--family-name", "Doe"),
    ("--email", "jane@example.com"), ("--title", "CEO"), ("--websites", "https://example.com"),
    ("--linkedin", "https://www.linkedin.com/in/janedoe"), ("--full-name", "Jane Doe"),
])
@pytest.mark.parametrize("dry_run", [False, True], ids=["save", "dry-run"])
def test_explicit_with_a_field_flag_is_an_error(capsys, saves, flag, value, dry_run):
    argv = ["--explicit", "jane@example.com", "Jane Doe", flag, value] + (["--dry-run"] if dry_run else [])
    status, out, err = run(capsys, *argv)
    assert status == 1
    assert err == f"jodie: --explicit cannot be combined with {flag}; use one or the other\n"
    assert out == ""
    assert saves.contacts == []


def test_explicit_without_flags_still_saves(capsys, save_succeeds):
    status, out, err = run(capsys, "--explicit", "jane@example.com", "Jane Doe", "Acme", "CEO")
    assert (status, err) == (0, "")
    assert name_of(save_succeeds.only) == ("Jane", "Doe")
    assert save_succeeds.only.company == "Acme"


# --- exit codes -----------------------------------------------------------------------

@pytest.mark.parametrize("argv, expected", [
    (["Jane Doe", "Acme", "jane@gmail.com"], 0),
    (["Jane Doe", "Acme"], 1),
    (["maria@gmail.com"], 1),
    (AMBIGUOUS, 2),
    (AMBIGUOUS + ["--dry-run"], 0),
    (AMBIGUOUS + ["--dry-run", "--json"], 0),
    (["Jane Doe", "--json"], 1),
])
def test_exit_codes(capsys, save_succeeds, argv, expected):
    status, out, err = run(capsys, *argv)
    assert status == expected
    assert bool(save_succeeds.contacts) == (expected == 0 and "--dry-run" not in argv)


# --- the report: readings that differ only in where the given name ends ---------------

def _reading(first, last, company=None):
    fields = dict.fromkeys(("first_name", "last_name", "email", "phone", "job_title",
                            "company", "websites", "note"))
    fields.update(first_name=first, last_name=last, company=company,
                  email="maria@example.com", websites=[])
    return Reading(fields, [Evidence("first_name", "shape", "test")], [])


def test_given_name_split_ambiguity_names_a_given_name_flag_for_each():
    long_given = _reading("Maria del Carmen", "Ruiz")
    short_given = _reading("Maria", "del Carmen Ruiz")
    outcome = ParseOutcome(long_given, [short_given], {})

    def reparse(constraints):
        chosen = long_given if constraints.first_name == "Maria del Carmen" else \
            short_given if constraints.first_name == "Maria" else None
        return ParseOutcome(chosen, [], {}) if chosen else outcome

    report = build_report(normalize(long_given.fields), outcome, Constraints(), reparse)
    assert [choice.flags for choice in report.choices] == [
        [("first_name", "Maria del Carmen")], [("first_name", "Maria")],
    ]
    assert report.problem() == (
        'the name can be read two ways; pass --given-name "Maria del Carmen" or --given-name Maria'
    )


def test_flags_fall_back_to_every_field_when_one_flag_does_not_select():
    long_given = _reading("Maria del Carmen", "Ruiz")
    other = _reading("Maria", "del Carmen", company="Ruiz")
    outcome = ParseOutcome(long_given, [other], {})
    flags = selecting_flags(normalize(long_given.fields), [normalize(other.fields)], Constraints(),
                            reparse=lambda constraints: outcome)
    assert flags == [("first_name", "Maria del Carmen"), ("last_name", "Ruiz")]
