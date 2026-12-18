#!/usr/bin/env bash
# issue.sh: file, link, board, rekind and check this repo's issues the same way every time.
#
#   issue.sh create <kind> --title <t> --body-file <f> [--label <area>]... [--parent <n>] [--priority P0..P3] [--status <s>]
#   issue.sh link <parent> <child>
#   issue.sh board <n> [--priority P0..P3] [--status Backlog|Todo|"In Progress"]
#   issue.sh rekind <n> <kind> [--why "<text>"] [--dry-run]
#   issue.sh kind <title>
#   issue.sh check
#   issue.sh ids [--write]
#
# Conventions: .claude/skills/issues/SKILL.md. Needs gh (scopes repo, project) and jq.
# The repo, the board and its field and option ids live in board.env beside the skill (KEY=value lines, sourced
# by load_config); this file is the same in every repo that uses the system. `ids` reads the board's ids by name
# and reports the ones board.env has wrong; `ids --write` rewrites the file.
# Every step is idempotent: create reuses an open issue with the same kind and title, link is a
# no-op when the child is already linked, rekind says so when the issue already is that kind, board
# finds the item through the issue itself (the board auto-adds new issues; `gh project item-add`
# errors once that has happened and `gh project item-list` lags behind it). The hierarchy rule
# (epic -> spec -> task | feature) lives in parent_objection; the title prefixes in prefix_of and
# kind_of_title, which `issue.sh kind` exposes to the hooks. `kind` and `--dry-run` touch nothing, and `kind`
# needs no board.env.

set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
CONFIG=${ISSUES_BOARD_ENV:-$HERE/../board.env}
ROOT=$(cd "$HERE/../../../.." && pwd)
KINDS="epic spec feature bug task"
LOOKUP_TRIES=6 # the auto-add usually lands within a few seconds; each lookup is one API call
CONFIG_KEYS="REPO OWNER NAME DEFAULT_BRANCH PROJECT_NUMBER PROJECT_ID PROJECT_URL PROJECT_TITLE
STATUS_FIELD STATUS_BACKLOG STATUS_TODO STATUS_IN_PROGRESS STATUS_DONE
PRIORITY_FIELD PRIORITY_P0 PRIORITY_P1 PRIORITY_P2 PRIORITY_P3"

die() { echo "issue.sh: $*" >&2; exit 1; }
usage() { sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 1; }

load_config() { # board.env -> the variables named in CONFIG_KEYS; a key the file lacks is empty
    [ -f "$CONFIG" ] || die "no board.env at $CONFIG; run /setting-up-github-project-tracking for this repo"
    local k
    for k in $CONFIG_KEYS; do eval "$k=''"; done
    # shellcheck disable=SC1090 # the path is the skill's own config file
    . "$CONFIG"
    for k in REPO OWNER NAME PROJECT_ID; do
        [ -n "${!k}" ] || die "board.env has no $k; run /setting-up-github-project-tracking for this repo"
    done
}

# Option ids as functions, not associative arrays: macOS ships bash 3.2.
status_id() { case $1 in Backlog) echo "$STATUS_BACKLOG" ;; Todo) echo "$STATUS_TODO" ;; "In Progress") echo "$STATUS_IN_PROGRESS" ;; Done) echo "$STATUS_DONE" ;; *) echo "" ;; esac; }
priority_id() { case $1 in P0) echo "$PRIORITY_P0" ;; P1) echo "$PRIORITY_P1" ;; P2) echo "$PRIORITY_P2" ;; P3) echo "$PRIORITY_P3" ;; *) echo "" ;; esac; }
is_kind() { [[ " $KINDS " == *" $1 "* ]]; }

graphql() { gh api graphql -f query="$1" "${@:2}"; }

# ---------------------------------------------------------------- kinds, prefixes, templates

