#!/usr/bin/env python3
"""Input shapes found by replaying a history through the interpreter (review of #18).

Signatures with a middle initial, credentials and a postal address; one-word
roles; quoted spans inside one argument; titles with commas; the tier 8 rule;
a grouped name in front of one-word leftovers. Every person, company and
address is made up. Each test runs with a small given-names list and, where it
matters, with none.
"""

import pytest

from jodie.parsers import evidence
from jodie.parsers.extractor import (
    _normalize_arguments,
    is_building_line,
    is_credentials,
    role_word_grade,
    strip_address,
)
from jodie.parsers.interpreter import (
    TIER_NAMES,
    deciding_tier,
    fragments,
    parse_contact,
    rank_readings,
)

GIVEN_NAMES = ["Jane", "Karen", "Maria", "Mary", "Jan", "Daniel", "Felix"]


@pytest.fixture(params=["names list", "no names list"], autouse=True)
def names_list(request, monkeypatch, tmp_path):
    path = tmp_path / "names"
    names = GIVEN_NAMES if request.param == "names list" else []
    path.write_text("".join(f"{name}\n" for name in names), encoding="utf-8")
    monkeypatch.setattr(evidence, "PROPERNAMES_PATH", str(path))
    return request.param


def read(arguments, constraints=None):
    outcome = parse_contact(arguments, constraints)
    fields = outcome.best.fields
    return fields["first_name"], fields["last_name"], fields["job_title"], fields["company"]


def tiers_of(arguments, first, last, company):
    for scored in rank_readings(arguments):
        fields = scored.reading.fields
        if (fields["first_name"], fields["last_name"], fields["company"]) == (first, last, company):
            return scored.tiers
    raise AssertionError(f"no reading {first} / {last} at {company}")


# --- 1. signature with a middle initial, credentials and an address ---------------

SIGNATURE = (
    "derek.fay@ucr.example\ndfay@fastmail.fm\n\n\nDerek A. Fay, Ph.D.\n"
    "Associate Professor\nDepartment of Anthropology\n"
    "University of California, Riverside\nWatkins Hall\nRiverside, CA 92521-0418"
)


def test_signature_with_middle_initial_credentials_and_address():
    outcome = parse_contact(SIGNATURE)
    fields = outcome.best.fields

    assert (fields["first_name"], fields["last_name"]) == ("Derek", "A. Fay")
    assert fields["job_title"] == "Associate Professor"
    assert fields["company"] == "University of California, Riverside"
    assert fields["email"] == "derek.fay@ucr.example"
    assert fields["phone"] is None
    assert not outcome.is_ambiguous
    assert set(outcome.best.ignored) == {
        "Ph.D.", "Department of Anthropology", "Watkins Hall", "Riverside, CA 92521-0418",
        "dfay@fastmail.fm",
    }
    kinds = {(e.field, e.kind) for e in outcome.best.evidence}
    assert ("last_name", "handle_full") in kinds
    assert ("company", "shape") in kinds


def test_signature_without_a_handle_never_reads_the_address_as_a_contact():
    text = SIGNATURE.replace("derek.fay@ucr.example\ndfay@fastmail.fm", "frontdesk@ucr.example")
    for scored in rank_readings(text):
        fields = scored.reading.fields
        for key in ("first_name", "last_name", "company", "job_title"):
            value = fields[key] or ""
            assert "Watkins" not in value and "92521" not in value and value != "Riverside"
            assert "Ph.D" not in value
    assert read(text) == ("Derek", "A. Fay", "Associate Professor", "University of California, Riverside")


def test_middle_initial_is_left_out_of_the_handle():
    with_handle = tiers_of(["Derek A. Fay", "Acme", "derek.fay@gmail.com"], "Derek", "A. Fay", "Acme")
    initial_handle = tiers_of(["Derek A. Fay", "Acme", "dfay@gmail.com"], "Derek", "A. Fay", "Acme")
    unrelated = tiers_of(["Derek A. Fay", "Acme", "sunny@gmail.com"], "Derek", "A. Fay", "Acme")

    assert with_handle.handle_full == initial_handle.handle_full == 1
    assert unrelated.handle_full == 0
    # Initials aside, it is a complete two-word name.
    assert unrelated.shape == with_handle.shape == 6


