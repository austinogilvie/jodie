#!/usr/bin/env python3
"""Unquoted names with a surname particle (spec #15).

``Jan`` ``de`` ``Vries``: each word is an argument of its own. The particle
joins the family name; it never starts a company and is never left over.
Every person, company and address is made up. The given-names list is
replaced by a small file, and the cases run without any list as well.
"""

import pytest

from jodie.parsers import evidence
from jodie.parsers.interpreter import Evidence, parse_contact, rank_readings

GIVEN_NAMES = ["Jane", "Maria", "Jan", "Daniel", "Juan"]


@pytest.fixture(autouse=True, params=["list", "no list"])
def names_list(request, monkeypatch, tmp_path):
    path = tmp_path / "names"
    if request.param == "list":
        path.write_text("".join(f"{name}\n" for name in GIVEN_NAMES), encoding="utf-8")
    monkeypatch.setattr(evidence, "PROPERNAMES_PATH", str(path))


def contact(reading):
    fields = reading.fields
    return fields["first_name"], fields["last_name"], fields["company"]


def read(arguments, constraints=None):
    outcome = parse_contact(arguments, constraints)
    assert outcome.alternatives == []
    return contact(outcome.best)


def email_positions(words, email):
    """The words as typed, with the email first, last and after each word between."""
    return [words[:index] + [email] + words[index:] for index in range(len(words) + 1)]


# (words, email, expected first, last, company); None for no email.
CASES = [
    # Nothing but the name: the particle and the word after it are the family name.
    (["Jan", "de", "Vries"], "jan@gmail.com", ("Jan", "de Vries", None)),
    (["Jan", "de", "Vries"], "jan.devries@gmail.com", ("Jan", "de Vries", None)),
    (["Jan", "de", "Vries"], "jdevries@gmail.com", ("Jan", "de Vries", None)),
    (["Jan", "de", "Vries"], None, ("Jan", "de Vries", None)),
    (["Jan", "de", "la", "Cruz", "Silva"], "jan@example.com", ("Jan", "de la Cruz Silva", None)),
    (["Jan", "de", "la", "Cruz", "Silva"], "jan.delacruzsilva@gmail.com", ("Jan", "de la Cruz Silva", None)),
    (["Jan", "de", "la", "Cruz", "Silva"], None, ("Jan", "de la Cruz Silva", None)),
    # No evidence of a company: every word stays in the name.
    (["Maria", "del", "Carmen", "Ruiz"], "maria@gmail.com", ("Maria", "del Carmen Ruiz", None)),
    (["Maria", "del", "Carmen", "Ruiz"], "maria.delcarmenruiz@gmail.com", ("Maria", "del Carmen Ruiz", None)),
    (["Maria", "del", "Carmen", "Ruiz"], None, ("Maria", "del Carmen Ruiz", None)),
    (["Jan", "de", "Vries", "Acme"], "jan@gmail.com", ("Jan", "de Vries Acme", None)),
    (["Jan", "de", "Vries", "Acme"], None, ("Jan", "de Vries Acme", None)),
    # The handle is explained by the shorter name: the word left over is the company.
    (["Jan", "de", "Vries", "Acme"], "jan.devries@gmail.com", ("Jan", "de Vries", "Acme")),
    (["Jan", "de", "Vries", "Acme"], "jdevries@gmail.com", ("Jan", "de Vries", "Acme")),
    # The domain names the company.
    (["Jan", "de", "Vries", "Acme"], "jan@acme.example", ("Jan", "de Vries", "Acme")),
    (["Jan", "de", "Vries", "Acme"], "jdevries@acme.example", ("Jan", "de Vries", "Acme")),
    (["Daniel", "van", "Horn", "Bell", "Globex"], "dan@globex.example", ("Daniel", "van Horn Bell", "Globex")),
    (["Daniel", "van", "Horn", "Bell", "Globex"], "daniel.vanhornbell@globex.example",
     ("Daniel", "van Horn Bell", "Globex")),
    # A business term is a company in itself.
    (["Jan", "de", "Vries", "Acme", "Labs"], "jan@gmail.com", ("Jan", "de Vries", "Acme Labs")),
    (["Jan", "de", "Vries", "Acme", "Labs"], None, ("Jan", "de Vries", "Acme Labs")),
    # A name holds three name words; the fourth is the company.
    (["Daniel", "van", "Horn", "Bell", "Globex"], None, ("Daniel", "van Horn Bell", "Globex")),
    # A particle further into the family name.
    (["Juan", "Ponce", "de", "Leon"], "juan@gmail.com", ("Juan", "Ponce de Leon", None)),
    (["Juan", "Ponce", "de", "Leon", "Acme"], "juan@gmail.com", ("Juan", "Ponce de Leon", "Acme")),
]


