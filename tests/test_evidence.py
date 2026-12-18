"""Table tests for jodie.parsers.evidence."""
import pytest

from jodie.parsers import evidence
from jodie.parsers.evidence import (
    Alignment,
    align_handle,
    company_from_domain,
    given_names,
    handle_split,
    is_given_name,
    is_personal_domain,
    is_shared_handle,
    is_webmail,
    match_domain,
    normalize_handle,
    registrable_label,
)

JANE = ["Jane", "Doe"]
KAREN = ["Karen", "Jacobsen"]


def _patterns(handle, words):
    return {(a.kind, a.pattern) for a in align_handle(handle, words)}


def _split_words(handle, words, **kwargs):
    """The split as (given words, family words), or None."""
    alignment = handle_split(handle, words, **kwargs)
    if alignment is None:
        return None
    if isinstance(words, str):
        words = words.split()
    given = " ".join(words[slice(*alignment.given)])
    family = " ".join(words[slice(*alignment.family)])
    return given, family


# ---------------------------------------------------------------- handles

@pytest.mark.parametrize("handle, expected", [
    ("jane.doe", ("janedoe", {4})),
    ("Jane_Doe", ("janedoe", {4})),
    ("jane-doe+news", ("janedoe", {4})),
    ("jacobsenk28", ("jacobsenk", set())),
    ("jane.doe@acme.example.com", ("janedoe", {4})),
    ("jos\u00e9.n\u00fa\u00f1ez", ("josenunez", {4})),
    ("2024", ("", set())),
    ("", ("", set())),
])
def test_normalize_handle(handle, expected):
    letters, separators = normalize_handle(handle)
    assert (letters, set(separators)) == expected


@pytest.mark.parametrize("handle, words, kind, pattern", [
    ("jane.doe", JANE, "full", "given.family"),
    ("janedoe", JANE, "full", "givenfamily"),
    ("jdoe", JANE, "full", "initial+family"),
    ("j.doe", JANE, "full", "initial+family"),
    ("doej", JANE, "full", "family+initial"),
    ("doe.jane", JANE, "full", "family.given"),
    ("janed", JANE, "full", "given+initial"),
    ("jane", JANE, "word", "word"),
    ("doe", JANE, "word", "word"),
    ("Jane.Doe+newsletter", JANE, "full", "given.family"),
    ("jane.doe2", JANE, "full", "given.family"),
    ("karen.jacobsen", KAREN, "full", "given.family"),
    ("jacobsenk28", KAREN, "full", "family+initial"),
    ("jacobsenk28", ["Jacobsen", "Karen"], "full", "given+initial"),
    ("kjacobsen", ["Jacobsen", "Karen"], "full", "initial+family"),
    ("ana.garcia.lopez", ["Ana", "Garcia", "Lopez"], "full", "all_words"),
    ("anagarcialopez", ["Ana", "Garcia", "Lopez"], "full", "all_words"),
    ("ana.garcialopez", ["Ana", "Garcia", "Lopez"], "full", "given.family"),
    ("agarcialopez", ["Ana", "Garcia", "Lopez"], "full", "initial+family"),
    ("maria.del.carmen", ["Maria", "del", "Carmen"], "full", "all_words"),
    ("jan.delacruzsilva", ["Jan", "de", "la", "Cruz", "Silva"], "full", "given.family"),
    ("jdelacruzsilva", ["Jan", "de la Cruz Silva"], "full", "initial+family"),
    ("jan.de.la.cruz.silva", ["Jan", "de la Cruz Silva"], "full", "given.family"),
    ("mjwatson", ["Mary", "Jane", "Watson"], "full", "initial+family"),
    ("jose.nunez", ["Jos\u00e9", "N\u00fa\u00f1ez"], "full", "given.family"),
    ("obrien.s", ["Sean", "O'Brien"], "full", "family+initial"),
    ("ana.garcia-lopez", ["Ana", "Garcia-Lopez"], "full", "given.family"),
    ("jane.doe@acme.example.com", JANE, "full", "given.family"),
    ("jane", "Jane Doe", "word", "word"),
])
def test_align_handle_fits(handle, words, kind, pattern):
    assert (kind, pattern) in _patterns(handle, words)


