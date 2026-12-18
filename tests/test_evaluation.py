"""Tests for the evaluation runner (tests/evaluation)."""

from tests.evaluation import (
    CONTACTS,
    EvalContact,
    adapt,
    evaluate,
    format_report,
    parse_current,
    select_orders,
)
from tests.evaluation.runner import DECIDED_ROWS


def stub_parser(args, flags):
    """Deterministic stand-in parser.

    The first argument with a space is the name; otherwise the first two
    single words are first and last name in the order given. ``Acme`` is the
    company. Any input containing ``Ruiz`` is reported as ambiguous.
    """
    multi = [a for a in args if " " in a]
    singles = [a for a in args if " " not in a and a != "Acme"]
    first, last = multi[0].split(" ", 1) if multi else (singles[0], singles[1])
    fields = {
        "first_name": first,
        "last_name": last,
        "company": "Acme" if "Acme" in args else None,
        "job_title": flags.get("title"),
    }
    return (fields, True) if "Ruiz" in args else fields


STUB_CONTACTS = (
    EvalContact("grouped", ("Jane Doe", "Acme"), "Jane", "Doe", "Acme"),
    EvalContact("order-free", ("Noah", "Bennett"), "Noah", "Bennett", order_free_name=True),
    EvalContact("order-fixed", ("Noah", "Bennett"), "Noah", "Bennett"),
    EvalContact("ambiguous", ("Jane Doe", "Ruiz"), "Jane", "Doe", expect_ambiguous=True),
    EvalContact("title-flag", ("Jane Doe",), "Jane", "Doe", title="CEO", flags={"title": "CEO"}),
)


def test_runner_scores_stub_parser():
    report = evaluate(stub_parser, STUB_CONTACTS)

    assert report.contacts == 5
    assert report.orders == 9
    assert report.correct_orders == 8
    assert report.contacts_always_correct == 4
    assert report.order_stable == 3          # order-free and order-fixed vary
    assert report.ambiguities == 2
    assert report.ambiguities_expected == 2
    assert report.ambiguities_missed == 0
    assert {n: (s.correct, s.wrong) for n, s in report.fields.items()} == {
        "first_name": (8, 1), "last_name": (8, 1), "company": (9, 0), "title": (9, 0),
    }
    (failure,) = report.failures
    assert failure.contact_id == "order-fixed"
    assert failure.args == ("Bennett", "Noah")
    assert failure.wrong == {"first_name": ("Noah", "Bennett"), "last_name": ("Bennett", "Noah")}

    text = format_report(report)
    assert "fully correct orders: 8/9" in text
    assert "order-fixed: 1/2 correct, unstable" in text
    assert "first_name: expected 'Noah', got 'Bennett'" in text


def test_select_orders():
    four = EvalContact("four", ("a", "b", "c", "d"), None, None)
    orders = select_orders(four, max_orders=24)
    assert len(orders) == 24 == len(set(orders))
    assert orders[0] == four.args

    five = EvalContact("five", ("a", "b", "c", "d", "e"), None, None)
    capped = select_orders(five, max_orders=10)
    assert len(capped) == 10 == len(set(capped))
    assert capped[0] == five.args
    assert capped == select_orders(five, max_orders=10)   # deterministic

    assert select_orders(four, max_orders=1) == [four.args]
    repeated = EvalContact("repeated", ("x", "x"), None, None)
    assert select_orders(repeated) == [("x", "x")]

    # The unquoted words of a name move as one block, in the order typed.
    block = EvalContact("block", ("Jan", "de", "Vries", "Acme", "j@x.example"), None, None,
                        name_words=3)
    moved = select_orders(block)
    assert len(moved) == 6 == len(set(moved)) and moved[0] == block.args
    for order in moved:
        start = order.index("Jan")
        assert order[start:start + 3] == ("Jan", "de", "Vries")


def test_adapt_accepts_both_result_shapes():
    fields = {"first_name": "Jane", "last_name": "Doe", "company": None, "job_title": "CEO"}
    assert adapt(fields) == ({"first_name": "Jane", "last_name": "Doe",
                              "company": None, "title": "CEO"}, False)
    assert adapt((dict(fields, title="CTO"), True))[0]["title"] == "CTO"
    assert adapt((fields, True))[1] is True


def test_evaluation_set_is_well_formed():
    assert 30 <= len(CONTACTS) <= 60
    assert len({c.id for c in CONTACTS}) == len(CONTACTS)
    failures_rows = [c for c in CONTACTS if c.spec.startswith("failures:")]
    assert len(failures_rows) == 9
    for contact in CONTACTS:
        assert contact.args
        if contact.email:
            assert any(contact.email in arg for arg in contact.args)


def test_report_counts_the_deciding_tier():
    report = evaluate(parse_current, max_orders=2)
    assert sum(report.tier_decided.values()) == report.orders
    assert set(report.tier_decided) <= set(DECIDED_ROWS)
    assert report.tier_decided.get("ambiguous", 0) == report.ambiguities
    text = format_report(report)
    assert "decided by (first tier where the best reading beats the runner-up):" in text
    for row in DECIDED_ROWS:
        assert any(line.split()[:1] == [row.split()[0]] for line in text.splitlines())

    # A parser that reports no tiers gets no table; a tier function can be supplied.
    plain = evaluate(lambda args, flags: {}, max_orders=1)
    assert plain.tier_decided == {} and "decided by" not in format_report(plain)
    fixed = evaluate(lambda args, flags: {}, max_orders=1, tier_fn=lambda args, flags: "5")
    assert fixed.tier_decided == {"5": fixed.orders}


def test_report_for_current_parser():
    # No numeric gate: the report is for finding errors, not for passing a threshold.
    report = evaluate(parse_current, max_orders=1)
    assert report.contacts == len(CONTACTS)
    assert report.orders == len(CONTACTS)
    assert "fully correct orders:" in format_report(report)
