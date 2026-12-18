#!/usr/bin/env python3
"""The interpreter for contact text (spec #15, task #18).

Parser-level acceptance criteria of the spec, tested through ``parse_contact``.
Every person, company and address is made up. The given-names list is
replaced by a small file for every test, so nothing here depends on the
system list.
"""

import dataclasses
import itertools
import time

import pytest

from jodie.parsers import evidence, extractor, interpreter, parse_contact_fields
from jodie.parsers.interpreter import (
    Constraints,
    Evidence,
    ParseOutcome,
    Reading,
    TIER_NAMES,
    TWO_WORD_DEFAULT,
    Tiers,
    fragments,
    parse_contact,
    rank_readings,
)

GIVEN_NAMES = ["Jane", "Karen", "Maria", "Mary", "Jan", "Daniel", "Felix"]


def use_names(monkeypatch, tmp_path, names):
    path = tmp_path / f"names-{len(names)}"
    path.write_text("".join(f"{name}\n" for name in names), encoding="utf-8")
    monkeypatch.setattr(evidence, "PROPERNAMES_PATH", str(path))


@pytest.fixture(autouse=True)
def names_list(monkeypatch, tmp_path):
    use_names(monkeypatch, tmp_path, GIVEN_NAMES)


def person(outcome):
    return outcome.best.fields["first_name"], outcome.best.fields["last_name"]


def contact(reading):
    fields = reading.fields
    return fields["first_name"], fields["last_name"], fields["company"]


def kinds(outcome, field):
    return [e.kind for e in outcome.best.evidence if e.field == field]


def orders(*arguments):
    return [list(order) for order in itertools.permutations(arguments)]


# --- what the parser returns (section 7) -------------------------------------

def test_dataclasses_match_the_spec():
    assert [f.name for f in dataclasses.fields(Evidence)] == ["field", "kind", "detail"]
    assert [f.name for f in dataclasses.fields(Reading)] == ["fields", "evidence", "ignored"]
    assert [f.name for f in dataclasses.fields(ParseOutcome)] == ["best", "alternatives", "candidates"]
    with pytest.raises(dataclasses.FrozenInstanceError):
        Evidence("company", "flag", "x").kind = "domain"


def test_outcome_shape_and_wrapper():
    arguments = ["Jane Doe", "jane@acme.example.com", "Acme", "VP Engineering"]
    outcome = parse_contact(arguments)

    assert isinstance(outcome, ParseOutcome)
    assert set(outcome.best.fields) == {
        "first_name", "last_name", "email", "phone", "job_title", "company",
        "websites", "note",
    }
    assert outcome.alternatives == []
    assert outcome.candidates == {}
    assert outcome.choices == [outcome.best]
    assert not outcome.is_ambiguous
    assert all(isinstance(e, Evidence) for e in outcome.best.evidence)
    assert parse_contact_fields(arguments) == outcome.best.fields


def test_empty_input():
    fields = parse_contact([]).best.fields
    assert fields["websites"] == []
    assert all(value is None for key, value in fields.items() if key != "websites")
    assert parse_contact(None).best.fields == fields


def test_old_parse_paths_are_gone():
    for module in (extractor, interpreter):
        assert not hasattr(module, "_parse_free_text")
        assert not hasattr(module, "_parse_segmented")


def test_constraints_coerce():
    constraints = Constraints.coerce({"title": "CEO", "company": "  ", "websites": ["https://example.com"]})
    assert constraints == Constraints(job_title="CEO", websites=("https://example.com",))
    assert Constraints.coerce(None) == Constraints()
    assert Constraints.coerce(constraints) is constraints
    with pytest.raises(TypeError):
        Constraints.coerce({"nickname": "JD"})


# --- fragments (section 1) -----------------------------------------------------

def test_fragments_record_source_and_separator():
    found = fragments(["Jane Doe, Acme | Berlin", "Tax Associate at Globex jane@example.com Initech", "a\nb"])
    assert [(f.text, f.source, f.separator) for f in found] == [
        ("Jane Doe", 0, "argument"),
        ("Acme", 0, "comma"),
        ("Berlin", 0, "pipe"),
        ("Tax Associate", 1, "argument"),
        ("Globex", 1, "at"),
        ("Initech", 1, "cut"),
        ("a", 2, "argument"),
        ("b", 3, "line"),
    ]
    assert [f.whole for f in found] == [False] * 6 + [True, True]


def test_one_multi_line_argument_reads_like_separate_arguments():
    lines = ["Jane Doe", "VP Engineering", "Acme Inc", "jane@acme.example.com", "+1 415 555 0100"]
    assert parse_contact("\n".join(lines)).best.fields == parse_contact(lines).best.fields
    fields = parse_contact("\n".join(lines)).best.fields
    assert (fields["first_name"], fields["last_name"]) == ("Jane", "Doe")
    assert fields["job_title"] == "VP Engineering"
    assert fields["company"] == "Acme Inc"
    assert fields["phone"] == "4155550100"


def test_legal_form_after_a_comma_stays_with_the_company():
    fields = parse_contact(["Jane Doe", "jane@gmail.com", "Acme Services, LLC"]).best.fields
    assert fields["company"] == "Acme Services, LLC"