def _cases():
    for words, email, expected in CASES:
        if email is None:
            yield pytest.param(words, expected, id=" ".join(words))
            continue
        for arguments in email_positions(words, email):
            yield pytest.param(arguments, expected, id=" ".join(arguments))


@pytest.mark.parametrize("arguments, expected", _cases())
def test_unquoted_particle_name(arguments, expected):
    outcome = parse_contact(arguments)

    assert contact(outcome.best) == expected
    assert outcome.alternatives == []
    assert outcome.best.ignored == []


def test_a_handle_that_shows_the_boundary_moves_it():
    # As the same words in one argument are read.
    words = ["Maria", "del", "Carmen", "Ruiz"]
    assert read(words + ["mruiz@gmail.com"]) == ("Maria del Carmen", "Ruiz", None)
    assert read([" ".join(words), "mruiz@gmail.com"]) == ("Maria del Carmen", "Ruiz", None)


@pytest.mark.parametrize("words, quoted", [
    (["Jan", "de", "Vries"], ["Jan", "de Vries"]),
    (["Jan", "de", "la", "Cruz", "Silva"], ["Jan", "de la Cruz Silva"]),
    (["Maria", "del", "Carmen", "Ruiz"], ["Maria", "del Carmen Ruiz"]),
])
@pytest.mark.parametrize("email", [[], ["jan@gmail.com"], ["jan@acme.example.com"]])
def test_ranks_like_the_quoted_family_name(words, quoted, email):
    unquoted = rank_readings(words + email)[0]
    grouped = rank_readings(quoted + email)[0]

    assert contact(unquoted.reading) == contact(grouped.reading)
    assert unquoted.tiers >= grouped.tiers
    assert unquoted.tiers.grouping == 1
    assert Evidence(
        "last_name", "grouping", "one-word argument, then a surname particle: given, then family",
    ) in unquoted.reading.evidence


def test_family_name_cut_short_is_not_vouched_for_by_the_grouping():
    ranked = rank_readings(["Maria", "del", "Carmen", "Ruiz", "maria@gmail.com"])
    best, short = ranked[0], ranked[1]

    assert contact(best.reading) == ("Maria", "del Carmen Ruiz", None)
    assert contact(short.reading) == ("Maria", "del Carmen", "Ruiz")
    assert (best.tiers.grouping, short.tiers.grouping) == (1, 0)
    assert best.tiers[:4] == short.tiers[:4]


def test_particle_never_starts_a_company_and_is_never_left_over():
    for arguments in (
        ["Jan", "de", "Vries", "jan@gmail.com"],
        ["Maria", "del", "Carmen", "Ruiz", "maria@gmail.com"],
        ["Jan", "de", "Vries", "Acme", "jan@acme.example"],
        ["Acme", "Jan", "de", "Vries", "jan@acme.example"],
    ):
        for scored in rank_readings(arguments):
            company = scored.reading.fields["company"] or ""
            assert company.split()[:1] not in (["de"], ["del"])
            assert not {"de", "del"} & set(scored.reading.ignored)


def test_company_typed_first():
    assert read(["Acme", "Jan", "de", "Vries", "jan@acme.example"]) == ("Jan", "de Vries", "Acme")
    assert read(["Acme", "Jan", "de", "Vries", "jan@gmail.com"]) == ("Jan", "de Vries", "Acme")
    assert read(["Globex", "Daniel", "van", "Horn", "Bell", "dan@globex.example"]) == (
        "Daniel", "van Horn Bell", "Globex")


