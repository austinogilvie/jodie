"""Run a parser over the evaluation contacts in every argument order and score it.

A parser is any callable ``parse_fn(args, flags)``:

* ``args`` is the list of argument strings, in the order being tried;
* ``flags`` maps field names (``first_name``, ``last_name``, ``company``,
  ``title``, ``email``) to the value of the corresponding flag, and is empty
  for most contacts.

It returns either a fields dict, or ``(fields, is_ambiguous)`` for a parser
that can report an ambiguity. ``adapt`` is the one place that turns either
shape into the four scored fields, so a new parser only needs its own
``parse_fn``. ``parse_current`` wraps today's ``parse_contact``.

Scoring compares values case-insensitively with whitespace collapsed, and
treats ``None`` and ``""`` alike. The as-typed order is always tried first.
"""

import itertools
import random
import zlib
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .contacts import CONTACTS, FIELDS, EvalContact

Fields = Dict[str, Optional[str]]
ParseFn = Callable[[List[str], Dict[str, str]], Any]

def parse_current(args: List[str], flags: Dict[str, str]) -> Tuple[Dict[str, Any], bool]:
    """Today's parser: ``parse_contact`` with the flags passed as constraints.

    Returns ``(fields of the best reading, whether the input is ambiguous)``.
    """
    from jodie.parsers.interpreter import parse_contact

    outcome = parse_contact(list(args), dict(flags))
    return outcome.best.fields, outcome.is_ambiguous


def tier_current(args: List[str], flags: Dict[str, str]) -> Optional[str]:
    """The tier that decided today's parser's answer (see ``deciding_tier``)."""
    from jodie.parsers.interpreter import deciding_tier

    return deciding_tier(list(args), dict(flags))


# Rows of the "decided by" table, in this order; tiers come from the parser.
DECIDED_ROWS = ("1a", "1b", "2", "3", "4", "5", "6", "7", "8", "order", "ambiguous", "only reading")
DECIDED_LABELS = {
    "1a": "handle explained by the whole name", "1b": "handle equals one name word",
    "2": "company matches the domain", "3": "title phrase", "4": "grouping",
    "5": "name and company shape", "6": "given-names list", "7": "fewer fragments left over",
    "8": "stated company over inferred", "order": "level; typed order",
    "ambiguous": "level; reported as ambiguous", "only reading": "no other contact to compare",
}


def adapt(result: Any) -> Tuple[Fields, bool]:
    """Turn a parser result into ``(scored fields, is_ambiguous)``.

    Accepts a fields dict or a ``(fields, is_ambiguous)`` tuple. The title is
    read from ``title`` or, as the current parser names it, ``job_title``.
    """
    ambiguous = False
    if isinstance(result, tuple):
        result, ambiguous = result
    result = result or {}
    title = result.get("title", result.get("job_title"))
    fields = {
        "first_name": result.get("first_name"),
        "last_name": result.get("last_name"),
        "company": result.get("company"),
        "title": title,
    }
    return fields, bool(ambiguous)


