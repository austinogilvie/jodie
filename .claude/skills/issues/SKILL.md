---
name: issues
description: >-
  How specs, features, bugs and tasks are tracked for jodie: GitHub Issues on
  austinogilvie/jodie plus the "jodie roadmap" project board. Use this
  whenever someone wants to file, find, update, prioritize or close an issue,
  write a spec, break a spec into tasks, or see the roadmap/backlog. Everything
  goes through the `gh` CLI — no plugin or MCP server is involved.
allowed-tools: Bash(${CLAUDE_SKILL_DIR}/scripts/issue.sh *)
---

# Issue tracking for jodie

One source of truth: **GitHub Issues** on `austinogilvie/jodie`, viewed on
the **jodie roadmap** project board (https://github.com/users/austinogilvie/projects/2). There is no local issue store and no
plugin; the only tool is `gh` (authenticated, with the `project` scope —
`gh auth refresh -s project` if a project command is refused).

## Vocabulary

The *kind* of issue is a label. Exactly one of these per issue:

| label     | means                                                         | template                                |
|-----------|---------------------------------------------------------------|-----------------------------------------|
| `epic`    | a multi-spec initiative; holds the why and ground rules       | `.github/ISSUE_TEMPLATE/epic.yml`       |
| `spec`    | a design/plan to refine before building; tasks hang off it    | `.github/ISSUE_TEMPLATE/spec.yml`       |
| `feature` | a bounded user-facing enhancement sized to land in one PR; sits under a spec | `.github/ISSUE_TEMPLATE/feature.yml`    |
| `bug`     | something that should work and doesn't                        | `.github/ISSUE_TEMPLATE/bug.yml`        |
| `task`    | a unit of implementation; sits under a spec                   | (free-form: goal, steps, done-when)     |

Other labels (`documentation`, for one) describe *area*, and can be added
freely alongside the kind label. Add a new area
label (`gh label create`) when a part of the system needs its own.

**Choosing the kind.** A `feature` is a bounded user-facing enhancement sized
to land in one PR; it is a sub-issue of a spec (never of an epic), the same
place a task sits. Anything that needs a Proposed design with a task list, or
Risks and open questions, is a `spec` under an epic. The one-line test: has a
task list or open design questions → spec. A wrong call is fixed with
`issue.sh rekind`, never by editing labels by hand.

Status and priority live on the project board, not in labels:

- **Status**: Backlog → Todo → In Progress → Done. Closing an issue or merging a
  PR that `Closes #N` moves it to Done automatically; reopening moves it back
  out of Done (to Todo, or to Backlog on a board that syncs with GitHub's own
  issue status).
- **Priority**: P0 (critical) · P1 (high) · P2 (medium) · P3 (low).

## The script: file, link, board, rekind, check

`scripts/issue.sh` next to this file does the multi-step parts in one call and
is idempotent, so use it first and the raw `gh` commands below only for what it
does not cover. Five hooks in `.claude/hooks/` keep the raw commands honest and
repair what they can rather than refuse:

| command | the hook |
|---|---|
| `gh issue create` with no kind label | adds `--label <kind>` read off the title (`[Bug]`, `[Spec]`, `[Feature]`, `[Epic]`; no prefix is a task) |
| `gh issue create` with two kind labels | blocked: that is a choice |
| `gh issue create` succeeded | boards the issue (Backlog), links the parent its first line names (`Parent: #n`) when the hierarchy allows it (a task or feature under an epic is reported, not linked) with the parent's priority, adds the kind label if it is still missing, and reports what the board shows |
| `gh pr create` whose body names no issue | passes when the branch name carries the number, with a reminder to add `Closes #n` / `Refs #n` by `gh pr edit`; blocked when nothing says which issue |
| `gh pr merge` succeeded | runs `issue.sh check` and reports its findings |
| `git push` of the default branch succeeded | runs `issue.sh check` and reports its findings |

The hooks act on a command in command position, not on those words inside a
heredoc or a quoted string. An inline `--body` is fine; a long body is easier
to get right in a file.

```bash
S=.claude/skills/issues/scripts/issue.sh

# file an issue: one kind, any areas, optional parent; links it, puts it on the board
$S create spec --title "Export to CSV" --body-file body.md --label documentation --parent 1 --priority P2
$S create task --title "Add the CSV writer" --body-file body.md --parent 123               # inherits the parent's priority
$S create feature --title "Download a report as CSV" --body-file body.md --parent 123      # a feature sits where a task does

$S link 123 456                       # make #456 a native sub-issue of #123 (no-op when it already is)
$S board 456 --priority P1            # set priority and/or status
$S board 456 --status "In Progress"
$S rekind 456 spec [--why "..."]      # swap the kind label and title prefix; --why only on someone else's issue;
                                      #   --dry-run prints the gh commands, and on an issue already of that kind
                                      #   it is the audit of its body headings and parent
$S check                              # audit: kind labels and title prefixes, hierarchy, board state, PR bodies; exit 1 on a failure
$S ids [--write]                      # the board's field and option ids against board.env; --write repairs the file
```

`create` reuses an open issue of the same kind and title instead of filing a
twin, prefixes `[Spec]` / `[Epic]` / `[Feature]` / `[Bug]` when the title lacks
it, warns when the body lacks the kind's template headings, and prints
`#<number> <url>` last. It refuses a kind passed as `--label` and a parent the
hierarchy forbids. `rekind` leaves exactly one kind label and the matching
prefix, says so when there is nothing to do, and on someone else's issue
requires `--why`, which it posts as a comment.

## Writing an issue

The body is the kind's template headings, in order
(`.github/ISSUE_TEMPLATE/<kind>.yml`; a task is free-form), even when creating
from the CLI, so UI-created and agent-created issues look the same. Write the
body to a file; never inline a long `--body`.

For a spec that adds or changes an interface (a command, an endpoint, a schema),
put the proposed usage or contract in **Proposed design**.

```bash
# the raw command the script wraps; with no --label the hook adds the kind the title says
gh issue create --label spec --title "[Spec] Export to CSV" --body-file body.md
```

## Breaking a spec into tasks

1. The spec's **Proposed design** ends with a numbered task list, in dependency
   order, each item one line: what it moves or builds and what it depends on.
2. One issue per item, kind `task` (or `feature`, when the item is a user-facing
   enhancement that lands in one PR), created with `issue.sh create task ... --parent <spec>`
   so it is a native sub-issue and inherits the spec's priority. Body, free-form:
   - first line `Parent: #<spec> (task <k>). Depends on task <j> (#<n>).` naming
     every dependency by issue number, so a reader never has to open the spec;
   - `### Goal` (one paragraph), `### Steps` (numbered, naming the files and
     modules), `### Done when` (checkboxes, each verifiable; include the tests
     and the docs that must change).
3. Write the issue numbers back into the spec's task list (`1. #83 **Baseline…**`)
   so the spec and the board agree. Specs are refined in place.
4. A task reports back to its spec when it lands: anything the spec promised
   to measure or tick goes in the spec's body, by editing it.

## Reading

```bash
gh issue list --label spec --state open
gh issue list --label bug --state open --limit 50
gh issue view 123 --comments
gh search issues --repo austinogilvie/jodie "csv" --state open   # substring match: "#2" also hits "#25"
```

The board's native sub-issue list is the authoritative parent → child map
(the `parent` and `subIssues` fields in GraphQL, shown as "Sub-issues" in the
UI); a `Parent: #N` line in a body is a convenience, not the link.

## Updating

```bash
$S rekind 123 feature [--why "..."]        # the kind: label, title prefix and the comment, together
gh issue edit 123 --body-file body.md
gh issue comment 123 --body "..."
gh issue close 123 --reason completed      # or: --reason "not planned"
gh issue reopen 123
```

An issue filed by mistake is closed with `--reason "not planned"` and its title
left as is; issues are not deleted.

## Landing work

An issue is closed by the change that finishes it, and the board follows. Two
ways, and a repo may use either:

- **A commit on the default branch.** Put `Closes #123` in the commit message.
  GitHub closes the issue when the commit reaches the default branch, so on a
  pushed feature branch nothing happens until it lands. After a push of the
  default branch a hook runs `issue.sh check`.
- **A pull request.** Put `Closes #123` in the PR body, and the merge closes
  the issue. After a `gh pr merge` a hook runs `issue.sh check`.

`Refs #123` names an issue without closing it, in either. For a
PR that lands some children of a spec, use `Refs #<spec>` plus one
`Closes #<child>` per implemented child. A PR with no issue says
`No issue: <why>` in its body. `.github/pull_request_template.md`, where the repo has one, starts a PR
with those lines; a `gh pr create` whose body has none of them passes with a
reminder when the branch name carries the issue number and is blocked when it
does not.

## Project board (status / priority)

New issues are added to the board by the board's own automation, usually
within seconds of creation; closing an issue moves it to Done and reopening
moves it back out of Done. Set status by hand only to mark something **In Progress**. Priority is
set the same way. `issue.sh board` does both and is the right tool.

Two things to know when scripting against the board without it:

- `gh project item-add` **fails** once the automation has added the issue
  (`Content already exists in this project`), so a script that takes the item
  id from item-add's output gets an empty id. Look the item up through the
  issue instead (`issue.projectItems` in GraphQL), retrying a few times right
  after creation.
- `gh project item-list` **lags** the board by minutes and has been seen to
  omit items the GraphQL query returns. Never use it to decide whether an issue
  is on the board; `issue.sh check` reads through the issues.

The board is https://github.com/users/austinogilvie/projects/2. Its project id, the Status and Priority field
ids and their option ids are in `board.env` next to this file (`KEY=value`
lines); `issue.sh` and the hooks read them from there.

```bash
. .claude/skills/issues/board.env

# the item id of issue #123, the way the script finds it
ITEM=$(gh api graphql -f query='query($o:String!,$r:String!,$n:Int!){ repository(owner:$o, name:$r){ issue(number:$n){ projectItems(first:10){ nodes { id project { id } } } } } }' -F o="$OWNER" -F r="$NAME" -F n=123 -q ".data.repository.issue.projectItems.nodes[] | select(.project.id==\"$PROJECT_ID\") | .id")

gh project item-edit --project-id "$PROJECT_ID" --id "$ITEM" \
  --field-id "$PRIORITY_FIELD" --single-select-option-id "$PRIORITY_P1"
gh project item-edit --project-id "$PROJECT_ID" --id "$ITEM" \
  --field-id "$STATUS_FIELD" --single-select-option-id "$STATUS_IN_PROGRESS"
```

If the ids ever drift (a field or an option was recreated on the board):
`issue.sh ids` says which, and `issue.sh ids --write` rewrites `board.env`.

To make an issue a native sub-issue by hand (what `issue.sh link` does):

```bash
PARENT=$(gh issue view 123 --json id -q .id)
CHILD=$(gh issue view 456 --json id -q .id)
gh api graphql -f query='mutation($p:ID!,$c:ID!){ addSubIssue(input:{issueId:$p, subIssueId:$c}){ issue { number } } }' -F p="$PARENT" -F c="$CHILD"
```

## Rules

- One kind label per issue; don't invent new kinds.
- Hierarchy is epic → spec → (task | feature). Specs are sub-issues of an epic;
  tasks and features are sub-issues of a spec. Never hang a task or feature
  directly off an epic. A standalone task or feature with no spec is allowed
  and `issue.sh check` only warns about it.
- An epic's body stays short: why, ground rules, the list of specs, done-when.
  Design detail lives in the specs.
- Change a kind with `issue.sh rekind`; on someone else's issue it requires
  `--why` and posts it as the comment.
- Specs are refined in place (edit the body); don't open a second issue to revise one.
- Never set Status to Done by hand — close the issue (or merge the PR) and let the board follow.
- Run `issue.sh check` after a batch of filing and before closing a spec; fix what it reports.
