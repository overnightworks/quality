# quality architecture

For the engineer or agent about to change quality: the parts, who talks to whom, where the trust ends and why the
constraints stand. The references ([gate](gate.md), [codeql](codeql.md), [sonar](sonar.md), [rules](rules.md),
[output](output.md), [commands](commands.md)) own the detail and are linked, never repeated.

## 1. Context and Scope

The engineer and the agent run `quality check` locally and in the commit hook, `quality loosenings` before a pull request exists to list what it would loosen, and `quality twins` to find, diff and cluster cross-repository twin functions and data shapes across local sibling clones. A fleet tool that has files to scan outside any
repository (marketplace's `/pc-security`) hands them to `quality secrets` on standard input. The operator rules the loosenings a pull
request may declare, except the import contract changes a repository's head decides ([gate](gate.md#declared-loosenings)); an agent runs the door
(`quality merge`) past a red gate for them. Every gated repository's CI calls the reusable `gate.yml`, which runs the check, the SonarCloud job and
the verdict. Outside quality lie GitHub (its API and Actions), SonarCloud, the OSV advisory archives, mise with the three scanners it installs, PyPI,
which uv installs quality's own dependencies from, and design's and logline's git sources on GitHub, the second source of a dependency:
`design.catalogs` reads the catalogs declaration and the catalog files for the languages rules, and `logline.check` judges the files of the `logging`
rule.

```mermaid
flowchart LR
    engineer["Engineer / agent<br/>quality check, commit hook, quality merge, quality twins"]
    tool["Fleet tool<br/>quality secrets"]
    operator["Operator<br/>rules exceptions"]
    ci["Gated repository's CI<br/>gate.yml"]
    quality(["quality"])
    github["GitHub API and Actions"]
    sonarcloud["SonarCloud"]
    osv["OSV advisory archives"]
    mise["mise and the three scanners"]
    pypi["PyPI via uv"]
    design["design's and logline's git sources<br/>pinned by tag, commit in the lock"]
    engineer --> quality
    tool --> quality
    operator --> github
    ci --> quality
    quality --> github
    quality --> sonarcloud
    quality --> osv
    quality --> mise
    pypi --> quality
    design --> quality
```

## 2. Building Block View

One command line starts every job. The layers contract in `pyproject.toml` (`[tool.importlinter]`) owns the order of
the blocks, and `quality check` enforces it: a module imports only from the layers below its own.

```mermaid
flowchart TB
    cli["cli.py: the one door; arguments, exit code"]
    door["merge.py, base_branch.py, gate_switch.py: the door past a red gate, what GitHub says about its base branch and the switch of the gate property"]
    verdict["verdict.py, loosenings.py, sides.py, branch_loosenings.py: the pull request's verdict, what counts as a loosening, the two sides it compares, and a branch's loosenings before its pull request exists"]
    reports["sonar_properties.py, sonar.py, fleet.py, fleet_twins.py: SonarCloud scan wiring and findings, fleet report, cross-repo twins"]
    check["check.py, staged.py, handed_files.py: areas in order, the commit hook, the files a fleet tool hands over"]
    fix["baseline_fix.py: the --fix recording of the baseline"]
    pin["pin.py: the release the gate pins"]
    rules["rule modules: one decision each"]
    shared["shared layers below the rules"]
    cli --> door
    cli --> verdict
    cli --> reports
    cli --> check
    door --> verdict
    verdict --> reports
    reports --> check
    check --> fix
    fix --> pin
    pin --> rules
    rules --> shared
```

Rules return findings and never print; `output.py` owns every printed line and the exit codes quality's commands return (`ExitCode`). `checkout.py` and `repository.py` are the
only readers of the checked-out files (`architecture.py` opens the sources itself, for grimp), `gate_calls.py` the one reader of the gate and CodeQL calls a checkout's workflows make and the pin they name, and the owner of the caller job's id and the verdict's check name, `branch_rules.py` the one owner of the branch rules endpoint's path, rule shape and words, which the door and the report share, `workflow_document.py` and `compose.py` the only parsers of YAML, `repository.py` the only parser of TOML (`parse_toml`, `parse_toml_file`), `web.py` the one HTTP transport and the only importer of `http.client`, `socket` and `urllib.request`, which follows no redirect, never waits without bound and opens no scheme but http and https, and whose `fetch_within` bounds a request by a deadline, `deadline.py` the one retry loop under a deadline, `gate_switch.py` the one owner of the `quality_gate` property switch (the door's off and on, and `quality restore-gate`), `gh.py` runs every `gh` command the door sends within its deadline, in a process group of its own, and names gh's login for the door's git, and `process.py` builds the environment of every git that reaches the network, in one of three accesses: anonymous, through one credential helper, or as the operator. `python_aliases.py` is the one owner of the local name an import alias binds, below every reader of an import. `python_imports.py` is the one reader of a module's import statements, and, for the rules that judge a syntax tree, the one mapping of a module Python cannot read to `Unparsable` (`readable`); the readers that stay apart are `ratchet.py` (the size rule notes such a file or refuses it), `architecture.py`'s checks before grimp reads, `python_lint.py` (what ruff reads), `logging_rule.py` (logline parses), and `clones.py` and `pytest_marks.py`, which skip such a file; `external_imports.py` reads the statements and keeps the submodules of an external package that a forbidden contract names (`agents.calling`), which grimp would squash, so nothing of the package is read or installed, and `private_names.py` reads the private names that a module takes from another module of the repository (with `layout.py` naming the repository's modules), and `kit_imports.py` finds the shipped modules that import a fleet package's test kit, from the same statements, `layout.py`'s modules and the locks `fleet_sources.py` reads. `type_check.py` judges the `[tool.pyright]` tables and the locks that pin pyright, and asks `type_check_table.py`, the one owner of which tracked files a table covers, checks and skips, read as pyright finds its files. `dead_code.py` is the one importer of vulture: it drives vulture's visitor over the trees `python_imports` parsed, and `dead_reach.py` holds the one table of reaches over the same trees, and `fleet_libraries.py` owns the report's table of the library names no other repository's production uses, from the names `dead_code.py` says only a declaration clears. `naming.py` is the one reader of a `pyproject.toml`'s `[project.scripts]`, its commands and their targets. `comments.py` is the one owner of reading a Python text's comments (by Python's tokenizer, so a `#` in a string is no comment) and of the one table of tool directives, which `python_lint.py`, `layout.py`'s `script-header` and `suppression_comments.py` call; the table of forms that silence a tool stands in `suppression_comments.py`, apart from `DIRECTIVES`, since that a tool reads a comment and that a comment silences a tool are two decisions; the readers that stay apart are `typescript_tokens.py` (no comment yield until a rule needs one), the leading comment heads of `comment_citations.py`, `run_script.py`'s shell lexer, and the declared comment grammars of `workflow_document.py`, `gate_calls.py` and `pip_requirements.py`. `coverage_config.py` is the one reader of coverage.py's configurations and of the coverage calls a workflow makes. `fleet_twins_index.py` owns pure function extraction (reusing `clones.functions` and `ratchet_scripts.script_functions`), stdlib sparse TF-IDF scoring (`rank_word_bags`, `bag_with_bigrams`) and connected-component clustering (`connected_components`) with zero I/O, and the records, orders, diff collector and cluster builder both kinds share; `fleet_twins_shapes.py` owns pure Python/TypeScript/Svelte/Vue data-shape extraction (reusing `typescript_tokens.tokenize`, stdlib `HTMLParser` and `ratchet.qualified_symbols`) and exact member-name Jaccard matching/clustering across Python and TypeScript; `fleet_twins_format.py` owns pure text and JSON formatting for both functions and shapes; and `fleet_twins.py` owns sibling discovery, the single `gh api graphql` freshness check, the atomic per-repo blob-SHA cache and subcommand dispatch for `quality twins`.