@pytest.mark.parametrize("handle, words", [
    ("bill", ["William", "Gates"]),        # no nicknames
    ("mark", ["Jane", "Markham"]),          # no substring search
    ("markham", ["Mark", "Jane"]),
    ("ja.nedoe", JANE),                     # separator inside a word
    ("jd", JANE),                           # initials only
    ("jane.smith", JANE),
    ("janedoex", JANE),
    ("info", ["Info", "Desk"]),             # shared mailbox
    ("sales", ["Sales"]),
    ("me", JANE),
    ("1234", JANE),
    ("jane.doe", []),
])
def test_align_handle_no_fit(handle, words):
    assert align_handle(handle, words) == []


@pytest.mark.parametrize("handle", ["jane.doe", "janedoe", "jdoe", "doej", "doe.jane"])
def test_spec_full_handles_for_jane_doe(handle):
    kinds = {a.kind for a in align_handle(handle, JANE)}
    assert kinds == {"full"}


def test_alignment_fields_and_detail():
    (alignment,) = align_handle("jdoe", JANE)
    assert alignment == Alignment("full", "initial+family", (0, 1), (1, 2), "jdoe = J + Doe")
    assert alignment.implies_split and alignment.primary
    assert alignment.split == ((0, 1), (1, 2))
    assert str(alignment) == "full/initial+family: jdoe = J + Doe"


def test_word_alignment_records_the_word():
    (alignment,) = align_handle("doe", JANE)
    assert alignment.word == 1
    assert alignment.split is None
    assert alignment.detail == "doe = Doe"


def test_jacobsenk_fits_both_assignments_in_either_order():
    for words in (KAREN, ["Jacobsen", "Karen"]):
        fits = align_handle("jacobsenk28", words)
        given_words = {words[slice(*a.given)][0] for a in fits}
        assert given_words == {"Karen", "Jacobsen"}
        assert all(a.detail == "jacobsenk28 = Jacobsen + K" for a in fits)


@pytest.mark.parametrize("handle, words, expected", [
    ("jane.doe", JANE, ("Jane", "Doe")),
    ("janedoe", JANE, ("Jane", "Doe")),
    ("jdoe", JANE, ("Jane", "Doe")),
    ("jdoe", ["Doe", "Jane"], ("Jane", "Doe")),
    ("karen.jacobsen", KAREN, ("Karen", "Jacobsen")),
    ("karen.jacobsen", ["Jacobsen", "Karen"], ("Karen", "Jacobsen")),
    ("kjacobsen", ["Jacobsen", "Karen"], ("Karen", "Jacobsen")),
    ("jacobsenk28", KAREN, None),
    ("jacobsenk28", ["Jacobsen", "Karen"], None),
    ("doej", JANE, None),
    ("jane", JANE, None),
    ("ana.garcia.lopez", ["Ana", "Garcia", "Lopez"], None),
    ("maria.del.carmen", ["Maria", "del", "Carmen"], None),
    ("ana.garcialopez", ["Ana", "Garcia", "Lopez"], ("Ana", "Garcia Lopez")),
    ("agarcialopez", ["Ana", "Garcia", "Lopez"], ("Ana", "Garcia Lopez")),
    ("jan.delacruzsilva", "Jan de la Cruz Silva", ("Jan", "de la Cruz Silva")),
    ("jdelacruzsilva", "Jan de la Cruz Silva", ("Jan", "de la Cruz Silva")),
    ("bill", ["William", "Gates"], None),
])
def test_handle_split(handle, words, expected):
    assert _split_words(handle, words) == expected


@pytest.mark.parametrize("handle, words, expected", [
    ("doe.jane", JANE, ("Jane", "Doe")),
    ("jane.doe", JANE, ("Jane", "Doe")),
    ("jacobsenk28", KAREN, ("Karen", "Jacobsen")),
    ("jacobsenk28", ["Jacobsen", "Karen"], ("Jacobsen", "Karen")),
    ("ana.garcia.lopez", ["Ana", "Garcia", "Lopez"], None),
])
def test_handle_split_keep_order(handle, words, expected):
    assert _split_words(handle, words, keep_order=True) == expected