def test_family_comma_given_in_one_argument():
    assert person(parse_contact(["Doe, Jane", "jane@gmail.com"])) == ("Jane", "Doe")


# --- Karen / Jacobsen / Acme in all 24 orders ------------------------------------

@pytest.mark.parametrize("arguments", orders("Karen", "Jacobsen", "Acme", "karen.jacobsen@gmail.com"))
def test_full_handle_gives_the_same_contact_in_every_order(arguments):
    outcome = parse_contact(arguments)

    assert contact(outcome.best) == ("Karen", "Jacobsen", "Acme")
    assert outcome.alternatives == []
    assert "handle_full" in kinds(outcome, "first_name")
    assert outcome.best.ignored == []


@pytest.mark.parametrize("arguments", orders("Karen", "Jacobsen", "Acme", "jacobsenk28@gmail.com"))
def test_handle_that_fits_both_orders_follows_the_typed_order(arguments):
    outcome = parse_contact(arguments)
    first, last, company = contact(outcome.best)
    typed_first = next(word for word in arguments if word in ("Karen", "Jacobsen"))

    assert {first, last} == {"Karen", "Jacobsen"}
    assert first == typed_first
    assert company == "Acme"
    assert outcome.alternatives == []
    reasons = [e for e in outcome.best.evidence if e.field == "first_name" and e.kind == "grouping"]
    assert reasons and reasons[0].detail == f"jacobsenk28 fits both orders; {typed_first} was typed first"


def test_one_alignment_fixes_the_given_name_against_the_typed_order():
    outcome = parse_contact(["Doe", "Acme", "Jane", "jdoe@gmail.com"])
    assert contact(outcome.best) == ("Jane", "Doe", "Acme")
    assert Evidence("first_name", "handle_full", "jdoe = J + Doe") in outcome.best.evidence


@pytest.mark.parametrize("arguments", orders("Noah", "Bennett", "Initech", "noah@initech.example"))
def test_unquoted_name_with_company_matching_the_domain(arguments):
    first, last, company = contact(parse_contact(arguments).best)
    assert {first, last} == {"Noah", "Bennett"}
    assert company == "Initech"


def test_three_unquoted_name_words_explained_by_the_handle():
    outcome = parse_contact(["Ana", "Garcia", "Lopez", "Acme", "ana.garcia.lopez@gmail.com"])
    assert contact(outcome.best) == ("Ana", "Garcia Lopez", "Acme")


# --- whole-name handle outranks one-word handle ----------------------------------

@pytest.mark.parametrize("arguments", orders("Jane Doe", "Jane", "jane@acme.example.com"))
def test_person_is_jane_doe_with_a_company_fragment_jane(arguments):
    outcome = parse_contact(arguments)
    assert contact(outcome.best) == ("Jane", "Doe", "Jane")
    assert outcome.alternatives == []


# --- the failures table ----------------------------------------------------------

@pytest.mark.parametrize("arguments", orders("jane.doe@acme.example.com", "Jane", "Doe"))
def test_failure_unquoted_name_after_the_email(arguments):
    assert contact(parse_contact(arguments).best) == ("Jane", "Doe", "Acme")


@pytest.mark.parametrize("arguments", orders(
    "Head of Corporate Development & Strategic Partnerships", "Jane Doe",
    "jane.doe@acme.example.com", "Acme",
))
def test_failure_long_title_with_ampersand(arguments):
    outcome = parse_contact(arguments)
    assert contact(outcome.best) == ("Jane", "Doe", "Acme")
    assert outcome.best.fields["job_title"] == "Head of Corporate Development & Strategic Partnerships"
    assert outcome.best.ignored == []


@pytest.mark.parametrize("arguments", orders("Jane Doe", "Tax Associate at Acme"))
def test_failure_title_at_company(arguments):
    outcome = parse_contact(arguments)
    assert contact(outcome.best) == ("Jane", "Doe", "Acme")
    assert outcome.best.fields["job_title"] == "Tax Associate"
    assert Evidence("company", "grouping", "introduced by 'at'") in outcome.best.evidence


def test_failure_title_only_free_text():
    fields = parse_contact(["VP Engineering jane@acme.example.com"]).best.fields
    assert (fields["first_name"], fields["last_name"]) == (None, None)
    assert fields["job_title"] == "VP Engineering"
    assert fields["company"] == "Acme"
    assert fields["email"] == "jane@acme.example.com"


@pytest.mark.parametrize("arguments", orders("Jan", "de la Cruz Silva", "jan@example.com"))
def test_failure_given_name_does_not_become_the_company(arguments):
    assert contact(parse_contact(arguments).best) == ("Jan", "de la Cruz Silva", None)


def test_failure_last_flag_keeps_del_carmen():
    outcome = parse_contact(["Maria del Carmen"], {"last_name": "Ruiz"})
    assert person(outcome) == ("Maria del Carmen", "Ruiz")


@pytest.mark.parametrize("arguments", orders("Jane Doe", "jane@mail.acme.co.uk"))
def test_failure_subdomain_is_not_the_company(arguments):
    assert contact(parse_contact(arguments).best) == ("Jane", "Doe", "Acme")