def test_every_email_in_the_text_is_tried_as_name_evidence():
    # The first address is a shared mailbox; the second one explains the name.
    arguments = ["Fay", "Derek", "frontdesk@acme.example.com", "dfay@gmail.com"]
    outcome = parse_contact(arguments)

    assert read(arguments) == ("Derek", "Fay", None, "Acme")
    assert outcome.best.fields["email"] == "frontdesk@acme.example.com"
    assert outcome.best.ignored == ["dfay@gmail.com"]
    assert tiers_of(arguments, "Derek", "Fay", "Acme").handle_full == 1
    # Without it the typed order stands.
    assert read(arguments[:3])[:2] == ("Fay", "Derek")


def test_second_email_domain_counts_for_the_company():
    arguments = ["Jane Doe", "Northwind", "Globex", "jane@gmail.com", "jdoe@globex.example.com"]
    assert read(arguments) == ("Jane", "Doe", None, "Globex")


@pytest.mark.parametrize("text, rest", [
    ("Riverside, CA 92521-0418", ""),
    ("Springfield, IL 62701", ""),
    ("New York, NY 10001, USA", ""),
    ("Acme Inc, Austin, TX 78701", "Acme Inc"),
    ("100 Main Street", ""),
    ("100 Main Street, Suite 400", ""),
    ("Suite 400", ""),
    ("PO Box 12", ""),
    ("Room 12", ""),
    ("Jane Doe", "Jane Doe"),
    ("Watkins Hall", "Watkins Hall"),
    ("Acme Rockets Inc", "Acme Rockets Inc"),
    ("4 Corners Studio", "4 Corners Studio"),
])
def test_strip_address(text, rest):
    assert strip_address(text) == rest


def test_building_line_is_address_only_above_an_address():
    assert is_building_line("Watkins Hall") and not is_building_line("Hall")
    text = "Jane Doe\nProfessor\nSilver Pine College\nWatkins Hall\nRoom 12\nSpringfield, IL 62701"
    outcome = parse_contact(text)
    assert read(text) == ("Jane", "Doe", "Professor", "Silver Pine College")
    assert outcome.best.ignored == ["Watkins Hall", "Room 12", "Springfield, IL 62701"]

    # On its own, or as the first line, it is ordinary text.
    assert read(["Jane Doe", "Watkins Hall"]) == ("Jane", "Doe", None, "Watkins Hall")
    assert read("Jane Hall\nAustin, TX 78701\njane@gmail.com")[:2] == ("Jane", "Hall")


def test_address_in_a_signature_is_ignored_not_assigned():
    text = (
        "Jane Doe\nEngineer\nAcme Inc\n100 Main Street, Suite 400\nAustin, TX 78701\n"
        "jane@acme.example.com\n512-555-0142"
    )
    outcome = parse_contact(text)
    assert read(text) == ("Jane", "Doe", "Engineer", "Acme Inc")
    assert outcome.best.fields["phone"] == "5125550142"
    assert outcome.best.ignored == ["100 Main Street, Suite 400", "Austin, TX 78701"]
    assert read("Jane Doe\nAcme Inc, Austin, TX 78701") == ("Jane", "Doe", None, "Acme Inc")


@pytest.mark.parametrize("text, expected", [
    ("Ph.D.", True), ("PhD", True), ("MD", True), ("MD MBA", True), ("CPA", True),
    ("Acme", False), ("MD Anderson", False), ("", False),
])
def test_is_credentials(text, expected):
    assert is_credentials(text) is expected


def test_credentials_after_a_name_are_ignored():
    for arguments in (["Jane Doe, PhD", "Acme"], ["Jane Doe, MD, MBA", "Acme"], ["Tara Yam, MD", "Acme"]):
        outcome = parse_contact(arguments)
        assert outcome.best.fields["company"] == "Acme"
        assert outcome.best.fields["job_title"] is None
        assert outcome.best.fields["last_name"] in ("Doe", "Yam")
    # Not after a comma: an argument of its own is ordinary text.
    assert read(["Jane Doe", "MA"]) == ("Jane", "Doe", None, "MA")


