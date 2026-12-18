#!/usr/bin/env python3
"""Tests for the single input-resolution path of ``jodie new`` (#1, #5, #6).

Nothing here writes to Contacts.app or reads the real clipboard: the
resolution helper is tested directly, end-to-end runs use ``--dry-run``, and
``Contact.save`` and the clipboard reader are replaced for every test.
"""
import inspect
import io
from unittest.mock import MagicMock

import pytest
from docopt import docopt

import jodie.input
from jodie.cli import __main__ as cli
from jodie.cli.__doc__ import __doc__ as USAGE
from jodie.contact import Contact
from jodie.parsers import parse_contact_fields


@pytest.fixture(autouse=True)
def _no_side_effects(monkeypatch):
    """Fail loudly if a test would touch the Contacts store or the clipboard."""
    monkeypatch.setattr(Contact, "save", MagicMock(side_effect=AssertionError("save() called")))
    monkeypatch.setattr(
        jodie.input, "read_clipboard",
        MagicMock(side_effect=AssertionError("real clipboard read")),
    )


def args_for(*argv):
    return docopt(USAGE, argv=["new", *argv])


def resolve(*argv):
    args = args_for(*argv)
    return cli.resolve_fields(args, cli.read_text(args))


def dry_run(capsys, *argv):
    assert "--dry-run" in argv
    status = cli.main(["new", *argv])
    out = capsys.readouterr().out
    assert status == 0
    return out


def name_of(fields):
    return fields["first_name"], fields["last_name"]


# --- text only / flags only -------------------------------------------------

def test_text_only_matches_parser_output():
    text = ["Jane Doe", "jane@example.com", "CEO", "Acme"]
    fields = resolve(*text)
    parsed = parse_contact_fields(text)

    assert fields["first_name"] == parsed["first_name"] == "Jane"
    assert fields["last_name"] == parsed["last_name"] == "Doe"
    assert fields["email"] == parsed["email"] == "jane@example.com"
    assert fields["job_title"] == parsed["job_title"] == "CEO"
    assert fields["company"] == parsed["company"] == "Acme"
    assert fields["websites"] is None
    assert set(fields) == set(cli.FIELD_KEYS)


def test_flags_only():
    fields = resolve(
        "--first", "Jane", "--last", "Doe", "--email", "jane@example.com",
        "--phone", "4155550100", "--title", "CEO", "--company", "Acme",
        "--websites", "https://example.com, https://acme.example.com",
        "--linkedin", "https://www.linkedin.com/in/janedoe",
    )
    assert fields == {
        "first_name": "Jane",
        "last_name": "Doe",
        "email": "jane@example.com",
        "phone": "4155550100",
        "job_title": "CEO",
        "company": "Acme",
        "websites": [
            "https://example.com",
            "https://acme.example.com",
            "https://www.linkedin.com/in/janedoe",
        ],
        "note": None,
    }


def test_flags_only_company_and_website():
    fields = resolve("--company", "Acme", "--websites", "https://example.com")
    assert fields["company"] == "Acme"
    assert fields["websites"] == ["https://example.com"]
    assert fields["first_name"] is None
    assert fields["last_name"] is None
    assert fields["email"] is None


def test_flag_aliases():
    fields = resolve(
        "--first-name", "Jane", "--lastname", "Doe",
        "--website", "https://example.com", "--email", "jane@example.com",
    )
    assert name_of(fields) == ("Jane", "Doe")
    assert fields["websites"] == ["https://example.com"]


# --- text plus flags (#1) ---------------------------------------------------

def test_text_plus_flags_keeps_parsed_fields():
    fields = resolve(
        "jane@example.com", "Jane Doe", "CEO", "Acme",
        "--company", "Acme", "--websites", "https://example.com",
    )
    assert name_of(fields) == ("Jane", "Doe")
    assert fields["email"] == "jane@example.com"
    assert fields["job_title"] == "CEO"
    assert fields["company"] == "Acme"
    assert fields["websites"] == ["https://example.com"]


def test_flag_overrides_parsed_value():
    fields = resolve("jane@example.com", "Jane Doe", "CEO", "Acme", "--company", "Acme Corp")
    assert fields["company"] == "Acme Corp"
    assert fields["job_title"] == "CEO"


@pytest.mark.parametrize("flag, key, value", [
    ("--email", "email", "jane.doe@example.com"),
    ("--phone", "phone", "4155550100"),
    ("--title", "job_title", "CTO"),
    ("--first", "first_name", "Janet"),
    ("--last", "last_name", "Smith"),
])
def test_each_flag_overrides_its_own_field_only(flag, key, value):
    base = resolve("Jane Doe", "jane@example.com", "CEO", "Acme")
    fields = resolve("Jane Doe", "jane@example.com", "CEO", "Acme", flag, value)
    assert fields[key] == value
    for other in cli.FIELD_KEYS:
        if other != key:
            assert fields[other] == base[other]


def test_blank_flag_does_not_erase_parsed_value():
    fields = resolve("Jane Doe", "jane@example.com", "Acme", "--company", "  ")
    assert fields["company"] == "Acme"


def test_websites_combined_in_order_without_duplicates():
    fields = resolve(
        "Jane Doe", "jane@example.com", "https://example.com",
        "--websites", "https://example.com,https://acme.example.com",
        "--website", "https://acme.example.com,https://blog.example.com",
        "--linkedin", "https://www.linkedin.com/in/janedoe",
    )
    assert fields["websites"] == [
        "https://example.com",
        "https://acme.example.com",
        "https://blog.example.com",
        "https://www.linkedin.com/in/janedoe",
    ]