@pytest.mark.parametrize("arguments", orders("Jane Doe", "me@janedoe.example"))
def test_failure_personal_domain_is_not_an_employer(arguments):
    assert contact(parse_contact(arguments).best) == ("Jane", "Doe", None)


# --- grouping --------------------------------------------------------------------

@pytest.mark.parametrize(("arguments", "expected"), [
    (["Jan", "de la Cruz Silva"], ("Jan", "de la Cruz Silva", None)),
    (["Ana", "Garcia Lopez"], ("Ana", "Garcia Lopez", None)),
    (["Jan", "de la Cruz Silva", "jan@gmail.com"], ("Jan", "de la Cruz Silva", None)),
    (["Ana", "Garcia Lopez", "ana@gmail.com"], ("Ana", "Garcia Lopez", None)),
    (["Ana", "Garcia Lopez", "Acme", "x@gmail.com"], ("Ana", "Garcia Lopez", "Acme")),
])
def test_given_and_family_as_grouped(arguments, expected):
    outcome = parse_contact(arguments)
    assert contact(outcome.best) == expected
    assert outcome.alternatives == []


def test_grouping_reason_is_recorded():
    outcome = parse_contact(["Ana", "Garcia Lopez"])
    assert Evidence(
        "last_name", "grouping", "one-word argument, then a name argument: given, then family"
    ) in outcome.best.evidence


@pytest.mark.parametrize("arguments", orders("Ana", "Garcia Lopez", "ana@globex.example.com"))
def test_handle_names_the_given_fragment_in_any_order(arguments):
    assert contact(parse_contact(arguments).best) == ("Ana", "Garcia Lopez", "Globex")


def test_one_word_argument_after_another_is_not_a_given_name():
    # "Doe" ends the unquoted name; it does not start "Doe Acme Rockets".
    outcome = parse_contact(["Jane", "Doe", "Acme Rockets", "x@gmail.com"])
    assert contact(outcome.best) == ("Jane", "Doe", "Acme Rockets")


def test_long_name_fragment_is_not_a_family_name_for_a_stray_word():
    outcome = parse_contact(["Acme", "Ana Garcia Lopez", "x@gmail.com"])
    assert contact(outcome.best) == ("Ana", "Garcia Lopez", "Acme")


# --- ordinary input is not ambiguous ----------------------------------------------

@pytest.mark.parametrize("arguments", orders("Jane Doe", "Acme", "jane@gmail.com"))
def test_two_word_name_and_one_leftover_is_not_ambiguous(arguments):
    outcome = parse_contact(arguments)
    assert contact(outcome.best) == ("Jane", "Doe", "Acme")
    assert outcome.alternatives == []
    assert outcome.best.ignored == []


@pytest.mark.parametrize("arguments", [
    ["Jane Doe", "Acme"],
    ["Jane Doe", "jane@example.com", "Acme", "Berlin"],
    ["Jane Doe", "Mark Chase", "x@gmail.com"],
    ["Jane", "Doe", "Acme", "x@gmail.com"],
    ["Ana Garcia Lopez", "Acme", "x@gmail.com"],
    ["Maria del Carmen Ruiz", "Acme", "maria@gmail.com"],
    ["Daniel van Horn", "Acme", "dvanhorn@gmail.com"],
    ["Daniel van Horn", "Acme", "daniel@acme.example.com"],
    ["Jane Doe", "jane@example.com", "Director of Sales, EMEA", "Acme"],
    ["Jane Doe", "VP Engineering", "Analyst", "Acme"],
    ["x@gmail.com", "Acme"],
])
def test_ordinary_shapes_raise_no_ambiguity(arguments):
    assert parse_contact(arguments).alternatives == []


def test_leftovers_that_fill_the_same_role_follow_the_typed_order():
    outcome = parse_contact(["Jane Doe", "jane@example.com", "Acme", "Berlin"])
    assert outcome.best.fields["company"] == "Acme"
    assert outcome.best.ignored == ["Berlin"]
    # An argument of its own is preferred to the rest of a title argument.
    outcome = parse_contact(["Jane Doe", "jane@example.com", "Director of Sales, EMEA", "Acme"])
    assert outcome.best.fields["company"] == "Acme"


# --- ambiguity (section 5) --------------------------------------------------------

MARIA = ["Maria del Carmen", "Ruiz", "maria@gmail.com"]


@pytest.mark.parametrize("arguments", orders(*MARIA))
def test_family_name_or_company_is_ambiguous(arguments):
    outcome = parse_contact(arguments)

    assert outcome.is_ambiguous
    assert len(outcome.alternatives) == 1
    assert {contact(reading) for reading in outcome.choices} == {
        ("Maria del Carmen", "Ruiz", None),
        ("Maria", "del Carmen", "Ruiz"),
    }
    for reading in outcome.choices:
        assert reading.ignored == []
        assert reading.fields["email"] == "maria@gmail.com"


def test_ambiguous_readings_are_level_on_every_tier():
    ranked = rank_readings(MARIA)
    assert ranked[0].tiers == ranked[1].tiers
    assert ranked[2].tiers < ranked[1].tiers


