# Jodie

A command line tool to quickly save new contacts to Contacts.app on macOS.

Named for [Jodie Foster](https://en.wikipedia.org/wiki/Jodie_Foster) for her stellar performance in [Contact](https://en.wikipedia.org/wiki/Contact_(1997_American_film)).

![Jodie Foster in Contact](jodie-foster-contact.gif)

## Installation

```bash
pip install jodie
```

Or install from source:

```bash
git clone git@github.com:austinogilvie/jodie.git
cd jodie
pip install .
```

After installation, both `jodie` and `jodie-cli` commands are available.

## Quick Start

```bash
# Smart parsing (default) - jodie figures out what's what
jodie new "Jane Doe" jane@acme.example.com "Acme Inc" "CEO"

# Preview before saving
jodie new "Jane Doe" jane@acme.example.com --dry-run

# Parse from clipboard (copy an email signature first)
jodie new --paste

# Parse from stdin
echo "Jane Doe <jane@acme.example.com>" | jodie new --stdin
```

## Usage

```
jodie - Manage macOS Contacts.app from command line!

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
```

## Examples

### Smart Parsing (Default)

Just pass the information in any order - jodie figures it out:

```bash
jodie new "Jane Doe" jane@acme.example.com "Acme Inc" "CEO" "https://linkedin.com/in/janedoe"
```

### Preview with --dry-run

See what jodie read, and why, before saving:

```bash
jodie new jdoe@acme.example.com "Jane Doe" "VP, Engineering" --dry-run
```

Output:
```
┌─────────────────────────────────────────────────────────────────────┐
│                           Contact Preview                           │
├────────────┬───────────────────────┬────────────────────────────────┤
│ Field      │ Value                 │ Source                         │
├────────────┼───────────────────────┼────────────────────────────────┤
│ First Name │ Jane                  │ handle jdoe = J + Doe          │
│            │                       │ Jane is a given name           │
│ Last Name  │ Doe                   │ handle jdoe = J + Doe          │
│            │                       │ two-word name                  │
│ Email      │ jdoe@acme.example.com │ found in the text              │
│ Title      │ VP, Engineering       │ recognised title phrase        │
│ Company    │ Acme                  │ inferred from acme.example.com │
└────────────┴───────────────────────┴────────────────────────────────┘

Can be saved: run without --dry-run to save this contact.
```

The Source column shows the evidence behind each field: the email handle
(`jdoe = J + Doe`), `set by flag`, `inferred from acme.example.com` for a
company taken from the email domain, or the default behind a two-word name.
Fragments that were not used are listed under the table as `Ignored`, a
suggestion that was not applied (see [Email only](#email-only)) as
`Suggestion, not applied`, and both readings of an ambiguous contact (see
[Ambiguity](#ambiguity-and-exit-status-2)). Nothing is truncated; long values
wrap. The last line says the contact can be saved only when it really can,
and otherwise says why not.

`--dry-run --json` prints the same information as one JSON object and nothing
else, for scripts:

```json
{
  "fields": {"first_name": "Jane", "last_name": "Doe", "email": "jdoe@acme.example.com",
             "phone": null, "job_title": "VP, Engineering", "company": "Acme",
             "websites": [], "note": null},
  "evidence": [{"field": "last_name", "kind": "handle_full", "detail": "jdoe = J + Doe"}, ...],
  "ignored": [],
  "alternatives": [],
  "candidates": {},
  "ambiguous": false,
  "can_save": true,
  "missing": []
}
```

`alternatives` holds the other equally supported readings (same `fields`,
`evidence`, `ignored` shape) when `ambiguous` is true; `candidates` holds
suggestions that were never applied; `missing` lists missing required fields
as `first_name`, `last_name` and `email_or_phone`. `--json` without
`--dry-run` is an error.

### Parse Email Signatures from Clipboard

Copy an email signature to your clipboard, then:

```bash
jodie new --paste --dry-run
```

Jodie handles common signature formats:
- Strips pronouns (he/him, she/her, they/them)
- Splits on bullet separators (•, |, —)
- Filters out reply headers and forwarded message noise
- Infers company from email domain

### Parse from Stdin

Pipe text directly:

```bash
echo "Jane Doe <jane@northwind.example> | CEO | Northwind Labs" | jodie new --stdin
```

Or use a heredoc:

```bash
jodie new --stdin << 'EOF'
Jane Doe
CEO, Northwind Labs
jane@northwind.example
415-555-0100
https://linkedin.com/in/janedoe
EOF
```

### Explicit Flags

For full control, use explicit flags:

```bash
jodie new \
    --given-name "Jane" \
    --family-name "Doe" \
    --email "jane@acme.example.com" \
    --phone "+1 555 555 0100" \
    --title "CEO" \
    --company "Acme Inc" \
    --linkedin "https://linkedin.com/in/janedoe" \
    --websites "https://acme.example.com,https://github.com/janedoe"
```

### Combine Text and Flags

Text and flags can be used together. A field flag is a fixed fact: it sets
its field, and the text (positional, `--paste` or `--stdin`) is read around
it. A fragment that restates a flag value is used up by the flag; every
other fragment is read as usual.

```bash
jodie new jane@example.com "Jane Doe" "CEO" Acme \
    --company "Acme Corp" \
    --websites https://example.com \
    --dry-run
```

This keeps the name, email and title read from the text, uses `Acme Corp` as
the company (the `Acme` fragment restates it and is used up), and adds the
website. Websites are never replaced: those found in the text,
`--websites`/`--website` and `--linkedin` are combined in that order with
duplicates removed.

With no company in the text or the flags, a work email domain gives one,
marked as inferred in the preview: `"Jane Doe" jane@mail.acme.co.uk` gives
`Acme`. A personal domain (`me@janedoe.example`) or a webmail address gives no
company, and a company in the text or a flag replaces the inferred one.

### Name Flags

`--given-name` and `--family-name` are aliases of `--first` and `--last`. Both
name flags together always set both names, whatever the text says. One name
flag sets its own name, and the text name fills the other by the first rule
that applies:

| Text | Flag | Result | Rule |
|---|---|---|---|
| `"Ana Garcia Lopez"` | `--family-name Lopez` | Ana Garcia / Lopez | the flag begins or ends the text name: split there |
| `"Jane Doe"` | `--given-name Janet` | Janet / Doe | the text is a complete name: the flag replaces its part |
| `"Jane Doe"` | `--family-name Smith` | Jane / Smith | (same) |
| `"Mary Jane"` | `--family-name Watson` | Mary / Watson | (same: two words are read as a complete name by default) |
| `"Maria del Carmen"` | `--family-name Ruiz` | Maria del Carmen / Ruiz | otherwise the text fills the other name whole |
| `"de la Cruz Silva"` | `--given-name Jan` | Jan / de la Cruz Silva | (same) |
| `"de Vries"` | `--given-name Jan` | Jan / de Vries | (same: a name starting with a particle is not complete) |
| `Doe` | `--given-name Janet` | Janet / Doe | (same) |

A complete name is exactly two words not starting with a particle such as
`de`, or a name the email handle splits. For Mary Jane / Watson pass both
flags: `--given-name "Mary Jane" --family-name Watson`. `--full-name` is split
like the text, and `--first`/`--last` win over it. Two spellings of one flag
with different values (`--first Jane --given-name Janet`) are an error.

### Ambiguity and Exit Status 2

When two readings of the text are equally supported and differ in the name
or the company, jodie does not guess. `"Maria del Carmen" Ruiz maria@gmail.com`
could be Maria del Carmen Ruiz, or Maria del Carmen at a company called Ruiz.

At a terminal (stdin and stdout are terminals, no `--stdin`, no `--dry-run`)
jodie shows both contacts and asks which to save: `1`, `2`, or `q` (or Enter)
to save nothing. Everywhere else (pipes, scripts, `--stdin`) it saves
nothing, prints both readings with the flag that selects each, and exits 2:

```
$ jodie new "Maria del Carmen" Ruiz maria@gmail.com < /dev/null
jodie: cannot save: "Ruiz" could be a family name or a company; pass --family-name Ruiz or --company Ruiz
  1. given name Maria del Carmen, family name Ruiz, email maria@gmail.com  (--family-name Ruiz)
  2. given name Maria, family name del Carmen, company Ruiz, email maria@gmail.com  (--company Ruiz)
```

There is no flag or setting that saves a guess instead. Ordinary input is not
affected: `"Jane Doe" Acme jane@gmail.com` saves Jane Doe at Acme with no
question, and a wrapper that passes `--company` or a name flag never hits
this. `--dry-run` shows both readings and the flags that settle it.

Exit status: `0` saved (or previewed with `--dry-run`, whether or not the
contact could be saved), `1` an error or missing required fields, `2`
ambiguous and nothing saved.

### Missing Required Fields

A contact needs a first name, a last name, and an email or phone. If any are
missing, nothing is saved and jodie prints one line naming them, then exits 1:

```
$ jodie new --company Acme --websites https://example.com
jodie: cannot save: missing first name, last name, and an email or phone
```

`--dry-run` still shows whatever was parsed, complete or not, and its last
line says what is missing.

### Email Only

Given only an email address whose handle is a given name in the system list
(`/usr/share/dict/propernames`), jodie suggests it but never applies it:

```
$ jodie new maria@gmail.com
jodie: cannot save: missing first name and last name; "Maria" may be the given name: pass --given-name Maria --family-name <family name>
```

Without the list, the suggestion is left out.

### Strict Positional Mode

If you prefer explicit ordering (email first, then name, company, title):

```bash
jodie new --explicit jane@acme.example.com "Jane Doe" "Acme Inc" "CEO"
```

Use `--dry-run` with explicit mode to preview before saving. Explicit mode
reads only its positional fields, so a field flag with it (`--explicit ...
--company Acme`) is an error rather than being silently dropped.

## Flag Aliases

For convenience, these aliases are supported:

| Primary | Aliases |
|---------|---------|
| `--first` | `--given-name`, `--first-name`, `--firstname` |
| `--last` | `--family-name`, `--last-name`, `--lastname` |
| `--full-name` | `--name` |
| `--websites` | `--website` |

## Known Limitations

- **Leading dashes**: contact text and flag values on the command line cannot start with a dash. A `--` or an option such as `--dry-run` where text or a value belongs is an error and nothing is saved (`jodie new Jane Doe -- --dry-run`, `--last --dry-run`). Text read with `--paste` or `--stdin` is not checked. Hyphens inside a word (`Jean-Luc`, `555-123-4567`) are fine.
- **Unquoted names of three or more words**: without quotes jodie cannot tell where a long name ends. A name with a lowercase particle is kept together (`jodie new Jan de Vries jan@gmail.com` is Jan / de Vries), but the first word is the given name and the rest the family name (`Maria del Carmen Ruiz` is Maria / del Carmen Ruiz), and a company typed straight after it joins the family name unless the email supports it. Without a particle, a third word is read as the company (`Ana Garcia Lopez ana@gmail.com` is Ana / Garcia at Lopez). Quote the name (`"Ana Garcia Lopez"`, `"Maria del Carmen" Ruiz`) or pass name flags.
- **Two-word default**: one name flag with a two-word text name replaces half of it (`"Mary Jane" --family-name Watson` is Mary / Watson). The preview shows this as the reason; pass both name flags to keep both words.
- **Nicknames**: an email handle such as `bill@` does not match William.
- **Notes field**: Currently disabled due to macOS entitlement requirements. Will be re-enabled in a future update.

## License

MIT