def test_linkedin_already_in_text_is_not_duplicated():
    url = "https://www.linkedin.com/in/janedoe"
    fields = resolve("Jane Doe", "jane@example.com", url, "--linkedin", url)
    assert fields["websites"] == [url]


def test_stdin_text_plus_flags(monkeypatch):
    monkeypatch.setattr(jodie.input, "read_stdin", lambda: "Jane Doe\njane@example.com\nCEO\n")
    fields = resolve("--stdin", "--company", "Acme", "--phone", "4155550100")
    assert name_of(fields) == ("Jane", "Doe")
    assert fields["email"] == "jane@example.com"
    assert fields["job_title"] == "CEO"
    assert fields["company"] == "Acme"
    assert fields["phone"] == "4155550100"


def test_paste_text_plus_flags(monkeypatch):
    monkeypatch.setattr(jodie.input, "read_clipboard", lambda: "Jane Doe <jane@example.com>\nCEO")
    fields = resolve("--paste", "--title", "CTO", "--linkedin", "https://www.linkedin.com/in/janedoe")
    assert name_of(fields) == ("Jane", "Doe")
    assert fields["email"] == "jane@example.com"
    assert fields["job_title"] == "CTO"
    assert fields["websites"] == ["https://www.linkedin.com/in/janedoe"]


def test_text_plus_flags_dry_run_shows_both(capsys):
    out = dry_run(
        capsys, "jane@example.com", "Jane Doe", "CEO", "Acme",
        "--company", "Acme", "--websites", "https://example.com", "--dry-run",
    )
    for label, value in [
        ("First Name", "Jane"), ("Last Name", "Doe"), ("Email", "jane@example.com"),
        ("Title", "CEO"), ("Company", "Acme"), ("Websites", "https://example.com"),
    ]:
        assert any(label in line and value in line for line in out.splitlines()), (label, out)


# --- names (#5) -------------------------------------------------------------

THREE_PART = ("Ana", "Garcia Lopez")
PREFIXED = ("Jane", "Doe")


def _names_in_every_mode(monkeypatch, name, email):
    """Resolve the same name through auto, stdin, paste, --full-name and --explicit."""
    results = {"auto": name_of(resolve(name, email))}

    monkeypatch.setattr(jodie.input, "read_stdin", lambda: f"{name} {email}\n")
    results["stdin"] = name_of(resolve("--stdin"))

    monkeypatch.setattr(jodie.input, "read_clipboard", lambda: f"{name}\n{email}\n")
    results["paste"] = name_of(resolve("--paste"))

    results["full-name"] = name_of(resolve("--full-name", name, "--email", email))
    results["name-alias"] = name_of(resolve("--name", name, "--email", email))
    results["explicit"] = name_of(resolve("--explicit", email, name))
    return results


def test_three_part_name_keeps_every_token_in_every_mode(monkeypatch):
    results = _names_in_every_mode(monkeypatch, "Ana Garcia Lopez", "ana@example.com")
    assert results == dict.fromkeys(results, THREE_PART)


def test_prefix_and_suffix_handled_the_same_in_every_mode(monkeypatch):
    results = _names_in_every_mode(monkeypatch, "Dr. Jane Doe Jr.", "jane@example.com")
    assert results == dict.fromkeys(results, PREFIXED)


def test_two_part_name_unchanged_in_every_mode(monkeypatch):
    results = _names_in_every_mode(monkeypatch, "Ana Lopez", "ana@example.com")
    assert results == dict.fromkeys(results, ("Ana", "Lopez"))


def test_three_part_name_dry_run_auto_and_stdin(capsys, monkeypatch):
    auto = dry_run(capsys, "Ana Garcia Lopez", "ana@example.com", "--dry-run")
    monkeypatch.setattr("sys.stdin", io.StringIO("Ana Garcia Lopez ana@example.com\n"))
    stdin = dry_run(capsys, "--stdin", "--dry-run")
    full = dry_run(capsys, "--full-name", "Ana Garcia Lopez", "--email", "ana@example.com", "--dry-run")
    for out in (auto, stdin, full):
        assert "Garcia Lopez" in out


def test_first_and_last_flags_win_over_full_name():
    fields = resolve("--full-name", "Ana Garcia Lopez", "--first", "Ana Maria", "--email", "ana@example.com")
    assert name_of(fields) == ("Ana Maria", "Garcia Lopez")

    fields = resolve("--full-name", "Ana Garcia Lopez", "--last", "Lopez", "--email", "ana@example.com")
    assert name_of(fields) == ("Ana", "Lopez")


def test_full_name_overrides_name_parsed_from_text():
    fields = resolve("Jane Doe", "jane@example.com", "--full-name", "Ana Garcia Lopez")
    assert name_of(fields) == THREE_PART
    assert fields["email"] == "jane@example.com"


def test_no_duplicated_name_reparse_in_cli():
    source = inspect.getsource(cli)
    assert "HumanName" not in source


# --- --explicit is unchanged ------------------------------------------------

def test_explicit_mode_reads_only_positional_fields():
    fields = resolve("--explicit", "jane@example.com", "Jane Doe", "Acme", "CEO", "--company", "Other Co")
    assert fields == {
        "first_name": "Jane",
        "last_name": "Doe",
        "email": "jane@example.com",
        "phone": None,
        "job_title": "CEO",
        "company": "Acme",
        "websites": None,
        "note": None,
    }