@pytest.mark.parametrize(("constraints", "expected"), [
    ({"last_name": "Ruiz"}, ("Maria del Carmen", "Ruiz", None)),
    ({"company": "Ruiz"}, ("Maria", "del Carmen", "Ruiz")),
    ({"company": "Acme"}, ("Maria del Carmen", "Ruiz", "Acme")),
])
def test_a_constraint_resolves_the_ambiguity(constraints, expected):
    for arguments in orders(*MARIA):
        outcome = parse_contact(arguments, constraints)
        assert contact(outcome.best) == expected
        assert outcome.alternatives == []
        assert outcome.best.ignored == []


def test_evidence_that_places_the_leftover_resolves_the_ambiguity():
    by_domain = parse_contact(["Maria del Carmen", "Ruiz", "maria@ruiz.example"])
    assert contact(by_domain.best) == ("Maria", "del Carmen", "Ruiz")
    assert by_domain.alternatives == []

    by_handle = parse_contact(["Maria del Carmen", "Ruiz", "maria.delcarmen@gmail.com"])
    assert contact(by_handle.best) == ("Maria", "del Carmen", "Ruiz")
    assert by_handle.alternatives == []

    whole_name = parse_contact(["Maria del Carmen", "Ruiz", "mariadelcarmen.ruiz@gmail.com"])
    assert contact(whole_name.best) == ("Maria del Carmen", "Ruiz", None)
    assert whole_name.alternatives == []


# --- name flags (section 4) -------------------------------------------------------

NAME_FLAG_TABLE = [
    ("Jane Doe", {"first_name": "Janet"}, "Janet", "Doe"),
    ("Jane Doe", {"last_name": "Smith"}, "Jane", "Smith"),
    ("Doe", {"first_name": "Janet"}, "Janet", "Doe"),
    ("de la Cruz Silva", {"first_name": "Jan"}, "Jan", "de la Cruz Silva"),
    ("Maria del Carmen", {"last_name": "Ruiz"}, "Maria del Carmen", "Ruiz"),
    ("de Vries", {"first_name": "Jan"}, "Jan", "de Vries"),
    ("Ana Garcia Lopez", {"last_name": "Lopez"}, "Ana Garcia", "Lopez"),
    ("Mary Jane", {"last_name": "Watson"}, "Mary", "Watson"),
]


@pytest.mark.parametrize(("text", "flag", "first", "last"), NAME_FLAG_TABLE)
def test_one_name_flag_with_a_text_name(text, flag, first, last):
    outcome = parse_contact([text], flag)

    assert person(outcome) == (first, last)
    assert outcome.alternatives == []
    assert outcome.best.ignored == []
    (flagged,) = flag
    assert Evidence(flagged, "flag", "set by flag") in outcome.best.evidence


def test_two_word_default_is_recorded_as_the_reason():
    outcome = parse_contact(["Mary Jane"], {"last_name": "Watson"})
    assert Evidence("first_name", "default", "two-word text read as a complete name") in outcome.best.evidence
    assert TWO_WORD_DEFAULT == "two-word text read as a complete name"

    # A boundary match and a completion do not rest on the default.
    for text, flag in (("Ana Garcia Lopez", {"last_name": "Lopez"}), ("Maria del Carmen", {"last_name": "Ruiz"})):
        assert "default" not in [e.kind for e in parse_contact([text], flag).best.evidence]


def test_handle_that_confirms_the_name_but_no_split_does_not_complete_it():
    outcome = parse_contact(["Maria del Carmen", "maria.del.carmen@gmail.com"], {"last_name": "Ruiz"})
    assert person(outcome) == ("Maria del Carmen", "Ruiz")


def test_handle_that_confirms_the_split_makes_the_name_complete():
    outcome = parse_contact(["Ana Garcia Lopez", "ana.garcialopez@gmail.com"], {"last_name": "Smith"})
    assert person(outcome) == ("Ana", "Smith")


def test_name_flag_with_unquoted_name_and_company():
    outcome = parse_contact(["Jane", "Doe", "Acme", "jane@gmail.com"], {"first_name": "Janet"})
    assert contact(outcome.best) == ("Janet", "Doe", "Acme")


@pytest.mark.parametrize("arguments", [
    [],
    ["Mary Jane"],
    ["Mary Jane Watson", "Acme"],
    ["Jane Doe", "jane@gmail.com", "Acme"],
    ["de la Cruz Silva"],
    ["Acme"],
])
def test_both_name_flags_always_set_both_fields(arguments):
    outcome = parse_contact(arguments, {"first_name": "Mary Jane", "last_name": "Watson"})
    assert person(outcome) == ("Mary Jane", "Watson")
    assert outcome.alternatives == []


def test_both_name_flags_leave_a_one_word_fragment_for_the_company():
    outcome = parse_contact(["Acme"], {"first_name": "Jane", "last_name": "Doe"})
    assert contact(outcome.best) == ("Jane", "Doe", "Acme")


def test_full_name_keeps_its_meaning():
    outcome = parse_contact(["Jane Doe", "jane@gmail.com", "Acme"], {"full_name": "Ana Garcia Lopez"})
    assert contact(outcome.best) == ("Ana", "Garcia Lopez", "Acme")

    outcome = parse_contact([], {"full_name": "Ana Garcia Lopez", "first_name": "Ana Maria"})
    assert person(outcome) == ("Ana Maria", "Garcia Lopez")
    outcome = parse_contact([], {"full_name": "Ana Garcia Lopez", "last_name": "Lopez"})
    assert person(outcome) == ("Ana", "Lopez")