def test_handle_split_reads_whole_word_handles_given_first():
    # Without a fixed order, a whole-word handle is read as given.family.
    assert _split_words("doe.jane", JANE) == ("Doe", "Jane")


@pytest.mark.parametrize("handle, shared", [
    ("info", True), ("Sales", True), ("hello", True), ("team", True),
    ("support", True), ("admin", True), ("contact", True), ("office", True),
    ("info2", True), ("info+leads", True), ("jane", False), ("jane.doe", False),
    ("information", False),
])
def test_is_shared_handle(handle, shared):
    assert is_shared_handle(handle) is shared


# ---------------------------------------------------------------- domains

@pytest.mark.parametrize("domain, label", [
    ("acme.com", "acme"),
    ("mail.acme.co.uk", "acme"),
    ("acme.co.uk", "acme"),
    ("eu.mail.globex.com.au", "globex"),
    ("acme.example.com", "acme"),
    ("mail.acme.example.com", "acme"),
    ("example.com", ""),
    ("example.org", ""),
    ("janedoe.example", "janedoe"),
    ("acme.example", "acme"),
    ("gmail.com", "gmail"),
    ("northwind-labs.io", "northwind-labs"),
    ("Mail.Acme.CO.UK.", "acme"),
    ("jane@mail.acme.co.uk", "acme"),
    ("co.uk", ""),
    ("localhost", ""),
    ("", ""),
    ("initech.unlistedtld", "initech"),
])
def test_registrable_label(domain, label):
    assert registrable_label(domain) == label


@pytest.mark.parametrize("domain, webmail", [
    ("gmail.com", True), ("GMAIL.COM", True), ("hotmail.co.uk", True),
    ("acme.example.com", False), ("example.com", False), ("mail.acme.co.uk", False),
])
def test_is_webmail(domain, webmail):
    assert is_webmail(domain) is webmail


@pytest.mark.parametrize("domain, fragment, matched", [
    # Spec acceptance criteria.
    ("northwindlabs.example", "Northwind Labs", True),
    ("acme.example.com", "Acme Inc", True),
    ("mail.acme.co.uk", "Acme", True),
    # Whole words, legal suffixes removed.
    ("acme.example.com", "Acme", True),
    ("acme.example.com", "ACME, Inc.", True),
    ("acme.example.com", "The Acme Company", True),
    ("acmeinc.example", "Acme Inc", True),
    ("northwind-labs.example", "Northwind Labs", True),
    ("globex.example.com", "Globex Corporation", True),
    ("acme.example.com", "Acme Rockets", True),         # rule 3: first word
    ("acme.example.com", "Acme Rocket Works GmbH", True),
    ("acme.example.com", "Acme Rocket Propulsion Works", False),  # four words
    ("acme.example.com", "Rockets Acme", False),         # not the first word
    ("acme.example.com", "Ac", False),                   # no partial words
    ("acme.example.com", "Acmeco", False),
    ("northwindlabs.example", "Northwind", True),        # rule 4: prefix of the label
    ("deltavcapital.example", "Delta-V", True),
    ("deltavcapital.example", "Delta V, LLC", True),
    ("deltavcapital.example", "Delt", True),             # four letters: the shortest prefix
    ("deltavcapital.example", "Del", False),
    ("deltavcapital.example", "Capital", False),         # not at the start
    ("deltavcapital.example", "Delta Ventures", False),
    ("yamdermatology.example", "Yam Dermatology", True),
    ("acmerockets.example", "Acme", True),
    ("acme.example.com", "Acme Rockets Group International", False),
    ("northwindlabs.example", "Labs", False),
    ("acme.example.com", "Inc", False),
    ("acme.example.com", "", False),
    # No company clue.
    ("gmail.com", "Gmail", False),
    ("example.com", "Example", False),
])
def test_match_domain(domain, fragment, matched):
    assert match_domain(domain, fragment) is matched


def test_match_domain_personal_domain_gives_nothing():
    assert match_domain("janedoe.example", "Jane Doe") is True
    assert match_domain("janedoe.example", "Jane Doe", JANE) is False
    assert match_domain("acme.example.com", "Acme", JANE) is True


