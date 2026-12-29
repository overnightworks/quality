# Commands

Ruled by the operator.

Reference for the engineer or operator who runs `quality check --fix`, `quality check secrets --staged`, `quality secrets`,
`quality report`, `quality twins`, installs the scanners, runs `quality loosenings`, `quality merge` or `quality restore-gate`, or reads
`quality --help` or a wrong invocation's pair.

## Help and wrong invocations

- HELP-1: `quality --help` shows the command tree wrapped at 80 columns,
- HELP-2: with `verdict` and `sonar` apart under "run by
  the gate",
- HELP-3: and `quality check --help` explains each area in one entry and says which rules an area holds;
- HELP-4: every other command's help, `quality sonar --help` and its three commands' included, stands in a frame of its
  own;
- HELP-5: `quality --version` prints the installed version and what this repository's gate pins: its release, read
  from the tag comment of the pin (`@<commit sha> # v<tag>`), or why none is known;
- HELP-6: exit `0`.
- HELP-7: A call of
  a repository's own `gate.yml` counts only in quality's checkout, told by a git remote that names
  `overnightworks/quality`.
- HELP-8: Help goes to stdout with exit `0`,
- HELP-9: plain
- HELP-10: and whole in
  every stream.
- HELP-11: `-h` prints the same help as `--help`.
- HELP-12: A wrong invocation runs nothing, prints the `error:`/`next:` pair on stderr and exits `2`:
- HELP-13: `no command <word> · commands: …` for a first word that names no command,
- HELP-14: `no command · commands: …` for
  none,
- HELP-15: `quality sonar` refuses a word that names none of its commands, or none, the same way, with `next:`
  naming `quality sonar --help`,
- HELP-16: `no area <word> · areas: …` for the first word `quality check` does not know
  as an area
- HELP-17: (an option may stand between areas),
- HELP-18: `no pull request <word> · a pull request reads OWNER/REPO#N` for a `quality merge` argument of another form
- HELP-19: (`no pull request · …` for none, `next:` naming `quality merge --help`),
- HELP-29: `no commit <word> · --head reads a full commit sha, 40 hexadecimal digits in lower case` for a `quality merge`
  `--head` word that is no such sha (`next:` naming `quality merge --help`),
- HELP-20: `unknown argument · <what is left over>` for what the command does not take,
- HELP-21: and otherwise the parser's own
  sentence;
- HELP-22: `--dry-run needs --fix · nothing checked` for `--dry-run` without `--fix` (`next:` names
  `quality check --fix --dry-run`);
- HELP-23: `--staged checks only secrets · nothing checked` for `--staged` with other
  areas or none (`next:` names `quality check secrets --staged`);
- HELP-24: `next:` otherwise names the help of the
  command that took the stray word, or of the parser that refused.

Ruled by the operator:

- Seven areas, `files`, `debt`, `imports`, `secrets`, `workflows`, `dependencies` and `code`; and the `secrets` line of
  `quality check --help`, `secrets in the committed history` (HELP-3).
- The areas replace the rule names in the verdict (CLOSING-6); `quality check --help` says which rules an area holds.

What a run that names areas judges and prints is in [rules](rules.md).

## Which release judges
- PIN-1: `quality check` judges only where the running quality is the commit the repository's gate pins,
- PIN-2: or quality's own
  checkout run from its code.
- PIN-3: The running commit is the one its installer recorded (`direct_url.json`),
- PIN-4: or,
  for an editable directory installation, that directory's HEAD while its work tree is clean and the version's release
  tag names that HEAD.
- PIN-5: Its first row names the release (`· release  v0.34.0  pinned in .github/workflows/ci.yml`,
- PIN-6: with `fetched now · ` before `pinned in` when the run fetched it),
- PIN-7: or `this checkout` with the running
  version in quality's checkout.
- PIN-8: Where no workflow calls the gate,
- PIN-9: the pin is unknown,
- PIN-10: its comment
  misnames its commit
- PIN-11: or it is below v0.31.0, the first release with a wheel set ([release](release.md), RELEASE-26), the run is
  exit `2` with the `error:`/`next:` pair, whose step is to raise the gate pin to v0.31.0 or later, and no row.
- PIN-12: The one exception is the commit hook: where no workflow calls the gate, `quality check secrets --staged` judges
  with the installed release and its row says `installed · no gate pins a release here`.

- PIN-13: Where the gate pins another commit, `check` runs as that release:
- PIN-14: the same process
- PIN-15: with the
  same words, folder, environment and terminal
- PIN-16: and its exit;
- PIN-17: `QUALITY_RUN_AT_PIN` marks that run,
- PIN-18: which never runs another,
- PIN-19: and a value of it that quality never sets is refused with the pair that names the
  value and asks to unset the variable and run the command again.
- PIN-20: It first makes sure the pinned commit is the
  release the pin's comment names:
- PIN-21: the first time on a machine by asking quality's remote,
- PIN-22: which then
  leaves an empty record per commit and release
- PIN-23: in the user's cache directory (`$XDG_CACHE_HOME` where it is an
  absolute path, else `~/.cache`, under `overnightworks-quality/releases`); removing it costs one more question
  per release.
- PIN-24 (retired).
- PIN-25 (retired).
- PIN-26 (retired).
- PIN-54: Then the release is installed from its wheel set ([release](release.md), RELEASE-26), and nothing is built:
- PIN-55: uv makes an environment with the Python the running quality runs on and installs into it only the wheels the
  release's `requirements.txt` names at its download address, with INSTALL-2's command ([gate](gate.md)).
- PIN-56: The environment stays in the user's cache directory, under `overnightworks-quality/environments/<tag>` beside
  the records (PIN-23).
- PIN-57: It is made beside that place and moved there only once complete, so no run takes a half-made one, and two runs
  that prepare one release at once both judge.
- PIN-58: One whose `quality` or Python is gone is first moved aside, then removed, and made again.
- PIN-59: Where a record stands and the environment is complete, the run becomes its `quality` without asking github.com
  and without uv, and its row names no fetch (PIN-6);
- PIN-60: a complete environment without a record costs one question to quality's remote and no download, and its row
  names no fetch either.
- PIN-61: Without a cache directory (PIN-23), or where it refuses the environment, the pair is
  `error: cannot prepare quality v0.34.0, which the gate pins · <cause>`
- PIN-62: with `next: give quality a writable cache directory, then run quality check again`, and nothing is installed.
- PIN-27: Offline, the pair
  `error: cannot fetch quality v0.34.0, which the gate pins · github.com did not answer` with
  `next: quality check, once online` (exit `2`)
- PIN-28: stands for every release this machine cannot run without
  github.com: one it has not yet checked on quality's remote, even one already prepared, and a checked one whose
  environment is gone.
- PIN-29 (retired).
- PIN-63: Where github.com answered but uv could not make or fill a set's environment, the pair is
  `error: cannot prepare quality v0.34.0, which the gate pins · uv exited 2: <uv's stderr>`
- PIN-64: with `next: quality check again`, and nothing stays in `environments/`; a uv that ran out of time or left no
  `quality` executable is the same pair with its own cause and the same `next: quality check again`.
- PIN-65: uv's stderr shows as its last five lines only once gitleaks clears all of it, else as
  `3 stderr lines withheld · not cleared by gitleaks`.
- PIN-66: The time limit of PIN-64 bounds `uv venv` and `uv pip install` together.
- PIN-30: Where uv is not installed the pair is
  `error: cannot fetch quality v0.34.0, which the gate pins · uv is not installed` with
  `next: install uv, then run quality check again`;
- PIN-31: where it cannot start, the pair names the cause after
  `cannot run uv:` and its one step is the uv command;
- PIN-32: where the prepared quality cannot start, the pair is
  `error: cannot start quality v0.34.0 · <cause>` with `next: quality check again`. While quality fetches or
  prepares the release, a terminal's stderr shows the live line ([output](output.md#colour-and-the-live-line)).
- PIN-33: Ctrl-C or
  SIGTERM while uv prepares ends quality, uv and every process uv started.
- PIN-34: In quality's checkout an installation
  runs the checkout's code, prepared through `uv run`; a run that is not the checkout's code (a marked child, which never
  runs another, PIN-18) is `error: this is quality <version>, not this checkout's code` with `next: uv run quality check`;
- PIN-35: a preparation that fails there is
  `error: cannot prepare this checkout · uv exited 2` with `next: uv run quality check`.

- PIN-51: A quality wheel whose installer recorded exactly its own version's download address on quality's release runs as the
  commit quality's remote shows that release's tag at, asked and remembered as PIN-21 and PIN-22 say.
- PIN-52: Where that ask fails, the run is the pair of PIN-27; where the tag stands at another commit than the pin, the
  pair of a misnamed pin (PIN-10).
- PIN-53: A wheel from any other address, a local file included, never runs as a pinned commit, so the run installs the pinned
  release from its wheel set as PIN-54 says.

- PIN-36: `quality merge` judges at the release its target's gate pins at the pull request's merge commit,
- PIN-37: read through
  `gh` before its first row
- PIN-38: (each listed workflow's name checked before it shapes a request
- PIN-39: and sent
  percent-encoded,
- PIN-40: every read at that commit)
- PIN-41: and prepared as `check`'s is;
- PIN-42: its first row
  names it.