# --- other flags as constraints ----------------------------------------------------

def test_company_flag_consumes_the_fragment_that_restates_it():
    for arguments in orders("Jane Doe", "Acme"):
        outcome = parse_contact(arguments, {"company": "Acme Corp"})
        assert contact(outcome.best) == ("Jane", "Doe", "Acme Corp")
        assert outcome.best.ignored == []
        assert Evidence("company", "flag", "set by flag") in outcome.best.evidence


def test_company_flag_closes_the_company_to_other_fragments():
    outcome = parse_contact(["Jane Doe", "Acme"], {"company": "Globex"})
    assert contact(outcome.best) == ("Jane", "Doe", "Globex")
    assert outcome.best.ignored == ["Acme"]


def test_company_flag_does_not_consume_the_persons_name():
    outcome = parse_contact(["Jane Doe", "jane@gmail.com"], {"company": "Jane Doe Consulting"})
    assert contact(outcome.best) == ("Jane", "Doe", "Jane Doe Consulting")


def test_title_email_phone_and_website_constraints():
    outcome = parse_contact(
        ["Jane Doe", "jane@example.com", "CEO", "Acme", "https://acme.example.com"],
        Constraints(
            job_title="CTO", email="jane.doe@acme.example.com", phone="4155550100",
            websites=("https://acme.example.com", "https://example.org"),
        ),
    )
    fields = outcome.best.fields
    assert contact(outcome.best) == ("Jane", "Doe", "Acme")
    assert fields["job_title"] == "CTO"
    assert fields["email"] == "jane.doe@acme.example.com"
    assert fields["phone"] == "4155550100"
    assert fields["websites"] == ["https://acme.example.com", "https://example.org"]
    assert "jane@example.com" in outcome.best.ignored


def test_constraints_alone():
    fields = parse_contact(None, {"first_name": "Jane", "last_name": "Doe", "company": "Acme"}).best.fields
    assert (fields["first_name"], fields["last_name"], fields["company"]) == ("Jane", "Doe", "Acme")


# --- company from the domain alone -------------------------------------------------

def test_company_inferred_from_the_domain_is_marked():
    outcome = parse_contact(["Jane Doe", "jane@mail.acme.co.uk"])
    assert outcome.best.fields["company"] == "Acme"
    assert Evidence("company", "domain_inferred", "acme from mail.acme.co.uk") in outcome.best.evidence


@pytest.mark.parametrize("email", ["me@janedoe.example", "jane@gmail.com", "jane@example.com"])
def test_no_company_from_a_personal_webmail_or_label_less_domain(email):
    outcome = parse_contact(["Jane Doe", email])
    assert outcome.best.fields["company"] is None
    assert kinds(outcome, "company") == []


def test_stated_company_replaces_the_inferred_one():
    in_text = parse_contact(["Jane Doe", "Globex", "jane@mail.acme.co.uk"])
    assert in_text.best.fields["company"] == "Globex"
    assert "domain_inferred" not in kinds(in_text, "company")

    by_flag = parse_contact(["Jane Doe", "jane@mail.acme.co.uk"], {"company": "Globex"})
    assert by_flag.best.fields["company"] == "Globex"
    assert kinds(by_flag, "company") == ["flag"]


@pytest.mark.parametrize(("company", "email"), [
    ("Northwind Labs", "jane@northwindlabs.example"),
    ("Acme Inc", "jane@acme.example.com"),
    ("Acme", "jane@mail.acme.co.uk"),
])
def test_company_fragment_matching_the_domain(company, email):
    outcome = parse_contact(["Jane Doe", "Springfield", company, email])
    assert outcome.best.fields["company"] == company
    assert "domain" in kinds(outcome, "company")
    assert outcome.best.ignored == ["Springfield"]


def test_a_name_matching_its_own_domain_is_not_a_company():
    # "Jane Doe" matches janedoe.example, but as the person, not as a company.
    for arguments in orders("Jane Doe", "Initech", "me@janedoe.example"):
        outcome = parse_contact(arguments)
        assert contact(outcome.best) == ("Jane", "Doe", "Initech")
        assert "domain" not in kinds(outcome, "company")


def test_a_two_word_company_matching_the_domain_is_still_a_company():
    for arguments in orders("Jane Doe", "Silver Pine", "me@silverpine.example"):
        outcome = parse_contact(arguments)
        assert contact(outcome.best) == ("Jane", "Doe", "Silver Pine")
        assert "domain" in kinds(outcome, "company")


# --- titles ------------------------------------------------------------------------

@pytest.mark.parametrize("arguments", orders("Jane Doe", "VP, Engineering", "Acme", "jane@gmail.com"))
def test_comma_inside_one_argument_continues_the_title(arguments):
    outcome = parse_contact(arguments)
    assert contact(outcome.best) == ("Jane", "Doe", "Acme")
    assert outcome.best.fields["job_title"] == "VP, Engineering"
    assert Evidence("job_title", "title_phrase", "VP, Engineering") in outcome.best.evidence


