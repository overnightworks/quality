# Runbook: a pull request the gate keeps red and only the door merges

Runbook for the agent that lands the pull request. What the command does and refuses is in [commands.md](../commands.md#quality-merge).

Symptom: `quality / verdict` is red on a pull request and no change to the pull request can turn it green. Two cases:

- every pull request is red, the fixing one included, because the default branch gained a legacy Sonar finding without a
  pull request introducing it (`[gate] legacy = "fail"`; a taint finding on an unchanged line, a SonarCloud rule-profile
  update);
- the pull request loosens the gate as the operator ruled or, for an import contract change that VERDICT-112
  ([gate](../gate.md#declared-loosenings)) leaves to the repository's head, as that head decided, and the verdict's only red
  row is `! loosenings  N declared`, its closing line `! red · only declared loosenings · only the door merges it` and
  `next:` names this command.

Impact: the ruleset refuses the pull request. `aco land` merges it through the door once Check holds: every check
completed and the only unsuccessful ones are `quality / verdict`, alone or with `quality / sonar`.

## Check

1. `gh pr checks <pr> --repo <owner/repo>`: every check other than `quality / sonar` and `quality / verdict` is green and
   none is running.
2. Read the verdict's rows in the failed `quality / verdict` job, to know which case this is. Whether each declared
   loosening has its ruling, or its head's decision, is aco's independent review's to judge, not yours to re-check; a
   review that did not approve sends the pull request back.
3. The pull request is no draft; the command refuses a draft.
4. The pull request body carries its one `Work-Item:` or `No-Item:` line outside a code block; the command refuses otherwise.
5. The branch holds `<base>`'s tip (`gh pr update-branch <pr> --repo <owner/repo>`, then wait for the checks); the command refuses a head behind it.

## Fix

1. Run `quality merge <owner/repo>#<pr> --head <sha> --dry-run`, `<sha>` being the full head its reviewers judged: it reads
   every row and changes nothing. Read the rows (first the release that judges, the one the target's gate pins at the merge
   commit; the first run of a release prepares it before the rows, online; then the pull request and its head, whether the
   head is the one you named, whether it holds the base's tip, the checks, each declared loosening with its item, date and
   reason, the legacy count, the method, and last the `landing` row: the work item or the issue-less kind the merge commit
   ends with).
2. Run `aco land <pr> --head <sha>`: it runs `quality merge <owner/repo>#<pr> --head <sha>` itself, once, and prints
   the door's rows and `next:` lines unchanged. Never run `quality merge` without `--dry-run` yourself. It merges only
   that head: a pull request with a new head is refused by `aco land` before any write (`head is <actual>, not the
   reviewed <reviewed>`), or by the door at `! head  moved` when it moves during the run, so have the new head reviewed
   first. One pull request per run; name the next after it. Where `aco land` refuses with
   `quality merge exited <code>`, follow the door's `next:` lines, the `quality_gate` one first.

Rollback: the command switches the repository's `quality_gate` property off for the merge and back on in every case.
To undo the merge, revert it with a new pull request. If the property could not be restored, the door exits `2` (aco
land shows `quality merge exited 2`) with `error: quality_gate MAY STILL BE OFF on <owner/repo>` and
`quality restore-gate <owner/repo>` alone below `next:`. If the door was killed instead (a SIGKILL or the out-of-memory
kill leaves no line), run `quality restore-gate <owner/repo>` the same way. Run it at once, since the repository is
ungated until then; it is safe where the gate is already on. An install that answers `no command restore-gate` is older
than the door that ran: update it, or set the repository's `quality_gate` property to `true` by hand.

## Escalate

- The door refuses a pull request of quality itself because `quality/config.toml` or `quality/baseline.toml` holds a
  table or key it does not know: main uses it before the installed release does. Leave main as it is, whatever `next:`
  says. Green pull requests land as always. Release quality, move platform's pin, then land again.
- The door refuses (aco shows its exit `1` as `quality merge exited 1`, nothing changed) and names a reason that is not
  yours to remove, for example a verdict that is red for an undeclared loosening: the pull request is not a case for
  this door; fix the pull request.
- `aco land` exits `2` and its `quality merge exited <code>` line carries the door's code; on door exit `2`, do what
  `next:` names; where it says `may be merged`, read the pull request on GitHub before running the door again.
- A refusal you think is wrong: open an idea in overnightworks/quality with the command's output as evidence; quality's
  head answers it.
