#!/usr/bin/env python3
"""Argument-aware extraction in the auto parser (spec #7, bugs #3 and #4).

When fields arrive as separate arguments, each field is taken from inside one
argument: titles such as "VP Engineering" stay whole, and the company comes
from a single leftover argument instead of concatenated residue.
"""

import pytest

from jodie.input import SignaturePreprocessor
from jodie.parsers import ParserPipeline, parse_contact_fields


EXPECTED_KEYS = {
    "first_name", "last_name", "email", "phone", "job_title", "company",
    "websites", "note",
}


# --- #4 + #3: title and company from separate arguments, either order -------

@pytest.mark.parametrize(
    "arguments",
    [
        ["Jane Doe", "jane@example.com", "Acme", "VP Engineering"],
        ["jane@example.com", "Jane Doe", "VP Engineering", "Acme"],
        ["Jane Doe", "jane@example.com", "VP Engineering", "Acme"],
        ["VP Engineering", "Acme", "Jane Doe", "jane@example.com"],
    ],
)
def test_title_and_company_arguments_in_any_order(arguments):
    fields = parse_contact_fields(arguments)

    assert fields["first_name"] == "Jane"
    assert fields["last_name"] == "Doe"
    assert fields["email"] == "jane@example.com"
    assert fields["job_title"] == "VP Engineering"
    assert fields["company"] == "Acme"


@pytest.mark.parametrize(
    "title",
    [
        "VP Engineering",
        "Director Product",
        "Head Engineering",
        "VP, Engineering",
        "SVP Engineering",
        "Vice President Engineering",
        "Senior VP Engineering",
        "VP Sales and Marketing",
        "Engineering Manager",
        "Chief Revenue Officer",
        "VP Customer Experience",
    ],
)
def test_title_argument_is_kept_whole(title):
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", "Acme", title])

    assert fields["job_title"] == title
    assert fields["company"] == "Acme"


@pytest.mark.parametrize("title", ["Head of Product", "VP of Engineering", "Director of Sales"])
def test_titles_with_of_are_unchanged(title):
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", "Acme", title])

    assert fields["job_title"] == title
    assert fields["company"] == "Acme"


def test_company_alone_is_unchanged():
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", "Acme"])

    assert fields["company"] == "Acme"
    assert fields["job_title"] is None


# --- A segment holding a title plus a name or company -----------------------

def test_name_and_title_in_one_argument():
    fields = parse_contact_fields(["Jane Doe, VP Engineering", "jane@example.com", "Acme"])

    assert fields["first_name"] == "Jane"
    assert fields["last_name"] == "Doe"
    assert fields["job_title"] == "VP Engineering"
    assert fields["company"] == "Acme"


def test_name_and_title_without_separator_keeps_name():
    fields = parse_contact_fields(["Jane Doe VP Engineering", "jane@example.com", "Acme"])

    assert (fields["first_name"], fields["last_name"]) == ("Jane", "Doe")
    assert fields["job_title"] == "VP Engineering"


def test_trailing_title_does_not_swallow_name():
    fields = parse_contact_fields(["Jane Doe CEO", "jane@example.com", "Acme"])

    assert (fields["first_name"], fields["last_name"]) == ("Jane", "Doe")
    assert fields["job_title"] == "CEO"
    assert fields["company"] == "Acme"


@pytest.mark.parametrize(
    "segment",
    ["VP Engineering at Acme", "VP Engineering, Acme", "VP Engineering | Acme", "VP Engineering - Acme"],
)
def test_title_and_company_in_one_argument(segment):
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", segment])

    assert fields["job_title"] == "VP Engineering"
    assert fields["company"] == "Acme"


def test_title_of_company_in_one_argument():
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", "CEO of Acme"])

    assert fields["job_title"] == "CEO"
    assert fields["company"] == "Acme"


def test_comma_separated_compound_title_then_company():
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", "Co-founder, CEO, Acme"])

    assert fields["job_title"] == "Co-founder, CEO"
    assert fields["company"] == "Acme"


def test_short_title_does_not_absorb_company_in_same_argument():
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", "CEO Acme"])

    assert fields["job_title"] == "CEO"
    assert fields["company"] == "Acme"


# --- #4: company comes from exactly one leftover argument -------------------

def test_other_leftover_arguments_are_dropped_not_appended():
    fields = parse_contact_fields(
        ["Jane Doe", "jane@example.com", "Acme", "VP Engineering", "Springfield Office"]
    )

    assert fields["company"] == "Acme"


def test_untouched_argument_preferred_over_leftover_of_title_argument():
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", "Director of Sales, EMEA", "Acme"])

    assert fields["job_title"] == "Director of Sales"
    assert fields["company"] == "Acme"


def test_argument_matching_email_domain_preferred():
    fields = parse_contact_fields(
        ["Jane Doe", "jane@acme.com", "VP Engineering", "Springfield Office", "Acme"]
    )

    assert fields["company"] == "Acme"


def test_argument_matching_website_domain_preferred():
    fields = parse_contact_fields(
        ["Jane Doe", "Springfield Office", "Acme", "https://www.acme.com"]
    )

    assert fields["company"] == "Acme"


def test_argument_with_business_term_preferred():
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", "Springfield Office", "Acme Labs"])

    assert fields["company"] == "Acme Labs"