def test_comma_can_also_separate_name_and_company():
    outcome = parse_contact(["Jane Doe, Acme", "jane@gmail.com"])
    assert contact(outcome.best) == ("Jane", "Doe", "Acme")


def test_title_at_company_in_one_argument():
    fields = parse_contact(["Tax Associate at Acme", "Jane Doe", "jane@gmail.com"]).best.fields
    assert fields["job_title"] == "Tax Associate"
    assert fields["company"] == "Acme"


def test_name_in_front_of_a_title_is_not_swallowed():
    fields = parse_contact(["Jane Doe CEO at Acme"]).best.fields
    assert (fields["first_name"], fields["last_name"]) == ("Jane", "Doe")
    assert fields["job_title"] == "CEO"
    assert fields["company"] == "Acme"


def test_adjacent_one_word_arguments_join_into_a_title():
    fields = parse_contact(["Jane Doe", "jane@acme.example.com", "VP", "Engineering", "Acme"]).best.fields
    assert fields["job_title"] == "VP Engineering"
    assert fields["company"] == "Acme"


def test_a_title_is_never_read_as_a_name():
    for text in ("VP Engineering", "Head of Product", "Chief Revenue Officer", "Engineer"):
        outcome = parse_contact([text, "x@gmail.com"])
        assert person(outcome) == (None, None)
        assert outcome.best.fields["job_title"] == text


# --- email only (section 6) --------------------------------------------------------

def test_email_only_offers_a_candidate_and_never_applies_it():
    outcome = parse_contact(["maria@gmail.com"])
    assert outcome.candidates == {"first_name": "Maria"}
    assert person(outcome) == (None, None)

    assert parse_contact(["maria28@gmail.com"]).candidates == {"first_name": "Maria"}


@pytest.mark.parametrize("email", ["zorblax@gmail.com", "maria.ruiz@gmail.com", "info@gmail.com"])
def test_email_only_without_a_listed_given_name(email):
    assert parse_contact([email]).candidates == {}


def test_email_only_without_the_list(monkeypatch, tmp_path):
    monkeypatch.setattr(evidence, "PROPERNAMES_PATH", str(tmp_path / "absent"))
    outcome = parse_contact(["maria@gmail.com"])
    assert outcome.candidates == {}
    assert person(outcome) == (None, None)


def test_no_candidate_when_the_text_names_the_person():
    assert parse_contact(["Maria Ruiz", "maria@gmail.com"]).candidates == {}


# --- tier order --------------------------------------------------------------------

def test_tiers_are_one_element_per_tier():
    assert TIER_NAMES == ("1a", "1b", "2", "3", "4", "5", "6", "7", "8")
    assert len(Tiers._fields) == len(TIER_NAMES)


@pytest.mark.parametrize("index", range(len(TIER_NAMES) - 1))
def test_a_tier_outranks_everything_below_it(index):
    """Lexicographic order: one step on a tier beats any amount on lower tiers."""
    higher = [0] * len(TIER_NAMES)
    lower = [0] * len(TIER_NAMES)
    higher[index] = 1
    for below in range(index + 1, len(TIER_NAMES)):
        lower[below] = 1000
    assert Tiers(*higher) > Tiers(*lower)


@pytest.mark.parametrize("arguments", [
    MARIA,
    ["Karen", "Acme", "Jacobsen", "jacobsenk28@gmail.com"],
    ["Jane Doe", "jane@example.com", "Acme", "VP Engineering", "Springfield Office"],
    ["Head of Corporate Development & Strategic Partnerships", "Jane Doe", "Acme"],
])
def test_readings_are_ranked_by_tiers_alone(arguments):
    ranked = rank_readings(arguments)
    assert len(ranked) > 1
    assert [r.tiers for r in ranked] == sorted((r.tiers for r in ranked), reverse=True)
    assert ranked[0].reading.fields == parse_contact(arguments).best.fields


def find(ranked, first, last, company, title=None):
    for scored in ranked:
        fields = scored.reading.fields
        if (fields["first_name"], fields["last_name"], fields["company"], fields["job_title"]) == (
            first, last, company, title,
        ):
            return scored.tiers
    raise AssertionError(f"no reading {first} / {last} at {company} ({title})")


def assert_dominates(winner, loser, tier, lower):
    """``winner`` leads on ``tier`` only; ``loser`` leads on the tier below."""
    index = Tiers._fields.index(tier)
    assert winner[:index] == loser[:index]
    assert winner[index] > loser[index]
    assert Tiers._fields[index + 1] == lower
    assert loser[index + 1] > winner[index + 1]


def test_tier_1a_outranks_1b():
    # jdoe is explained by the whole name Jane Doe; it equals one word of
    # "Jdoe Smith", whose reading also has the company that matches the domain.
    arguments = ["Jane Doe", "Jdoe Smith", "jdoe@janedoe.example"]
    ranked = rank_readings(arguments)
    winner = find(ranked, "Jane", "Doe", "Jdoe Smith")
    loser = find(ranked, "Jdoe", "Smith", "Jane Doe")

    assert ranked[0].tiers == winner
    assert (winner.handle_full, loser.handle_full) == (1, 0)
    assert (winner.handle_word, loser.handle_word) == (1, 1)
    assert loser[2:] > winner[2:]