def test_campus_stays_with_its_institution():
    texts = [fragment.text for fragment in fragments(["University of California, Riverside"])]
    assert texts == ["University of California, Riverside"]
    assert [f.text for f in fragments(["Acme Rockets, Riverside"])] == ["Acme Rockets", "Riverside"]
    assert [f.text for f in fragments(["University of California, Director"])] == [
        "University of California", "Director"]


def test_institution_term_counts_like_a_business_term_only_for_the_company():
    arguments = ["Jane Doe", "Department of History", "Silver Pine University"]
    assert read(arguments) == ("Jane", "Doe", None, "Silver Pine University")
    assert read(list(reversed(arguments))) == ("Jane", "Doe", None, "Silver Pine University")
    # It does not stop a title or a name.
    assert read(["Jane Doe", "Head of School", "Acme"]) == ("Jane", "Doe", "Head of School", "Acme")
    assert read(["Jane School", "Acme"]) == ("Jane", "School", None, "Acme")


# --- 2. one-word roles and the domain prefix ----------------------------------------

@pytest.mark.parametrize("arguments, expected", [
    (["Nina Shaw", "nina@deltavcapital.example", "https://www.linkedin.com/in/nina-shaw/",
      "Investor", "Delta-V"], ("Nina", "Shaw", "Investor", "Delta-V")),
    (["Nina Shaw", "nina@gmail.com", "Investor", "Delta-V"], ("Nina", "Shaw", "Investor", "Delta-V")),
    (["Nina Shaw", "nina@gmail.com", "Investor", "Acme"], ("Nina", "Shaw", "Investor", "Acme")),
    (["Nina Shaw", "nina@gmail.com", "Acme", "Investor"], ("Nina", "Shaw", "Investor", "Acme")),
    (["Jean-Luc Picard", "jlpicard@starfleet.example", "Captain"],
     ("Jean-Luc", "Picard", "Captain", "Starfleet")),
    (["Jane Doe", "Photographer"], ("Jane", "Doe", "Photographer", None)),
    (["Jane Doe", "Electrician", "jane@gmail.com"], ("Jane", "Doe", "Electrician", None)),
    (["Jane Doe", "Student", "MIT"], ("Jane", "Doe", "Student", "MIT")),
])
def test_one_word_role_is_the_title(arguments, expected):
    assert read(arguments) == expected
    assert parse_contact(arguments).best.ignored == []


def test_profession_in_a_signature():
    text = (
        "Tara Yam, MD\nDermatologist\nYam Dermatology\ndr.tara.yam@yamdermatology.example\n"
        "https://yamdermatology.example/\n"
    )
    outcome = parse_contact(text)
    assert read(text) == ("Tara", "Yam", "Dermatologist", "Yam Dermatology")
    assert outcome.best.ignored == ["MD"]
    assert ("company", "domain") in {(e.field, e.kind) for e in outcome.best.evidence}


@pytest.mark.parametrize("word, grade", [
    ("Investor", 2), ("investor", 2), ("Captain", 2), ("Adviser", 2),
    ("Dermatologist", 1), ("Electrician", 1), ("Cinematographer", 1), ("Psychiatrist", 1),
    ("dermatologist", 0),          # the ending alone counts only for a capitalised word
    ("Acme", 0), ("Partners", 0), ("Station", 0), ("Investor Group", 0), ("Captain Cook", 0),
])
def test_role_word_grade(word, grade):
    assert role_word_grade(word) == grade


def test_role_word_never_beats_a_domain_match():
    assert read(["Jane Doe", "Captain", "jane@captain.example"]) == ("Jane", "Doe", None, "Captain")
    assert read(["Jane Doe", "Dermatologist", "jane@dermatologist.example"]) == (
        "Jane", "Doe", None, "Dermatologist")


