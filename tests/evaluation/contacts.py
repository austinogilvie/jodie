"""Made-up contacts with their true fields, for evaluating the parser.

Every person, company and address here is invented; domains are reserved
documentation domains (``example.com``, ``*.example``), fictional company
names, or webmail. Each contact lists the arguments a user would type to
``jodie new`` (``args``), any field flags (``flags``, keyed by field name), and
the fields a correct parser returns.

Conventions:

* ``company`` is the company the contact should be saved with. When no
  argument names a company and the email has a work domain, that is the
  company inferred from the domain (``jane@mail.acme.co.uk`` -> ``Acme``).
* ``order_free_name`` marks contacts whose given/family order cannot be
  recovered once the arguments are shuffled (the name is typed as unquoted
  single words and nothing else pins the order). In shuffled orders either
  order of the two name words counts as correct.
* ``name_words`` is set on contacts whose name is typed as unquoted single
  words in an order that carries meaning (``Jan`` ``de`` ``Vries``: the
  particle belongs to the word after it). The first ``name_words`` arguments
  are that name; they stay together and in order while the other arguments
  move around them.
* ``expect_ambiguous`` marks input the spec says must be reported as
  ambiguous (#15, section 5).
* ``spec`` names the spec #15 row or criterion a contact comes from.
"""

from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

FIELDS = ("first_name", "last_name", "company", "title")


@dataclass(frozen=True)
class EvalContact:
    id: str
    args: Tuple[str, ...]
    first_name: Optional[str]
    last_name: Optional[str]
    company: Optional[str] = None
    title: Optional[str] = None
    email: Optional[str] = None
    flags: Dict[str, str] = field(default_factory=dict)
    order_free_name: bool = False
    name_words: int = 0
    expect_ambiguous: bool = False
    spec: str = ""

    def expected(self) -> Dict[str, Optional[str]]:
        return {name: getattr(self, name) for name in FIELDS}


def _c(id, args, first, last, company=None, title=None, email=None, **kwargs):
    return EvalContact(id, tuple(args), first, last, company, title, email, **kwargs)


