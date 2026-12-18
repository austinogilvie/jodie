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

    # The comma part joins the title: the company is the argument of its own.
    assert fields["job_title"] == "Director of Sales, EMEA"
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


def test_one_word_arguments_are_not_rejoined_into_a_company():
    # Only the name may be rebuilt from one-word arguments; "Labs" alone is
    # not a company name, so "Acme" is chosen and "Labs" dropped.
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", "Acme", "Labs", "VP Engineering"])

    assert fields["company"] == "Acme"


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
    # example.com has no registrable label (spec #15), so no company is inferred.
    assert fields["company"] is None


def test_single_string_head_of_with_work_domain():
    fields = parse_contact_fields("Jane Smith <jane@acme.example.com> Head of Product")

    assert fields["job_title"] == "Head of Product"
    assert fields["company"] == "Acme"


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


# --- One-word arguments, company-like arguments, competing titles -----------

def _both_orders(head, a, b):
    return [head + [a, b], head + [b, a]]


@pytest.mark.parametrize(
    "arguments", _both_orders(["Mark Chase", "mark@example.com"], "Chase", "Partner")
)
def test_one_word_title_and_company_stay_separate(arguments):
    fields = parse_contact_fields(arguments)

    assert (fields["first_name"], fields["last_name"]) == ("Mark", "Chase")
    assert fields["email"] == "mark@example.com"
    assert fields["job_title"] == "Partner"
    assert fields["company"] == "Chase"


@pytest.mark.parametrize(
    "arguments", _both_orders(["Jane Doe", "jane@example.com"], "Acme", "Berlin")
)
def test_one_word_leftovers_are_not_rejoined(arguments):
    fields = parse_contact_fields(arguments)

    assert (fields["first_name"], fields["last_name"]) == ("Jane", "Doe")
    assert fields["company"] in {"Acme", "Berlin"}
    assert " " not in fields["company"]


def test_first_one_word_leftover_is_the_company():
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", "Acme", "Berlin"])

    assert fields["company"] == "Acme"


@pytest.mark.parametrize(
    "arguments",
    [
        ["Jane", "Doe", "jane@example.com", "Acme", "VP Engineering"],
        ["jane@example.com", "Jane", "Doe", "VP Engineering", "Acme"],
    ],
)
def test_one_word_arguments_rejoin_only_into_the_name(arguments):
    fields = parse_contact_fields(arguments)

    assert (fields["first_name"], fields["last_name"]) == ("Jane", "Doe")
    assert fields["job_title"] == "VP Engineering"
    assert fields["company"] == "Acme"


def test_company_argument_is_not_split_into_title_and_company():
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", "Growth Marketing Partners"])

    assert (fields["first_name"], fields["last_name"]) == ("Jane", "Doe")
    assert fields["job_title"] is None
    assert fields["company"] == "Growth Marketing Partners"


@pytest.mark.parametrize(
    "arguments", _both_orders(["Jane Doe", "jane@example.com"], "President Foods", "Analyst")
)
def test_clean_title_argument_beats_seniority_led_company(arguments):
    fields = parse_contact_fields(arguments)

    assert (fields["first_name"], fields["last_name"]) == ("Jane", "Doe")
    assert fields["job_title"] == "Analyst"
    assert fields["company"] == "President Foods"


@pytest.mark.parametrize(
    "arguments", _both_orders(["Jane Doe", "jane@example.com"], "Head Start Labs", "Teacher")
)
def test_business_term_argument_does_not_donate_a_title(arguments):
    fields = parse_contact_fields(arguments)

    assert (fields["first_name"], fields["last_name"]) == ("Jane", "Doe")
    assert fields["job_title"] == "Teacher"
    assert fields["company"] == "Head Start Labs"


def test_business_term_argument_with_ambiguous_title_word_is_all_company():
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", "Head Start Labs"])

    assert fields["job_title"] is None
    assert fields["company"] == "Head Start Labs"


@pytest.mark.parametrize(
    ("segment", "title", "company"),
    [
        ("CEO Acme Inc", "CEO", "Acme Inc"),
        ("VP Engineering Acme Inc", "VP Engineering", "Acme Inc"),
    ],
)
def test_unambiguous_title_at_edge_of_company_argument(segment, title, company):
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", segment])

    assert fields["job_title"] == title
    assert fields["company"] == company


@pytest.mark.parametrize("word", ["Analyst", "Teacher", "Consultant", "Specialist", "Coordinator", "Associate"])
def test_title_vocabulary_includes_professional_roles(word):
    fields = parse_contact_fields(["Jane Doe", "jane@example.com", "Acme Labs", word])

    assert fields["job_title"] == word
    assert fields["company"] == "Acme Labs"


@pytest.mark.parametrize(
    ("arguments", "first", "last", "title", "company"),
    [
        (["Ana Garcia Lopez", "jane@example.com", "Acme", "VP Engineering"],
         "Ana", "Garcia Lopez", "VP Engineering", "Acme"),
        (["jane@example.com", "Ana Garcia Lopez", "VP Engineering", "Acme"],
         "Ana", "Garcia Lopez", "VP Engineering", "Acme"),
        (["Jane Doe", "jane@example.com", "Founder & CEO", "Acme"],
         "Jane", "Doe", "Founder & CEO", "Acme"),
        (["Jane Doe", "jane@example.com", "Chief People Officer", "People Inc"],
         "Jane", "Doe", "Chief People Officer", "People Inc"),
        (["Jane Doe", "jane@example.com", "Data Scientist", "Data Corp"],
         "Jane", "Doe", "Data Scientist", "Data Corp"),
        (["Jane Doe", "jane@example.com", "Designer", "Design Within Reach"],
         "Jane", "Doe", "Designer", "Design Within Reach"),
        (["Maria del Carmen Ruiz", "jane@example.com", "Managing Director", "Acme Capital Partners"],
         "Maria", "del Carmen Ruiz", "Managing Director", "Acme Capital Partners"),
    ],
)
def test_title_and_company_that_share_words(arguments, first, last, title, company):
    fields = parse_contact_fields(arguments)

    assert (fields["first_name"], fields["last_name"]) == (first, last)
    assert fields["job_title"] == title
    assert fields["company"] == company


@pytest.mark.parametrize(
    ("text", "title", "company"),
    [
        ("Jane Doe\nVP, Engineering | Acme Corp\njane@example.com", "VP, Engineering", "Acme Corp"),
        ("Jane Doe\nSenior Director of Sales, EMEA\nNorthwind Labs\njane@example.com",
         "Senior Director of Sales, EMEA", "Northwind Labs"),
    ],
)
def test_signature_title_lines_next_to_company(text, title, company):
    fields = parse_contact_fields(SignaturePreprocessor.preprocess(text))

    assert (fields["first_name"], fields["last_name"]) == ("Jane", "Doe")
    assert fields["job_title"] == title
    assert fields["company"] == company