def test_role_word_is_not_taken_out_of_a_company():
    assert read(["Jane Doe", "Captain Cook Foods", "jane@gmail.com"]) == (
        "Jane", "Doe", None, "Captain Cook Foods")
    assert read(["Jane Doe", "Investor Group"]) == ("Jane", "Doe", None, "Investor Group")
    assert read(["Jane Doe", "Broker Street Labs"]) == ("Jane", "Doe", None, "Broker Street Labs")


def test_profession_ending_is_weaker_than_a_vocabulary_title():
    arguments = ["Jane Doe", "Dermatologist", "Director", "x@gmail.com"]
    assert read(arguments) == ("Jane", "Doe", "Director", "Dermatologist")
    weak = next(s.tiers for s in rank_readings(arguments) if s.reading.fields["job_title"] == "Dermatologist")
    strong = next(s.tiers for s in rank_readings(arguments) if s.reading.fields["job_title"] == "Director")
    assert (weak.title_phrase, strong.title_phrase) == (1, 2)


def test_company_matching_a_prefix_of_the_domain_is_tier_2():
    arguments = ["Jane Doe", "Springfield", "Northwind", "jane@northwindlabs.example"]
    assert read(arguments) == ("Jane", "Doe", None, "Northwind")
    assert read(["Jane Doe", "Northwind", "Springfield", "jane@northwindlabs.example"])[3] == "Northwind"
    assert tiers_of(arguments, "Jane", "Doe", "Northwind").domain == 1
    assert tiers_of(arguments, "Jane", "Doe", "Springfield").domain == 0
    assert deciding_tier(["Jane Doe", "Springfield", "Northwind", "jdoe@northwindlabs.example"]) == "2"


def test_hyphenated_given_name_gives_two_initials():
    fits = evidence.align_handle("jlpicard", ["Jean-Luc", "Picard"])
    assert [fit.pattern for fit in fits] == ["initial+family"]
    assert fits[0].detail == "jlpicard = JL + Picard"
    assert tiers_of(["Jean-Luc Picard", "jlpicard@starfleet.example", "Captain"],
                    "Jean-Luc", "Picard", "Starfleet").handle_full == 1


# --- 3. quoted spans inside one argument ----------------------------------------------

def test_quoted_span_in_one_argument_is_a_fragment_of_its_own():
    text = (
        "Molly Hoff molly@sixthirty.example https://linkedin.com/in/mollyhoff +1.314.555.0132 "
        "'Director of Corporate Partnerships'"
    )
    outcome = parse_contact(text)
    fields = outcome.best.fields

    assert read(text) == ("Molly", "Hoff", "Director of Corporate Partnerships", "Sixthirty")
    assert fields["phone"] == "3145550132"
    assert fields["websites"] == ["https://linkedin.com/in/mollyhoff"]
    assert outcome.best.ignored == []
    quoted = fragments(text)[-1]
    assert (quoted.text, quoted.separator, quoted.whole) == (
        "Director of Corporate Partnerships", "argument", True)


@pytest.mark.parametrize("text", [
    "Jane Doe \"Acme Rockets\" jane@gmail.com",
    "Jane Doe 'Acme Rockets' jane@gmail.com",
    "Jane Doe \u201cAcme Rockets\u201d jane@gmail.com",
    "Jane Doe \u2018Acme Rockets\u2019 jane@gmail.com",
    "\"Jane Doe\" \"Acme Rockets\" jane@gmail.com",
    "jane@gmail.com 'Acme Rockets' \"Jane Doe\"",
])
def test_quote_styles(text):
    assert read(text) == ("Jane", "Doe", None, "Acme Rockets")


def test_quoted_span_matches_separate_arguments():
    one = parse_contact("\"Maria del Carmen\" 'Ruiz' maria@gmail.com")
    separate = parse_contact(["Maria del Carmen", "Ruiz", "maria@gmail.com"])
    assert [r.fields for r in one.choices] == [r.fields for r in separate.choices]
    assert one.is_ambiguous


