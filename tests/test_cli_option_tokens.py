#!/usr/bin/env python3
"""Tests for rejecting option-like tokens in contact text and flag values (#16).

docopt treats ``--`` as the end of options, so ``--dry-run`` after it used to
become contact text and the contact was saved. ``Contact.save`` is mocked in
every test, so nothing is written to Contacts.app; the clipboard reader is
replaced so it is never read.
"""
import io
from unittest.mock import MagicMock

import pytest

import jodie.input
from jodie.cli import __main__ as cli
from jodie.contact import Contact


@pytest.fixture(autouse=True)
def save(monkeypatch):
    """Replace Contact.save; by default any call fails the test."""
    mock = MagicMock(side_effect=AssertionError("save() should not be called"))
    monkeypatch.setattr(Contact, "save", mock)
    monkeypatch.setattr(
        jodie.input, "read_clipboard",
        MagicMock(side_effect=AssertionError("real clipboard read")),
    )
    return mock


@pytest.fixture
def save_succeeds(save):
    save.side_effect = None
    save.return_value = True
    return save


def run(capsys, *argv):
    status = cli.main(["new", *argv])
    captured = capsys.readouterr()
    return status, captured.out, captured.err


def assert_rejected(status, out, err, token):
    assert status == 1
    assert err.startswith("jodie: ")
    assert err.count("\n") == 1 and err.endswith("\n")
    assert token in err
    assert "nothing was saved" in err
    assert "Traceback" not in out + err
    assert "Saving..." not in out
    assert "Contact Preview" not in out


# --- the commands from the issue --------------------------------------------

@pytest.mark.parametrize("dry_run", [True, False], ids=["dry-run", "no-dry-run"])
def test_double_dash_in_text_is_rejected(capsys, save_succeeds, dry_run):
    argv = ["Jane", "Doe", "--", "Acme", "jane@example.com"] + (["--dry-run"] if dry_run else [])
    status, out, err = run(capsys, *argv)
    assert_rejected(status, out, err, "'--'")
    assert err == "jodie: '--' is not allowed in contact text; nothing was saved\n"
    save_succeeds.assert_not_called()


@pytest.mark.parametrize("dry_run", [True, False], ids=["dry-run", "no-dry-run"])
def test_flag_value_that_is_an_option_is_rejected(capsys, save_succeeds, dry_run):
    # With --dry-run, --last swallows it as its value; without, --email does.
    argv = ["--full-name", "Jane Doe", "--last"] + (["--dry-run"] if dry_run else []) + ["--email", "jane@example.com"]
    status, out, err = run(capsys, *argv)
    if dry_run:
        assert err == "jodie: --last needs a value but got the option '--dry-run'; nothing was saved\n"
    else:
        assert err == "jodie: --last needs a value but got the option '--email'; nothing was saved\n"
    assert_rejected(status, out, err, "--last")
    save_succeeds.assert_not_called()


# --- option-like tokens in TEXT ---------------------------------------------

@pytest.mark.parametrize("argv, token", [
    (["--", "Jane", "Doe", "jane@example.com"], "'--'"),
    (["Jane", "Doe", "jane@example.com", "--"], "'--'"),
    (["Jane", "Doe", "jane@example.com", "--dry-run", "--"], "'--'"),
    (["Jane", "Doe", "--", "--company", "Acme", "jane@example.com"], "'--'"),
    (["Jane", "Doe", "--", "--family-name", "Doe", "jane@example.com"], "'--'"),
])
def test_double_dash_anywhere_in_text_is_rejected(capsys, save_succeeds, argv, token):
    status, out, err = run(capsys, *argv)
    assert_rejected(status, out, err, token)
    save_succeeds.assert_not_called()


@pytest.mark.parametrize("token", ["--dry-run", "--company", "--company=Acme", "-D", "-x"])
def test_option_like_token_in_text_is_rejected(capsys, save_succeeds, monkeypatch, token):
    # docopt only lets such a token reach TEXT after '--'; check the guard on
    # its own by handing main() a parsed result that contains it.
    real_docopt = cli.docopt

    def docopt_with_token(*a, **kw):
        args = real_docopt(*a, **kw)
        args["TEXT"] = args["TEXT"] + [token]
        return args

    monkeypatch.setattr(cli, "docopt", docopt_with_token)
    status, out, err = run(capsys, "Jane", "Doe", "jane@example.com")
    assert err == f"jodie: '{token}' looks like an option, not contact text; nothing was saved\n"
    assert_rejected(status, out, err, token)
    save_succeeds.assert_not_called()


