# Proof and CI time

Reference for the engineer or head who adds tests or a CI job in a covered repository and asks what proof the repository owes and how fast its CI must be. The standard binds every repository that has tests, and its [type checking](#type-checking) every repository that tracks a Python file; quality owns it and judges it: the rules in [rules.md](rules.md) on every pull request, the numbers in the weekly report ([commands.md](commands.md)). Each rule takes effect with the quality release that carries it, the one its section in rules.md names under "first ships"; a gate pinned below that release shows `not in <tag>` in the fleet matrix. R11 takes effect in two steps: from v0.27.0 on where the contract stands, and from v0.41.0 on a missing contract is red too; a gate pinned between the two shows `no adapter contract` where it is missing (ADAPTERIMPORT-69).

## The layers

| Layer | Proves | Unit of isolation | How it runs in parallel |
|---|---|---|---|
| unit | logic and its cases | the test | xdist workers in one job, always |
| integration | one adapter against its real dependency | the worker, with its own database, schema or socket | xdist workers; it may share a job with the unit layer |
| flow | what a person or an agent does at a surface, through the real entry point | the stack | shards, each with its own stack; workers inside one stack only where every test owns its data |
| probe | deployed state: cluster cells, image and network proofs | the cluster or container | parts, each with its own cluster |
| live | the deployed app through a real sign-in | the operator's PC | one run through platform's live-check command (overnightworks/platform#804), never in CI |

Flow and probe tests that share one running app turn flaky when more workers hit it, so for them parallel means more copies of the stack. A live check is a probe in operation, not a test layer: outside the gate, coverage and the fake, determinism and parallel rules, and never the only proof of logic CI can reach. A job's name says its layers; flow and probe run in jobs of their own. Every flow test keeps running in every browser and viewport its app has set up; sharding brings the time down.

A pytest suite split across shards selects each shard's share with pytest-split (`--splits N --group i`), never with a repository's own selector. Every shard of one run passes the same pytest-randomly seed, because pytest-split cuts after the shuffle and shards on different seeds drop and double tests. Each shard stores its durations with `--store-durations`, CI joins them into one artifact, and a committed durations file is refreshed from main's newest one; a stale or missing file costs only balance, never a test.

## The limits

No CI job runs longer than 15 minutes, every pull request shows its CI time, and a repository whose weekly median exceeds 10 minutes breaches the standard. A breach stays a breach whatever its cause; the report's `Breach` cell names who acts: `chain`, the repository's head; `waiting`, nobody, as Where the standard bends says; each head keeps the jobs its own workflows start. Every job runs on every pull request; no job is skipped because of the paths a change touches. Inside one mandatory job, a probe layer may run only the parts its declared paths reach, plus one part that reconciles the whole tree; an unknown path runs every part; the full matrix runs nightly on main and on demand. The verdict checks it for a mandatory job: one that was skipped is red (VERDICT-8, `docs/gate.md`); the skip of a non-mandatory job is not machine-read.

## The rules a machine checks

Each is checked by quality's gate, either as a rule on the repository's files or through the verdict on the run, so the check has no timing noise.

| Rule | What it holds | Checked by |
|---|---|---|
| R1 | every job of a workflow that runs on a pull request or on a push to main declares `timeout-minutes` of at most 15; a higher value is recorded debt that only falls | `job-timeout` (TIMEOUT-1 and on) |
| R2 | every pytest call in a workflow passes `-n` with workers, or carries its reason in the rule's marker | `pytest-workers` (PYTEST-1 and on) |
| R3 | every workflow a pull request triggers groups its pull-request runs by number and cancels only those; every other run gets a group of its own, so a run on main always finishes | `pr-concurrency` (CONCURRENCY-1 and on) |
| R4 | every workflow a pull request triggers is the gate's caller, CodeQL's, or declared with its reason | `pr-workflows` (PRWORKFLOW-1 and on) |
| R5 | a sharded mandatory job keeps its name as an aggregator job that needs every shard | the verdict: a name the run holds only as shard legs is `missing  not in the run` (VERDICT-7), and dropping the name from the config is a loosening (VERDICT-13), both in `docs/gate.md`; whether the aggregator fails on a failed or skipped shard is not machine-read |
| R6 | the unit and integration layers run in random order with the seed printed | `pytest-random` (RANDOM-1 and on), `vitest-random` (VITEST-1 and on), `node-test-random` (NODETEST-1 and on) |
| R7 | no workflow runs the live layer | `live-layer` (LIVE-1 and on): a pytest call that can select a test marked `live` is a finding. No coverage check stands beside it, since coverage is measured only inside CI runs and no workflow runs the live layer; a call behind a script is left to the live layer's own boundary (LIVE-8) |
| R8 | every pytest configuration lists each test phase slower than the unit layer's limit in the CI log: `--durations=0` and a `--durations-min` of at most that limit in `addopts` | `pytest-durations` (DURATIONS-1 and on) |
| R9 | every coverage.py configuration holds its floor of 100 as `fail_under`, and no workflow call passes `--fail-under` or `--cov-fail-under` (Joined coverage, rule 1) | `coverage-floor` (COVFLOOR-1 and on) |
| R10 | a job that joins coverage data and reports it is a mandatory job (Joined coverage, rule 3) | `coverage-join` (COVJOIN-1 and on); its other clauses and rule 2 are judged by the `tests` lens |
| R11 | every repository whose import-linter config quality reads declares one `forbidden` contract with the `id` `core-imports-no-adapter`, its `source_modules` the core and its `forbidden_modules` the adapters, and a core unit test imports no adapter except through the registered `imports_adapter` marker counted per test directory | `adapter-import` (ADAPTERIMPORT-1 and on) |
| R12 | every pyright table holds only the keys and values rule 2 of Type checking lists, leaves out no Python file it covers, and is pinned by a lock (Type checking, rules 1, 2 and 5 in part) | `type-check` (TYPECHECK-1 and on); a repository without a table is not judged yet |
| R13 | no comment but `pyright: ignore` and a bare `pyright: strict` silences or sets a type checker (Type checking, rules 2, 5 and 7 in part) | `suppression-comment` (SUPPRESS-1 and on) |

## The rules only judgement sees

The audit skill's `tests` lens judges them per repository on the standing audit's cadence.

- One behaviour, one test, at the lowest layer that can prove it; a flow test proves a path once, and a branch it reaches gets no mirror unit test.
- Cases that differ only in data are one parametrized test; shared arrangement lives in fixtures and builders.
- A test waits for a condition through one wait helper or an event, never for a fixed time.
- The slowest tests of each layer are known: a unit test over one second or a flow test over thirty is examined.
- An integration test over five seconds is examined as well. pytest's figure is its list of each setup, call and teardown phase above the unit limit, which R8 holds in every pytest configuration; a listed test's layer is the one `Tests per layer` counts it in (FLEET-120, FLEET-121). vitest's default reporter prints each test above `slowTestThreshold` (300 ms unless set), and Playwright's `list` and node's `spec` and `tap` reporters print each test's duration, so a TypeScript project sets nothing; a reporter that drops them, or a threshold above the unit limit, is not machine-read.

## Joined coverage

1. Each coverage configuration holds its one floor as `fail_under` in its own configuration. No workflow or script passes `--fail-under` or `--cov-fail-under`. The floor is 100. A lower one stands in a `[[coverage.allow]]` entry with the item that ends it, and only the operator's ruling lets it in or lowers it.
   - Scope: every coverage.py configuration; the ban covers a flag of zero too.
2. A run that holds only part of a configuration's data judges no floor of that configuration: it collects with `coverage run`, never with pytest-cov over that configuration, since pytest-cov judges the configuration's `fail_under` on every run it measures. Under `-n` the configuration carries `patch = ["subprocess"]`, or the xdist workers go unmeasured.
3. One mandatory job joins the data. It names each run's data by path or glob, never by directory. Where one glob stands for several shards, the job fails unless data of every shard arrived, counted against the number of shards the workflow starts. It fails when a named input is missing or cannot be read; its report judges the floor.
4. The joined total of unchanged code is the same on every run. A measured process ends in a way coverage.py saves its data: on its own, or by an end its settings cover (SIGTERM with `[run] sigterm = true`, `os._exit` with `patch = ["_exit"]`, `exec` with `patch = ["execv"]`; coverage.py's "Ending processes" page owns that list). A process that a scenario ends by SIGKILL, sent by the test or by the code under test, runs without coverage measurement from its start, so it writes no data file a kill could tear. Any other measured process is killed only after a bounded wait for its own end.

Scope: coverage.py only; JavaScript coverage joins are not covered.

Order inside a repository: a join that fails on an unreadable input turns red whenever a killed process tears its file, so a repository makes rule 4 hold first.

A rule or clause of this section that no row of [the rules a machine checks](#the-rules-a-machine-checks) names is judged by the audit skill's `tests` lens on the standing audit's cadence.

## Type checking

1. Every tracked Python file, tests, scripts and stubs included, is checked by pyright in strict mode, at the version a lock of the repository pins.
2. The settings are the `[tool.pyright]` table of the environment's `pyproject.toml`, with `typeCheckingMode = "strict"`. No `pyrightconfig.json` is tracked, since pyright reads it instead of the table. Beside the mode the table holds only keys that say where the files, the interpreter and the stubs are (`include`, `exclude`, `extraPaths`, `stubPath`, `venvPath`, `venv`, `pythonVersion`, `pythonPlatform`, and `executionEnvironments` with `root` and `extraPaths`) and `report…` keys set to `"error"`. `exclude` names only a folder that another environment's table checks.
3. For each locked environment that holds Python files, a mandatory job runs `pyright` once, with no path and no option that changes what is checked or reported, so the table alone decides the set. A file outside every locked environment belongs to the call of the environment that holds the repository's production code. A further call may check another view of the same code, such as a host's against the built package, and replaces none of these.
4. For each package that tracks a `py.typed`, a mandatory job runs `pyright --verifytypes <import name> --ignoreexternal` in an environment that installs the package. The call fails while a public symbol's type is incomplete; `--ignoreexternal` leaves out what another package's types leave open.
5. Nothing lowers a finding: no baseline, no `ignore` path, no report switched off or lowered, no weaker mode for a path or a file, no comment that silences the checker.
6. A dependency that ships types is installed in the job. One that ships none, or that the review of the change accepts as too heavy for the job, gets its published stub package, else a stub of what the code uses under `stubPath`. No stub stands for the repository's own module or for an installed package that ships types; a member such a package leaves partly untyped is reached through another typed member or through a `Protocol` the code declares.
7. No other type checker's settings are tracked.

Scope: every repository of the fleet ([Covered repositories](#covered-repositories)) that tracks a Python file, with or without tests.

Adoption: this section binds without waiting for a quality release; a release only starts the gate's judgement of it. A repository that joins the fleet, and the first Python file of one that had none, start in this form. No repository steps back from what it holds: its mode does not fall, a path it checks strict stays checked strict, its job stays mandatory. A repository below the form holds an open cleanup item until rules 1 to 7 hold on its main. Until then its table may hold part of the form: strict mode over an `include` of the paths it has cleaned, or, where a weaker mode already checks more paths, that mode with a `strict` list of the cleaned ones. Both lists only grow, and each cleanup change says in its pull request how many `cast`, `Any`, `object` and `Callable[..., X]` it added.

quality's gate judges this section in two steps: from the release that first carries each part of the rule, the form of every table and call that exists; from the first release after the last cleanup item closed, every clause that a row of [the rules a machine checks](#the-rules-a-machine-checks) names, in every covered repository. Until then review holds the duty not to step back, and it looks for the two steps the table's diff does not show: a checked file that moves out of the table's folders, and a deleted `py.typed`. A clause no row names is held by the repository's own job and judged by the review of each change. R13 does not wait for the second step: it judges every covered repository from the release that first carries it.

## The numbers

The weekly report prints them in the run summary of `report.yml`, for the heads and the audit; no weekly list goes to the operator.

| Number | What it counts | Where it stands |
|---|---|---|
| M1 | a run's wall clock, slowest job and longest chain of waiting jobs; per repository the median, p90, the `Breach` cell, red share, the `Chain` and `Waiting` medians, queue p90, the jobs over 12 minutes at p90, and per landing the minutes of every started job of every run of its pull request and its push run, `Minutes per landing`, `Runs per landing` and `Landing wait`, the wait being from the pull request's first commit to its merge | the verdict's `time` note (VERDICT-74 in [gate.md](gate.md)); the CI-time table (FLEET-104, FLEET-152 to FLEET-163) |
| M2 | jobs that failed and then passed on a re-run | the `Re-runs` and `Green on re-run` columns (FLEET-104); by test id: open on quality#720 |
| M3 | the share of red push runs on main | the `Red on main` column (FLEET-104) |
| M4 | test lines against source lines and tests per layer | the size table's `Lines prod / test` and `test:prod` (FLEET-77, FLEET-84); the `Tests per layer` table (FLEET-119 to FLEET-121) |
| M5 | re-runs and failures before a job's first test step | the `Re-runs` column (FLEET-104); failures before a job's first test step: open on quality#720 |
| M6 | skipped and fixme-marked tests | the `Skipped` and `Fixme` columns of the `Tests per layer` table (FLEET-122, FLEET-123) |

quality's own coverage floor stands in `pyproject.toml` as `fail_under`.

## The alert route

A breach reaches the operator only as a mail through the platform's alert route, never as a list. quality publishes the weekly median per repository as a file the platform reads without a credential (`site/fleet-ci-time.json`, FLEET-106 to FLEET-111); the platform's own alert route mails the operator (platform#359). The breach knows no recorded debt: every repository whose weekly median exceeds 10 minutes fires the alert each week. Until that check stands, the table in the weekly summary is the only place a breach shows.

## Where the standard bends

Only the operator rules a deviation. He accepts the fleet's waiting for runners and buys no capacity: a `waiting` breach stays in the report and obliges no head to act, until he rules on capacity again. A job above 15 minutes is recorded debt in `quality/baseline.toml` that only falls (R1); a pytest call that cannot take `-n`, or a flow layer that cannot shuffle, carries its reason in the rule's marker line (R2, R6); the live layer has no marker, since no workflow may run it (R7); R8 has no marker, since `addopts` holds for every layer, and a flow call may raise its own floor to its layer's limit; R9 has no marker, and its one exception is the `[[coverage.allow]]` entry of Joined coverage, rule 1 (COVFLOOR-16, COVFLOOR-17); R10 has no marker, so nothing clears a `coverage-join` finding (COVJOIN-7); a workflow outside the gate's caller is declared with its reason (R4). R11 has no exemption: a library without adapters declares the contract against the external packages that do IO. Its top import-linter table then sets `include_external_packages = true`; without it import-linter refuses the contract. A core test's one exception is the counted imports_adapter marker (ADAPTERIMPORT-22, ADAPTERIMPORT-24). Type checking has no marker and no baseline: nothing clears a finding but the code (TYPECHECK-18).

## Covered repositories

Every repository that has tests; for [type checking](#type-checking), every repository that tracks a Python file. The fleet quality measures is the organization's public, non-archived, non-fork repositories, selected once in `quality/fleet.toml` (FLEET-49); the weekly table and the matrix in the report show each repository's state.