@pytest.mark.parametrize("arguments", [
    ["Jane Doe' Acme Labs"],
    ["'Jane Doe", "Acme Labs"],
    ["Jane Doe", "\"Acme Labs"],
    ["Jane Doe", "Acme Labs\u201d", "\u2018CEO"],
    ["Jane Doe \"Acme Labs\" 'CEO' jane@gmail.com"],
    ["`Jane Doe`", "Acme Labs"],
])
def test_no_quote_character_survives_into_a_field(arguments):
    for scored in rank_readings(arguments):
        for key in ("first_name", "last_name", "job_title", "company"):
            value = scored.reading.fields[key] or ""
            assert not set(value) & set("\"'`\u201c\u201d\u2018\u2019"), (key, value)
    fields = parse_contact(arguments).best.fields
    assert (fields["first_name"], fields["last_name"], fields["company"]) == ("Jane", "Doe", "Acme Labs")


def test_apostrophe_inside_a_word_stays():
    assert read(["Jane O'Brien", "Acme"]) == ("Jane", "O'Brien", None, "Acme")
    assert read("Jane O'Brien 'Acme Rockets' jane@gmail.com") == ("Jane", "O'Brien", None, "Acme Rockets")
    assert read(["Jane Doe", "O\u2019Malley's", "jane@gmail.com"])[3] == "O\u2019Malley's"


def test_nickname_in_quotes_stays_in_the_name():
    assert _normalize_arguments('Jane "JD" Doe') == [('Jane "JD" Doe', "argument", False)]
    assert read(['Jane "JD" Doe', "Acme"]) == ("Jane", "Doe", None, "Acme")


def test_segments_around_a_quoted_span():
    assert _normalize_arguments("Jane Doe 'Acme Rockets' CEO") == [
        ("Jane Doe", "argument", True),
        ("Acme Rockets", "argument", False),
        ("CEO", "cut", True),
    ]
    assert _normalize_arguments(["'Jane Doe'", "a\nb"]) == [
        ("Jane Doe", "argument", False), ("a", "argument", False), ("b", "line", False),
    ]


# --- 4. titles with commas -------------------------------------------------------------

def test_title_with_commas_before_at():
    arguments = ["Kevin Merr", "kevin@onefootprod.example",
                 "Director, Theatre, Broadcast Entertainment at One Foot Productions"]
    outcome = parse_contact(arguments)
    assert read(arguments) == (
        "Kevin", "Merr", "Director, Theatre, Broadcast Entertainment", "One Foot Productions")
    assert outcome.best.ignored == []
    assert ("company", "grouping") in {(e.field, e.kind) for e in outcome.best.evidence}
    for order in (arguments[::-1], [arguments[2], arguments[0], arguments[1]]):
        assert read(order) == read(arguments)


@pytest.mark.parametrize("arguments, title, company", [
    (["Jane Doe", "Director, Theatre, Broadcast Entertainment", "Acme"],
     "Director, Theatre, Broadcast Entertainment", "Acme"),
    (["Jane Doe", "CTO, Platform, Infra", "Acme"], "CTO, Platform, Infra", "Acme"),
    (["Jane Doe", "Director of Sales, EMEA", "Acme", "jane@gmail.com"], "Director of Sales, EMEA", "Acme"),
    (["Jane Doe", "VP, Engineering at Acme"], "VP, Engineering", "Acme"),
])
def test_comma_parts_after_a_title_join_it_rather_than_being_ignored(arguments, title, company):
    outcome = parse_contact(arguments)
    assert read(arguments) == ("Jane", "Doe", title, company)
    assert outcome.best.ignored == []


@pytest.mark.parametrize("arguments, expected", [
    # One part after the title is still the company.
    (["Jane Doe", "CTO, Acme", "jane@gmail.com"], ("Jane", "Doe", "CTO", "Acme")),
    (["Jane Doe", "VP Engineering, Acme"], ("Jane", "Doe", "VP Engineering", "Acme")),
    (["Jane Doe", "CTO, Acme", "jane@other.example"], ("Jane", "Doe", "CTO", "Acme")),
    # A domain match keeps the company out of the title.
    (["Jane Doe", "CTO, Acme, Platform", "jane@acme.example.com"], ("Jane", "Doe", "CTO", "Acme")),
    # A business term ends the title.
    (["Jane Doe", "CTO, Acme Labs, Platform"], ("Jane", "Doe", "CTO", "Acme Labs")),
    # The name is not swallowed.
    (["Jane Doe, CEO, Acme"], ("Jane", "Doe", "CEO", "Acme")),
    (["CEO, Jane Doe at Acme"], ("Jane", "Doe", "CEO", "Acme")),
])
def test_joining_does_not_take_the_company_or_the_name(arguments, expected):
    assert read(arguments) == expected