prefix_of() { case $1 in epic) echo "[Epic]" ;; spec) echo "[Spec]" ;; feature) echo "[Feature]" ;; bug) echo "[Bug]" ;; *) echo "" ;; esac; }
kind_of_title() { case $1 in "[Bug]"*) echo bug ;; "[Spec]"*) echo spec ;; "[Feature]"*) echo feature ;; "[Epic]"*) echo epic ;; *) echo task ;; esac; }
with_prefix() { # kind, title -> the title carrying that kind's prefix and no other (a task carries none)
    local p t; p=$(prefix_of "$1"); t=$(sed -E 's/^(\[(Spec|Feature|Epic|Bug)\] *)+//' <<<"$2")
    if [ -n "$p" ]; then echo "$p $t"; else echo "$t"; fi
}

issue_kind() { # issue number -> its kind label, or empty
    gh issue view "$1" --repo "$REPO" --json labels -q "[.labels[].name | select(. == (\"$KINDS\" | split(\" \")[]))] | first // \"\""
}

parent_objection() { # child kind, parent number -> the hierarchy rule the link would break, or nothing
    local pk; pk=$(issue_kind "$2")
    case $1 in
        epic) echo "an epic has no parent" ;;
        spec) [ "$pk" = epic ] || echo "a spec sits under an epic; #$2 is ${pk:-unlabelled}" ;;
        task | feature) [ "$pk" != epic ] || echo "a $1 sits under a spec, never an epic; #$2 is an epic" ;;
    esac
}

template_headings() { # kind -> its template's section headings in order, one per line (a task is free-form: none)
    local f=$ROOT/.github/ISSUE_TEMPLATE/$1.yml
    [ -f "$f" ] || return 0
    awk '/^[[:space:]]+label:/ { sub(/^[[:space:]]+label:[[:space:]]*/, ""); sub(/[[:space:]]+$/, ""); print }' "$f"
}

heading_findings() { # kind, body file -> what the body lacks of the kind's template headings, in order; nothing when it fits
    local want have missing="" h
    want=$(template_headings "$1"); [ -n "$want" ] || return 0
    have=$(grep -E '^#{1,6} ' "$2" | sed -E 's/^#+ +//; s/ +$//' || true)
    while IFS= read -r h; do grep -qxF -- "$h" <<<"$have" || missing="$missing, $h"; done <<<"$want"
    if [ -n "$missing" ]; then
        echo "lacks the $1 template's headings: ${missing#, }"
    elif [ "$(grep -xF -f <(printf '%s\n' "$want") <<<"$have")" != "$want" ]; then
        echo "has the $1 template's headings out of order"
    fi
    local other theirs foreign # a heading that belongs to another kind's template alone says the kind may be wrong
    for other in $KINDS; do
        [ "$other" != "$1" ] || continue
        theirs=$(template_headings "$other"); [ -n "$theirs" ] || continue
        foreign=$(grep -xF -f <(printf '%s\n' "$theirs") <<<"$have" | grep -vxF -f <(printf '%s\n' "$want") | paste -sd, - | sed 's/,/, /g' || true)
        [ -z "$foreign" ] || echo "carries the $other template's headings: $foreign"
    done
}

# ---------------------------------------------------------------- lookups

node_id() { gh issue view "$1" --repo "$REPO" --json id -q .id; }

parent_of() { # issue number -> its native parent's number, or empty
    graphql 'query($o:String!,$r:String!,$n:Int!){ repository(owner:$o,name:$r){ issue(number:$n){ parent { number } } } }' \
        -F o="$OWNER" -F r="$NAME" -F n="$1" -q '.data.repository.issue.parent.number // empty'
}

project_item() { # issue number -> project item id, or empty
    graphql 'query($o:String!,$r:String!,$n:Int!){ repository(owner:$o,name:$r){ issue(number:$n){
        projectItems(first:10){ nodes { id project { id } } } } } }' \
        -F o="$OWNER" -F r="$NAME" -F n="$1" \
        -q ".data.repository.issue.projectItems.nodes[] | select(.project.id==\"$PROJECT_ID\") | .id"
}

