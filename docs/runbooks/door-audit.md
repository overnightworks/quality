# Runbook: the audit of door merges

Runbook for the agent that runs the audit. What the door does and logs is in [commands.md](../commands.md#quality-merge).

Trigger: `aco next` names the `door-merges` audit as due.

Impact: no code compares a declared loosening with the item it names, so a merge without the operator's ruling stands
until this audit reports it. The audit changes nothing but its own item.

## Check

Run in a quality checkout, in this order:

1. Read where the last run started, before this run's item exists:

   ```sh
   since=$(gh issue list --repo overnightworks/quality --label audit-door-merges --state all --limit 1 \
     --json createdAt --jq '.[0].createdAt // "2000-01-01"') &&
     echo "$since"
   ```

   Step 3 takes this printed value. Never run step 1 again after step 2: it would return this run's own item.

2. Open this run's distributor item, which follows the audit skill's
   [Standing audit](https://github.com/overnightworks/marketplace/blob/main/plugins/atelier/skills/audit/SKILL.md) rule:

   ```sh
   git fetch origin
   printf 'audited through %s\n' "$(git rev-parse origin/main)" |
     aco item new --kind container --audit door-merges --title "Door audit $(date -I)" --not-a-twin \
       --now "The door audit run is reading the door merges." \
       --next "Judge each door merge and write what the run found into this item." \
       --done-when "Every door merge since the last run is judged, and each finding is reported to quality's head."
   ```

3. Read the log comment of every door merge since then. The search also finds comments that only quote the command;
   only one that names a full head and a merge counts:

   ```sh
   set -o pipefail
   since='<the value step 1 printed>'
   gh search prs 'quality merge run by' --owner overnightworks --match comments --merged-at ">=$since" --limit 1000 \
     --json repository,number --jq '.[] | "\(.repository.nameWithOwner) \(.number)"' |
   while read -r repository number; do
     gh api --paginate "repos/$repository/issues/$number/comments" \
       --jq ".[] | select(.author_association == \"MEMBER\" or .author_association == \"OWNER\") | .body
         | select(test(\"^quality merge run by .*head [0-9a-f]{40}.*→ merge( state unknown)? →\"))
         | \"$repository#$number \" + ." || exit 1
   done
   ```

## Judge

A comment names each ruling as `N declared loosening(s) on <item> of <date>`, further ones as `N on <item> of <date>`;
`#<n>` is an item of the merged repository. A merge with legacy findings alone declares nothing. For each ruling:

1. Read every entry of `quality/config.toml` at the logged head that carries that `item` and `date`, the
   `[[gate.loosened]]` entries and the entries that
   [declare their own loosening](../gate.md#declared-loosenings):

   ```sh
   gh api "repos/<repository>/contents/quality/config.toml?ref=<head>" -H 'Accept: application/vnd.github.raw'
   ```

   Where more entries match than the comment counts, the merge's are those `gh pr diff <number> --repo <repository>`
   adds or changes.
2. Read the item: `gh issue view <n> --repo <item repository> --json body,comments`.
3. It holds the ruling only if it holds the operator's ruling for exactly that loosening: a ruled line, his words quoted
   with their source, or a grant in the merged repository's `AGENTS.md`. Anything else is a finding.

## Report

1. Write into the run's item:
   - each finding: repository, pull request, head, declaration, item. Of a private repository
     (`gh repo view <repository> --json visibility`) write only pointers: repository, pull request, head and item.
   - in every run, one with no finding included, as the Standing audit rule step 2 links asks: the largest entry of
     `quality/baseline.toml` (the most debt) and its owner, or that there is no baseline; and the previous item's
     still-open rows, or its number. That item, if any, is the second one of
     `gh issue list --repo overnightworks/quality --label audit-door-merges --state all --limit 2`. Its unread-merge
     rows are always folded into this run and judged as [Judge](#judge) says; naming the item is not enough for them,
     since the search in [Check](#check) starts at that item's creation and misses the merges before it.

   To write, take `body` and `body_hash` from `aco item show <n> --json`, add the text above the aco block, keep the
   `audited through` line and the block, and give the whole new body on stdin to
   `aco item edit <n> --base <body_hash>`.
2. With no finding and no open row, close the item at once: `gh issue close <n> --repo overnightworks/quality`.
3. Report the findings to quality's head, who tells the head of each repository with a finding; that head reverts the
   merge or brings the ruling as a card.

## Escalate

A search, comment, file or item you cannot read is not a clean result: leave the run's item open and write the unread
merges into it as open rows.