# Two roles around a comma are one title.
@pytest.mark.parametrize("title", [
    "Owner, President", "Founder, CEO", "CEO, Co-founder", "Owner, President, CEO",
    "President, Owner", "Partner, Investor",
])
def test_roles_separated_by_commas_are_one_title(title):
    arguments = ["Jerry Cow", "jerry@shmaltzbrewing.example", title, "Shmaltz Brewing"]
    for order in (arguments, arguments[::-1], [arguments[2], arguments[3], arguments[0], arguments[1]]):
        outcome = parse_contact(order)
        assert read(order) == ("Jerry", "Cow", title, "Shmaltz Brewing")
        assert outcome.best.ignored == []
    # Without a company argument, and inside a longer argument.
    assert read(["Jerry Cow", "jerry@gmail.com", title]) == ("Jerry", "Cow", title, None)
    assert read([f"Jerry Cow, {title}, Shmaltz Brewing"]) == ("Jerry", "Cow", title, "Shmaltz Brewing")
    assert read(["Jerry Cow", f"{title}, Shmaltz"]) == ("Jerry", "Cow", title, "Shmaltz")


# Without " at ", a part after the title may be the company itself: the joined
# title needs a company from somewhere else.
@pytest.mark.parametrize("arguments, expected, ignored", [
    (["Jane Doe", "CEO, Acme, Berlin, Germany", "jane@gmail.com"],
     ("Jane", "Doe", "CEO", "Acme"), ["Berlin", "Germany"]),
    (["Jane Doe", "CEO, Acme, Berlin, Germany"], ("Jane", "Doe", "CEO", "Acme"), ["Berlin", "Germany"]),
    (["Jane Doe", "CEO, Acme, Berlin, Germany", "jane@other.example"],
     ("Jane", "Doe", "CEO", "Acme"), ["Berlin", "Germany"]),
    (["Jane Doe", "CEO, Acme, Berlin", "jane@gmail.com"], ("Jane", "Doe", "CEO", "Acme"), ["Berlin"]),
    (["Jane Doe", "Owner, President, Acme, Berlin"], ("Jane", "Doe", "Owner, President", "Acme"), ["Berlin"]),
    (["Jane Doe", "Director, Theatre, Broadcast Entertainment", "jane@onefootprod.example"],
     ("Jane", "Doe", "Director", "Theatre"), ["Broadcast Entertainment"]),
    # With " at ", everything in front of it is the title.
    (["Jane Doe", "CEO, Theatre, Broadcast at Acme", "jane@gmail.com"],
     ("Jane", "Doe", "CEO, Theatre, Broadcast", "Acme"), []),
])
def test_comma_join_does_not_swallow_the_company(arguments, expected, ignored):
    outcome = parse_contact(arguments)
    assert read(arguments) == expected
    assert outcome.best.ignored == ignored


# --- 5. tier 8 (see also test_interpreter.py) ----------------------------------------------

def test_family_name_or_company_is_ambiguous_with_a_work_address():
    for arguments in (
        ["Maria del Carmen", "Ruiz", "maria@acme.example.com"],
        ["maria@acme.example.com", "Maria del Carmen", "Ruiz"],
    ):
        outcome = parse_contact(arguments)
        found = {
            (r.fields["first_name"], r.fields["last_name"], r.fields["company"]) for r in outcome.choices
        }
        assert found == {("Maria del Carmen", "Ruiz", "Acme"), ("Maria", "del Carmen", "Ruiz")}
        assert len(outcome.alternatives) == 1
        assert deciding_tier(arguments) == "ambiguous"

    # A flag settles it either way.
    assert read(["Maria del Carmen", "Ruiz", "maria@acme.example.com"], {"company": "Ruiz"}) == (
        "Maria", "del Carmen", None, "Ruiz")
    assert read(["Maria del Carmen", "Ruiz", "maria@acme.example.com"], {"last_name": "Ruiz"}) == (
        "Maria del Carmen", "Ruiz", None, "Acme")