- PIN-43: A pull request refused from its own read (no admin right, closed, a draft: see
  [the door's refusals](#quality-merge)) stops at its row before the pin is read.
- PIN-44: No merge commit,
- PIN-45: no
  gate,
- PIN-46: an unknown pin,
- PIN-47: a pin below v0.31.0
- PIN-48: and a preparation that fails are the pair alone,
  nothing changed; so are a merge commit `gh` names that is no commit sha,
- PIN-49: a workflow listing or file `gh`
  cannot read, a listing that is no list of files and a workflow that is a symlink.
- PIN-50: For quality itself, where
  its gate calls its own `gate.yml`, the installed quality judges, never the pull request's own code:
  `· release  installed  <version> · quality's gate pins no release`.

Ruled by the operator:

- The release row always (PIN-5), also in the commit hook, as a grey note: proof that locally the same release judges as
  in the gate.
- The release is missing: quality fetches exactly the pin through uv (PIN-54) and says so in the release row (PIN-6);
  offline is exit 2 (PIN-27).
- No pin, old pin, quality itself: no workflow calls `gate.yml` is exit 2 (PIN-8), except for `check secrets --staged`,
  which judges with the installed release (PIN-12); a pin older than the first release with a wheel set is exit 2 with "raise the
  gate pin" (PIN-11); in quality itself the checkout judges (PIN-2).

## `quality check --fix`

`quality check debt --fix` lowers the debt ceiling (`quality/baseline.toml`) where code shrank, or records it where no
ceiling lies on disk, in the index or in any commit `HEAD` reaches, and then judges the tree against the new file. It
writes the file when an entry changes and when its bytes are not what the fix would render, an older header included;
one that renders byte for byte stays untouched. It never raises an entry and never adds one to a table the file holds:
what grew or is new stays a finding, and a raise is a hand edit with a declared loosening ([rules](rules.md)). A file git renamed into the index
since the ceiling's last commit takes its entries with it ([rules](rules.md)). An entry whose path the index no longer
tracks, whose Python or script function is gone or whose file is declared generated goes; one only missing from disk stands; a
held pair the tree lost goes ([rules](rules.md)). A held `[job_minutes]` entry falls to its job's rounded-up limit or goes where it is no
debt or its job is gone, and a workflow that cannot be read refuses the whole fix while such an entry is held
([rules](rules.md)). Where the file has no `[job_minutes]` table and git never held one, it records the jobs above 15 at
their rounded-up limits, none where no job is above 15 and none where a workflow cannot be read ([rules](rules.md)), and
without an `[adapter_imports]` table, where git never held one and a registered `imports_adapter` mark exempts an import, it
records the marked modules per test directory. A held `[adapter_imports]` count falls to the measured one and goes at
0, never rises, and a count follows a renamed marked module to its new directory; without the contract that carries the
id the table is left as it is. Without a `[test_twins]` table, where git never held one and the tree holds a Python test
file, every one on disk, it records each test file's twins and copied helpers, its header alone at zero; a held table falls
to the measured counts, drops a kind at zero and a file git no longer tracks, follows a renamed file and never rises, and a
tracked test file missing from disk refuses the fix while the table is held (TWIN-18 to TWIN-21). For the counts `quality check debt --fix` reads the import contracts and builds the
import graph, and a read that cannot be judged refuses the fix while the table is held ([rules](rules.md)). A
`[literal_text]`, `[spec_citations]` or `[file_lines]` table, which an earlier release wrote, is read and ignored, and the rewrite leaves it
out ([rules](rules.md)). A
ceiling or `[clones]` table git holds and the tree lacks, or a `[job_minutes]` table where a job above 15 would be
recorded or a `[test_twins]` table where it would be recorded, refuses with the restore step, and a
shallow clone that cannot prove a first recording names `git fetch --unshallow` ([rules](rules.md)).

- HELP-25: It takes no
  `--staged`
- HELP-26: and needs `debt` among the named areas,
- HELP-27: or no area named; either refusal keeps a
  `--dry-run` in its `next:`.
- FIXCMD-1: `quality check --fix --dry-run` makes, judges and renders the same ceiling,
  refuses where the fix refuses before its write,
- FIXCMD-2: writes nothing, and exits `1` while the fix would change the
  file, `0` when not ([rules](rules.md)); a refusal only the write meets shows at the fix alone. Exit `0`
  clean, `1` findings, `2` could not fix ([exit codes](output.md#exit-codes)).
- HELP-28: No workflow runs `--fix` or
  its dry run.

The rows and rules are in [rules](rules.md), the rows' form in [output](output.md).

Ruled by the operator:

- A fall below a metric's threshold drops the entry (`dropped  function read_rows 65 → 59 lines · debt from 60 lines`) (FIX-4).
- A ceiling that can fall stays a finding: `!` and exit 1 (CEILING-6). The dry run `--fix --dry-run` exits 1 while
  anything can be lowered (FIX-23). Without a ceiling file the size and clone ceilings are a grey note with exit 0
  (ROW-40); job-timeout is judged with or without a ceiling file.

## `quality check secrets --staged`

- STAGED-1: `quality check secrets --staged` scans exactly what the next commit records: the effective index of the repository it
  runs in, compared with `HEAD`,
- STAGED-2: or taken whole before the first commit, with no path argument.
- STAGED-3: It
  is meant for a pre-commit hook, which runs it in the work-tree top or below it.
- STAGED-4: A relative `GIT_INDEX_FILE`
  is resolved against the working directory, as git does,
- STAGED-5: so `git commit -a`, `git commit <path>` and a linked
  worktree scan the index git is committing.

`--staged` takes exactly the area `secrets`; any other set of
areas, or none, is a [wrong invocation](#help-and-wrong-invocations).

Ruled by the operator: `--staged` only with `secrets`: any other area with `--staged` is exit 2 with
`next: quality check secrets --staged` (HELP-23).

The index is written as a tree (`git write-tree`, only tree objects a commit writes anyway) and read into a scratch
repository inside a 0700 scratch directory.

- STAGED-6: The scratch repository borrows the objects
  (`objects/info/alternates`), has an empty work tree and none of the live repository's config or `info/attributes`, so a
  staged `.gitleaksignore`, `.gitleaks.toml`, `.gitattributes` with `-diff`, or a `gitleaks:allow` comment changes
  nothing. gitleaks runs in the same attribute-free environment as `check`, with quality's config.
- STAGED-7: The allow
  list is the staged tree's own `quality/config.toml` (none staged: no allowances).
- STAGED-8: The staged run validates
  only the `[secrets]` table of that config and ignores other tables and keys ([gate](gate.md#declared-loosenings)),
  while `check` (when a selected area needs the config) and `verdict` stay strict, so schema
  growth never blocks a commit.

- STAGED-9: The output is [`check`'s frame](output.md#rows): the `secrets` row with `staged change · N files` (the paths the staged
  diff lists, each added, changed, deleted or renamed path one file), the finding rows and the allowed notes
  under it, and the verdict.
- STAGED-10: It prints no unused allowance: one change cannot tell a stale entry from one the history
  still needs, so `quality check secrets` reports them. [`-v`](output.md#verbose-runs) is `check`'s: it shows
  the raw scanner output under the row, never a secret. At a terminal stderr shows `check`'s live line while gitleaks runs
  ([output](output.md#colour-and-the-live-line)).
- STAGED-11: A refused staged config names the fact on the row and the example under
  `next:` ([refusals](output.md#refusals)), followed by `stage the fix, then run quality check secrets --staged again`: the refused file is the staged one, so an edit alone changes nothing.

gitleaks' staged mode sees only added and changed lines, so a known false positive blocks only the commits that touch
its line, and then needs its allowance, as in CI.

- STAGED-12: A key only in the work tree or only in `HEAD` is clean.
- STAGED-13: Exit `2` (never clean): a scanner missing or at another version, with the command that installs it
  ([scanners](#scanners)), git older than 2.41 ([rules](rules.md)), an unreadable allow list,
- STAGED-14: an index with
  unmerged entries,
- STAGED-15: a [folder that is not a repository](output.md#the-closing-line), or a gitleaks run without
  a report.

## `quality secrets`

For a fleet tool that has files to scan outside any repository. `quality check secrets` judges a repository's committed history;
this command judges the files it is handed, with the same pinned gitleaks and `gitleaks.toml`, and keeps the same value
boundary: no value reaches a stream, a file left behind or an error, and without `-v` no file name or path reaches a stream (HANDED-19).

- HANDED-1: `quality secrets --files0-from -` scans the files named on its standard input, each name ended by a NUL byte, with the pinned gitleaks under quality's own `gitleaks.toml`.
- HANDED-2: The last name may end without a NUL. An empty name, or a `--files0-from` value other than `-`, is a wrong invocation and scans nothing.
- HANDED-3: A relative name is read from the working directory. Any folder serves, inside a repository or not, and no git is needed: the installed release judges, and no release row stands.

A row names a file by its position in the list, counted from 1, never by its name: a printed name cannot be mapped back
exactly, and a position can, so the caller that keeps state per file maps each row to the file it handed.

- HANDED-4: A row names a file by its position in the list, counted from 1, never by its name.
- HANDED-5: A finding is `! <position>:<line>  secret  gitleaks rule <rule> · value not shown`, without `:<line>` for a rule that reads only the name; one `fix: rotate it, then remove it from the file` follows the findings.
- HANDED-6: The findings stand first, in the order of positions, a file's by line and then rule; the `✗` rows follow, in the order of positions.

quality reads each file itself and gitleaks reads only quality's copies, so a link, an unreadable file or a file that
changes after the check cannot make a file pass as clean.

- HANDED-7: quality opens each file without following a link at the last step of its name, reads it to its end whatever size it states, and copies it into the 0700 scratch directory; gitleaks reads only the copies.
- HANDED-8: A file not copied is `✗ <position>  not checked  <reason>`: `a link, never followed`, `not a regular file`, `gone`, `larger than 64 MiB`, `cannot be read · <errno name>` or `cannot be copied · <errno name>`.
- HANDED-9: Each copy keeps its file's own name in a folder named by its position, so a gitleaks rule or allowance that reads the name applies; one that reads a folder, such as `node_modules`, does not.
- HANDED-10: gitleaks scans the copies batch by batch, standing in the scratch directory, with the folder of the batch's copies as its one source, which holds nothing else.
- HANDED-11: gitleaks runs with `--redact`. quality reads only each leak's `File`, `StartLine` and `RuleID`; a rule id with a character other than a lower-case ASCII letter, a digit or `-` is exit `2`.
- HANDED-12: A leak in a file quality did not copy, or a report that disagrees with gitleaks' exit, is exit `2` with the pair alone and no row.
- HANDED-20: A file that gitleaks' rules leave out by its name, such as an image or a lock file, or by content it reads as an `application/*` type, counts as checked.
- HANDED-21: A batch holds at most 64 MiB of copies, each counted as its size rounded up to whole 4 KiB and as at least 4 KiB; its copies are deleted before the next batch is copied.

The output is [`check`'s row form](output.md#rows) with files in place of areas: rows and the closing line go to stdout, `error:` and
`next:` to stderr. The exit is `0`, `1` or `2`; Ctrl-C ends it as `check` does (`130`), and SIGTERM, SIGHUP or SIGQUIT with `128` plus the signal (SECRET-30).

- HANDED-13: Exit `0` ends with `✓ clean · N files · <duration>`, exit `1` with `! F findings in K files · M files clean · <duration>`, the clean part left out when M is 0, both on stdout.
- HANDED-14: A `✗` row makes the run exit `2` with `error: K of N files could not be checked`, followed by `· F findings in the others` where any stand.
- HANDED-15: After that error line stands `next: fix what the ✗ rows name, then run quality secrets again`.
- HANDED-16: A run that cannot scan prints only the `error:`/`next:` pair and exits `2`: gitleaks missing or at another version, named with the install command as in `check`, or the run's 540 seconds spent.
- HANDED-17: With no name on its input it prints `✓ clean · 0 files · <duration>` and asks for no scanner.
- HANDED-22: Rows print only once the last batch is judged: a batch that fails prints no finding or `✗` row, only the `error:`/`next:` pair, whatever earlier batches found; without `-v`, stdout stays empty.

A run that finds secrets and checks every file:

    $ printf 'clean.txt\0aws.txt\0store.p12\0' | quality secrets --files0-from -
      ! 2:1           secret         gitleaks rule aws-access-token · value not shown
      ! 3             secret         gitleaks rule pkcs12-file · value not shown
          fix: rotate it, then remove it from the file
    ! 2 findings in 2 files · 1 file clean · <1s

A run with a file it could not check, `3` here, which was gone:

    $ printf 'aws.txt\0clean.txt\0nothing.txt\0' | quality secrets --files0-from -
      ! 1:1           secret         gitleaks rule aws-access-token · value not shown
          fix: rotate it, then remove it from the file
      ✗ 3             not checked    gone
    error: 1 of 3 files could not be checked · 1 finding in the others
    next: fix what the ✗ rows name, then run quality secrets again

- HANDED-18: The copies and the report go with the scratch directory on every exit path SECRET-9 names. No value reaches stdout, stderr, an exception text or a file left behind.
- HANDED-19: `-v` adds each gitleaks run's exit and its stderr once gitleaks cleared it, as `check -v` does; that stderr may name a copy by its file's name.
- HANDED-23: The scratch directory is made by `tempfile`, which takes `$TMPDIR` first where it is writable, so a caller can point `TMPDIR` at a folder it owns.

The scratch directory lies in the first of `$TMPDIR`, `$TEMP` and `$TMP` that is a writable folder, else a system folder such as `/tmp`. A kill by SIGKILL or the out-of-memory killer leaves it
as it is, at most one batch of copies and the redacted report, so a caller that wants none left points `TMPDIR` at a folder
it owns and empties that folder at its start.

What the command does not do:

- A key that stands only in a file's name is not found.
- The rules that read a folder do not apply (HANDED-9), so such files are scanned, which can only add findings.
- There is no allowance: every run reports every leak again, and the caller keeps its own state.
- quality's reads of the handed files have no time bound of their own, so a hung network or FUSE mount holds the run past its
  540 seconds.
- One run has 540 seconds (SCANNER-19), so a caller with very many files batches its calls.

## `quality report`

- FLEET-28: `quality report` reads `quality/fleet.toml` in the folder it runs in
- FLEET-29: and takes no path.
- FLEET-30: The file
  has three optional keys, `organizations = [...]` (GitHub organization names), `repositories = [...]` (single
  `owner/name`s, a fork too)
- FLEET-31: and `exclude = [...]` (single `owner/name`s left out of what the organizations
  list);
- FLEET-32: the fleet is every public, non-archived, non-fork repository GitHub lists for each organization, less the excluded ones, plus the named ones.
- FLEET-33: On stderr it prints
  `· fleet  N found  <organizations> · quality/fleet.toml` (without `<organizations> · ` when the file names none),
- FLEET-34: then a row per repository as it is measured, sorted by name, case-insensitively:
- FLEET-35: `✓ <owner/name>  measured  <commit> · <time>`,
- FLEET-36: `✗ …  not measured <reason>`,
- FLEET-103: whose reason for a repository without a commit is `holds no commit`,
- FLEET-37: or
  `✗ …  partly read  cannot read <files>`,
- FLEET-105: or, for a repository whose runs could not be read, `✗ …  partly read  cannot read CI time`;
- FLEET-38: a failed read of the release tags adds
  `✗ release tags  not read <reason>` under the fleet line.
- FLEET-39: The subjects share one column.
- FLEET-40: On stdout
  it prints the six markdown tables and nothing else, so `quality report > fleet.md` writes only them:
- FLEET-41: the size
  of every repository under a heading with the date and the quality version,
- FLEET-42: then the same rows as a repo × rule matrix,
- FLEET-104: then under
  `CI time, last 7 days · N API calls` one row per repository: `Repo`, `Commits`, `Median`, `p90`, `Breach`, `Red`,
  `Red on main`, `Re-runs`, `Green on re-run`, `Jobs sampled`, `Chain`, `Waiting`, `Queue p90`, `Over 12 min` and the landing columns.
- Then stand the clone pairs between repositories (FLEET-113), the library names (FLEET-164) and the tests per layer
  (FLEET-119).

A commit is the unit, except in `Re-runs` and `Green on re-run`, which count runs. One commit fans out into several
runs: the runs created in the 7 days before the report's day over the events `pull_request` and `push`, grouped by head
commit; its wall is its latest `updated_at` minus its earliest `created_at`, so a re-run counts from its first attempt. A
commit with a run still in progress and a commit whose runs are all `cancelled` are left out, as FLEET-141 adds. `Commits`, `Median` and `p90`
are over every counted commit, median and p90 nearest-rank over the walls. `Red` is the share of the counted commits
with a `pull_request` run that have one concluded `failure` or `timed_out`, `Red on main` the same over the commits with a
`push` run on the default branch; each cell reads `N % (K of M)` over its own population, a push run on another branch, or on none (a null `head_branch`), is in
neither, and a commit red only through a verdict of declared loosenings counts as red. After every repository's runs are
read, the jobs listing reads, for a sample of its counted commits, the jobs of one run each (FLEET-137, at most 10, an even share of the calls the
report's cap of 600 leaves, and only while the report's deadline allows (FLEET-126)): `Jobs sampled` is the number of sampled commits whose jobs listing was read, `Queue p90` the nearest-rank 90th percentile of the time
the sampled jobs waited between creation and start (a skipped or cancelled job is left out), counted apart from their
running time, and `Over 12 min` each job name with at least 5 samples whose running time is above 12 minutes at its 90th
percentile, the slowest first, or `none`.

- FLEET-137: The jobs sample reads, for counted commits spread evenly over the window, the jobs of the run that ended last, and only commits whose runs are all first attempts.
- FLEET-138: `Chain` is the median over the sampled commits of the most running time along jobs that waited on each other in that run, wherever that chain ends and a lone job included, by VERDICT-74's link rule.
- FLEET-139: `Waiting` is the median over the sampled commits of the commit's wall less its chain; `Chain` and `Waiting` need not add up to `Median`.
- FLEET-140: `Breach` reads `chain` when `Median` and `Chain` both exceed 10 minutes, `waiting` when only `Median` does, `none` when `Median` does not, and a dash when `Median` does but no chain was sampled.
- FLEET-141: A commit is left out when one of its runs was cancelled after a newer run of the same workflow on the same branch was created; a run cancelled otherwise counts.
- FLEET-142: A sampled commit whose run gives no chain is left out of `Chain` and `Waiting`.
- FLEET-143: A sampled commit whose jobs listing cannot be read, or lists fewer than its `total_count` of jobs, is left out of the jobs sample, and `Jobs sampled` counts the commits whose listing was read.
- FLEET-152: After the jobs sample, the report reads one listing of the closed pull requests of each repository and samples from those merged into the default branch since the window began that have a pull_request run in the window, spread evenly.
- FLEET-161: The sample has the same size in every repository, the most of up to 10 landings that all fit the calls the cap leaves, and one landing from each of the cheapest repositories when not even that fits.
- FLEET-162: The requests of the landing columns go out together, because the deadline does not allow their number one by one.
- FLEET-163: `Landings sampled` is the number of landings the other landing cells are over, so a cell over one landing does not read as a mean.
- FLEET-160: A run is a pull request's when it ran on the pull request's head branch between its opening and its merge, because GitHub empties `pull_requests` of the runs of a merged pull request.
- FLEET-153: For each sampled landing the report reads its first commit and the jobs listing of every attempt of each of those runs created in the window and of its merge commit's push run, while its deadline allows.
- FLEET-154: A landing the report's cap of 600 calls leaves no room to read whole is not sampled, and one of whose reads fails or lists fewer than its `total_count` of jobs is left out.
- FLEET-155: `Minutes per landing` is the mean over the sampled landings of the running time, completion less start, of every job of those runs that started, green, red and cancelled alike, queue time excluded.
- FLEET-156: `Runs per landing` is the mean over the sampled landings of the number of those runs, the push run included, to one decimal.
- FLEET-157: `Landing wait` is the median over the sampled landings of the time from the pull request's first commit to its merge.
- FLEET-158: A repository with no landing shows dashes in the four landing columns, and one none of whose landings could be read shows `cannot read jobs`.
- FLEET-159: A repository whose landings the call cap or the deadline left unread shows `not sampled · call cap` or `not sampled · time limit` in all four landing columns.

A repository none of whose jobs listings can be read shows `cannot read jobs`, one whose runs were read but whose jobs the cap left no call for shows `not sampled · call cap` in all five jobs cells, and one whose jobs the deadline stopped before the first call shows `not sampled · time limit`. The report reads
runs without a page cap per repository, within its 600 calls; a repository the cap stops shows `partly read` and the pages
read, or `cannot read CI time` where its runs cannot be read, in place of its numbers, and the table raises no finding and
changes no exit (FLEET-105, FLEET-130). One large repository can use up the cap and leave those read after it `partly read`, in the
listing's order. Private repositories are not read, and a commit whose runs begin before the window counts by its runs inside it.

`Re-runs` and `Green on re-run` count runs, not commits, per repository over the same window and events, from the
`run_attempt` and `conclusion` of each finished run's latest attempt: `Re-runs` the runs with a `run_attempt` above 1,
`Green on re-run` those among them concluded `success`. A `run_attempt` that is not an integer makes the repository
`cannot read CI time`. A `partly read` row, or one with no counted commit, shows dashes.

- FLEET-112: They add no API call, no finding
  and no exit, and the JSON document (FLEET-106) does not carry them.

Named gaps: G1, a run re-run after a green
first attempt counts as green on re-run; G2, no job names or failing steps are read; G3, a run created before the window
but re-run inside it is not counted.

The CI-time read starts before the first clone and runs beside the clones, the size measurement and the pairs between
repositories, one request at a time; its rows print after the last repository's row, and the tables and the document are
those a read after the clones gives. The report has one deadline of 720 seconds from its start: no request
and no clone starts after it, and a clone in flight ends at it.

- FLEET-125: A repository whose runs it stops is `partly read · N pages
  read` and makes `complete` false; one whose jobs it stops before the first call shows `not sampled · time limit` in its
  three cells, and one it stops mid-sample shows the sample it read; one whose clone it does not start is `not measured ·
  the report's 720 seconds are spent` (exit `2`, FLEET-46).
- FLEET-126: Like the call cap, it falls on the repositories read last, in
  the listing's order.
- FLEET-127: The `fleet report` job's limit covers its setup, the deadline, one request in flight
  and the tail (tables, summary, document, upload): 60 + 720 + 30 + 90 = 900 seconds.

Named gaps: the pairs
between repositories are not bounded (24 s at 18 repositories, inside the tail); a size measurement in flight finishes
after the deadline; a cut is not spread evenly.

- FLEET-128: The runs are read from the repository's runs listing without a date filter, newest first, 100 to a page, because a
  filtered listing returns at most 1,000 runs; the read stops after the first page whose oldest run, of any event, was
  created before the window, or at the listing's end, and a run created before the window is not counted, so a window of
  more than 1,000 runs is counted whole.
- FLEET-129: A run listed on two pages, because runs created during the read shift
  the pages, counts once by its id, as its later sighting shows it.
- FLEET-130: A listing that ends before the run total it
  reports is `partly read · N pages read` and makes `complete` false.

Named gaps: a run deleted during the read
can let one run slip past a page boundary unread; the stop assumes the listing's id order agrees with `created_at` at the
window's edge.

- FLEET-43: With `GITHUB_STEP_SUMMARY` set, the
  tables are appended there.
- FLEET-44: Every cell puts a backslash before `` \ ` * _ ~ [ ] < > & | ``, so repository text
  opens no HTML comment, link or new cell; a bare URL still renders as a link to its own address.
- FLEET-45: The run ends
  on stderr with `✓ N of N repositories measured · <time>` (`repository` for one, exit `0`)
- FLEET-150: or, with every repository measured, none partly read, the release tags read and one or more ungated,
  with `! K of N repositories ungated · <time>` (`repository` for one, exit `1`);
- FLEET-46: or with `error: `
  and what applies of `K of N repositories not measured`, `J partly read`, `U ungated` and `the release tags not read`, then `the
  tables say so`, and `next: quality report` (exit `2`);
- FLEET-47: an unwritable summary is
  `error: GITHUB_STEP_SUMMARY is not writable · <reason>` (exit `2`, with
  `fix what the error names, then run quality report again` under `next:`).
- FLEET-48: `-v` adds nothing: the report runs
  no scanner.
- FLEET-49: The fleet's selection lives once, in `quality/fleet.toml`; `.github/workflows/report.yml` runs it every Monday at 05:17 UTC and on dispatch; the tables stand in that run's
  summary.
- FLEET-50: The report writes to no repository and lists and reads branch rules with its own read-only job token (`GITHUB_TOKEN`,
  sent to `api.github.com` only, never to git); a local run reads anonymously.

`quality report --ci-time-json` also writes the CI time as one JSON document to the fixed relative path
`site/fleet-ci-time.json`, creating `site/` when it is missing, after the step summary, in UTF-8 with a trailing newline,
and prints nothing of its own; without the switch no file is written. The switch takes no path, so no caller chooses
where the file lands.

- FLEET-106: The top level holds, in this
  order, `schema` (`1`; a change of any key goes through it), `generated_at` and `window_start` and `window_end` (RFC 3339 UTC
  instants: `window_start` is midnight UTC seven days before the report's day, the bound of the runs read, and `window_end`
  equals `generated_at`), `limit_seconds` (`600`, the one limit the CI-time module owns), `complete` and `repositories`, a flat
  array with one row per repository of the report's selection in the table's order, each with `name`, `median_seconds`,
  `commits_sampled`, `measured` and `breach`: only the name, whole numbers and booleans, no commit author and no reason
  text.
- FLEET-107: A repository with a median over at least one counted commit is `measured` with that median in whole
  seconds and its count of commits, and `breach` is true when the median is strictly above `limit_seconds`; a repository whose
  runs the cap left `partly read`, whose runs `cannot read CI time`, or with no counted commit is not measured and carries
  `0`, `0` and `breach` false, so a thin week is judged by `commits_sampled` and never by a minimum the file applies.
- FLEET-108: `complete` is false when any repository's CI time is `partly read` or `cannot read CI time`, and true
  otherwise, zero counted commits included; the size rows do not touch it.
- FLEET-109: An unwritable path (`site` a file, no
  write permission) is `error: site/fleet-ci-time.json is not writable · <reason>` with `fix what the error names, then run quality report
  again` under `next:`, exit `2`, after the tables. An unwritable step summary ends the report before the
  document is written, and a report that ends with a repository not measured still writes it.
- FLEET-110: Private repositories are not
  read, so the public document names none; that is a named gap, not a list.
- FLEET-111: `report.yml` passes the bare switch, uploads `site/` as the Pages artifact whenever the file
  exists, and its `publish` job deploys it to the repository's GitHub Pages at `https://overnightworks.github.io/quality/fleet-ci-time.json`
  (`application/json`, no token): the workflow keeps `contents: read`, and the `publish` job alone adds `pages: write` and
  `id-token: write` and runs only on the repository's default branch, so a dispatch from another branch uploads the
  artifact and never deploys. A run that wrote no file deploys nothing and leaves the last file in place.

The
Pages source (GitHub Actions) is a repository setting that no code owns.

- FLEET-51: A missing,
- FLEET-52: unreadable (a directory, a dangling link, not UTF-8),
- FLEET-53: malformed,
- FLEET-54: duplicating
  (also across case, and across `repositories` and `exclude`: `exclude[0] repeats repositories[1]`),
- FLEET-55: empty
  (`selects no repository`)
- FLEET-56: or badly named
- FLEET-57: `quality/fleet.toml` is the pair, exit `2`, before any
  request or clone:
- FLEET-58: `error: ` and what is wrong with `quality/fleet.toml`, named repository-relative, and
  `next: write it in quality/fleet.toml like this:` with the file's shape below;
- FLEET-59: each bad entry is named by its
  place (`repositories[3]`, `exclude[1]`, `organizations[0]`), never by its text.
- FLEET-60: The listing is read once per
  organization, before any clone,
- FLEET-61: and a problem of any organization is one pair that ends `· nothing measured`:
- FLEET-62: an organization GitHub does not know (`organizations[0] is no GitHub organization`),
- FLEET-63: a listing
  GitHub did not give (`GitHub did not list <organization> · HTTP <status>`, a timeout, an unreachable host),
- FLEET-64: more than 100 public repositories (quality reads one page),
- FLEET-65: an answer that is not a list of repositories,
- FLEET-66: a fleet the listing and `exclude` leave empty (`selects no repository`),
- FLEET-67: or a `repositories`
  entry the organization already lists (`repositories[0] is already in <organization>`),
- FLEET-68: or an `exclude` entry
  that matches no repository found (`exclude[0] matches no repository found`: the same for a name GitHub does not list and
  for one that is private, archived or a fork;
- FLEET-69: an entry of an organization whose listing failed is judged on
  the rerun).
- FLEET-70: A failure of GitHub adds `fix what the error names, then run quality report again` under `next:`,
  after the shape when the file is also at fault.
- FLEET-71: No listed text is printed,
- FLEET-72: and a private
  repository a token can list is dropped without a trace.

- FLEET-73: Each repository is cloned from `https://github.com/<owner>/<name>`
- FLEET-74: with `git -c credential.helper= clone
  --depth 1 --no-tags`, `GIT_TERMINAL_PROMPT=0` and no askpass, into a temporary directory that is removed on every
  exit,
- FLEET-75: and its default branch tip is measured.
- FLEET-76: git runs anonymously: without system, global or `GIT_CONFIG_*` config and with an empty `HOME`, so no configured
  header, helper or `~/.netrc` reaches the host.
- FLEET-77: Lines are the physical lines of the tracked files of the `size` rule's languages,
- FLEET-78: the same count as the `size`
  rule (blank and comment lines included),
- FLEET-79: and a tracked file whose name is not UTF-8 counts like any
  other;
- FLEET-80: `Languages` lists each with its lines, production and tests together,
- FLEET-81: largest first,
  ties by name,
- FLEET-82: and `—` for a row with no measured file.
- FLEET-83: Production versus test is the `size`
  rule's file-name rule, so `scripts/test_inventory.py` counts as test.
- FLEET-84: `test:prod` is test lines divided by
  production lines with two decimals,
- FLEET-85: `—` without production lines.
- FLEET-86: The debt columns count the functions from 60 lines and with a CCN above 15 of Python, TypeScript, JavaScript, Svelte and Vue, [`size`](rules.md)'s debt.
- FLEET-87: `Clone pairs prod / test` counts the `clone` rule's pairs (two near-identical functions in two files, at 40 tokens and
  90 %);
- FLEET-88: a pair counts as test only when both sides are tests, so a test that copies production code counts
  as prod.
- FLEET-113: Under `Clone pairs between repositories · N pairs`, after the CI-time table, stands one row per pair of near-identical
  functions in two different measured repositories, found by the `clone` rule's detector and thresholds: `Repo`,
  `Function`, `Repo`, `Function` and `Kind`, where `Function` reads `<path> <symbol>` as `clone` names a function; each
  pair stands once, its sides in sorted order.
- FLEET-114: A pair inside one repository stands only in that
  repository's `Clone pairs prod / test` cell, never in this table.
- FLEET-115: `Kind` is `test` when both sides are
  test files under the `size` rule's file-name rule, else `prod`; `prod` rows come first, then rows by their sides.
- FLEET-116: The table is computed each run from the measured default-branch tips, so a pair whose copy is gone or
  drifted below the threshold leaves it, and a repository not measured adds no pair.
- FLEET-117: It raises no finding
  and changes no exit. Named limit: the detector reads Python, not workflow files, so the copied jobs of
  `ci.yml` are outside it; the CI standard's shared building blocks own them.
- FLEET-164: Under `Library names no other repository's production uses · N names · R rows need action · M of K repositories
  read`, after the clone pairs between repositories, stands one table: `Repo`, `Library`, `Imported by`, `Name`, `Place`
  and `Tests`.
- FLEET-177: `R` counts the rows that cannot be judged, those whose `Tests` is `none` and the row of a library with
  `Imported by` `0` and no name to list.
- FLEET-178: Under the heading, every run: `The rows that need action stand first. A row that
  other repositories' tests use needs action too, unless its module is a test kit: docs/commands.md in
  overnightworks/quality, "Who acts on the library table".`
- FLEET-165: Its names are those of each `[[dead.library]]` module of a measured repository that only the declaration
  clears: `dead-code` would report them without it, and no reach but DEAD-23 clears them.
- FLEET-166: `Name` is the top-level name or `Class.member`, and `Place` its path and first line; several definitions of
  one name in one file are one row, and an import that `__all__` lists has its own row.
- FLEET-176: A method whose name starts with `test` has no row, because pytest runs it through the class that inherits
  it: it goes or stays with its class. A function, field or property so named keeps its row.
- FLEET-167: Another repository uses a name when one of its tracked `.py` files holds the name's last part as a Python
  name token and imports the declared module or one of its submodules.
- FLEET-168: A name that another repository's production half uses has no row; `Tests` lists the repositories whose test
  half uses it, or reads `none`.
- FLEET-169: `Imported by` counts the other measured repositories with a file, in either half, that imports the module or
  a submodule; a library with no name to list has one row whose `Name` is `none`.
- FLEET-170: Rows that cannot be judged stand first, then those whose `Tests` is `none` and the `none` row of a library
  nothing imports, then the rest; each group is sorted by repository, library, path and line.
- FLEET-171: A repository whose `[dead]` table or production files cannot be read, or that lacks a declared module, has
  one row: `Library` is `—` and `Name` reads `cannot judge: <reason>`.
- FLEET-172: A repository without `quality/config.toml` or without a `[[dead.library]]` entry has no row.
- FLEET-173: A repository not measured and a file Python cannot parse add no use, so rows can be too many; the heading
  says how many repositories were read, and the size table's `Note` counts such files.
- FLEET-174: The table is computed in the clones the size table measures, with no further GitHub call, raises no finding,
  changes no exit and is not in `site/fleet-ci-time.json`.

Who acts on the library table:

- A test kit is a module or package of a declared library that its repository sets apart for other repositories' tests
  and that no production module outside the repository's test kits imports. A module joins only by a pull request of its
  repository that names it one.
- A test kit's row needs action only when `Tests` is `none`. A row whose `Name` is `none` needs action only when
  `Imported by` is `0`. Any other row needs action as it stands.
- The library repository's head triages each row that needs action, as quality#1203 line 1 rules. The name is deleted,
  stops being exported, or stays with its consumer named: a file of another fleet repository the match missed, or an open
  item that names the name as its caller.
- A library whose `Imported by` is `0` loses its `[[dead.library]]` entry.
- After each fleet run that read every repository, quality's head opens one item in each library repository that has a
  row needing action and no open item naming it. The item has `[caller] kind = "ruling"`, cites quality#1203 line 1 and
  quality#1264, and lists its rows inline.

The tests-per-layer table follows:

- FLEET-119: Under `Tests per layer`, last, stands one row per repository: `Repo`, `Unit`, `Integration`, `Flow`, `Live`,
  `Skipped`, `Fixme` and `Note`, numbers with thousands separators as the size table. It is counted in the clone the
  size table measures, with no further GitHub call or clone, runs no repository code, raises no finding, changes no exit
  and is not in `site/fleet-ci-time.json`.
- FLEET-120: A Python test is a function named `test*` in a Python test file,
  a parametrized one once; a script test is a call of `it` or `test` in a TypeScript or JavaScript test file, bare or
  with a modifier (`skip`, `skipIf(…)`, `runIf(…)`, `only`, `fixme`, `concurrent`, `each(…)`), whose first argument
  is a string or a template; `test.step(`, `test.describe(`, `test.use(`, hooks, a member `x.test(` and a runtime
  `test.skip(<condition>, …)` are no test. The layer comes from the path first: `Live` is a test under
  `tests/e2e/live/` of the root or of a judged project, or under a frontend project's spec folder (LAYOUT-51) in `live/`;
  `Flow` is one under `tests/e2e/` or a frontend project's spec folder otherwise.
- FLEET-121: Every other Python test is `Integration` when an `integration`
  mark reaches it, in the forms `Skipped` reads (on the test, on an enclosing class, in a class's or the module's
  `pytestmark`, or through a module-level name bound to the mark), and `Unit` otherwise; every other script test is
  `Unit`.
- FLEET-122: `Skipped` counts each test a skip mark reaches: Python `pytest.mark.skip` or `skipif`, bare or
  called, on the test, an enclosing class, a module's `pytestmark` (one mark, a list or a tuple) or through a
  module-level name bound to such a mark; script `skip` or `skipIf(…)` on the call, every test inside `describe.skip(`,
  `describe.skipIf(…)(` or `test.describe.skip(`, and a runtime `test.skip(<condition>, …)`, which marks the innermost
  enclosing test or, in a describe outside any test, every test of that describe, and outside any test or describe every
  test of the file; a conditional mark counts even where CI runs the test. The forms of a Python test's
  marks are read by `pytest_marks`, the one owner `adapter-import` and `integration-marker` share, and `suites` maps
  its mark names to these columns. A module's or class's `pytestmark` is read only where the name is bound once in that
  body, by a plain or annotated assignment standing directly in it, to a mark or a list or tuple of marks, and a
  module-level alias only where it is bound once directly in the module body; every other shape (a second binding in
  any form, a binding inside an `if`, `try`, `with`, `for`, `while` or `match`, a value that is no mark) gives no marks,
  so the test counts as unmarked, `adapter-import` exempts nothing and `integration-marker` leaves the module red. A write no
  statement shows (a star import, `globals()`, a conftest hook) is not seen.
- FLEET-123: `Fixme` counts the same way for Playwright `test.fixme`, `describe.fixme` and pytest `pytest.mark.xfail`; a
  test with both marks counts in both columns.
- FLEET-124: A Python test file that does not parse and a script test file
  that is not UTF-8 or that the lexer refuses count no test; `Note` reads `N files not read`, and an unmeasured
  repository reads `cannot judge: <reason>` there with `—` in every number. Named limits: probe and
  `browser`-marked pytest tests outside `tests/e2e/` count by their `integration` mark; an `integration` mark that only
  a conftest hook adds counts as `Unit`, as does an integration layer by folder (`tests/integration/`), and a script
  test has no integration mark; not read are imperative `pytest.skip()` and `pytest.xfail()`, `pytest.param(marks=…)`,
  `from pytest import mark`, marks added by conftest hooks, `-m` or `--deselect` in workflows, `unittest.skip`,
  Playwright `test.fail`, vitest `todo` and `fails` and `.only`; a test written in a loop counts once; the counts are
  static, not what a run skipped.
- FLEET-89: A `.py` file Python cannot parse, or a TypeScript, JavaScript, Svelte or Vue file that is not UTF-8 or
  nested too deeply to read, still has its lines counted;
- FLEET-90: the row's note says how many such files there are, as `N files not valid Python`, `N files not UTF-8`
  and `N files nested too deeply to read`,
- FLEET-91: never which.
- FLEET-179: `Strict` is the share of the repository's tracked `.py` and `.pyi` files that a pyright table checks strictly,
  as a whole percentage rounded down, so `100 %` means every file.
- FLEET-180: A table checks a file strictly when it checks it (TYPECHECK-2 to TYPECHECK-4) in mode `strict` or under an
  entry of its `strict` list, each entry read by itself as pyright reads it, with `*`, `?` and `**` as patterns.
- FLEET-181: The cell is `0 %` without a pyright table and `—` without a Python file.
- FLEET-182: A `pyproject.toml` that cannot be read shows `cannot read <file>` in the cell, and the repository's row is
  `partly read`.
- FLEET-1: The matrix stands under a heading naming the newest release tag of `overnightworks/quality` by version, read by an
  anonymous `git ls-remote --tags` and never from the running code's version; an annotated tag counts at the commit it
  points to, a name that is no release tag is ignored, and a listing without a release tag is unreadable.
- FLEET-2: It
  has one `Gate` and one `CodeQL` cell per repository.
- FLEET-3: They come from the job-level `uses:` of each tracked
  `.github/workflows/*.yml|yaml`, parsed as data and never run.
- FLEET-4: A pin to a commit (40 hexadecimal digits, in
  either case) shows the release tag at that commit;
- FLEET-132: a pin behind the newest release shows `(behind D days)`, D the whole 24-hour periods since the tagged commit of
  the oldest release it lacks;
- FLEET-5: `<7 characters> (no release)` when no tag points there,
- FLEET-6: `<ref> (not a commit)` for a branch or tag name,
- FLEET-7: `no gate` or `none` without a caller,
- FLEET-8: and `self` for the repository's own `./` or `$/` file in
  `overnightworks/quality`.
- FLEET-9: Two callers show both, joined by ` · `.
- FLEET-10: The `# v` comment is never read.
- FLEET-11: The owner and repository of a `uses:` match in any case, the workflow path exactly.
- FLEET-12: After `Gate` and `CodeQL` the matrix has `Mandatory jobs` (the number in `[gate] mandatory_jobs` of
  `quality/config.toml`, `no config` without the file, `—` without a gate), `Sonar legacy` (`report` or `fail` from
  `[gate] legacy`, `no config` without the file, `—` without a gate)
- FLEET-13: and one column per rule whose
  enforcement depends on the release or the repository.
- FLEET-14: The rules every release enforces stand once in the
  sentence under the heading.
- FLEET-15: A rule cell says what the pinned gate does with the rule, never whether the
  repository passes it: `enforced`, `report-only` (`size` without `quality/baseline.toml`,
- FLEET-16: `import-contract` without an import-linter config, and `adapter-import` without one on main and from
  v0.41.0 on (ADAPTERIMPORT-21),
- FLEET-17: `clone` on v0.4.0 and, from v0.5.0 on, without a `[clones]` table in
  `quality/baseline.toml`,
- FLEET-133: `test-twin` from v0.23.0 until v0.30.0 and, from v0.30.0 on, without a `[test_twins]` table in `quality/baseline.toml` (TWIN-6, TWIN-25),
- FLEET-134: `spec-citation` under a tag from v0.25.0 until v0.31.0, without a `[spec_citations]` table in `quality/baseline.toml` (CITE-6, FLEET-118; never on main, FLEET-144),
- FLEET-135: `literal-text` under a tag below v0.16.0, which only measures, and from v0.16.0 until the release that names the catalogs declaration without a `[literal_text]` table (FLEET-101, FLEET-102; `SwitchChange` in `src/quality/rules.py`),
- FLEET-18: `catalog-check` under a tag, which only reports it (FLEET-98), `logging` under a tag from v0.23.0 until v0.39.0 (LOGGING-6), `not in <tag>` when the pinned release predates the rule,
- FLEET-136: `no adapter contract` (`integration-marker`, and `adapter-import` under a tag before v0.41.0, when the clone's import-linter config holds no `forbidden` contract with the id `core-imports-no-adapter`) (ADAPTERIMPORT-69, INTEGRATION-11),
- FLEET-19: `not released` when only main has the rule,
- FLEET-20: `no catalogs declaration` (`catalog-check` on main, `literal-text` on main and from the release that names the catalogs declaration as its switch, `locator-text` on main and from v0.21.0 on, `render-pass` on main and from v0.17.0 on, in the gate's own
  repository, when the clone's `pyproject.toml` does not declare `overnightworks-design[catalogs]`; `enforced` when it does)
  (FLEET-99), `no judged project` (`test-layout`, from v0.7.0 on, when the
  clone has no Python project with a package under `src/` and no frontend project (a `package.json` outside every
  project's `tests/`)),
- FLEET-175: `no logline declaration` (`logging` on main and from v0.39.0 on, when the clone's `pyproject.toml` does not declare `overnightworks-logline`; `enforced` when it does) (LOGGING-6),
- FLEET-21: and `—` without a gate.
- FLEET-22: Two pins give the oldest release; a pin that is
  no release (a commit without a tag, a branch or tag name, or unreadable release tags) gives `release unknown`. The table of first releases lives in `rules.py`.
- FLEET-23: A workflow file that cannot be read shows `cannot read <file>` in every cell that needs the pin,
- FLEET-100: a
  malformed `quality/config.toml`, `quality/baseline.toml` or `pyproject.toml` and an import-linter config that cannot be read
  or that two files hold show `cannot read <file>` (`import-linter config`) in each cell that reads the file,
- FLEET-24: while a cell that does
  not keeps its value (every cell under no gate, a rule cell under a pin before the rule or `release unknown`),
- FLEET-25: unreadable release tags say so in the heading and show pins as commits,
- FLEET-26: and each makes the exit
  `2`.
- FLEET-131: The settings cells read the `[gate]` table alone, so an entry that a newer release requires elsewhere in `quality/config.toml` leaves the row readable; a malformed `[gate]` table stays `cannot read`.
- FLEET-27: No matrix value but `not required` (FLEET-146) makes the run red; `behind`, `no gate` and `report-only` do not.
- FLEET-145: Before the first clone the report reads each repository's active rules for `main`
  (`repos/<owner>/<name>/rules/branches/main`, one page of 100), one request at a time with the listing's token, within the
  report's deadline and outside the CI time's call cap.
- FLEET-146: A repository holds the config when its measured tip tracks `quality/config.toml`; one holding it whose rules
  hold no `required_status_checks` rule naming the context `quality / verdict` is `! <owner/name>  ungated  main does
  not require quality / verdict`.
- FLEET-147: The matrix's `Verdict` column, after `Sonar legacy`, reads `required` or `not required` for a repository
  holding the config and `no config` for any other, whatever its rules say.
- FLEET-148: A repository holding the config whose rules cannot be read (an HTTP error, a timeout, an
  answer that is no list of rules) shows `cannot read the branch rules of main` there and is `partly read`.
- FLEET-149: A repository holding the config whose `main` does not require the verdict but whose row is `partly read`
  shows that row, and the pair (FLEET-46) counts it among the ungated too.
- FLEET-151: The `Verdict` cell keeps its value in a row whose workflow files cannot be read, since it needs no pin.

Named gaps, each erring toward red except G9: G4, the integration is not judged, so a requirement of `quality / verdict`
from any app counts (platform's GH-2 pins it); G5, bypass actors are not judged (GH-1: the verdict ruleset has none); G6,
classic branch protection is not read, so a requirement held only there shows `not required`; G7, `main` is assumed, so a
repository whose default branch has another name shows `not required`; G8, one page of 100 rules is read; G9, the report
runs weekly, so a shorter ungated window is unseen and a door merge in flight during a run shows its repository ungated
in that run.

- FLEET-92: Found rows are named by GitHub's own `owner/name`,
- FLEET-93: named rows by the entry as written; all are
  [sorted by it, case-insensitively](#quality-report).
- FLEET-94: A private repository is not measured, because the tables are
  published and it is not anonymously readable: one named in `repositories` shows as a `cannot judge` row like any
  repository that cannot be cloned.
- FLEET-95: A repository that cannot be cloned or measured shows `cannot judge: <reason>` (for example `cannot clone (git exited
  128)`),
- FLEET-96: with no local path;
- FLEET-97: every other row still shows, and
  [the exit](#quality-report) is `2`.

## Scanners

gitleaks, actionlint and osv-scanner are not quality's to install: they come through
[mise](https://mise.jdx.dev/installing-mise.html) from the manifest and lock inside quality's installation.

- SCANNER-1: `quality/mise/mise.toml` holds the one version of each scanner, `quality/mise/mise.lock` the sha256 of its
  release asset (linux x64 only, written by `mise lock --platform linux-x64`, never by hand).
- No dependency updater reads `mise.toml`, so `.github/workflows/report.yml` runs `scripts/check_scanner_releases.py`
  every Monday at 05:17 UTC and on dispatch, in a job of its own. It asks `mise latest` for each tool with a release age
  of seven days; an answer higher than the pin opens one issue per tool and release on quality's board, titled
  `<tool> <release> is out; quality pins <pin>`. It opens none while the workflow's bot has an open issue for that tool,
  or has an open or closed one for that release. A tool mise names no release for fails the run.

The command that installs
them from the lock (SCANNER-2) is

    mise --cd <quality's installation>/quality/mise install --locked

and `check` names it once in its `next:` step, however many rules lack a scanner ([Refusals](output.md#refusals)), the
path filled in.

- SCANNER-3: A path with a control character is shown escaped, on one line.
- SCANNER-4: A scan finds a scanner by
  asking `mise which` in that directory, for exactly the manifest's version,
- SCANNER-5: and runs it only when it reports
  that version.
- SCANNER-6: A scanner on `PATH` is never used.
- SCANNER-7: mise reads only the manifest directory and the
  operator's own user and system configuration: it starts in that directory under `MISE_CEILING_PATHS` set to the
  directory above it,
- SCANNER-8: so a `mise.toml` or `.miserc.toml` in the scanned repository (or in the checkout the
  gate holds the manifest in) takes no part in which binary runs.

Ruled by the operator:

- SCANNER-2: The command that installs a scanner: `mise --cd <quality's installation>/quality/mise install --locked`,
  the release's own manifest and lock; the path is quality's installation, shown as the example shows it.

- SCANNER-9: `check` and `check secrets --staged` exit `2` for a scanner mise cannot locate,
- SCANNER-10: that is at another version
  or cannot report one,
- SCANNER-11: or whose answer names no executable,
- SCANNER-12: and for a machine without mise,
  which names mise's install page and the command; only the rule that needs the scanner cannot judge
  ([rules](rules.md)).
- SCANNER-13: A repository with no workflow needs no actionlint and one with no lock file no osv-scanner.

zizmor (the `workflow-security` rule) and ruff (`python-security`, `python-print`) are not mise's.

- SCANNER-14: They are pinned
  dependencies of quality's package (`pyproject.toml`, hashed in `uv.lock`), so installing quality installs them.
- SCANNER-15: quality runs the executable its own installation recorded, never one on `PATH`.
- SCANNER-16: A missing one,
- SCANNER-17: or one at another version or that cannot report one,
- SCANNER-18: makes its rules `cannot judge` (exit
  `2`) with the two commands that reinstall quality, one in its checkout and one for a tool install, as alternatives under
  `next:` ([Refusals](output.md#refusals)); a scanner quality's own metadata does not pin exactly makes them
  `cannot judge` as a defect in quality's release.

- SCANNER-19: One `check` run and one `check secrets --staged` run each have one deadline of 540 seconds, started when the run's
  inputs are built, after the release row. gitleaks (in both), zizmor, actionlint, osv-scanner and ruff
  have it as their only time bound, and the advisory database requests end at the earlier of their own
  deadline and the run's. A rule that would start one of them, or a request, with no time left starts nothing, and a
  scanner or request still running when the time ends is stopped, gitleaks with its whole process group so the `git`
  it starts dies too, and its scratch directory and mirror are deleted.
- SCANNER-20: Both make the rule `cannot judge` (exit `2`),
  worded as in [Refusals](output.md#refusals), with no step of their own and the other rules' rows standing. The calls
  that locate a scanner (`mise which`) and ask it for its version run under the same deadline and
  keep their own 30 seconds, taking the smaller of 30 seconds and the time left (SCANNER-19): with no time left they start
  nothing, and one still running when the run ends is stopped and cuts the rule the same way, `mise` or the scanner being
  its subject and no install or reinstall step following; with 30 seconds the smaller, the call ends at 30
  seconds with its step (SCANNER-9, SCANNER-10, SCANNER-17). [The vet](output.md#the-vet) stays outside the clock.

Ruled by the operator: quality builds the logic and the process itself and never a specialist scanner (language
linters and test runners, gitleaks, osv-scanner, mutation tools); the scanners it uses run pinned underneath the one
door (SCANNER-5).

## `quality twins`

Search, compare and cluster cross-repository twin functions and data shapes across local sibling clones of the fleet:

- `quality twins find [WORDS ...] [--like FILE[:NAME]] [--kind KIND] [--json] [--offline]` searches indexed
  production and test-support functions and data shapes by words (with common-prefix matching of 4 or more characters)
  or by similarity to a reference file or named symbol. Passing both `WORDS` and `--like`, or neither, refuses with
  exit `2`.
- `quality twins diff [BASE] [--kind KIND] [--json] [--offline]` compares functions and data shapes added or edited
  since `BASE` (default: the repository's own `origin/<default branch>`) against the fleet, excluding each item's
  earlier version, and reports edited items that have sibling twins in other repositories.
- `quality twins scan [--kind KIND] [--json] [--offline]` clusters cross-repository twin functions and data shapes into
  connected components with deterministic short SHA-256 cluster IDs, file roll-ups, score ranges and top shared terms.
  Production (`prod`) and test-support (`support`: files under `support/` or `conftest.py`) pools are never mixed.
- `--kind KIND` selects `all` (default), `functions` or `shapes`; any other word refuses with exit `2`
  (`no kind <word> · kinds: all, functions, shapes`) and names that subcommand's `--help`.

**Very small fleets.** `find --like`, `diff` and `scan` count per language: from 8 units of a language on, a term that
stands in more than a quarter of them does not count in the word score. So in a language with at least 8 units but fewer
than four times as many functions as one function has places, `find --like` and `diff` can name no twin of it, while
`scan`, which counts production and test support apart, may still cluster it.

**Discovery and freshness.** Sibling clones are discovered in the directory holding the repository's main checkout
(`.parent.parent` of `git rev-parse --git-common-dir`), working identically from main checkouts and linked worktrees,
and deduplicated by `owner/repo`. The fleet comes from `quality/fleet.toml` when present, otherwise from the current
repository's `origin` owner. Online (default), one `gh api graphql` call reads public, non-archived, non-fork
repositories, their default branches and tip commits: `scan` refuses missing or behind local clones with exit `2` and
fetch commands, while `find` and `diff` warn in the header or JSON and continue. The call reads one page of 100
repositories per organization: an organization with a next page refuses `find`, `diff` and `scan` with exit `2`,
`<organization> has more than 100 public repositories · quality twins reads one page` and the command with `--offline`
as `next:`. `--offline` scans matching sibling checkouts locally using `refs/remotes/origin/HEAD` (falling back to
`main`) and reports `checked: offline`; it searches every clone of a fleet organization, so its output can name a
private, archived or forked repository.

**Extraction, cache and output.** Python functions are extracted through `clones.functions` after docstring stripping
and script functions (`.ts`, `.js`, `.mjs`, `.svelte`, `.vue`) through `ratchet_scripts.script_functions`, keeping
functions with at least 12 non-blank body lines and 20 tokens. Data shapes with at least 4 normalized non-private
members are extracted from Python (`@dataclass`, `BaseModel`/`TypedDict`/`NamedTuple`, `Enum`/`StrEnum`/`IntEnum`/
`Flag`/`IntFlag`, skipping `ClassVar` and private/dunder members) and from TypeScript, Svelte and Vue (`interface`,
object `type` aliases and string literal unions via `typescript_tokens.tokenize` and `HTMLParser`); `.js`/`.mjs` files
produce no shapes. Data shapes are matched across Python and TypeScript by exact member-name Jaccard similarity
(`>= 0.75` and at least 3 shared normalized members) within the same `prod` or `support` pool. Regular test files and
other file suffixes are not searched. Files declared under `[[size.generated]]` in a repository's `quality/config.toml`
are skipped leniently (unknown keys ignored; unreadable configs and source files are counted in `unread`). Each hit
carries a package label (`overnightworks-*` from its `pyproject.toml` or `package.json`, or `app`). Extracted features
are cached atomically per repository by blob SHA and combined extractor fingerprint under
`<user cache>/overnightworks-quality/twins/`. A cache directory that refuses a write keeps no cache. Human output prints
`checked:`, `not searched:` and `unread:` headers, package labels and `shared:` terms; `--json` writes one JSON object
on stdout (including `kind`, `shapes_indexed`, `changed_shapes`, `shape_kind` and `members` alongside the function
fields, and `{"ok": false, "reason": ..., "next": [...]}` on operational refusals). Exit codes: `0` answered, `2` could not
answer, `130` interrupted.

## `quality loosenings`

For the builder of a change that may loosen the gate, who asks before a pull request exists what its verdict would list,
so the operator's ruling, or the head's decision and its plan review ([gate](gate.md#declared-loosenings)), is there in
time.

- LOOSENINGS-1: `quality loosenings` lists the loosenings and unmatched declarations the verdict would print for the
  checked-out commit, before a pull request exists, in the verdict's own rows and lines (VERDICT-30, VERDICT-31, VERDICT-53).
- LOOSENINGS-2: **Two commits.** It compares `HEAD` with its merge base with `origin/main` as last fetched, so what main
  changed since is no loosening of the branch; `· base  compared  merge base with origin/main <sha> · head <sha>` names both.
- LOOSENINGS-3: **Uncommitted changes.** A pull request holds commits. A tracked file that differs from `HEAD`, or a
  gate or import-linter file on disk that `HEAD` lacks, is exit `2`, with `next: commit or undo the change, then run
  quality loosenings again`.
- LOOSENINGS-4: **No merge base.** It is exit `2`, never clean: `the loosenings cannot be compared, HEAD has no merge base with
  origin/main`, with the step SPECLENGTH-8 names.
- LOOSENINGS-5: **The answer.** An undeclared loosening or an unmatched declaration is exit `1`, and the closing line counts
  these and the declared ones, as in `! 1 undeclared loosening · <1s`. Otherwise it is exit `0`: `✓ no loosening · <1s`, or
  as LOOSENINGS-6 says.
- LOOSENINGS-6: **Only declared.** A declared loosening keeps its `!` line with ruling and reason. Alone it is exit `0`,
  closed by `✓ every loosening declared · only the door merges it · <1s`, while the verdict stays red (VERDICT-62).
- LOOSENINGS-7: **The release.** The release the branch's gate pins answers, chosen, prepared and named as for `quality
  check` (PIN-1, PIN-5). One older than this command answers `no command loosenings`, exit `2`, until the branch takes a
  newer pin.
- LOOSENINGS-8: **An unreadable config.** A `quality/config.toml` it cannot read is exit `2` with the verdict's fact and
  example; the merge base's is read first.
- LOOSENINGS-9: Its step is `fix it on main first, then merge main into this branch` for the merge base's and `fix and commit
  it, then run quality loosenings again` for the head's.
- LOOSENINGS-10: **Not the verdict.** It judges no job and no finding, so its `✓` is no green gate. The verdict compares with
  main as it then stands, by the release the merge pins; either can add or remove a line.
- LOOSENINGS-11: **No network.** It fetches nothing and asks no server, except to prepare the pinned release where that is
  not installed.

## `quality merge`

The steps to take are in [the runbook](runbooks/merge.md); this is what the command does.

- MERGE-53: `quality merge <owner/repo>#<pr> --head <sha> [--dry-run] [-v]` is the door past a red gate: it merges the
  pull request that the gate keeps red only for legacy Sonar findings or for
  [declared loosenings](gate.md#declared-loosenings), at the head it is given.

Ruled by the operator:

- A body the door refuses for its line (MERGE-67) stops at `! landing  refused` under the pull request's row instead,
  the same row as the last one of the rows (MERGE-5).
- `merge` names no aco step; that step belongs in the head's instructions.

- MERGE-54: **Rights.** It runs under the `gh` login of whoever runs it, which needs admin permission on the repository
  (checked first: exit `2`, nothing changed,
- MERGE-55: the missing right named). An agent runs it on the operator's standing permission, and nothing asks him before
  a merge.
- MERGE-124: **It asks no one.** It reads no review and no membership and nothing from stdin, and needs no terminal.

That is the agreed path, not a lock, as [gate](gate.md#declared-loosenings) says: agents on the operator's machine share
his `gh` login, so the door cannot tell who runs it, and that login could switch `quality_gate` directly. A real lock
(agents acting under an identity of their own, with the operator's credentials out of their reach) belongs to the
machine's setup, owned by [overnightworks/platform](https://github.com/overnightworks/platform), not to quality; it is a
known residual risk.

- MERGE-56: **It refuses unless the door is the only way** (exit `1`, nothing changed): the pull request is open
- MERGE-57: and
  no draft (a draft is refused before its body or any check is read,
- MERGE-58: `next:` naming `gh pr ready`);
- MERGE-59: no check is still running;
- MERGE-60: every check run and commit status
  other than `quality / sonar` and `quality / verdict` succeeded, was skipped or ended neutral;
- MERGE-61: `quality / verdict` has failed;
- MERGE-62: and `quality / sonar` is green or has failed (it did not run, or it ended `timed_out`, `cancelled` or anything else:
  refused).
- MERGE-82: The verdict is then judged again by its own decider, with the config, baseline and import-linter configs read at the
  pull request's current merge commit and at the tip the base comparison named (MERGE-106)
- MERGE-83: and the Sonar job
  taken as green:
- MERGE-84: an
  undeclared loosening,
- MERGE-85: a declaration that matches nothing,
- MERGE-86: or a missing or red
  mandatory job is refused, naming the verdict's lines.
- MERGE-89: When both sides hold a baseline, or a contract list
  drops a module or a contract is removed, the files git renamed between the two commits count as they do in the
  verdict and the files each commit holds are listed as the verdict lists them, so the door fetches the pull request's
  compared tip and merge commit
- MERGE-90: (`git fetch --depth=1` from `https://github.com/<owner>/<repo>.git`) into a
  temporary bare repository that is removed afterwards,
- MERGE-91: also when the command is interrupted.
- MERGE-92: This
  needs `git` and `gh` on the path. git runs with an empty home
- MERGE-93: and no inherited `GIT_*` variable,
- MERGE-94: so `.netrc` and git's own configuration count for nothing; `gh` is the only credential source,
- MERGE-95: told where
  its login lives (`GH_CONFIG_DIR`, else `$XDG_CONFIG_HOME/gh`, else `~/.config/gh`),
- MERGE-96: and reaches a private
  repository through git's credential helper.
- MERGE-97: git never prompts and an askpass program is never run.
- MERGE-98: The fetch, the file listing and the rename list share one limit of 120 seconds each,
- MERGE-99: and
  each of these git commands runs in its own process group, which is killed with it at that limit
- MERGE-100: or when
  the command is interrupted. git's own output is never printed:
- MERGE-101: a fetch, file listing or rename list that fails, or under LOOSE-24 a rename list that came with a
  warning, could not be checked, and its `✗ loosenings` row says so in the door's words (exit `2`),
- MERGE-102: never an empty file or rename list.
- MERGE-104: **The head holds the base's tip** (exit `1`, nothing changed, no log comment): after the head row and before the
  checks
- MERGE-103: the door reads GitHub's comparison of `refs/heads/<base>`, the live tip, with the pull request's
  head sha, one commit per page.
- MERGE-133: A head that lacks commits of the tip is `! base  behind  <n> commit(s) behind <base>` and `error: not merged ·
  the head lacks <n> commit(s) of <base>, so its checks did not run on what would merge · nothing changed`.
- MERGE-134: `next:` is `gh pr update-branch <pr> --repo <owner/repo>` (on a fork the author may have to allow
  maintainer edits or update the branch himself), then waiting for the checks, then the door again.
- MERGE-135: A head that contains the tip is `✓ base  up to date  <base> at <tip, 7 characters>`, the row after the
  head's (MERGE-104).
- MERGE-105: A comparison that cannot be read, or whose `behind_by` is no whole number of zero or
  more or whose `base_commit.sha` is no commit sha, is the `✗ base` row (exit `2`), never up to date.
- MERGE-106: The
  verdict's base side and the fetch of the base commit use the compared tip, never the `base.sha` the pull request
  names.
- MERGE-107: After the rows and before the gate is touched the comparison is read again: another tip than the one shown
  is `! base  moved` with `error: not merged · <base> moved since the rows were shown · nothing changed` (exit `1`).
- MERGE-136: `next:` is the update step where the head is now behind, else the door again (MERGE-130); no log comment is
  posted.
- MERGE-137: Ctrl-C during that read, which is outside the gate's restore, ends the run interrupted (exit `130`) with
  nothing changed.

Because the head contains the tip and the default branch only moves forward (`non_fast_forward`), every check run on the
head tested the tree that merges. A non-default base that is rewound can leave a head tested against commits since
removed, and the few seconds between the gate request and the merge request stay open, since GitHub pins only the head.

- MERGE-63: **The landing line.** The pull request body carries exactly one `Work-Item:` or `No-Item:` line
- MERGE-64: outside a
  fenced code block,
- MERGE-65: as the fleet's landings read it: `Work-Item: #<n>` or `Work-Item: <owner>/<repo>#<n>` of
  this repository,
- MERGE-66: or `No-Item: docs`, `fix` or `deps`.
- MERGE-67: Otherwise its `! landing` row names why
- MERGE-68: and `next:` asks for the one line (exit `1`, nothing changed).
- MERGE-69: The merge commit's message is the
  body without that line, a blank line, then the line as `Work-Item: #<n>` or `No-Item: <kind>`, the last paragraph (a
  body that holds only the line gives the line alone), the trailer a landing is read from.
- MERGE-70: The body is the
  one read with the head.
- MERGE-87: **Sonar green: declared loosenings.** The re-derived verdict must hold at least one declared loosening (otherwise
  `re-run the verdict`).
- MERGE-88: SonarCloud is not asked and `SONAR_TOKEN` is not needed, since a failed gate fails the Sonar job (SONAR-10).
- MERGE-71: **Sonar failed: legacy findings,** with or without a declared loosening:
- MERGE-72: `[gate] legacy` is `fail` at the
  merge commit
- MERGE-73: (under `report` the Sonar job cannot be red on legacy findings, and a missing config reads as
  `report`),
- MERGE-74: SonarCloud's analysis of the pull request is of the head being merged
- MERGE-75: and adds no
  finding (the findings are named otherwise),
- MERGE-139: and SonarCloud's quality gate for the pull request has not failed: a failed gate is refused at the `! sonar` row,
  each failed condition [whole](output.md#length) below it as the Sonar job prints it,
- MERGE-140: read from `api/qualitygates/project_status` by the project key and the pull request's number, after the analysed
  commit matched the head and no finding was named;
- MERGE-141: a gate answer other than `OK` or a readable `ERROR`, or a gate read that fails or times out, never counts as passed:
  it is the `✗ sonar` row (exit `2`) unless `legacy = report` refuses first,
- MERGE-76: and the default branch has legacy findings.
- MERGE-77: `SONAR_TOKEN` is read from the environment and sent when set,
- MERGE-78: never shown in a row:
- MERGE-79: without it
  the door reads a public project anonymously, with no Authorization header,
- MERGE-80: and an anonymous read that
  SonarCloud refuses (a private project answers 404) is exit `2`, naming `SONAR_TOKEN`;
- MERGE-81: with a token, a 401 or 403 says the token was rejected.
- MERGE-1: **It shows each step:** on stdout the [release](#which-release-judges) that judges first, then a row as each step
  passes:
- MERGE-2: the pull request (`open`, head, base), the `head` row, the `base` row, the checks, the declared loosenings, each
  [whole](output.md#length) with its `item` and `date` and its `reason` on the line below,
- MERGE-3: the legacy count
  where Sonar failed,
- MERGE-4: the merge method (`allowed on <base>`),
- MERGE-5: and last the `landing` row naming the
  line the merge commit ends with (`work item` and `#<n>`, or `no item` and its kind).
- MERGE-6 (retired).
- MERGE-7 (retired).
- MERGE-8 (retired).
- MERGE-9 (retired).
- MERGE-10 (retired).
- MERGE-11 (retired).
- MERGE-12 (retired).
- MERGE-13 (retired).
- MERGE-119 (retired).
- MERGE-120 (retired).
- MERGE-121 (retired).
- MERGE-122 (retired).
- MERGE-125: **`--head`** takes one full commit sha, 40 hexadecimal digits in lower case, as git prints it; any other word
  is a usage refusal before any request (HELP-29), exit `2`.
- MERGE-126: **The head** is judged after the release row and the landing line and before the base: the `head` row stands
  between the pull request's row and the `base` row, and a pin on another release re-executes first.
- MERGE-127: **Without `--head`** the door stops at `! head  missing` (exit `1`, a dry run too) with
  `error: not merged · quality merge needs --head <sha>, the head its reviewers judged · nothing changed` and `next:`
  naming the door with `--head <sha>` as written.
- MERGE-128: **Another head** than the value, whole or by its start, is `! head  moved  now <head, 7 characters>` (exit
  `1`, nothing changed, the gate untouched).
- MERGE-138: Its pair is `error: not merged · the pull request's head is <head, 40 characters>, not <the value> · nothing
  changed` and `next: have the head reviewed as it is now, then name it with --head`.
- MERGE-129: **The head the value names** is `✓ head  as named  <head, 7 characters>`, and the merge request carries it as
  `sha`.
- MERGE-130: **The two commands** the door prints for a run at the same head (the base moved, a merge that failed) carry
  `--head <the head in full>`; instructions that follow a new head name the door without it.
- MERGE-131: A dry run ends as a dry run does and exits `0` only where the same words without `--dry-run` merge.
- MERGE-14: A refusal is its `!` row and the `error:`/`next:` pair on
  stderr (exit `1`),
- MERGE-15: each blocking line of the verdict [whole](output.md#length) below the `loosenings`
  row, an undeclared root or layout entry's with its `fix:` beneath (VERDICT-77);
- MERGE-16: a step that cannot be judged is its `✗` row and the pair (exit `2`);
- MERGE-17: a
  `quality/config.toml` it cannot read at the base or at the merge commit is the `✗ loosenings` row with the config's
  fact, and under `next:` [the example to copy](output.md#refusals) where the fact has one,
- MERGE-18: then the step
  for that commit: `fix it on <base branch> first` for the base,
- MERGE-19: which is read first,
- MERGE-20: or
  `push the fix to the pull request's branch, then run quality merge <owner/repo>#<pr> again` for the merge commit.
- MERGE-21 (retired).
- MERGE-22: Every line it prints is
  escaped as [the other doors' lines are](output.md#masking), so a `reason` cannot hide anything or forge a line.
- MERGE-23: **Dry run:** `--dry-run` reads and shows every row the door shows, the `head` row included,
- MERGE-24: refuses where it refuses before the merge (the read after the rows it cannot make),
- MERGE-25: and in place of the merge ends with
  `~ dry run · would switch quality_gate off, merge #<pr>, switch it on · nothing changed` on stdout (exit `0`);
- MERGE-26 (retired).
- MERGE-27: it sends no request that changes anything (no `gh api -X`).
- MERGE-28: `-v` is taken and adds nothing:
  the door runs no scanner.
- MERGE-29: **Off, merge, on:** it sets the repository's `quality_gate` property to `false` (this takes off both rulesets the property selects,
  `quality / verdict required` and `code scanning: high or higher blocks the merge`), runs `gh api -X PUT repos/<owner/repo>/pulls/<pr>/merge --input -`, the JSON on its stdin
  holding `sha` (the head sha), `merge_method` and `commit_message` (the message of MERGE-69, sent as it is; no
  `commit_title`, so a squash takes its headline from the repository's squash title setting).
- MERGE-30: The request merges or
  fails and has no merge queue or auto-merge path; `#<pr> merged` is shown only on an answer with `merged: true`, and
  anything else is read back as below
- MERGE-31: (`merge_method` is `squash` where the repository settings or a rule on the pull request's base
  branch exclude a merge commit but allow a squash, else `merge`;
- MERGE-32: when neither is allowed, or the settings or rules cannot be read
  or are malformed (an answer or a page that is no array, a rule that is no object, or whose `parameters` are present
  but no object), its `✗ merge` row ends the run before the gate is touched (exit `2`);
- MERGE-33: the shown text and the log comment name the method),
- MERGE-34: and sets the property back to `true`
  in every case: merged, merge failed, Ctrl-C.
- MERGE-35: After the rows each step is a row on stdout as GitHub answers it
  (`quality_gate  off`, `#<pr>  merged` with the method, `quality_gate  on`, `log comment  posted`),
- MERGE-36: ending
  `✓ merged #<pr> · quality_gate on again · <duration>` (counted from the end of the rows) (exit `0`).
- MERGE-37: A step
  not done is a `✗` row (`off failed`, `not merged`, `state unknown`, `not restored`, `not posted`) and one pair on
  stderr, exit `2`,
- MERGE-38: the gate first (`quality_gate MAY STILL BE OFF on <owner/repo>` where it is not on),
- MERGE-39: `next:` the commands that finish it, the gate's first, alone on its line and
  [never shortened](output.md#length).
- MERGE-40: A gate not switched on is its row before any further request.
- MERGE-41: After Ctrl-C the next line starts on a line of its own.
- MERGE-42: A merge whose outcome GitHub does not
  confirm (a refused, failed or cut request, no answer, an answer without `merged: true`) is read back after the gate is
  on, its row below the gate's;
- MERGE-43: if that does
  not settle it, the row is `state unknown` and the pair says `#<pr> may be merged` with `gh pr view`.
- MERGE-44: Before
  the gate is touched a stdout that refuses a row stops the door (exit `2`, nothing changed);
- MERGE-45: after that such a
  stdout takes no further row and no closing line, and the run does every step and keeps its exit.
- MERGE-46: **Logged:** one comment on the pull request, opening `quality merge run by @<login>`
- MERGE-47: (who, when,
- MERGE-132: the head in full, each declared loosening's ruling once with the count of its declarations (`<k> declared
  loosening(s) on <item> of <date>, <k> on <item> of <date>`), and no text a repository wrote,
- MERGE-48: the legacy count,
- MERGE-49 (retired).
- MERGE-123 (retired).
- MERGE-50: `quality_gate off → <outcome> → on`
  (`<outcome>` is `merge`, `merge failed`, `merge state unknown`, or `no merge` where a held signal skipped the merge),
- MERGE-51: or
  `quality_gate not switched off → no merge → on` when switching off failed),
- MERGE-52: also when the restore failed,
  the comment then ending `NOT restored, it may still be off` in place of `on`. A comment not posted is its
  `✗` row, its command under `next:`.

A SIGKILL, the out-of-memory kill among them, between the switch-off request and the switch-on's answer leaves the
property off without a word; `quality restore-gate <owner/repo>` switches it on, as the runbook's Rollback says.

**Restore.**

- MERGE-142: **Every `gh` call ends within 20 seconds:** one still running then is stopped and fails as `gh did not finish
  within 20 seconds`, so a hung call is a step not done, before the switch-off and after it alike.
- MERGE-143: Each `gh` call runs in a process group of its own and reads nothing but a request's body from stdin, so
  Ctrl-C at the terminal or a signal to the door's process group reaches the door, never `gh`.
- MERGE-144: **Once the door has sent the switch-off, it switches the gate on:** a SIGINT, SIGTERM, SIGHUP or SIGQUIT from
  the switch-off request until the switch-on's answer is held, and the running request ends with GitHub's answer or its
  deadline.
- MERGE-145: A signal held once the switch-off has answered skips the merge request: `✗ #<pr>  not merged  interrupted`
  stands below the gate's `on` row, the log comment reads `quality_gate off → no merge → on`, and `next:` names the door
  again.
- MERGE-146: A held signal stops nothing after the switch-on: the read back where it is needed and the log comment follow,
  a Ctrl-C during either stops only that step, and the exit is the outcome's.
- MERGE-147: A signal ignored when the door starts stays ignored, and once the switch-on has answered, the handlers the hold
  replaced are back.
- MERGE-148: **`quality restore-gate <owner/repo>`** sends the door's switch-on request for that repository under the `gh`
  login, whatever the property holds, within the same deadline and with the same signals held; it reads no pull request.
- MERGE-149: It prints `✓ quality_gate  on  <owner/repo>` (exit `0`); a request that fails is
  `✗ quality_gate  not restored  <reason>` and `error: quality_gate MAY STILL BE OFF on <owner/repo>`, its `next:` the
  same command alone on its line (exit `2`).
- MERGE-150: A word that is no `<owner>/<repo>`, or none, is a usage refusal before any request,
  `no repository <word> · a repository reads OWNER/REPO` (`no repository · …` for none), `next:` naming
  `quality restore-gate --help`, exit `2`.
- MERGE-151: Where the door could not switch the gate on, the gate's step under `next:` is `quality restore-gate
  <owner/repo>`, alone on its line.

- MERGE-108 (retired).
- MERGE-109 (retired).
- MERGE-110 (retired).
- MERGE-111 (retired).
- MERGE-112 (retired).
- MERGE-113 (retired).
- MERGE-114 (retired).
- MERGE-115 (retired).
- MERGE-116 (retired).
- MERGE-117 (retired).
- MERGE-118 (retired).
