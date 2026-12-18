#!/usr/bin/env python3
# jodie/cli/__doc__.py
"""jodie - Manage macOS Contacts.app from command line!

Usage:
    jodie new TEXT... [options]
    jodie new [options]
    jodie new --paste [options]
    jodie new --stdin [options]
    jodie new --explicit EMAIL NAME [COMPANY] [TITLE] [options]

Arguments:
    TEXT                                Contact text to parse automatically.
    EMAIL                               Email address for explicit positional mode.
    NAME                                Full name for explicit positional mode.
    COMPANY                             Company name for explicit positional mode.
    TITLE                               Job title for explicit positional mode.

Text and Flags:
    A field flag is a fixed fact: it sets its field, and the text is read
    around it. A fragment of the text that restates a flag value is used up
    by it, and every other fragment is read as usual: with --company Acme, a
    leftover word can only be part of the name. Websites from the text, the
    website flags and the LinkedIn flag are combined, in that order, without
    duplicates. With no company in the text or flags, a work email domain
    gives one, shown as inferred (jane@mail.acme.co.uk gives Acme).
    Contact text and flag values cannot start with a dash: a '--' or an
    option such as --dry-run in their place is an error. Explicit positional
    mode reads only its positional fields; a field flag with it is an error.

Name Flags:
    The aliases --given-name and --family-name are --first and --last. Both
    name flags together always set both names. One name flag sets its own
    name, and the text name fills the other by the first rule that applies:
      "Ana Garcia Lopez" --last Lopez    Ana Garcia / Lopez  (flag ends the text)
      "Jane Doe" --first Janet           Janet / Doe   (two words: a full name)
      "Mary Jane" --last Watson          Mary / Watson (same default)
      "Maria del Carmen" --last Ruiz     Maria del Carmen / Ruiz  (the rest)
      "de la Cruz Silva" --first Jan     Jan / de la Cruz Silva   (the rest)
    For Mary Jane / Watson pass both flags. Two spellings of one flag with
    different values (--first and --given-name) are an error.

Ambiguity:
    When two readings of the text are equally supported and differ in the
    name or company, nothing is guessed. "Maria del Carmen" Ruiz
    maria@gmail.com could be Maria del Carmen / Ruiz or a person at a
    company named Ruiz. At a terminal jodie shows both and asks which to
    save. Anywhere else (pipes, scripts, --stdin) it saves nothing, prints
    both readings and exits 2; pass --family-name Ruiz or --company Ruiz.
    Quote names of three or more words, or pass a name flag.

Exit Status:
    0 saved or previewed, 1 an error or missing fields, 2 ambiguous and
    nothing saved.

Input Modes:
    --paste                             Read contact text from clipboard.
    --stdin                             Read contact text from stdin.
    --explicit                          Use positional fields: EMAIL NAME [COMPANY] [TITLE].
    -A --auto                           Force automatic parsing. Default for TEXT input.

Contact Fields:
    -E EMAIL --email=EMAIL              Email address.
    -F FIRST --first=FIRST              First (given) name.
    --given-name=FIRST                  Given name (alias for --first).
    --first-name=FIRST                  First name (alias for --first).
    --firstname=FIRST                   First name (alias for --first).
    -L LAST --last=LAST                 Last (family) name.
    --family-name=LAST                  Family name (alias for --last).
    --last-name=LAST                    Last name (alias for --last).
    --lastname=LAST                     Last name (alias for --last).
    -U NAME --full-name=NAME            Full name.
    --name=NAME                         Full name (alias for --full-name).
    -P PHONE --phone=PHONE              Phone number.
    -T TITLE --title=TITLE              Job title.
    -C COMPANY --company=COMPANY        Company name.
    -W WEBSITES --websites=WEBSITES     Comma-separated list of websites/URLs.
    --website=WEBSITES                  Website URLs (alias for --websites).
    --linkedin=URL                      LinkedIn profile URL (auto-labeled as LinkedIn).

Output:
    -D --dry-run                        Preview the contact, the evidence for each field and whether it can be saved.
    --json                              With --dry-run: print the outcome as one JSON object.

General:
    -H --help                           Show this screen.
    -V --version                        Show version.

"""

__version__     = '0.2.0'
__title__       = "jodie"
__license__     = "MIT"
__description__ = "Jodie lets you add contacts to Contacts.app on macOS from command line"
__keywords__    = "macOS Contacts.app Contact management Contacts command line tool CLI"
__author__      = "austin"
__email__       = "tips@cia.lol"
__url__         = "https://github.com/austinogilvie/jodie"


__all__ = ['__version__', '__description__', '__url__', '__doc__']