def test_email_domain_fallback_is_unchanged():
    fields = parse_contact_fields(["Jane Doe", "jane@acme.com", "VP Engineering"])

    assert fields["job_title"] == "VP Engineering"
    assert fields["company"] == "Acme"


def test_no_company_from_webmail_domain():
    fields = parse_contact_fields(["Jane Doe", "jane@gmail.com", "Product Designer"])

    assert fields["job_title"] == "Product Designer"
    assert fields["company"] is None


# --- Unquoted shell words ----------------------------------------------------

def test_unquoted_name_with_quoted_title():
    # jodie new Jane Doe jane@example.com Acme "VP Engineering"
    fields = parse_contact_fields(["Jane", "Doe", "jane@example.com", "Acme", "VP Engineering"])

    assert (fields["first_name"], fields["last_name"]) == ("Jane", "Doe")
    assert fields["job_title"] == "VP Engineering"
    assert fields["company"] == "Acme"


def test_unquoted_words_rejoin_into_one_company():
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", "Acme", "Labs", "VP Engineering"])

    assert fields["company"] == "Acme Labs"


# --- Single-string input -----------------------------------------------------

@pytest.mark.parametrize(
    ("text", "title"),
    [
        ("Jane Doe jane@example.com VP Engineering Acme", "VP Engineering"),
        ("Jane Doe jane@example.com Director Product Acme", "Director Product"),
        ("Jane Doe jane@example.com Head Engineering Acme", "Head Engineering"),
        ("Jane Doe jane@example.com VP, Engineering Acme", "VP, Engineering"),
        ("Jane Doe jane@example.com SVP Customer Success Acme", "SVP Customer Success"),
    ],
)
def test_single_string_seniority_function_title(text, title):
    fields = parse_contact_fields([text])

    assert (fields["first_name"], fields["last_name"]) == ("Jane", "Doe")
    assert fields["job_title"] == title
    assert fields["company"] == "Acme"


def test_single_string_company_unchanged():
    fields = parse_contact_fields(["Jane Doe jane@example.com Founder Acme Labs"])

    assert fields["job_title"] == "Founder"
    assert fields["company"] == "Acme Labs"


def test_single_string_head_of_unchanged():
    fields = parse_contact_fields("Jane Smith <jane@example.com> Head of Product")

    assert fields["job_title"] == "Head of Product"
    assert fields["company"] == "Example"


# --- Pasted signatures (one segment per line) --------------------------------

def test_signature_block_one_field_per_line():
    text = "\n".join([
        "Jane Doe",
        "VP Engineering",
        "Acme Inc",
        "jane@acme.com",
        "+1 415 555 0100",
        "https://www.acme.com",
    ])
    fields = parse_contact_fields(SignaturePreprocessor.preprocess(text))

    assert (fields["first_name"], fields["last_name"]) == ("Jane", "Doe")
    assert fields["job_title"] == "VP Engineering"
    assert fields["company"] == "Acme Inc"
    assert fields["email"] == "jane@acme.com"
    assert fields["phone"] == "4155550100"
    assert fields["websites"] == ["https://www.acme.com"]


def test_signature_with_signoff_and_labels():
    text = "\n".join([
        "Thanks,",
        "Jane Doe",
        "VP Engineering | Acme",
        "M: 415-555-0100",
        "jane@example.com",
    ])
    fields = parse_contact_fields(SignaturePreprocessor.preprocess(text))

    assert (fields["first_name"], fields["last_name"]) == ("Jane", "Doe")
    assert fields["job_title"] == "VP Engineering"
    assert fields["company"] == "Acme"
    assert fields["phone"] == "4155550100"


def test_signature_title_line_with_company():
    text = "Best,\nJane Doe\nFounder, Acme Labs\njane@acme.com"
    fields = parse_contact_fields(SignaturePreprocessor.preprocess(text))

    assert (fields["first_name"], fields["last_name"]) == ("Jane", "Doe")
    assert fields["job_title"] == "Founder"
    assert fields["company"] == "Acme Labs"


def test_signature_name_and_title_on_one_line(sample_signatures):
    sample = sample_signatures[0]
    fields = parse_contact_fields(SignaturePreprocessor.preprocess(sample["input"]))

    for key, value in sample["expected"].items():
        assert fields[key] == value


def test_signature_with_address_line():
    text = "Jane Doe\nSenior Software Engineer\nAcme Technologies\n123 Main Street, Springfield\njane@example.com"
    fields = parse_contact_fields(SignaturePreprocessor.preprocess(text))

    assert (fields["first_name"], fields["last_name"]) == ("Jane", "Doe")
    assert fields["job_title"] == "Senior Software Engineer"
    assert fields["company"] == "Acme Technologies"


# --- Return shape --------------------------------------------------------------

def test_return_shape_unchanged():
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", "Acme", "VP Engineering"])

    assert set(fields) == EXPECTED_KEYS
    assert fields["websites"] == []


def test_pipeline_uses_segment_aware_extraction():
    results = ParserPipeline.parse(["Jane Doe", "jane@example.com", "Acme", "VP Engineering"])
    fields = ParserPipeline.to_dict(results)

    assert fields["job_title"] == "VP Engineering"
    assert fields["company"] == "Acme"