item_fields() { # issue number -> "Priority=P2 Status=Backlog"
    graphql 'query($o:String!,$r:String!,$n:Int!){ repository(owner:$o,name:$r){ issue(number:$n){
        projectItems(first:10){ nodes { project { id } fieldValues(first:20){ nodes {
          ... on ProjectV2ItemFieldSingleSelectValue { field { ... on ProjectV2SingleSelectField { name } } name } } } } } } } }' \
        -F o="$OWNER" -F r="$NAME" -F n="$1" \
        -q ".data.repository.issue.projectItems.nodes[] | select(.project.id==\"$PROJECT_ID\")
            | [.fieldValues.nodes[] | select(.name != null) | \"\(.field.name)=\(.name)\"] | join(\" \")"
}

sub_issues() { # parent number -> child numbers, one per line
    graphql 'query($o:String!,$r:String!,$n:Int!){ repository(owner:$o,name:$r){ issue(number:$n){
        subIssues(first:100){ nodes { number } } } } }' \
        -F o="$OWNER" -F r="$NAME" -F n="$1" -q '.data.repository.issue.subIssues.nodes[].number'
}

# ---------------------------------------------------------------- board

cmd_board() {
    [ $# -ge 1 ] || usage
    local n=$1 priority="" status=""; shift
    while [ $# -gt 0 ]; do
        case $1 in
            --priority) priority=$2; shift 2 ;;
            --status) status=$2; shift 2 ;;
            *) die "board: unknown option $1" ;;
        esac
    done
    case $priority in "" | P0 | P1 | P2 | P3) ;; *) die "board: priority must be one of P0, P1, P2, P3" ;; esac
    case $status in "" | Backlog | Todo | "In Progress" | Done) ;; *) die "board: status must be one of Backlog, Todo, In Progress, Done" ;; esac
    [ -z "$priority" ] || [ -n "$(priority_id "$priority")" ] || die "board: board.env has no id for $priority; run issue.sh ids --write"
    [ -z "$status" ] || [ -n "$(status_id "$status")" ] || die "board: board.env has no id for $status; run issue.sh ids --write"
    [ "$status" != "Done" ] || die "board: never set Done by hand; close the issue and the board follows"

    local item="" i
    for ((i = 0; i < LOOKUP_TRIES; i++)); do
        item=$(project_item "$n")
        [ -z "$item" ] || break
    done
    if [ -z "$item" ]; then
        # The automation did not add it; add it ourselves. If that races with the automation, look again.
        item=$(graphql 'mutation($p:ID!,$c:ID!){ addProjectV2ItemById(input:{projectId:$p, contentId:$c}){ item { id } } }' \
            -F p="$PROJECT_ID" -F c="$(node_id "$n")" -q '.data.addProjectV2ItemById.item.id' 2>/dev/null || true)
        [ -n "$item" ] && [ "$item" != null ] || item=$(project_item "$n")
    fi
    [ -n "$item" ] || die "board: #$n is not on the board and could not be added"

    if [ -n "$priority" ]; then
        gh project item-edit --project-id "$PROJECT_ID" --id "$item" --field-id "$PRIORITY_FIELD" \
            --single-select-option-id "$(priority_id "$priority")" >/dev/null
    fi
    if [ -n "$status" ]; then
        gh project item-edit --project-id "$PROJECT_ID" --id "$item" --field-id "$STATUS_FIELD" \
            --single-select-option-id "$(status_id "$status")" >/dev/null
    fi
    echo "#$n board: $(item_fields "$n")"
}

# ---------------------------------------------------------------- link