CONTACTS = (
    # ---- Spec #15 failures table (every row) -------------------------------
    _c("f1-unquoted-name-after-email", ["jane.doe@acme.example.com", "Jane", "Doe"],
       "Jane", "Doe", "Acme", email="jane.doe@acme.example.com",
       spec="failures: unquoted name after the email"),
    _c("f2-jacobsenk-any-order", ["Karen", "Jacobsen", "Acme", "jacobsenk28@gmail.com"],
       "Karen", "Jacobsen", "Acme", email="jacobsenk28@gmail.com", order_free_name=True,
       spec="failures: result depends on argument order"),
    _c("f3-long-title-ampersand",
       ["Head of Corporate Development & Strategic Partnerships", "Jane Doe",
        "jane.doe@acme.example.com", "Acme"],
       "Jane", "Doe", "Acme", "Head of Corporate Development & Strategic Partnerships",
       email="jane.doe@acme.example.com", spec="failures: half of a title beats a name"),
    _c("f4-title-at-company", ["Jane Doe", "Tax Associate at Acme"],
       "Jane", "Doe", "Acme", "Tax Associate", spec="failures: Title at Company"),
    _c("f5-title-only-free-text", ["VP Engineering jane@acme.example.com"],
       None, None, "Acme", "VP Engineering", email="jane@acme.example.com",
       spec="failures: a title read as a name"),
    _c("f6-given-then-family-fragment", ["Jan", "de la Cruz Silva", "jan@example.com"],
       "Jan", "de la Cruz Silva", None, email="jan@example.com",
       spec="failures: given name becomes the company"),
    _c("f7-last-flag-completes-name", ["Maria del Carmen"],
       "Maria del Carmen", "Ruiz", flags={"last_name": "Ruiz"},
       spec="failures: del Carmen dropped"),
    _c("f8-subdomain", ["Jane Doe", "jane@mail.acme.co.uk"],
       "Jane", "Doe", "Acme", email="jane@mail.acme.co.uk",
       spec="failures: subdomain taken for the company"),
    _c("f9-personal-domain", ["Jane Doe", "me@janedoe.example"],
       "Jane", "Doe", None, email="me@janedoe.example",
       spec="failures: personal domain taken for an employer"),

    # ---- Spec #15 acceptance criteria --------------------------------------
    _c("a-karen-jacobsen-full-handle", ["Karen", "Jacobsen", "Acme", "karen.jacobsen@gmail.com"],
       "Karen", "Jacobsen", "Acme", email="karen.jacobsen@gmail.com",
       spec="acceptance: all 24 orders"),
    _c("a-whole-name-beats-one-word", ["Jane Doe", "Jane", "jane@acme.example.com"],
       "Jane", "Doe", "Jane", email="jane@acme.example.com",
       spec="acceptance: handle_full outranks handle_word"),
    _c("a-ana-grouped", ["Ana", "Garcia Lopez", "ana@globex.example.com"],
       "Ana", "Garcia Lopez", "Globex", email="ana@globex.example.com",
       spec="acceptance: grouping gives given and family"),
    _c("a-plain-webmail-no-question", ["Jane Doe", "Acme", "jane@gmail.com"],
       "Jane", "Doe", "Acme", email="jane@gmail.com",
       spec="acceptance: no question, no warning"),
    _c("a-maria-ambiguous", ["Maria del Carmen", "Ruiz", "maria@gmail.com"],
       "Maria del Carmen", "Ruiz", None, email="maria@gmail.com", expect_ambiguous=True,
       spec="acceptance: ambiguous"),
    _c("a-maria-handle-no-split", ["Maria del Carmen", "maria.del.carmen@gmail.com"],
       "Maria del Carmen", "Ruiz", None, email="maria.del.carmen@gmail.com",
       flags={"last_name": "Ruiz"}, spec="acceptance: handle confirms name, not split"),
    _c("a-first-flag-replaces", ["Jane Doe"], "Janet", "Doe", flags={"first_name": "Janet"},
       spec="acceptance: name flag table"),
    _c("a-first-flag-completes-particle", ["de la Cruz Silva"], "Jan", "de la Cruz Silva",
       flags={"first_name": "Jan"}, spec="acceptance: name flag table"),
    _c("a-first-flag-de-vries", ["de Vries"], "Jan", "de Vries", flags={"first_name": "Jan"},
       spec="acceptance: name flag table"),
    _c("a-last-flag-boundary", ["Ana Garcia Lopez"], "Ana Garcia", "Lopez",
       flags={"last_name": "Lopez"}, spec="acceptance: name flag table"),
    _c("a-last-flag-two-word-default", ["Mary Jane"], "Mary", "Watson",
       flags={"last_name": "Watson"}, spec="acceptance: name flag table (two-word default)"),
    _c("a-company-flag-consumes", ["Jane Doe", "Acme"], "Jane", "Doe", "Acme Corp",
       flags={"company": "Acme Corp"}, spec="acceptance: flag consumes restated fragment"),
    _c("a-title-comma", ["Jane Doe", "VP, Engineering", "Acme"],
       "Jane", "Doe", "Acme", "VP, Engineering", spec="acceptance: VP, Engineering"),

    # ---- Handle shapes ------------------------------------------------------
    _c("h-initial-family", ["Tomas Lindqvist", "Initech", "tlindqvist@initech.example"],
       "Tomas", "Lindqvist", "Initech", email="tlindqvist@initech.example"),
    _c("h-family-given", ["Lena Fischer", "Northwind Labs", "fischer.lena@northwindlabs.example"],
       "Lena", "Fischer", "Northwind Labs", email="fischer.lena@northwindlabs.example"),
    _c("h-nickname", ["William Hart", "Globex", "bill@globex.example.com"],
       "William", "Hart", "Globex", email="bill@globex.example.com"),
    _c("h-initials-only", ["Grace Okafor", "Initech", "go@initech.example"],
       "Grace", "Okafor", "Initech", email="go@initech.example"),
    _c("h-unquoted-given-handle", ["Noah", "Bennett", "Initech", "noah@initech.example"],
       "Noah", "Bennett", "Initech", email="noah@initech.example", order_free_name=True),

    # ---- Longer names ---------------------------------------------------------
    _c("n-van-particle", ["Daniel van Horn Bell", "Acme", "daniel@acme.example.com"],
       "Daniel", "van Horn Bell", "Acme", email="daniel@acme.example.com"),
    _c("n-compound-given", ["Jean-Luc Moreau", "Globex", "jeanluc.moreau@globex.example.com"],
       "Jean-Luc", "Moreau", "Globex", email="jeanluc.moreau@globex.example.com"),

    # ---- Companies --------------------------------------------------------------
    _c("c-company-is-given-name", ["Olivia Grant", "Grace", "olivia@grace.example"],
       "Olivia", "Grant", "Grace", email="olivia@grace.example"),
    _c("c-company-chase", ["Marcus Hale", "Chase", "marcus.hale@gmail.com"],
       "Marcus", "Hale", "Chase", email="marcus.hale@gmail.com"),
    _c("c-legal-suffix", ["Sofia Rossi", "Acme Inc", "srossi@acme.example.com"],
       "Sofia", "Rossi", "Acme Inc", email="srossi@acme.example.com"),
    _c("c-three-word-company", ["Ethan Park", "Northwind Robotics Group", "ethan@northwind.example"],
       "Ethan", "Park", "Northwind Robotics Group", email="ethan@northwind.example"),
    _c("c-co-uk", ["Omar Haddad", "Globex", "omar.haddad@globex.co.uk"],
       "Omar", "Haddad", "Globex", email="omar.haddad@globex.co.uk"),
    _c("c-personal-domain-with-company", ["Ines Duarte", "Initech", "ines@inesduarte.example"],
       "Ines", "Duarte", "Initech", email="ines@inesduarte.example"),
    _c("c-domain-only", ["Samuel Okoye", "samuel.okoye@northwindlabs.example"],
       "Samuel", "Okoye", "Northwindlabs", email="samuel.okoye@northwindlabs.example"),

    # ---- Titles -----------------------------------------------------------------
    _c("t-one-word", ["Chloe Martin", "Engineer", "Initech", "chloe.martin@initech.example"],
       "Chloe", "Martin", "Initech", "Engineer", email="chloe.martin@initech.example"),
    _c("t-head-of", ["Hannah Weber", "Head of Product", "Globex", "hannah.weber@globex.example.com"],
       "Hannah", "Weber", "Globex", "Head of Product", email="hannah.weber@globex.example.com"),
    _c("t-eight-words",
       ["Felix Hartmann", "Senior Director of Global Sales and Business Operations", "Initech"],
       "Felix", "Hartmann", "Initech", "Senior Director of Global Sales and Business Operations"),

    # ---- Phones and URLs mixed in ------------------------------------------------
    _c("m-phone-and-url",
       ["Yuki Tanaka", "Globex", "yuki@globex.example.com", "(212) 555-0142",
        "https://globex.example.com"],
       "Yuki", "Tanaka", "Globex", email="yuki@globex.example.com"),

    # ---- Shapes found by replaying a history (review of #18) -------------------
    _c("r-signature-middle-initial",
       ["derek.fay@ucr.example\ndfay@fastmail.fm\n\n\nDerek A. Fay, Ph.D.\n"
        "Associate Professor\nDepartment of Anthropology\n"
        "University of California, Riverside\nWatkins Hall\nRiverside, CA 92521-0418"],
       "Derek", "A. Fay", "University of California, Riverside", "Associate Professor",
       email="derek.fay@ucr.example"),
    _c("r-role-word-prefix-domain",
       ["Nina Shaw", "nina@deltavcapital.example", "https://www.linkedin.com/in/nina-shaw/",
        "Investor", "Delta-V"],
       "Nina", "Shaw", "Delta-V", "Investor", email="nina@deltavcapital.example"),
    _c("r-role-word-webmail", ["Nina Shaw", "nina@gmail.com", "Investor", "Acme"],
       "Nina", "Shaw", "Acme", "Investor", email="nina@gmail.com"),
    _c("r-role-word-inferred-company", ["Jean-Luc Picard", "jlpicard@starfleet.example", "Captain"],
       "Jean-Luc", "Picard", "Starfleet", "Captain", email="jlpicard@starfleet.example"),
    _c("r-signature-profession",
       ["Tara Yam, MD\nDermatologist\nYam Dermatology\ndr.tara.yam@yamdermatology.example\n"
        "https://yamdermatology.example/\n"],
       "Tara", "Yam", "Yam Dermatology", "Dermatologist",
       email="dr.tara.yam@yamdermatology.example"),
    _c("r-quoted-span-in-one-argument",
       ["Molly Hoff molly@sixthirty.example https://linkedin.com/in/mollyhoff +1.314.555.0132 "
        "'Director of Corporate Partnerships'"],
       "Molly", "Hoff", "Sixthirty", "Director of Corporate Partnerships",
       email="molly@sixthirty.example"),
    _c("r-title-with-commas-at",
       ["Kevin Merr", "kevin@onefootprod.example",
        "Director, Theatre, Broadcast Entertainment at One Foot Productions"],
       "Kevin", "Merr", "One Foot Productions", "Director, Theatre, Broadcast Entertainment",
       email="kevin@onefootprod.example"),
    _c("r-two-roles-one-title",
       ["Jerry Cow", "jerry@shmaltzbrewing.example", "Owner, President", "Shmaltz Brewing"],
       "Jerry", "Cow", "Shmaltz Brewing", "Owner, President", email="jerry@shmaltzbrewing.example"),
    _c("r-title-company-location", ["Jane Doe", "CEO, Acme, Berlin, Germany", "jane@gmail.com"],
       "Jane", "Doe", "Acme", "CEO", email="jane@gmail.com"),
    _c("r-family-or-company-work-domain", ["Maria del Carmen", "Ruiz", "maria@acme.example.com"],
       "Maria del Carmen", "Ruiz", "Acme", email="maria@acme.example.com",
       expect_ambiguous=True, spec="review of #18: tier 8 compares readings with the same name"),

    # ---- Unquoted names with a surname particle (order of the name words kept) --
    _c("p-particle-webmail", ["Jan", "de", "Vries", "jan@gmail.com"],
       "Jan", "de Vries", None, email="jan@gmail.com", name_words=3,
       spec="particle typed as its own argument joins the family name"),
    _c("p-particle-two-words-after", ["Maria", "del", "Carmen", "Ruiz", "maria@gmail.com"],
       "Maria", "del Carmen Ruiz", None, email="maria@gmail.com", name_words=4,
       spec="no evidence of a company: every word stays in the name"),
    _c("p-particle-company-by-domain",
       ["Daniel", "van", "Horn", "Bell", "Globex", "dan@globex.example"],
       "Daniel", "van Horn Bell", "Globex", email="dan@globex.example", name_words=4,
       spec="the domain names the company; the rest is the name"),
    _c("p-particle-company-by-handle", ["Jan", "de", "Vries", "Acme", "jdevries@gmail.com"],
       "Jan", "de Vries", "Acme", email="jdevries@gmail.com", name_words=3,
       spec="the handle is explained by the shorter name; the word left over is the company"),
)
