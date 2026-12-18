#!/usr/bin/env python3
"""Tests for required-field validation and save errors in ``jodie new`` (#2).

``Contact.save`` is mocked in every test, so nothing is written to
Contacts.app; the clipboard reader is replaced so it is never read.
"""
from unittest.mock import MagicMock

import pytest

import jodie.input
from jodie.cli import __main__ as cli
from jodie.contact import Contact

# The real save(), captured before the fixture below replaces it. It is only
# called on contacts missing required fields, so it raises before it reaches
# the Contacts store.
REAL_SAVE = Contact.save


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


def run(capsys, *argv):
    status = cli.main(["new", *argv])
    captured = capsys.readouterr()
    return status, captured.out, captured.err


def assert_clean_failure(status, out, err, message):
    assert status == 1
    assert err == f"jodie: {message}\n"
    assert "Traceback" not in out + err
    assert "Saving..." not in out


# --- Contact.missing_required_fields ----------------------------------------

@pytest.mark.parametrize("kwargs, missing", [
    ({}, ["first name", "last name", "an email or phone"]),
    ({"first_name": "Jane", "last_name": "Doe"}, ["an email or phone"]),
    ({"first_name": "Jane", "email": "jane@example.com"}, ["last name"]),
    ({"last_name": "Doe", "phone": "4155550100"}, ["first name"]),
    ({"first_name": "  ", "last_name": "Doe", "email": "jane@example.com"}, ["first name"]),
    ({"first_name": "Jane", "last_name": "Doe", "email": "jane@example.com"}, []),
    ({"first_name": "Jane", "last_name": "Doe", "phone": "4155550100"}, []),
])
def test_missing_required_fields(kwargs, missing):
    assert Contact(**kwargs).missing_required_fields() == missing


def test_save_still_raises_value_error_for_library_callers():
    with pytest.raises(ValueError, match="last name, an email or phone"):
        REAL_SAVE(Contact(first_name="Jane"))


@pytest.mark.parametrize("missing, text", [
    (["an email or phone"], "an email or phone"),
    (["first name", "last name"], "first name and last name"),
    (["first name", "last name", "an email or phone"], "first name, last name, and an email or phone"),
])
def test_format_missing(missing, text):
    assert cli.format_missing(missing) == text


# --- CLI: missing fields ----------------------------------------------------

def test_missing_everything_but_company_and_website(capsys, save):
    status, out, err = run(capsys, "--company", "Acme", "--websites", "https://example.com")
    assert_clean_failure(status, out, err, "cannot save: missing first name, last name, and an email or phone")
    save.assert_not_called()


def test_full_name_without_contact_method_reports_only_that(capsys, save):
    status, out, err = run(capsys, "--full-name", "Jane Doe", "--company", "Acme")
    assert_clean_failure(status, out, err, "cannot save: missing an email or phone")
    save.assert_not_called()


def test_missing_last_name_only(capsys, save):
    status, out, err = run(capsys, "--first", "Jane", "--email", "jane@example.com")
    assert_clean_failure(status, out, err, "cannot save: missing last name")
    save.assert_not_called()


def test_auto_mode_missing_contact_method(capsys, save):
    status, out, err = run(capsys, "Jane Doe", "Acme")
    assert_clean_failure(status, out, err, "cannot save: missing an email or phone")
    save.assert_not_called()


def test_dry_run_unchanged_when_fields_missing(capsys, save):
    status, out, err = run(capsys, "--company", "Acme", "--websites", "https://example.com", "--dry-run")
    assert status == 0
    assert err == ""
    assert "Contact Preview" in out
    assert "Acme" in out and "https://example.com" in out
    assert "Saving..." not in out
    save.assert_not_called()


# --- CLI: save outcome ------------------------------------------------------

def test_successful_save(capsys, save):
    save.side_effect = None
    save.return_value = True
    status, out, err = run(capsys, "Jane Doe", "jane@example.com", "--company", "Acme")
    assert status == 0
    assert err == ""
    assert out.startswith("Saving...\n")
    assert "Jane Doe" in out
    save.assert_called_once()


def test_rejected_save_is_one_line_error(capsys, save):
    save.side_effect = Exception(
        "Failed to save contact: Error Domain=CNErrorDomain Code=100\n\"Access Denied\""
    )
    status, out, err = run(capsys, "Jane Doe", "jane@example.com")
    assert status == 1
    assert err == 'jodie: cannot save: Failed to save contact: Error Domain=CNErrorDomain Code=100 "Access Denied"\n'
    assert err.count("\n") == 1
    assert "Traceback" not in out + err
    save.assert_called_once()


def test_unreadable_stdin_is_one_line_error(capsys, monkeypatch, save):
    def no_stdin():
        raise RuntimeError("No input provided via stdin")

    monkeypatch.setattr(jodie.input, "read_stdin", no_stdin)
    status, out, err = run(capsys, "--stdin")
    assert_clean_failure(status, out, err, "no input provided via stdin")
    save.assert_not_called()