def test_tier_1b_outranks_2():
    arguments = ["Jane Doe", "Mark Chase", "jane@janedoe.example"]
    ranked = rank_readings(arguments)
    winner = find(ranked, "Jane", "Doe", "Mark Chase")
    loser = find(ranked, "Mark", "Chase", "Jane Doe")

    assert ranked[0].tiers == winner
    assert_dominates(winner, loser, "handle_word", "domain")


def test_tier_2_outranks_3():
    arguments = ["Jane Doe", "President Foods", "x@presidentfoods.example"]
    ranked = rank_readings(arguments)
    winner = find(ranked, "Jane", "Doe", "President Foods")
    loser = find(ranked, "Jane", "Doe", "Presidentfoods", "President Foods")

    assert ranked[0].tiers == winner
    assert_dominates(winner, loser, "domain", "title_phrase")


def test_tier_3_outranks_4_and_below():
    # A title fragment is never a name fragment, so no input sets tier 3
    # against tier 4 alone; the order of the two is pinned on the tuple, and
    # the parse shows tier 3 beating a reading that leads from tier 5 down.
    assert Tiers(0, 0, 0, 1, 0, 0, 0, 0, 0) > Tiers(0, 0, 0, 0, 1, 7, 1, 0, 1)

    arguments = ["Head of Corporate Development & Strategic Partnerships", "Acme Labs"]
    ranked = rank_readings(arguments)
    whole = find(ranked, None, None, "Acme Labs", "Head of Corporate Development & Strategic Partnerships")
    part = find(ranked, "Strategic", "Partnerships", "Acme Labs", "Head of Corporate Development")

    assert ranked[0].tiers == whole
    assert (whole.title_phrase, part.title_phrase) == (2, 1)
    assert part.grouping == whole.grouping
    assert part[5:] > whole[5:]


def test_tier_4_outranks_5():
    arguments = ["Ana", "Garcia Lopez"]
    ranked = rank_readings(arguments)
    winner = find(ranked, "Ana", "Garcia Lopez", None)
    loser = find(ranked, "Garcia", "Lopez", "Ana")

    assert ranked[0].tiers == winner
    assert_dominates(winner, loser, "grouping", "shape")


def test_tier_5_outranks_6():
    # "Maria" is a listed given name; "Robin Hale" is a complete two-word name.
    arguments = ["Robin Hale", "Maria"]
    ranked = rank_readings(arguments)
    winner = find(ranked, "Robin", "Hale", "Maria")
    loser = find(ranked, "Maria", None, "Robin Hale")

    assert ranked[0].tiers == winner
    assert_dominates(winner, loser, "shape", "names_list")


def test_tier_6_outranks_7():
    arguments = ["Acme", "Berlin", "Jane Doe"]
    ranked = rank_readings(arguments)
    winner = find(ranked, "Jane", "Doe", "Acme")
    loser = find(ranked, "Acme", "Berlin", "Jane Doe")

    assert ranked[0].tiers == winner
    assert ranked[0].reading.ignored == ["Berlin"]
    assert_dominates(winner, loser, "names_list", "kept")


def test_tier_7_outranks_8():
    # A fragment left unassigned can always be taken as the company, so no
    # input sets tier 7 against tier 8 alone; the order is pinned on the tuple.
    assert Tiers(0, 0, 0, 0, 0, 4, 1, 0, 0) > Tiers(0, 0, 0, 0, 0, 4, 1, -1, 1)

    # Tier 7 deciding: with the company closed, the reading that keeps "Ruiz"
    # beats the one that drops it, and nothing above tier 7 separates them.
    arguments = ["Maria del Carmen", "Ruiz", "maria@gmail.com"]
    ranked = rank_readings(arguments, {"company": "Acme"})
    keeps = ranked[0]
    drops = next(scored for scored in ranked if scored.reading.ignored == ["Ruiz"]
                 and scored.reading.fields["first_name"] == "Maria")
    assert contact(keeps.reading) == ("Maria del Carmen", "Ruiz", "Acme")
    assert keeps.tiers[:7] == drops.tiers[:7]
    assert (keeps.tiers.kept, drops.tiers.kept) == (0, -1)


def test_tier_8_compares_only_readings_with_the_same_name():
    # A stated company beats an inferred one on the tuple ...
    assert Tiers(0, 0, 0, 0, 0, 4, 1, 0, 1) > Tiers(0, 0, 0, 0, 0, 4, 1, 0, 0)

    # ... but not across two readings of the name: family name or company
    # stays ambiguous although one reading only infers its company.
    arguments = ["Maria del Carmen", "Ruiz", "maria@acme.example.com"]
    ranked = rank_readings(arguments)
    stated = find(ranked, "Maria", "del Carmen", "Ruiz")
    inferred = find(ranked, "Maria del Carmen", "Ruiz", "Acme")
    assert stated == inferred == ranked[0].tiers
    assert (stated.stated, inferred.stated) == (1, 1)

    outcome = parse_contact(arguments)
    assert outcome.is_ambiguous
    assert {contact(reading) for reading in outcome.choices} == {
        ("Maria del Carmen", "Ruiz", "Acme"),
        ("Maria", "del Carmen", "Ruiz"),
    }
    assert contact(outcome.best) == ("Maria del Carmen", "Ruiz", "Acme")
    assert "domain_inferred" in kinds(outcome, "company")