`config.py` parses `quality/config.toml` once: the verdict and the door read the whole document into the settings record, and `quality check` reads it table by table, so a refused table refuses only the rules that read it; `config_allowances.py` owns the readers of the root, layout, python, compose, workflow, sonar and coverage allow tables, of the dead allow and library tables and of the program owner table, those of root and layout in two readings chosen by the side of the pull request (the head strictly, the base by each entry's identity), and `config_entries.py` the entry reading they share. `loosenings.py` judges an added root or layout entry through the one path every self-declaring entry takes, so the verdict and the door share it; an advisory, a sonar, a coverage and a dead allowance share the one later-date rule that declares a later `until`, a higher `count` or a lower `floor`, and a dead library is declared like the self-declaring entries, by its own `item` and `date`. `sonar_properties.py` hands the scan one multi-criteria criterion per sonar allowance beside the Dependabot one. `python_lint.py` clears a `python-security` or `python-print` finding by the output or process owner `program_owners.py` finds, an entry of the program owner table or a one-file program.

## 3. Runtime View

`quality check` is the core flow; the verdict in CI judges the finished jobs of a run and is described in
[the gate](gate.md).

```mermaid
sequenceDiagram
    participant Door as cli.py
    participant Pin as pin.py
    participant uv
    participant Check as check.py
    participant Rule as rule module
    participant Files as checkout.py, repository.py
    participant Scanner as scanner via process.py
    participant Output as output.py
    Door->>Pin: the release that judges here
    alt another commit
        Pin->>uv: prepare (tag query once, then a cached environment or the release's wheel set installed), then exec the release's quality
    end
    Door->>Check: named areas, or all
    loop each selected area, in Area's order
        Check->>Rule: judge the area's rules
        Rule->>Files: read tracked files inside the repository
        opt scanner rule
            Check->>Check: hold the live line up
            Rule->>Scanner: gitleaks, actionlint, osv-scanner via mise which; ruff, zizmor from quality's installation
            Scanner-->>Rule: exit and output
        end
        Rule-->>Check: findings or a refusal, as values
        Check->>Output: the finished area
    end
    Check-->>Door: the worst outcome
    Door->>Door: exit 0, 1 or 2
```

gitleaks, actionlint and osv-scanner are found with `mise which` in quality's manifest directory and run only at the
manifest's version. ruff and zizmor are dependencies of quality's package, found in its own installation at their pin.

## 4. Deployment View

A person installs quality from a release's wheel set ([README](../README.md#install)). A caller's CI runs the
reusable `gate.yml` at the tag it pins; its caller contract stands in [gate](gate.md), and each of its jobs calls the
install action `.github/actions/install` of the same commit through `$/`, which installs that release's wheel set from
its hashes and the three mise scanners from `src/quality/mise/`; quality's own gate, release gate, CI and the
`scanner-releases` job install their checkout from its lock instead. `codeql.yml` is the reusable CodeQL workflow,
with its caller contract in [codeql](codeql.md), and `code-scanning.yml` quality's own caller of it. quality's CI runs
pyright over the files `[tool.pyright]` includes, runs its suite with coverage and calls its local `gate.yml`. `report.yml` runs the fleet report weekly and lists the organizations' public repositories with the job's read-only token. The
report writes no repository and opens no issue: its measuring job holds `contents: read`, and a second job deploys the weekly
CI-time file to the repository's GitHub Pages with `pages: write` and `id-token: write`, on the default branch only. A third
job, `scanner-releases`, runs `scripts/check_scanner_releases.py` and alone holds `issues: write`: it opens an issue on
quality's board for each scanner release newer than its pin, because no dependency updater reads `mise.toml`. `release.yml`, dispatched with a version, calls the reusable `release-gate.yml`, which judges the commit's dependencies
on the day of the release, then builds the release's wheel set
(`scripts/build_wheel_set.py`: wheels of quality and of the fleet packages `uv.lock` takes from git, built in
isolation, held to the backends the lock pins by hash, by a script that runs in an empty environment and never syncs the project, and a `requirements.txt` naming every runtime package by its hashes) and runs
`scripts/verify_release.py` in the environment the set installs into; its tag job publishes the set and calls `release-tag.yml` and is the only job that writes to the repository
([release](release.md)). `image.yml` is the reusable image build an app's release calls; it pushes to GHCR and attests
([release](release.md)). Locally, `check` runs at the repository's pinned release and `merge` at its target's pin, which quality prepares
from the release's wheel set into its cache directory; quality then becomes that release's process. quality keeps one empty record per checked release under the user's cache
directory.

## 5. Crosscutting Concepts

**Trust.** The operator and his settings are trusted. A pull request's content and every repository text are untrusted
input: output masks them and stops workflow commands ([output](output.md#masking)). Reads stay inside the
repository (`repository.py`): design's catalog functions get only text
that `repository.py` has read, never a path, so no symlink is followed out of the repository and no untracked file is read.
The first exception is the files `quality secrets` is handed: `handed_files.py` opens each itself without following a link at the
last step of its name and copies it into the scratch directory before gitleaks reads it. The second exception is `quality twins`. It reads the `origin` URL
of each git checkout beside the repository's main checkout. In the fleet's clones (its organizations and the `repositories`
list of `quality/fleet.toml`, without its `exclude` entries) it reads the tracked files as git objects of the commit the
clone's `origin/<default branch>` points to, never a checkout file. It also reads the one file a person names with
`--like` and its own cache in the user's cache directory. Online, `gh` asks GitHub under the caller's login for the
organizations' public repositories and for each repository in that `repositories` list. It
writes only its cache, but in a partial clone git also fetches a missing file into that clone, offline too. It runs none
of the code it reads. Its offline output can name a private repository ([commands](commands.md#quality-twins)). The secret scan reads a mirror clone's history and, for the rules its config tags `tree`, HEAD's tree in a scratch repository that borrows the clone's objects, so it reads no checkout file. A scanner's stderr is shown only once gitleaks clears it. The GitHub transport follows no
redirect. The fleet report's listing is public repositories only (a private one an operator's token can list is dropped
before any line, so no file names one either), and its token, which also reads each repository's branch rules (a read it cannot make fails closed), goes to `api.github.com` only: `process.network_git` withholds it from anonymous git, which the report's clones and tag read use, and no git ever prompts on the terminal. The door's fetch asks gh's helper alone, with an empty home; the pin's tag read runs in the operator's own git configuration. `check`'s `workflows` area reads quality's release tags and their commits' dates anonymously from github.com (`pin-lag`), and a run fails closed, exit `2`, when it cannot. The weekly CI-time file is
public by design: repository names and numbers, no commit author and no run text; the deploy job runs no repository code and holds
the Pages permissions in its job only, and the consumer needs no token. A workflow's pin selects which code runs
locally. The install action works in the runner's temp directory with `uv --no-config`, no cache and no build, so a
caller's checkout can neither take the installed quality in nor configure it; a checkout is bound to its commit by its
hash, and a release wheel to its tag by GitHub's immutable release and quality's release run. A pin is installed from its release's wheel set, held by the hashes there, and nothing is built; a pin before v0.31.0 is refused. quality runs a pinned commit only after quality's remote showed the comment's release tag at that commit:
asked before every fetch, and remembered per machine by a record that only a matched answer writes. That holds for a
wheel too: one its installer fetched from its own version's download address on quality's release runs as a pinned commit
only after the same ask, and a wheel from any other address never does. The door reads that
pin through `gh` at the pull request's merge commit and checks every listed name before it shapes a request; for
quality itself it runs the installed quality, never the pull request's own code. The Sonar token's boundary stands in
[sonar](sonar.md#quality-sonar-findings); a value of the caller's `quality/config.toml` enters the scan's argument line only as an exact tracked path of `A-Za-z0-9._/@+-` and a `<repository>:S<digits>` key. The advisory archive is an unsigned zip over TLS; a local copy is used only
when the server confirms the ETag it came with, and is trusted as the user's other files are, the quality he runs among
them ([rules](rules.md)). Agents are cooperative and share the operator's
`gh` login, so the door is the agreed path, not a lock; a real lock (agents acting under identities
of their own) belongs to the machine's setup, not to quality.

**Proof strategy.** A test's layer is the `integration` mark in its module's `pytestmark`, which every test module that
reaches an adapter declares; the contract `core-imports-no-adapter` names the core modules and the adapters.
`tests/conftest.py` fails a test without the mark that starts a process or opens a socket. Only a marked module gets the
fake scanners, which a fake `mise` serves unless a test is marked `scanner`, and the fake GitHub. Workflow tests sit in
`tests/workflows/`. CI runs the whole suite with coverage and the gate on quality itself.

**Errors.** The [exit contract](output.md#exit-codes) is 0 clean, 1 findings, 2 cannot judge, 130 interrupted.
Cannot judge is never clean, and a rule that cannot judge refuses only itself.
One `check` run has one time budget, so a scanner that hangs leaves the rules after it without time, and each of them
cannot judge.

## 6. Constraints and reasons

- A loosening is declared and stays red; only the door merges it, and only the head named to it. A pull request writes its
  own declaration, so the declaration alone proves nothing: an agent could write the declaration and the loosening in one
  pull request. The operator's ruling, or the head's decision and plan review for an import contract change, stands in
  the item the declaration names, which the pull request's independent review judges for each entry; the door reads an
  entry's form and merges only the head it is given. Agents share the operator's `gh` login, so the door is the agreed
  path, not a lock; the boundary is agents acting under identities of their own (platform#885).
- Callers pin quality's workflows by commit with the tag in a comment, and Dependabot bumps them; quality's own action
  pins move the same way. One release then reaches every caller through a pull request it judges itself, with no token
  that writes to every repository.
- A repository turns SonarCloud off only in `quality/config.toml`: the verdict holds the config against the base, so switching it off is a loosening only the door merges, which a workflow input would not be.
- Every line quality prints follows one grammar of rows, `glyph · subject · event · fact`, the principle hal's output follows too, so a reader or a script learns it once for the fleet.
- One reusable CodeQL workflow serves the fleet and uploads under the Default Setup's category, so alerts carry over when
  a repository switches.

## 7. Not chosen

- An install action that builds quality from its source at its own commit: GitHub hands an action its tree without `.git`,
  so quality's version needs a second checkout, and every caller keeps building quality, design and logline with backends
  fetched without a hash. The release's wheel set installs the same code from hashes. Reopens when an action's tree carries
  its git metadata and the build backends are held by hash.
- A step that runs a quality command instead of installing quality: a caller's tests call `quality` themselves, so it must
  be on `PATH`, and a command run from an input is what `runtime-install` cannot read. Reopens when no caller needs `quality`
  on its own `PATH`.
- A container action on an image `image.yml` builds: the image's digest exists only after the build, so it cannot stand in
  the commit callers pin, each job pays a pull and `quality` is not on the job's `PATH`. Reopens when a digest can stand in
  the pinned commit.
- The hosted SonarCloud gate alone instead of quality's own count: the hosted gate has no condition on new issues and
  SonarCloud backdates an issue raised on an unchanged line, so it cannot fail on one, and at the pinned scanner a
  properties file can still reach the token. Reopens when the hosted gate fails on such a finding and the pinned scanner
  no longer lets a properties file reach the token.
- SonarCloud's automatic configuration instead of the declared scope: it is in open beta, SonarSource advises against it
  for configured projects, and it documents no way to mark test code. Reopens when it leaves beta and documents how a
  repository marks its tests.
- A Sonar exception for one rule in one file in `sonar-project.properties` instead of `[[sonar.allow]]`: the file carries
  no ruling, and the verdict does not hold it against the base; its multi-criteria keys stay refused. Reopens when the
  verdict holds the file against the base with the operator's ruling.
- A Sonar exception for one rule in one file in SonarCloud's interface: no pull request reviews it, and the scanner's value
  takes precedence over it. Reopens when a pull request can review a setting of SonarCloud's interface.
- A `NOSONAR` comment for a Sonar exception: the operator's „kein nosonar“ rules it out. Reopens when the operator lifts
  that ruling.
- Skipping the `sonar` job, by a job `if:` or by repository visibility: a job `if:` cannot read the config, so every scan would wait for its check and the verdict and the door would need a second meaning of `skipped`; visibility is no scanning intent and bypasses the config comparison. Reopens when a job `if:` can read the caller's files. A run SonarCloud serves nothing of (neither a pull request nor on the default branch) is no reason to skip the job either: the verdict reads a skipped job as red, and the properties step, which already judges the token and the properties, decides the run's kind and hands the job `sonar=off`.
- Downloading the coverage artifact outside the checkout, or reading the config from git in the `sonar` job: the scanner
  reads each report at the checkout-relative path the properties file names, so quality would have to copy reports in, and
  reading the config from git guards one key but not a planted source or properties file. The properties check refuses a
  checkout whose tracked files differ from the commit instead. Reopens when a report path outside the checkout reads the
  same on every runner.
- A copier template or a token that writes to every repository: callers pin a tag that Dependabot bumps. Reopens when a
  caller needs a file that a reusable workflow cannot give it.
- One Sonar exception per exact `FROM` line, or a per-image entry: Sonar's own exception for `docker:S8431` checks only
  that `.github/dependabot.yml` exists. Reopens when Sonar's exception reads the file's content.
- CodeQL on private repositories: it needs GitHub Code Security, which the fleet does not pay for. Reopens when the
  operator buys it.
- jscpd or lizard's duplicate mode for clones: jscpd names a pair so that a neighbouring edit orphans its baseline entry
  and leaves tests out, and lizard's duplicate mode returned import lists; quality's own detector names a pair by the path
  and qualified symbol of both sides, which survives unrelated changes. Reopens when a tool names a pair that way and
  judges tests.
- A validated hand list of fleet repositories: it still forgets a new repository. Reopens when the fleet spans owners no
  organization holds.
- Selecting the fleet by a custom property or topic: `quality_gate` means the ruleset applies and the door switches it off, and a
  topic is one more hand step per repository. Reopens when the report should measure exactly the gated repositories.
- Parallel REST requests in the fleet report: GitHub counts response time against 90 seconds of CPU time per 60 seconds and recommends serial requests, so a pool gains at most 1.5×. Reopens when the read needs more than the deadline holds at serial speed.
- Judging whether `main` requires the verdict by the `quality_gate` property or by the org rulesets: the property is the cause, not the outcome, misses every ruleset change and copies platform's ruleset condition, and the org rulesets need an org permission the job token lacks, so a new secret. The report reads the effective rules of `main` instead. Reopens when GitHub's effective rules stop listing org rules for a public read.
- A consent per door merge (the operator's review, click or prompt before each merge): his step under another name, which his word ended. Reopens when a door merge's declaration names an item that holds neither the ruling nor the head's decision it needs.
- A check that exits 2 with the `uvx --from git+…` command for the pinned release instead of fetching it. Reopens when the operator rules it.
- Per-test durations in the weekly report, read from junit artifacts or job logs: every repository would upload a report, and the report would download and parse untrusted XML per sampled run inside its deadline, for a list R8 already prints in the log. Reopens when the standing audits cannot read the lists from the logs.

## 8. Risks and Technical Debt

- Agents share the operator's `gh` login, so the door is the agreed path, not a lock.
- A SIGKILL, the out-of-memory kill among them, between the door's switch-off request and the switch-on's answer leaves the gate off without a row, a pair or a log comment, and a `gh` call in flight outlives the killed door until GitHub answers; `quality restore-gate` switches the gate on again. The window closes only with a door under an identity agents trigger but do not hold.
- No code compares a declaration with its item: the pull request's independent review judges it, and a declaration whose item holds neither the ruling nor the head's decision it needs is undone by a revert. A pull request no one reviewed independently can still be named to the door, which cannot tell; the [door audit](runbooks/door-audit.md) finds it afterwards.
- Each repository is judged by the release it pins, so a fix reaches it only with its next pin move, and a defect stays until then.
- SonarCloud's engine is downloaded unpinned, an accepted trust boundary ([sonar](sonar.md#quality-sonar-findings)).