cmd_link() {
    [ $# -eq 2 ] || usage
    local parent=$1 child=$2
    if sub_issues "$parent" | grep -qx "$child"; then
        echo "#$child already a sub-issue of #$parent"
        return
    fi
    local objection; objection=$(parent_objection "$(issue_kind "$child")" "$parent")
    [ -z "$objection" ] || die "link: $objection"
    local p c
    p=$(node_id "$parent"); c=$(node_id "$child")
    graphql 'mutation($p:ID!,$c:ID!){ addSubIssue(input:{issueId:$p, subIssueId:$c}){ issue { number } } }' \
        -F p="$p" -F c="$c" >/dev/null
    echo "#$child linked as a sub-issue of #$parent"
}

# ---------------------------------------------------------------- create

cmd_create() {
    [ $# -ge 1 ] || usage
    local kind=$1 title="" body="" parent="" priority="" status="Backlog"; shift
    local -a areas=()
    is_kind "$kind" || die "create: kind must be one of $KINDS"
    while [ $# -gt 0 ]; do
        case $1 in
            --title) title=$2; shift 2 ;;
            --body-file) body=$2; shift 2 ;;
            --label) is_kind "$2" && die "create: '$2' is a kind; pass it as the first argument, not as --label"; areas+=("$2"); shift 2 ;;
            --parent) parent=$2; shift 2 ;;
            --priority) priority=$2; shift 2 ;;
            --status) status=$2; shift 2 ;;
            *) die "create: unknown option $1" ;;
        esac
    done
    [ -n "$title" ] || die "create: --title is required"
    [ -n "$body" ] && [ -f "$body" ] || die "create: --body-file must name a file (write the body to a file, not inline)"
    title=$(with_prefix "$kind" "$title")
    if [ -n "$parent" ]; then
        local objection; objection=$(parent_objection "$kind" "$parent")
        [ -z "$objection" ] || die "create: $objection"
    fi
    local findings f; findings=$(heading_findings "$kind" "$body")
    while IFS= read -r f; do [ -z "$f" ] || echo "create: the body $f (.github/ISSUE_TEMPLATE/$kind.yml); filing it anyway" >&2; done <<<"$findings"

    # Reuse an open issue with the same kind and title rather than filing a twin.
    local existing
    existing=$(gh issue list --repo "$REPO" --label "$kind" --state open --limit 200 --json number,title \
        | jq -r --arg t "$title" '.[] | select(.title == $t) | .number' | head -1)
    local number url
    if [ -n "$existing" ]; then
        number=$existing
        url="https://github.com/$REPO/issues/$number"
        echo "#$number already exists with this title; reusing it" >&2
    else
        local -a label_args=(--label "$kind")
        local a; for a in "${areas[@]:-}"; do [ -n "$a" ] && label_args+=(--label "$a"); done
        url=$(gh issue create --repo "$REPO" "${label_args[@]}" --title "$title" --body-file "$body")
        number=${url##*/}
    fi

    if [ -n "$parent" ]; then
        cmd_link "$parent" "$number" >&2
        # A child inherits its parent's priority unless told otherwise.
        if [ -z "$priority" ]; then
            priority=$(item_fields "$parent" | grep -oE 'Priority=P[0-3]' | cut -d= -f2 || true)
        fi
    fi
    local -a board_args=("$number" --status "$status")
    [ -z "$priority" ] || board_args+=(--priority "$priority")
    cmd_board "${board_args[@]}" >&2
    echo "#$number $url"
}

# ---------------------------------------------------------------- rekind

DRY_RUN=""
run() { # the gh commands rekind sends: printed under --dry-run, run otherwise
    if [ -n "$DRY_RUN" ]; then
        local a out=""
        for a in "$@"; do
            case $a in
                *[!A-Za-z0-9_./:=#@,+-]*) out="$out \"$(sed -E 's/([\\"$`])/\\\1/g' <<<"$a")\"" ;;
                *) out="$out $a" ;;
            esac
        done
        echo "dry-run:$out"
    else
        "$@" >/dev/null
    fi
}