@pytest.mark.parametrize("domain, words, personal", [
    ("janedoe.example", JANE, True),
    ("doe.example", JANE, True),
    ("jdoe.example", JANE, True),
    ("jane-doe.example", JANE, True),
    ("acme.example.com", JANE, False),
    ("gmail.com", JANE, False),
    ("example.com", JANE, False),
    ("janedoe.example", KAREN, False),
])
def test_is_personal_domain(domain, words, personal):
    assert is_personal_domain(domain, words) is personal


@pytest.mark.parametrize("domain, words, company", [
    ("mail.acme.co.uk", JANE, "Acme"),
    ("acme.example.com", JANE, "Acme"),
    ("initech.example", JANE, "Initech"),
    ("janedoe.example", JANE, None),
    ("gmail.com", JANE, None),
    ("example.com", JANE, None),
    ("janedoe.example", (), "Janedoe"),
])
def test_company_from_domain(domain, words, company):
    assert company_from_domain(domain, words) == company


# ---------------------------------------------------------------- given names

@pytest.fixture
def names_file(tmp_path, monkeypatch):
    path = tmp_path / "propernames"
    path.write_text("Jane\nKaren\nMaria\n\nWilliam\n", encoding="utf-8")
    monkeypatch.setattr(evidence, "PROPERNAMES_PATH", str(path))
    return path


def test_given_names_reads_the_configured_file(names_file):
    assert given_names() == frozenset({"jane", "karen", "maria", "william"})


@pytest.mark.parametrize("word, expected", [
    ("Jane", True), ("JANE", True), ("karen", True), (" Maria ", True),
    ("Jan", False),          # no prefix match
    ("Bill", False),         # no nicknames
    ("Williams", False),     # no substring match
    ("Doe", False), ("", False),
])
def test_is_given_name(names_file, word, expected):
    assert is_given_name(word) is expected


def test_given_names_missing_file_is_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(evidence, "PROPERNAMES_PATH", str(tmp_path / "absent"))
    assert given_names() == frozenset()
    assert is_given_name("Jane") is False


def test_given_names_unreadable_path_is_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(evidence, "PROPERNAMES_PATH", str(tmp_path))  # a directory
    assert given_names() == frozenset()


# --- middle initials (review of #18) --------------------------------------------------

DEREK = ["Derek", "A.", "Fay"]


@pytest.mark.parametrize("handle, pattern, detail", [
    ("derek.fay", "given.family", "derek.fay = Derek + Fay"),
    ("derekfay", "givenfamily", "derekfay = Derek + Fay"),
    ("dfay", "initial+family", "dfay = D + Fay"),
])
def test_middle_initial_may_be_left_out_of_the_handle(handle, pattern, detail):
    fits = align_handle(handle, DEREK)
    assert fits and fits[0].kind == "full"
    assert (fits[0].pattern, fits[0].detail) == (pattern, detail)
    # The initial goes with the family name: Derek | A. Fay.
    split = handle_split(handle, DEREK, keep_order=True)
    assert split is not None and split.split == ((0, 1), (1, 3))


def test_middle_initial_spelled_out_in_the_handle_still_fits():
    assert any(fit.kind == "full" for fit in align_handle("derek.a.fay", DEREK))
    assert any(fit.kind == "full" for fit in align_handle("dafay", DEREK))


def test_middle_initial_word_fits_keep_their_index():
    assert [(fit.kind, fit.word) for fit in align_handle("fay", DEREK)] == [("word", 2)]
    assert [(fit.kind, fit.word) for fit in align_handle("derek", DEREK)] == [("word", 0)]


def test_family_first_handle_with_a_middle_initial():
    split = handle_split("fay.derek", DEREK)
    assert split is not None and split.pattern == "given.family"
    assert split.split == ((1, 3), (0, 1))


def test_initials_are_dropped_only_when_two_words_remain():
    assert align_handle("jane", ["Jane", "D."]) == align_handle("jane", ["Jane", "D"])
    assert [fit.kind for fit in align_handle("jane", ["Jane", "D."])] == ["word"]
    assert align_handle("sunny", DEREK) == []
    # A name without initials is aligned exactly as before.
    assert [fit.pattern for fit in align_handle("jane.doe", ["Jane", "Doe"])] == [
        "given.family", "family.given"]