def _norm(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = " ".join(str(value).split()).casefold()
    return text or None


def select_orders(contact: EvalContact, max_orders: int = 24) -> List[Tuple[str, ...]]:
    """The argument orders to try: as typed first, then up to ``max_orders`` in all.

    When there are more permutations than ``max_orders``, the rest are drawn
    with a random generator seeded from the contact id, so the selection is
    the same on every run. The first ``contact.name_words`` arguments move as
    one block, in the order typed.
    """
    typed = tuple(contact.args)
    block = max(contact.name_words, 1)
    units = [typed[:block]] + [(argument,) for argument in typed[block:]]
    others = [
        p for p in (tuple(itertools.chain.from_iterable(order))
                    for order in itertools.permutations(units))
        if p != typed
    ]
    others = list(dict.fromkeys(others))  # repeated words give repeated orders
    room = max(max_orders - 1, 0)
    if len(others) > room:
        rng = random.Random(zlib.crc32(contact.id.encode("utf-8")))
        others = rng.sample(others, room)
    return [typed] + others


def _wrong_fields(contact: EvalContact, got: Fields, shuffled: bool) -> Dict[str, Tuple[Any, Any]]:
    expected = contact.expected()
    wrong = {}
    for name in FIELDS:
        if _norm(expected[name]) != _norm(got[name]):
            wrong[name] = (expected[name], got[name])
    if shuffled and contact.order_free_name:
        swapped = (_norm(got["last_name"]), _norm(got["first_name"]))
        if swapped == (_norm(expected["first_name"]), _norm(expected["last_name"])):
            wrong.pop("first_name", None)
            wrong.pop("last_name", None)
    return wrong


@dataclass
class FieldScore:
    correct: int = 0
    wrong: int = 0


@dataclass
class Failure:
    contact_id: str
    args: Tuple[str, ...]
    wrong: Dict[str, Tuple[Any, Any]]   # field -> (expected, got)
    ambiguous: bool


@dataclass
class ContactResult:
    contact_id: str
    orders: int
    correct_orders: int
    stable: bool
    ambiguous_orders: int
    expect_ambiguous: bool


@dataclass
class Report:
    contacts: int = 0
    orders: int = 0
    fields: Dict[str, FieldScore] = field(default_factory=lambda: {n: FieldScore() for n in FIELDS})
    correct_orders: int = 0
    contacts_always_correct: int = 0
    order_stable: int = 0
    ambiguities: int = 0               # orders where the parser reported one
    ambiguities_expected: int = 0      # ... on contacts expected to be ambiguous
    ambiguities_missed: int = 0        # expected-ambiguous orders with none reported
    # Runs decided at each tier: the first tier where the best reading beats
    # the runner-up. Empty for a parser that cannot say.
    tier_decided: Dict[str, int] = field(default_factory=dict)
    results: List[ContactResult] = field(default_factory=list)
    failures: List[Failure] = field(default_factory=list)


TierFn = Callable[[List[str], Dict[str, str]], Optional[str]]


def evaluate(parse_fn: ParseFn, contacts: Sequence[EvalContact] = CONTACTS,
             max_orders: int = 24, tier_fn: Optional[TierFn] = None) -> Report:
    """Run ``parse_fn`` over ``contacts`` in up to ``max_orders`` orders each.

    ``tier_fn(args, flags)`` names the tier that decided a run; it defaults to
    ``tier_current`` when ``parse_fn`` is ``parse_current`` and is otherwise
    off, so a parser without tiers gets no "decided by" table.

    Returns a ``Report`` with per-field correct/wrong counts over every
    (contact, order) run, the number of fully correct runs, contacts correct
    in every order, order-stable contacts (identical output in every order),
    ambiguity counts and one ``Failure`` per run with a wrong field.
    """
    report = Report()
    if tier_fn is None and parse_fn is parse_current:
        tier_fn = tier_current
    for contact in contacts:
        orders = select_orders(contact, max_orders)
        outputs = set()
        correct = ambiguous_orders = 0
        for index, args in enumerate(orders):
            got, ambiguous = adapt(parse_fn(list(args), dict(contact.flags)))
            outputs.add(tuple(_norm(got[name]) for name in FIELDS))
            wrong = _wrong_fields(contact, got, shuffled=index > 0)
            for name in FIELDS:
                score = report.fields[name]
                if name in wrong:
                    score.wrong += 1
                else:
                    score.correct += 1
            if ambiguous:
                ambiguous_orders += 1
            if tier_fn is not None:
                decided = tier_fn(list(args), dict(contact.flags)) or "only reading"
                report.tier_decided[decided] = report.tier_decided.get(decided, 0) + 1
            if wrong:
                report.failures.append(Failure(contact.id, args, wrong, ambiguous))
            else:
                correct += 1

        report.contacts += 1
        report.orders += len(orders)
        report.correct_orders += correct
        report.contacts_always_correct += correct == len(orders)
        report.order_stable += len(outputs) == 1
        report.ambiguities += ambiguous_orders
        if contact.expect_ambiguous:
            report.ambiguities_expected += ambiguous_orders
            report.ambiguities_missed += len(orders) - ambiguous_orders
        report.results.append(ContactResult(
            contact.id, len(orders), correct, len(outputs) == 1,
            ambiguous_orders, contact.expect_ambiguous,
        ))
    return report


def _show(value: Any) -> str:
    return "-" if value in (None, "") else repr(value)


def format_report(report: Report, examples: int = 1) -> str:
    """Render ``report`` as plain text: totals, per-field scores, failing contacts.

    For each contact that is wrong in some order, ``examples`` failing runs
    are shown with the expected and actual value of every wrong field.
    """
    lines = [
        f"contacts: {report.contacts}   orders run: {report.orders}",
        f"fully correct orders: {report.correct_orders}/{report.orders}",
        f"contacts correct in every order: {report.contacts_always_correct}/{report.contacts}",
        f"order-stable contacts: {report.order_stable}/{report.contacts}",
        f"ambiguities raised: {report.ambiguities} "
        f"(on expected-ambiguous contacts: {report.ambiguities_expected}; "
        f"missed: {report.ambiguities_missed})",
        "",
        f"{'field':<12} {'correct':>8} {'wrong':>8}",
    ]
    for name in FIELDS:
        score = report.fields[name]
        lines.append(f"{name:<12} {score.correct:>8} {score.wrong:>8}")

    if report.tier_decided:
        lines += ["", "decided by (first tier where the best reading beats the runner-up):"]
        rows = list(DECIDED_ROWS) + sorted(set(report.tier_decided) - set(DECIDED_ROWS))
        for row in rows:
            count = report.tier_decided.get(row, 0)
            label = DECIDED_LABELS.get(row, "")
            lines.append(f"  {row:<13}{count:>5}  {label}".rstrip())

    failing = [r for r in report.results if r.correct_orders < r.orders]
    if failing:
        lines += ["", f"contacts wrong in some order ({len(failing)}):"]
    by_contact: Dict[str, List[Failure]] = {}
    for failure in report.failures:
        by_contact.setdefault(failure.contact_id, []).append(failure)
    for result in failing:
        stable = "stable" if result.stable else "unstable"
        lines.append(f"  {result.contact_id}: {result.correct_orders}/{result.orders} correct, {stable}")
        for failure in by_contact.get(result.contact_id, [])[:examples]:
            lines.append(f"    args {list(failure.args)}")
            for name, (expected, got) in failure.wrong.items():
                lines.append(f"      {name}: expected {_show(expected)}, got {_show(got)}")
    return "\n".join(lines)