cmd_rekind() {
    [ $# -ge 2 ] || usage
    local n=$1 kind=$2 why=""; shift 2
    is_kind "$kind" || die "rekind: kind must be one of $KINDS"
    while [ $# -gt 0 ]; do
        case $1 in
            --why) why=$2; shift 2 ;;
            --dry-run) DRY_RUN=1; shift ;;
            *) die "rekind: unknown option $1" ;;
        esac
    done
    local issue title author kinds new_title
    issue=$(gh issue view "$n" --repo "$REPO" --json title,body,author,labels)
    title=$(jq -r .title <<<"$issue"); author=$(jq -r .author.login <<<"$issue")
    kinds=$(jq -r "[.labels[].name | select(. == (\"$KINDS\" | split(\" \")[]))] | join(\" \")" <<<"$issue")
    new_title=$(with_prefix "$kind" "$title")

    local -a edit=()
    [[ " $kinds " == *" $kind "* ]] || edit+=(--add-label "$kind")
    local k; for k in $kinds; do [ "$k" = "$kind" ] || edit+=(--remove-label "$k"); done
    [ "$new_title" = "$title" ] || edit+=(--title "$new_title")
    if [ ${#edit[@]} -eq 0 ]; then
        echo "#$n is already a $kind with the title to match; nothing to do"
    else
        local me; me=$(gh api user -q .login)
        if [ "$author" != "$me" ] && [ -z "$why" ]; then
            die "rekind: #$n was filed by $author, not $me; say why with --why \"<text>\" and it is posted as a comment"
        fi
        run gh issue edit "$n" --repo "$REPO" "${edit[@]}"
        [ -z "$why" ] || run gh issue comment "$n" --repo "$REPO" --body "Kind changed from ${kinds:-none} to $kind (issue.sh rekind): $why"
        if [ -n "$DRY_RUN" ]; then echo "#$n would become a $kind (was ${kinds:-none}); title: $new_title"
        else echo "#$n is now a $kind (was ${kinds:-none}); title: $new_title"; fi
    fi

    # What the kind asks for and the issue, as it stands, lacks: said, not done. Runs on the no-op path too, so
    # `rekind <n> <kind> --dry-run` is the audit of an issue's body and parent against its kind.
    local tmp findings f parent body_parent
    tmp=$(mktemp); jq -r '.body // ""' <<<"$issue" >"$tmp"
    findings=$(heading_findings "$kind" "$tmp"); rm -f "$tmp"
    while IFS= read -r f; do [ -z "$f" ] || echo "WARN #$n: the body, as it stands, $f; restructure it with gh issue edit $n --body-file <f>" >&2; done <<<"$findings"
    case $kind in
        spec | task | feature)
            parent=$(parent_of "$n")
            if [ -z "$parent" ]; then
                body_parent=$(jq -r '.body // ""' <<<"$issue" | head -1 | grep -oE '^Parent: #[0-9]+' | grep -oE '[0-9]+' || true)
                echo "WARN #$n: no native parent${body_parent:+ (the body names #$body_parent)}; link one with issue.sh link <parent> $n" >&2
            fi ;;
    esac
}

# ---------------------------------------------------------------- check

