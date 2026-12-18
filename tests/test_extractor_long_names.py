#!/usr/bin/env python3
"""Long names in auto mode (#12).

Only name words count toward the name-length limit: lowercase particles and
the honorifics and suffixes HumanName strips do not. The first name holds
exactly one name and every other name word goes to the last name.
"""

import pytest

from jodie.parsers import NameParser, parse_contact_fields


LONG_NAMES = [
    ("Ana Garcia Lopez", "Ana", "Garcia Lopez"),
    ("Daniel van Horn Bell", "Daniel", "van Horn Bell"),
    ("Maria del Carmen Ruiz", "Maria", "del Carmen Ruiz"),
    ("Jean-Luc Marc Olivier Petit", "Jean-Luc", "Marc Olivier Petit"),
    ("Jan de la Cruz Silva", "Jan", "de la Cruz Silva"),
    ("Dr. Jane Q Public Jr.", "Jane", "Q Public"),
    ("Luis Miguel Santos de Oliveira", "Luis", "Miguel Santos de Oliveira"),
]


def _orders(name):
    return [
        ["jane@example.com", name, "Acme"],
        [name, "jane@example.com", "Acme"],
        ["Acme", name, "jane@example.com"],
        [name, "jane@example.com", "Acme", "VP Engineering"],
        ["Acme", "VP Engineering", name, "jane@example.com"],
    ]


@pytest.mark.parametrize(
    ("arguments", "first", "last"),
    [
        (arguments, first, last)
        for name, first, last in LONG_NAMES
        for arguments in _orders(name)
    ],
)
def test_long_name_in_auto_mode(arguments, first, last):
    fields = parse_contact_fields(arguments)

    assert fields["first_name"] == first
    assert len(fields["first_name"].split()) == 1
    assert fields["last_name"] == last
    assert fields["company"] == "Acme"
    assert fields["email"] == "jane@example.com"


@pytest.mark.parametrize(("name", "first", "last"), LONG_NAMES)
def test_long_name_without_company_argument(name, first, last):
    fields = parse_contact_fields([name, "jane@example.com"])

    assert (fields["first_name"], fields["last_name"]) == (first, last)
    # example.com is a reserved domain with no registrable label (spec #15):
    # nothing is inferred from it. A work domain still gives the company.
    assert fields["company"] is None
    assert parse_contact_fields([name, "jane@acme.example.com"])["company"] == "Acme"


@pytest.mark.parametrize(("name", "first", "last"), LONG_NAMES)
def test_long_name_before_email_in_one_string(name, first, last):
    fields = parse_contact_fields(f"{name} <jane@example.com>")

    assert (fields["first_name"], fields["last_name"]) == (first, last)


@pytest.mark.parametrize(("name", "first", "last"), LONG_NAMES)
def test_name_parser_first_name_is_one_word(name, first, last):
    # NameParser is also what --full-name uses.
    assert NameParser.parse(name) == (first, last)


def test_name_parser_moves_extra_first_words_to_last_name():
    first, last = NameParser.parse("Jane and John Doe")

    assert first == "Jane"
    assert last == "and John Doe"


@pytest.mark.parametrize(
    "arguments",
    [
        ["jane@example.com", "Acme Capital Partners"],
        ["Acme Capital Partners", "jane@example.com"],
    ],
)
def test_company_is_not_taken_for_a_name(arguments):
    fields = parse_contact_fields(arguments)

    assert fields["first_name"] is None
    assert fields["company"] == "Acme Capital Partners"


def test_company_and_long_name_arguments():
    fields = parse_contact_fields(["Acme Capital Partners", "Jan de la Cruz Silva", "jane@example.com"])

    assert (fields["first_name"], fields["last_name"]) == ("Jan", "de la Cruz Silva")
    assert fields["company"] == "Acme Capital Partners"


def test_surname_that_is_a_title_word_stays_in_the_name():
    fields = parse_contact_fields(["Daniel Lead", "jane@example.com", "Acme", "CTO"])

    assert (fields["first_name"], fields["last_name"]) == ("Daniel", "Lead")
    assert fields["job_title"] == "CTO"
    assert fields["company"] == "Acme"


def test_free_text_with_title_words_is_not_a_long_name():
    # Five words before the email, but "Founder" is a title: not a name.
    fields = parse_contact_fields(["Jane Doe Founder Acme Labs jane@example.com"])

    assert fields["job_title"] == "Founder"
    assert fields["first_name"] == "Jane"


def test_more_than_five_name_words_is_not_a_name():
    fields = parse_contact_fields(["Ana Bea Cruz Dana Eve Faye", "jane@example.com", "Acme"])

    assert fields["first_name"] != "Ana"