def test_tier_8_same_name_stated_company_wins():
    # Same name in both readings: the leftover argument is the company and
    # the work domain is not consulted.
    outcome = parse_contact(["Jane Doe", "Acme", "jane@other.example"])
    assert contact(outcome.best) == ("Jane", "Doe", "Acme")
    assert not outcome.is_ambiguous


def test_domain_match_decides_family_name_or_company():
    outcome = parse_contact(["Maria del Carmen", "Ruiz", "maria@ruiz.example"])
    assert contact(outcome.best) == ("Maria", "del Carmen", "Ruiz")
    assert not outcome.is_ambiguous


# --- the given-names list (tier 6) --------------------------------------------------

MISS_INPUTS = [
    ["Jane Doe", "Acme", "jane@gmail.com"],
    ["Acme", "Jane Doe"],
    ["Ana", "Garcia Lopez"],
    ["Karen", "Acme", "Jacobsen", "jacobsenk28@gmail.com"],
    MARIA,
    ["Jane Doe", "Acme", "Berlin"],
    ["Robin Hale", "Maria"],
    ["Jane Doe", "Mark Chase", "x@gmail.com"],
]


def snapshot(arguments):
    outcome = parse_contact(arguments)
    return (
        [reading.fields for reading in outcome.choices],
        [scored.tiers for scored in rank_readings(arguments)],
    )


def test_a_given_names_miss_changes_nothing(monkeypatch, tmp_path):
    use_names(monkeypatch, tmp_path, [])
    without_list = [snapshot(arguments) for arguments in MISS_INPUTS]

    # A list that holds none of the words in the input: every lookup misses.
    use_names(monkeypatch, tmp_path, ["Zebedee", "Quentin"])
    with_misses = [snapshot(arguments) for arguments in MISS_INPUTS]

    assert with_misses == without_list
    assert all(tiers.names_list == 0 for _, ranked in with_misses for tiers in ranked)


def test_a_given_names_hit_decides_only_when_higher_tiers_are_level(monkeypatch, tmp_path):
    arguments = ["Jane Doe", "Mark Chase", "x@gmail.com"]
    use_names(monkeypatch, tmp_path, ["Mark"])
    assert contact(parse_contact(arguments).best) == ("Mark", "Chase", "Jane Doe")
    use_names(monkeypatch, tmp_path, [])
    assert contact(parse_contact(arguments).best) == ("Jane", "Doe", "Mark Chase")

    # Tier 1b is higher: the handle keeps Jane Doe whatever the list says.
    use_names(monkeypatch, tmp_path, ["Mark"])
    assert contact(parse_contact(["Jane Doe", "Mark Chase", "jane@gmail.com"]).best) == (
        "Jane", "Doe", "Mark Chase")


def test_company_before_a_quoted_name(monkeypatch, tmp_path):
    # Tier 4 is silent when the list places the given name inside the name
    # fragment and not in the one-word fragment in front of it.
    assert contact(parse_contact(["Acme", "Jane Doe"]).best) == ("Jane", "Doe", "Acme")
    # Without that, the grouping reads given, then family.
    use_names(monkeypatch, tmp_path, [])
    assert contact(parse_contact(["Acme", "Jane Doe"]).best) == ("Acme", "Jane Doe", None)
    # Any handle or domain evidence settles it without the list.
    assert contact(parse_contact(["Acme", "Jane Doe", "jane@gmail.com"]).best) == ("Jane", "Doe", "Acme")
    assert contact(parse_contact(["Acme", "Jane Doe", "jd@acme.example.com"]).best) == ("Jane", "Doe", "Acme")


# --- bounded work -------------------------------------------------------------------

SIGNATURE = "\n".join([
    "Best regards,",
    "Karen Jacobsen",
    "Senior Director, Product",
    "Acme Rockets Inc",
    "100 Main Street",
    "Suite 400",
    "Springfield, IL 62701",
    "T: +1 415 555 0100",
    "M: +1 415 555 0101",
    "karen.jacobsen@acme.example.com",
    "www.acme.example.com",
    "Book a meeting",
    "This email is confidential",
])


def test_long_signature_parses_quickly_and_correctly():
    parse_contact(["warm", "up"])
    start = time.perf_counter()
    outcome = parse_contact(SIGNATURE)
    elapsed = time.perf_counter() - start

    fields = outcome.best.fields
    assert contact(outcome.best) == ("Karen", "Jacobsen", "Acme Rockets Inc")
    assert fields["job_title"] == "Senior Director, Product"
    assert fields["phone"] == "4155550100"
    assert fields["email"] == "karen.jacobsen@acme.example.com"
    assert fields["websites"] == ["www.acme.example.com"]
    assert outcome.alternatives == []
    assert elapsed < 0.25
    assert len(rank_readings(SIGNATURE)) < 2000


def test_many_arguments_stay_bounded():
    arguments = [f"Word{chr(65 + i)}" for i in range(40)] + ["x@gmail.com"]
    start = time.perf_counter()
    outcome = parse_contact(arguments)
    assert time.perf_counter() - start < 0.5
    assert len(rank_readings(arguments)) < 2000
    assert outcome.alternatives == []