def test_title_and_company_after_the_name():
    outcome = parse_contact(["Jan", "de", "Vries", "Engineer", "Acme", "jan@gmail.com"])
    assert contact(outcome.best) == ("Jan", "de Vries", "Acme")
    assert outcome.best.fields["job_title"] == "Engineer"
    assert read(["Jan", "de", "Vries", "Acme Rockets", "jan@gmail.com"]) == ("Jan", "de Vries", "Acme Rockets")


@pytest.mark.parametrize("constraints, expected", [
    ({"first_name": "Jan"}, ("Jan", "de Vries", None)),
    ({"last_name": "de Vries"}, ("Jan", "de Vries", None)),
    ({"last_name": "Vries"}, ("Jan", "Vries", None)),
    ({"company": "Acme"}, ("Jan", "de Vries", "Acme")),
])
def test_with_flags(constraints, expected):
    outcome = parse_contact(["Jan", "de", "Vries"], constraints)
    assert contact(outcome.best) == expected
    assert outcome.best.ignored == []


# --- what must not change ----------------------------------------------------------

def test_quoted_compound_given_name_stays_ambiguous():
    outcome = parse_contact(["Maria del Carmen", "Ruiz", "maria@gmail.com"])

    assert len(outcome.alternatives) == 1
    assert {contact(reading) for reading in outcome.choices} == {
        ("Maria del Carmen", "Ruiz", None),
        ("Maria", "del Carmen", "Ruiz"),
    }


@pytest.mark.parametrize("arguments, expected", [
    (["Jane", "Doe", "Acme", "jane@gmail.com"], ("Jane", "Doe", "Acme")),
    (["Jan", "de Vries", "Acme", "jan@gmail.com"], ("Jan", "de Vries", "Acme")),
    (["Maria del Carmen Ruiz", "maria@gmail.com"], ("Maria", "del Carmen Ruiz", None)),
    # Capitalised words are not particles.
    (["Jane", "Doe", "La", "Colombe", "jane@gmail.com"], ("Jane", "Doe", "La Colombe")),
    (["La", "Colombe", "jane@gmail.com", "Jane", "Doe"], ("Jane", "Doe", "La Colombe")),
    (["Jane", "Doe", "Van", "Leeuwen", "Ice", "Cream", "jane@gmail.com"],
     ("Jane", "Doe", "Van Leeuwen Ice Cream")),
    (["Jane", "Doe", "De", "Beers", "jane@gmail.com"], ("Jane", "Doe", "De Beers")),
    # A lowercase particle inside a company that follows a complete name.
    (["Jane", "Doe", "Banco", "de", "Chile", "jane@gmail.com"], ("Jane", "Doe", "Banco de Chile")),
])
def test_unchanged(arguments, expected):
    assert read(arguments) == expected


# --- evidence ----------------------------------------------------------------------

@pytest.mark.parametrize("arguments", [
    ["Jane Doe", "jdoe@gmail.com"],
    ["Jane", "Doe", "jdoe@acme.example.com"],
    ["Maria", "del", "Carmen", "Ruiz", "mruiz@gmail.com"],
    ["Maria del Carmen", "Ruiz", "maria@gmail.com"],
])
def test_each_piece_of_evidence_is_given_once(arguments):
    for reading in parse_contact(arguments).choices:
        assert len(reading.evidence) == len(set(reading.evidence))


def test_handle_evidence_for_the_family_name_is_not_repeated():
    outcome = parse_contact(["Jane Doe", "jdoe@gmail.com"])
    family = [e for e in outcome.best.evidence if e.field == "last_name" and e.kind == "handle_full"]
    assert family == [Evidence("last_name", "handle_full", "jdoe = J + Doe")]


def test_family_name_after_a_compound_given_name_has_evidence():
    outcome = parse_contact(["Maria del Carmen", "Ruiz", "maria@gmail.com"])
    (family,) = [r for r in outcome.choices if r.fields["last_name"] == "Ruiz"]

    assert Evidence("last_name", "grouping", "typed after the given name") in family.evidence