cmd_check() {
    local fail=0 warn=0
    # Every issue with its labels, state, title, first body line, parent and board fields, in one paginated query.
    local rows
    rows=$(gh api graphql --paginate -f query='query($o:String!,$r:String!,$endCursor:String){ repository(owner:$o,name:$r){
        issues(first:100, after:$endCursor, orderBy:{field:CREATED_AT, direction:ASC}){
          pageInfo { hasNextPage endCursor }
          nodes { number state title body labels(first:20){ nodes { name } } parent { number labels(first:20){ nodes { name } } }
            projectItems(first:10){ nodes { project { id } fieldValues(first:20){ nodes {
              ... on ProjectV2ItemFieldSingleSelectValue { field { ... on ProjectV2SingleSelectField { name } } name } } } } } } } } }' \
        -F o="$OWNER" -F r="$NAME" \
        -q ".data.repository.issues.nodes[] | {
              n: .number, state: .state, title: .title,
              kinds: [.labels.nodes[].name | select(. == (\"$KINDS\" | split(\" \")[]))],
              parent: .parent.number,
              parent_kinds: [(.parent.labels.nodes // [])[].name | select(. == (\"$KINDS\" | split(\" \")[]))],
              body_parent: ((.body // \"\") | split(\"\n\")[0] | [capture(\"^Parent: #(?<n>[0-9]+)\") | .n | tonumber] | first),
              board: ([.projectItems.nodes[] | select(.project.id==\"$PROJECT_ID\")] | first),
            } | . + { status: ([.board.fieldValues.nodes[]? | select(.field.name==\"Status\") | .name] | first),
                      priority: ([.board.fieldValues.nodes[]? | select(.field.name==\"Priority\") | .name] | first) }
              | del(.board) | tostring")

    local line n state title nkinds kind parent parent_kinds body_parent status priority want have
    while IFS= read -r line; do
        [ -n "$line" ] || continue # no issues yet: the query returns nothing
        n=$(jq -r .n <<<"$line"); state=$(jq -r .state <<<"$line"); title=$(jq -r .title <<<"$line")
        nkinds=$(jq -r '.kinds | length' <<<"$line"); kind=$(jq -r '.kinds[0] // ""' <<<"$line")
        parent=$(jq -r '.parent // ""' <<<"$line"); parent_kinds=$(jq -r '.parent_kinds | join(",")' <<<"$line")
        body_parent=$(jq -r '.body_parent // ""' <<<"$line")
        status=$(jq -r '.status // ""' <<<"$line"); priority=$(jq -r '.priority // ""' <<<"$line")

        if [ "$nkinds" != 1 ]; then
            echo "FAIL #$n: $nkinds kind labels ($(jq -r '.kinds | join(",")' <<<"$line")); exactly one of $KINDS"; fail=$((fail + 1))
        else # the title prefix says the same kind as the label; on a closed issue that is history, so a warning
            want=$(prefix_of "$kind"); have=$(grep -oE '^\[(Spec|Feature|Epic|Bug)\]' <<<"$title" || true)
            if [ "$have" != "$want" ]; then
                if [ "$state" = OPEN ]; then echo "FAIL #$n: title prefix ${have:-none} but kind label $kind; issue.sh rekind $n $kind"; fail=$((fail + 1))
                else echo "WARN #$n: closed; title prefix ${have:-none} but kind label $kind"; warn=$((warn + 1)); fi
            fi
        fi
        if [ "$state" = OPEN ]; then # hierarchy matters while the work is live; a closed stray is history
            case $kind in
                task | feature)
                    if [ -z "$parent" ]; then echo "WARN #$n: $kind with no parent spec"; warn=$((warn + 1))
                    elif [ "$parent_kinds" = epic ]; then echo "FAIL #$n: $kind hangs directly off epic #$parent"; fail=$((fail + 1)); fi ;;
                spec)
                    if [ -z "$parent" ]; then echo "WARN #$n: spec with no parent epic"; warn=$((warn + 1)); fi ;;
            esac
            if [ -n "$body_parent" ] && [ "$body_parent" != "$parent" ]; then
                echo "WARN #$n: body says Parent: #$body_parent but the native parent is ${parent:-none}; the native link is authoritative"; warn=$((warn + 1))
            fi
        fi
        if [ "$state" = OPEN ]; then
            if [ -z "$status" ] || [ -z "$priority" ]; then
                echo "FAIL #$n: open but board status='${status:-none}' priority='${priority:-none}'"; fail=$((fail + 1))
            elif [ "$status" = Done ]; then
                echo "FAIL #$n: open but board status is Done"; fail=$((fail + 1))
            fi
        elif [ -n "$status" ] && [ "$status" != Done ]; then
            echo "FAIL #$n: closed but board status is $status"; fail=$((fail + 1))
        fi
    done <<<"$rows"

    # Merged PRs name what they land: Refs #spec and Closes #task, or say they have no issue (No issue: <why>).
    local prs
    prs=$(gh pr list --repo "$REPO" --state merged --limit 50 --json number,body \
        -q '.[] | select((.body // "") | test("(?i)((closes|fixes|resolves|refs) #[0-9]+|no issue)") | not) | .number')
    local pr; for pr in $prs; do echo "WARN PR #$pr: merged with no Closes/Refs line and no \"No issue\" line"; warn=$((warn + 1)); done

    echo "check: $fail failures, $warn warnings"
    [ "$fail" -eq 0 ]
}

# ---------------------------------------------------------------- ids

write_config() { # the variables named in CONFIG_KEYS -> board.env, replaced in one move
    local k tmp; tmp=$(mktemp "$CONFIG.XXXXXX")
    {
        echo "# The repo and its project board, read by issue.sh and the hooks in .claude/hooks/. Commit this file."
        echo "# Written by /setting-up-github-project-tracking; when the board's fields change, issue.sh ids --write rewrites it."
        for k in $CONFIG_KEYS; do printf '%s=%q\n' "$k" "${!k}"; done
    } >"$tmp"
    command mv -f "$tmp" "$CONFIG"
}

cmd_ids() { # the board's number, url, title, field ids and option ids, read by name, against what board.env holds
    local write=""
    while [ $# -gt 0 ]; do
        case $1 in
            --write) write=1; shift ;;
            *) die "ids: unknown option $1" ;;
        esac
    done
    local board
    board=$(graphql 'query($p:ID!){ node(id:$p){ ... on ProjectV2 { number url title fields(first:50){ nodes {
        ... on ProjectV2SingleSelectField { id name options { id name } } } } } } }' -F p="$PROJECT_ID" -q .data.node) \
        || die "ids: could not read project $PROJECT_ID"
    [ -n "$board" ] && [ "$board" != null ] || die "ids: project $PROJECT_ID not found"
    local found
    found=$(jq -r '
        def field($n): [.fields.nodes[] | select(.name == $n)] | first;
        def opt($f; $o): [(field($f).options // [])[] | select(.name == $o) | .id] | first // "";
        [ "PROJECT_NUMBER=\(.number)", "PROJECT_URL=\(.url)", "PROJECT_TITLE=\(.title)",
          "STATUS_FIELD=\(field("Status").id // "")",
          "STATUS_BACKLOG=\(opt("Status"; "Backlog"))", "STATUS_TODO=\(opt("Status"; "Todo"))",
          "STATUS_IN_PROGRESS=\(opt("Status"; "In Progress"))", "STATUS_DONE=\(opt("Status"; "Done"))",
          "PRIORITY_FIELD=\(field("Priority").id // "")",
          "PRIORITY_P0=\(opt("Priority"; "P0"))", "PRIORITY_P1=\(opt("Priority"; "P1"))",
          "PRIORITY_P2=\(opt("Priority"; "P2"))", "PRIORITY_P3=\(opt("Priority"; "P3"))" ] | .[]' <<<"$board")
    local line k v drift=0 missing=0
    while IFS= read -r line; do
        k=${line%%=*}; v=${line#*=}
        if [ -z "$v" ]; then echo "MISSING $k: the board has no such field or option"; missing=$((missing + 1)); continue; fi
        if [ "${!k}" != "$v" ]; then
            echo "DRIFT $k: board.env has '${!k}', the board has '$v'"; drift=$((drift + 1))
            eval "$k=\$v"
        fi
    done <<<"$found"
    if [ -n "$write" ] && [ "$drift" -gt 0 ]; then
        write_config
        echo "ids: board.env rewritten ($drift values)"
    else
        echo "ids: $drift drifted, $missing missing"
    fi
    [ "$missing" -eq 0 ] && { [ "$drift" -eq 0 ] || [ -n "$write" ]; }
}

# ---------------------------------------------------------------- main

[ $# -ge 1 ] || usage
cmd=$1; shift
case $cmd in
    create) load_config; cmd_create "$@" ;;
    link) load_config; cmd_link "$@" ;;
    board) load_config; cmd_board "$@" ;;
    rekind) load_config; cmd_rekind "$@" ;;
    kind) [ $# -eq 1 ] || usage; kind_of_title "$1" ;;
    check) load_config; cmd_check "$@" ;;
    ids) load_config; cmd_ids "$@" ;;
    -h|--help|help) usage ;;
    *) die "unknown command '$cmd'" ;;
esac