def test_two_word_name_with_leftover_and_other_domain_is_not_ambiguous():
    for arguments in (["Jane Doe", "Acme", "jane@other.example"], ["Acme", "jane@other.example", "Jane Doe"]):
        outcome = parse_contact(arguments)
        assert read(arguments) == ("Jane", "Doe", None, "Acme")
        assert not outcome.is_ambiguous


# --- a grouped name in front of one-word leftovers -------------------------------------------

def test_grouped_two_word_name_outranks_a_name_from_two_leftovers():
    arguments = ["Jane Doe", "Acme", "Berlin"]
    outcome = parse_contact(arguments)

    assert read(arguments) == ("Jane", "Doe", None, "Acme")
    assert outcome.best.ignored == ["Berlin"]
    assert not outcome.is_ambiguous
    winner = tiers_of(arguments, "Jane", "Doe", "Acme")
    loser = tiers_of(arguments, "Acme", "Berlin", "Jane Doe")
    assert winner[:4] == loser[:4]
    assert (winner.grouping, loser.grouping) == (0, -1)     # tier 4, not tier 6 or 7
    assert loser.kept > winner.kept
    assert read(["Robin Hale", "Acme", "Berlin", "robin@gmail.com"]) == ("Robin", "Hale", None, "Acme")


def test_unquoted_name_before_a_grouped_company_is_unchanged():
    assert read(["Jane", "Doe", "Acme Rockets"]) == ("Jane", "Doe", None, "Acme Rockets")
    assert read(["Jane", "Doe", "Silver Pine", "jane.doe@gmail.com"]) == ("Jane", "Doe", None, "Silver Pine")
    assert read(["Silver Pine", "Jane", "Doe", "jane.doe@gmail.com"]) == ("Jane", "Doe", None, "Silver Pine")


def test_names_list_still_speaks_against_the_grouped_fragment(names_list):
    # "Silver Pine" could be a name; only the list says "Jane" is the given name.
    got = read(["Silver Pine", "Jane", "Doe"])
    if names_list == "names list":
        assert got == ("Jane", "Doe", None, "Silver Pine")
    else:
        assert got == ("Silver", "Pine", None, "Jane")


# --- deciding_tier ------------------------------------------------------------------------------

@pytest.mark.parametrize("arguments, decided", [
    (["Jane Doe", "Acme", "jane.doe@gmail.com"], "1a"),
    (["Karen", "karen@gmail.com"], "1b"),
    (["Jane Doe", "Northwind", "Acme", "jdoe@acme.example.com"], "2"),
    (["Ana", "Garcia Lopez"], "4"),
    (["Jane Doe"], "5"),
    (["Jane Doe", "Acme"], "5"),
    (["Maria del Carmen", "Ruiz", "maria@gmail.com"], "ambiguous"),
    (["jane@example.com"], None),
])
def test_deciding_tier(arguments, decided):
    assert deciding_tier(arguments) == decided
    assert decided in TIER_NAMES + ("ambiguous", "order", None)


def test_deciding_tier_typed_order(names_list):
    # Two leftover arguments, nothing to tell them apart: the earlier one.
    assert deciding_tier(["Jane Doe", "jane@example.com", "Acme", "Berlin"]) == "order"


def test_deciding_tier_prefers_a_contradicting_runner_up():
    # The next reading down is the same contact without its company (tier 7);
    # the tier reported is the one that beat a different reading of the name.
    arguments = ["Jane Doe", "Acme", "jane.doe@gmail.com"]
    ranked = rank_readings(arguments)
    assert ranked[1].reading.fields["company"] is None
    assert ranked[1].reading.fields["last_name"] == "Doe"
    assert deciding_tier(arguments) == "1a"
    # With nothing to contradict it, the same contact with less in it is the runner-up.
    assert deciding_tier(["Acme", "ceo@example.com"], {"first_name": "Jane", "last_name": "Doe"}) == "7"
