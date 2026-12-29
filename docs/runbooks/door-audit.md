# Runbook: the audit of door merges

Runbook for the agent that runs the audit. What the door does and logs is in [commands.md](../commands.md#quality-merge).

Trigger: `aco next` names the `door-merges` audit as due.

Impact: no code compares a declared loosening with the item it names, so a merge without the operator's ruling, or the
head's decision that may stand in for it, stands until this audit reports it. The audit changes nothing but its own items.

## Check

Run in a quality checkout, in this order:

1. Read where the window starts, the creation of the newest closed audit item:

   ```sh
   since=$(gh issue list --repo overnightworks/quality --label audit-door-merges --state closed --limit 1 \
     --json createdAt --jq '.[0].createdAt // "2000-01-01"') &&
     echo "$since"
   ```

   Step 3 takes this printed value.

2. Open this run's distributor item, which follows the audit skill's
   [Standing audit](https://github.com/overnightworks/marketplace/blob/main/plugins/atelier/skills/audit/SKILL.md) rule:

   ```sh
   git fetch origin
   printf 'audited through %s\n' "$(git rev-parse origin/main)" |
     aco item new --kind container --audit door-merges --title "Door audit $(date -I)" --not-a-twin \
       --now "The door audit run is reading the door merges." \
       --next "Judge each door merge and write what the run found into this item." \
       --done-when "Every door merge in the window is judged, and each finding is reported to quality's head."
   ```

3. Read the log comment of every door merge since then. It lists the comments of every repository instead of searching
   them, because GitHub's search index misses comments. Only a comment that names a full head and a merge counts, not one
   that only quotes the command; a comment without a head is out of scope, because the operator typed that merge's yes
   himself:

   ```sh
   since='<the value step 1 printed>'
   repositories=$(gh api --paginate 'orgs/overnightworks/repos?type=all&per_page=100' --jq '.[].full_name') ||
     { echo 'repository listing failed' >&2; false; } &&
   printf '%s\n' "$repositories" | (while read -r repository; do
     gh api --paginate "repos/$repository/issues/comments?since=$since&per_page=100" \
       --jq '.[] | select(.author_association == "MEMBER" or .author_association == "OWNER")
         | select(.body | test("^quality merge run by .*head [0-9a-f]{40}.*→ merge( state unknown)? →"))
         | "\(.issue_url | sub(".*/repos/"; "") | sub("/issues/"; "#")) \(.body)"' ||
       { echo "comment listing failed: $repository" >&2; exit 1; }
   done)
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
   with their source, his answered card in the item's block, which counts as a ruled line, or a grant in the merged
   repository's `AGENTS.md`. For an import contract change that VERDICT-112 leaves to the repository's head ([Declared
   loosenings](../gate.md#declared-loosenings)), the item holds instead the head's decision and an independent plan
   review that names that line. Read the import contracts in `gh pr diff <number> --repo <repository>` too: an import
   newly allowed that the review does not name is a finding, and so is anything VERDICT-112's duties keep with the
   operator, such as a new ignored import, without his ruling. Anything else is a finding. A ruling that can be read two
   ways is a finding too, written with the reading of that repository's head beside it; quality's head settles it. Take
   that reading from the item or the pull request (`gh pr view <number> --repo <repository> --json body,comments`, the
   merge log comment included); where neither records one, write `no reading recorded`.
4. For each finding, check whether the entry still exempts anything at the merged repository's default branch today, and
   say so in the finding.

## Report

1. Write into the run's item:
   - each finding: repository, pull request, head, declaration, item, the reading of that repository's head where a ruling
     can be read two ways, and whether the entry still exempts anything. Of a private repository
     (`gh repo view <repository> --json visibility`) write only pointers: repository, pull request, head and item; the
     reading and whether the entry still exempts anything go to quality's head with step 3, not into the item.
   - in every run, one with no finding included, as the Standing audit rule that Check's step 2 links asks: the largest
     entry of `quality/baseline.toml` (the most debt) and its owner, or that there is no baseline; and each older item
     still open with the label, by number.

   To write, take `body` and `body_hash` from `aco item show <n> --json`, add the text above the aco block, keep the
   `audited through` line and the block, rewrite the block's `now` and `next` to what the run found, and give the whole
   new body on stdin to `aco item edit <n> --base <body_hash>`.
2. With no finding and every merge read, close the item at once: `gh issue close <n> --repo overnightworks/quality`.
   Once this run's item is closed, an older open one can be closed too: this run judged its window again.
3. Report the findings to quality's head, who tells the head of each repository with a finding; that head deletes the
   entry where it exempts nothing, else reverts the merge or brings the ruling as a card.

## Escalate

A listing, comment, file or item you cannot read is not a clean result: leave the run's item open; the next run reads the
same window again.