def test_explicit_positionals_after_double_dash_are_rejected(capsys, save_succeeds):
    status, out, err = run(capsys, "--explicit", "jane@example.com", "Jane Doe", "--", "--dry-run")
    assert_rejected(status, out, err, "'--'")
    save_succeeds.assert_not_called()


# --- option-like flag values ------------------------------------------------

@pytest.mark.parametrize("argv, flag, value", [
    (["Jane", "Doe", "jane@example.com", "--company", "--dry-run"], "--company", "--dry-run"),
    (["Jane", "Doe", "jane@example.com", "--company", "-D"], "--company", "-D"),
    (["Jane", "Doe", "jane@example.com", "-C", "--dry-run"], "--company", "--dry-run"),
    (["Jane", "Doe", "jane@example.com", "--company=--dry-run"], "--company", "--dry-run"),
    (["Jane", "Doe", "--email", "--"], "--email", "--"),
    (["Jane", "Doe", "jane@example.com", "--last-name", "--dry-run"], "--last-name", "--dry-run"),
    (["Jane", "Doe", "jane@example.com", "--title", "--company"], "--title", "--company"),
    (["Jane", "Doe", "jane@example.com", "--websites", "--dry-run"], "--websites", "--dry-run"),
    (["Jane", "Doe", "jane@example.com", "--linkedin", "--dry-run"], "--linkedin", "--dry-run"),
])
def test_option_as_flag_value_is_rejected(capsys, save_succeeds, argv, flag, value):
    status, out, err = run(capsys, *argv)
    assert err == f"jodie: {flag} needs a value but got the option '{value}'; nothing was saved\n"
    assert_rejected(status, out, err, flag)
    save_succeeds.assert_not_called()


@pytest.mark.parametrize("token", ["--dry-run", "--last=Doe", "-D", "-x", "--", "Jean-Luc"])
def test_looks_like_option(token):
    assert cli.looks_like_option(token) is (token != "Jean-Luc")


@pytest.mark.parametrize("token", ["-", "-555", "Jean-Luc", "Co-founder", "555-123-4567", "+1-555-123-4567", ""])
def test_does_not_look_like_option(token):
    assert not cli.looks_like_option(token)


# --- ordinary hyphens are unaffected ----------------------------------------

def test_hyphenated_text_still_saves(capsys, save_succeeds):
    status, out, err = run(
        capsys, "Jean-Luc", "Picard", "Co-founder", "jean-luc@example.com", "555-123-4567",
    )
    assert status == 0, err
    assert err == ""
    assert "Jean-Luc" in out
    save_succeeds.assert_called_once()


def test_hyphenated_text_dry_run(capsys, save):
    status, out, err = run(capsys, "Jean-Luc", "Picard", "jean-luc@example.com", "+1-555-123-4567", "--dry-run")
    assert status == 0, err
    assert err == ""
    assert "Contact Preview" in out
    assert "Jean-Luc" in out
    save.assert_not_called()


def test_hyphenated_flag_values_still_save(capsys, save_succeeds):
    status, out, err = run(
        capsys,
        "--first", "Jean-Luc", "--last", "Picard", "--title", "Co-founder",
        "--phone", "+1-555-123-4567", "--email", "jean-luc@example.com",
    )
    assert status == 0, err
    assert err == ""
    save_succeeds.assert_called_once()


def test_lone_dash_in_text_is_allowed(capsys, save):
    status, out, err = run(capsys, "Jane", "Doe", "-", "Acme", "jane@example.com", "--dry-run")
    assert status == 0, err
    assert err == ""
    assert "Contact Preview" in out
    save.assert_not_called()


# --- stdin text is not checked ----------------------------------------------

SIGNATURE = """\
Thanks,
--
Jane Doe
Co-founder, Acme
jane@example.com
555-123-4567
"""


def test_stdin_signature_with_double_dash_line_dry_run(capsys, monkeypatch, save):
    monkeypatch.setattr(jodie.input, "read_stdin", lambda: SIGNATURE)
    status, out, err = run(capsys, "--stdin", "--dry-run")
    assert status == 0, err
    assert err == ""
    assert "Contact Preview" in out
    assert "jane@example.com" in out
    save.assert_not_called()


def test_stdin_signature_with_double_dash_line_saves(capsys, monkeypatch, save_succeeds):
    monkeypatch.setattr("sys.stdin", io.StringIO(SIGNATURE))
    status, out, err = run(capsys, "--stdin")
    assert status == 0, err
    assert err == ""
    assert out.startswith("Saving...\n")
    assert "Jane Doe" in out and "jane@example.com" in out
    save_succeeds.assert_called_once()
