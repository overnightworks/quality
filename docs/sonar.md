# SonarCloud

Ruled by the operator.

Reference for the engineer who reads SonarCloud findings through `quality sonar findings` or the gate. Why quality
judges the findings itself and keeps the properties check stands in [ARCHITECTURE](ARCHITECTURE.md).

## `quality sonar findings`

- SONAR-83: `gate.yml` runs SonarCloud's scanner in its `sonar` job and judges it through `verdict`; callers use `gate.yml`,
  never an action, because quality publishes none.
- SONAR-84: A caller passes the Actions secret by name
  (`secrets: SONAR_TOKEN: ${{ secrets.SONAR_TOKEN }}`),
- SONAR-47: has automatic analysis off in SonarCloud, and commits a
  root `sonar-project.properties`.
- SONAR-68: A missing or empty token is red (`error: SONAR_TOKEN is empty: …`, with the
  step to set and pass the secret), never skipped while SonarCloud runs; `[gate] sonar = false` turns it off
  ([the gate](gate.md#gateyml)). Dependabot runs resolve the Dependabot secret of the same name.

Ruled by the operator:

- The secret is passed by name. Dependabot uses its own token under the same name, which is a separate org Dependabot
  secret.
- The CI scanner analyses, and automatic analysis is off.

- SONAR-85: The `sonar` job checks out the caller with its full history and without stored credentials, holds `contents: read` alone
  and the job, its scanner install step and its scan step are each bounded by a timeout, the job's covering the install,
  the scan, the task wait and the findings wait.
- SONAR-86: `SONAR_TOKEN` reaches only the properties check, the scan and
  the findings step, each through its own `env`, never through a workflow's or a job's; the install step gets
  none.
- SONAR-87: The pull request's number reaches the findings step alone, as `PULL_REQUEST_NUMBER`.

### What the three steps print

- SONAR-100: Every command prints rows on stdout and ends with one closing line: `✓ clean · <time>` when the properties check passes,
  `✓ off · nothing reaches SonarCloud · <time>`, `✓ clean · new 0 · legacy N · <time>`, `! red · …` or
  `✓ unserved · <time>`; `scanner` prints `✓ clean · <time>` after its row
  `✓ scanner  installed  <version> · signature verified by <fingerprint>`, or its row
  `· scanner  cached  <version> is in the tool cache` (SONAR-114).
- SONAR-101: When they cannot judge (exit `2`) they print the
  `error:`/`next:` pair on stderr instead.
- SONAR-102: A refusal that knows its own step names it: a `quality/config.toml`
  it cannot read shows [its example to copy](output.md#refusals), where the refusal has one, and
  `push the fix; the gate judges the new commit`;
- SONAR-103: an empty `SONAR_TOKEN` the step to set the secret and pass
  it to `gate.yml`; an unwritable `GITHUB_OUTPUT` `fix what the error names, then re-run this run's failed jobs`;
- SONAR-104: a changed tracked file the step to let the artifact add reports only; an issue search that
  never reaches the analysis's own count `re-run this run's failed jobs` (SONAR-112).
- SONAR-105: Every other refusal falls back to
  its step's general step: `properties` the push step, `scanner` the push step (its key-file and download lines name
  their own step, SONAR-117, SONAR-115), `findings` the re-run step.
- SONAR-106: `-v` adds nothing: no step runs a scanner.

```text
$ quality sonar properties
  ✓ properties    clean          sonar-project.properties
  · scan          excludes       docker:S8431 · .github/dependabot.yml exists
  · scan          excludes       python:S7503 · an awaited port's implementation may have nothing to await
  · scan          excludes       python:S5332 in src/http_transport.py · overnightworks/songmaker#3740 of 2026-12-07
✓ clean · <1s
```

```text
$ quality sonar findings        # a pull request
  · analysis      pull request   #7 · overnightworks_quality
  ! new           2 findings
    ! src/a1.py:1  open  python:S1: m
    ! src/a2.py:2  open  python:S1: m
      fix: fix it in the code; an accepted or false-positive mark in SonarCloud still counts
  · legacy        17 open        on main
  ! quality gate  failed         1 condition
    ! new_coverage is 70.0, the gate needs at least 80
! red · new 2 · legacy 17 · quality gate failed · 4s
```

### Coverage on new code

The scan only sees a coverage report that is in the checkout when it starts. `gate.yml` never runs a caller's tests; the
caller hands over the report its checks job wrote, in four steps:

1. SONAR-88: Upload the report from the checks job: `actions/upload-artifact` with `name: coverage` and `path: coverage.xml`.
2. SONAR-89: Give the gate job `needs: [checks]` (the checks job's id), so the artifact exists when the gate downloads it.
3. SONAR-90: Pass the artifact's name to the gate: `with: coverage-artifact: coverage`.
4. SONAR-91: Name the report in `sonar-project.properties`, for example `sonar.python.coverage.reportPaths=coverage.xml` (or
   `sonar.javascript.lcov.reportPaths` for JavaScript and TypeScript). The path is relative to the upload's
   common directory, which is where the download puts it.

- SONAR-48: Before anything reads the checkout, the properties check refuses (exit `2`) a checkout whose tracked files differ from
  the checked-out commit, naming the first.
- SONAR-49: The artifact may add a report but never change a file the commit
  tracks: not `quality/config.toml`, whose `[gate] legacy` the findings step reads and the verdict holds at the commit,
  not `sonar-project.properties`, not a source the scan reads.
- SONAR-92: In release mode the install action works outside the workspace and neither runs nor reads as configuration
  a file there, so a file the artifact adds can neither stand in for the pinned tool nor configure it.

A planted `.git/` still reaches git; upload-artifact leaves hidden paths out unless the caller's own workflow sets
`include-hidden-files`, which the caller's workflow could do anyway.

- SONAR-50: The properties check exits `2` naming the key and the entry when a listed report does not exist:
- SONAR-51: each
  comma-separated entry is judged on its own,
- SONAR-52: a glob (`*`, `?`, `**`) must match at least one file
- SONAR-53: and `**` must be a whole path segment,
- SONAR-54: a plain entry must be a file,
- SONAR-55: and an absolute entry or one
  with `..` is refused. So a key whose report is missing, for instance because no `coverage-artifact` was
  passed, is red, not a silent `0.0%`.
- SONAR-56: A caller that names no coverage key and passes no input scans as before.

- SONAR-93: The gate downloads the named artifact the same way for every repository, reading its name through `with:` and never in a
  shell.
- SONAR-94: No step or job of the `sonar` job continues on error, so an artifact the run does not have fails the
  download, the job and the verdict.

- SONAR-95: `quality sonar properties` runs after the install action and before the scan
- SONAR-57: and refuses (exit `2`, naming the key) any property outside
  an allowlist (`sonar.organization`, `sonar.projectKey`, `sonar.projectName`, `sonar.sources`, `sonar.tests`, the
  inclusion/exclusion keys, `sonar.sourceEncoding`, `sonar.python.version` and the two coverage report path keys),
- SONAR-58: any value containing a `${...}` substitution after decoding (the scanner would expand `${env.SONAR_TOKEN}`),
- SONAR-59: a `sonar.organization` or `sonar.projectKey` other than `<owner>` and `<owner>_<repo>` (the procedure that changes a key is P2 in [naming.md](naming.md)),
- SONAR-60: a tracked
  `.scannerwork/`,
- SONAR-61: a tracked file that differs from the checked-out commit, and an empty token.
- SONAR-62: The
  file is read with the `java.util.Properties` grammar (`=`, `:` or whitespace separators, `\` continuation, `\uXXXX` and
  `\` escapes).
- SONAR-63: The file is read inside the checkout; a link leading out of it is refused,
- SONAR-64: and every
  refusal names the file repository-relative. The check does not stop a pull request that edits the caller's
  workflow, which holds the token itself.

- SONAR-150: The scan passes `-Dsonar.scanner.autoconfig.enabled=false`, so the scope a repository declares in
  `sonar-project.properties` is the scope SonarCloud analyses.

SonarCloud creates new projects with this automatic configuration on, and it ignores `sonar.sources`, `sonar.tests` and
the inclusion keys. It is not the automatic analysis of SONAR-47. The argument beats the project's setting, so switching
it on in SonarCloud has no effect for a repository that runs the gate.

- SONAR-13: After its checks pass,
- SONAR-14: the properties check also hands the scan its issue exclusion: it appends
  `scanner-arguments=<value>` to the file named by `$GITHUB_OUTPUT`, keeping the lines the file holds;
- SONAR-15: outside
  a workflow step it appends nothing, prints its `· scan  excludes` rows (the Dependabot one reads
  `docker:S8431 · .github/dependabot.yml exists`) and exits `0`.
- SONAR-96: `gate.yml` appends that step output to the scan's `args`.
- SONAR-16: The value holds the criteria of quality's exclusions over every file and one criterion per `[[sonar.allow]]` entry;
  every key it sets is a `sonar.issue.ignore.multicriteria` key (see the exclusions over every file and the Sonar allowance below).
- SONAR-65: With `[gate] sonar = false` the properties check refuses a properties file and a passed
  token,
- SONAR-66: prints `· sonar  off  quality/config.toml sets [gate] sonar = false` instead and appends `sonar=off`,
  and ends with `✓ off · nothing reaches SonarCloud`. A run SonarCloud serves nothing of
  ([below](#runs-sonarcloud-serves)) gets `sonar=off` too, after every refusal above (SONAR-129).

- SONAR-114: `quality sonar scanner` runs before the scan, with the same `if:` as the scan, so with `[gate] sonar = false` it does
  not run. The scan action would verify the scanner CLI's signature against a key it fetches from a key server
  at every run, with no time limit, so a server that does not answer left the job red or hanging.
- SONAR-121: The command takes that
  check over and leaves the key servers out of the trust path:
  - SONAR-122: `gate.yml` names the version (`SCANNER_VERSION`, the job's `env`, which the scan's `scannerVersion` reads too)
  - SONAR-124: and the
    primary key's fingerprint (`SCANNER_SIGNER_FINGERPRINT`, the install step's `env`).
  - SONAR-123: A missing
    or malformed one is exit `2` naming the variable and where gate.yml sets it: the `sonar` job's `env` for the version,
    the install step's `env` for the fingerprint.
  - SONAR-116: The key file `src/quality/sonarsource-scanner-key.asc` holds SonarSource's public key without its expired and revoked
    subkeys. `gpg --show-keys` must list exactly one primary key, with that fingerprint and neither expired nor revoked;
  - SONAR-125: otherwise the command stops before any download with a line that names the file and says to replace it.
    A file whose primary key differs from the fingerprint says so in that line. If the file was changed by
    accident, restore the file that matches `SCANNER_SIGNER_FINGERPRINT`. If SonarSource has rotated its primary key,
    replace the file and `SCANNER_SIGNER_FINGERPRINT` together, see below.
  - SONAR-115: It downloads the zip and its `.asc` from `binaries.sonarsource.com`, retrying a failed attempt while the deadline has
    time left; an answer that no retry changes (a redirect or a 4xx other than 429) ends the download at once with its
    status and the step to set `SCANNER_VERSION` to another release. One deadline of `COMMAND_DEADLINE_SECONDS` covers
    the whole command: a download is cut at the deadline however slowly its name lookup, connect, headers or body arrive,
    and each `gpg` call and `unzip` get the smaller of their own limit and the time left. A failed or stalled download
    ends with one line naming the URL and `re-run this run's failed jobs`, and when an attempt is cut by the deadline the
    line keeps the last real failure of the attempts before it (a refused connection, a name that does not resolve, a
    status) beside "no answer in time"; a deadline spent in `gpg` or `unzip` names that
    program and says the same.
  - SONAR-120: The install step's `timeout-minutes` is larger than the deadline plus the
    start-up of `uv` and Python.
  - SONAR-117: It installs only when `gpg --status-fd` reports `GOODSIG` and a `VALIDSIG` whose last field, the primary key's
    fingerprint, is the pinned one, and reports none of `EXPKEYSIG`, `REVKEYSIG`, `BADSIG` or `ERRSIG`; the exit status
    alone decides nothing, because `gpg` exits `0` for a signature by an expired key. A `KEYEXPIRED` line alone refuses
    nothing: `gpg` prints it for any expired subkey in the file, also one that did not sign.
  - SONAR-126: Otherwise the line names the
    key file and what to do, exit `2`, and nothing is installed.
  - SONAR-128: When the signing subkey has
    expired (`EXPKEYSIG`) or revoked (`REVKEYSIG`), replacing the file does not help: the line says to set
    `SCANNER_VERSION` to a release signed by a subkey that has neither expired nor been revoked and to re-export the key
    file; for a signature by a subkey the file does not hold (`ERRSIG`) it says to set `SCANNER_VERSION` to a
    release whose signing subkey the file holds, or to re-export the file for the pinned release; for a zip that does not
    match (`BADSIG`) it says to re-run and, when the same line returns, to set `SCANNER_VERSION` to another release.
  - SONAR-118: The scanner is unpacked beside its place in the runner tool cache and moved there whole; the `.complete` marker the
    action looks for is written last. The action finds the directory and the marker, prints
    `Using cached Sonar Scanner CLI`, and downloads and verifies nothing; a marker without its directory is no install
    and is removed. Before `unzip` runs, every entry name must be unique and its own normal form inside the
    scanner's folder, and every link's target, followed through the links the zip declares, must stay inside it, so no
    entry reaches outside whatever `unzip` does.
  - SONAR-119: The scan sets `scannerBinariesUrl` to a host under `.invalid`, which a cache hit never reads: a later action version
    that looks elsewhere fails at the download, before any key fetch, instead of falling back to a key server.

Re-pinning the key: SonarSource's own key file is https://binaries.sonarsource.com/sonarsource-public.key. See which
subkey signed a release with `gpg --list-packets` on the release's `.asc`, export only that subkey with
`gpg --armor --export --export-options export-minimal <subkey fingerprint>!` (the exclamation mark exports only that
subkey; without it gpg exports every subkey of the key), and check the file with `gpg --show-keys --with-colons` (one
`pub` record, that fingerprint, its expiry). Compare the fingerprint with the constant in the pinned action's
`dist/index.js` and with SonarSource's own key file. When SonarSource rotates its primary key, the key file and
`SCANNER_SIGNER_FINGERPRINT` in the install step change together; the pinned action's constant still names the old
fingerprint and so cannot confirm the new one. The new fingerprint must match SonarSource's own key file and a source
that `binaries.sonarsource.com` does not serve, such as the constant in a newer `SonarSource/sonarqube-scan-action`
release's `dist/index.js` on GitHub or the key https://keys.openpgp.org/vks/v1/by-email/infra%40sonarsource.com serves,
which that server does only for an address its owner has confirmed.

- SONAR-97: The scanner's transport, verified at sonar-scanner-java-library 4.2.1.1698 (the library of sonar-scanner-cli
  8.3.1.16491, which `gate.yml` pins through `SCANNER_VERSION`):
  - The scanner CLI's signature is checked against the key file above; `binaries.sonarsource.com` is trusted for the bytes
    and SonarSource's signing key for the signature. A cache hit is trusted as found: with the directory and its marker
    present the command verifies nothing again (SONAR-118), and on a GitHub-hosted runner the tool cache starts empty.
  - SONAR-98: The bootstrap's authenticated requests reach only `sonarcloud.io` and `api.sonarcloud.io`. This holds only with the
    pinned `-Dsonar.host.url=https://sonarcloud.io` argument, a properties file that passed the properties
    check, and a job environment that sets none of `SONAR_HOST_URL`, `SONAR_REGION`, `SONAR_SCANNER_*`,
    `SONAR_SCANNER_JSON_PARAMS` and `SONARQUBE_SCANNER_PARAMS`, which the library turns into properties: only the steps
    of the `sonar` job set environment variables, and none of those.
  - The properties check keeps out every key that steers the endpoint or the requests: it allows only listed keys, so
    `sonar.host.url`, `sonar.scanner.apiBaseUrl`, `sonar.scanner.sonarcloudUrl`, `sonar.region`, the proxy keys and
    `sonar.scanner.httpExtraHeaders` are refused (SONAR-57). The last is new in this library version: its headers go on
    every request, and an `Authorization` header among them replaces the token.
  - Residual limit: a redirect issued by SonarCloud itself carries the token to the host it names.
  - Sources at 4.2.1.1698, the tag https://github.com/SonarSource/sonar-scanner-java-library/tree/4.2.1.1698,
    paths under `lib/src/main/java/org/sonarsource/scanner/lib/`:
    - `internal/endpoint/ScannerEndpointResolver.java` lines 39-44
    - `internal/endpoint/ScannerEndpointResolver.java` lines 86-104
    - `internal/endpoint/OfficialSonarQubeCloudInstance.java` lines 33-34
    - `internal/http/HttpClientFactory.java` line 72
    - `internal/http/ScannerHttpClient.java` lines 162-172
    - `internal/http/ScannerHttpClient.java` lines 227-233
    - `internal/facade/forked/ScannerEngineLauncherFactory.java` lines 81-82
    - `internal/facade/forked/ScannerEngineLauncherFactory.java` lines 99-106
    - `internal/facade/forked/ScannerEngineLauncherFactory.java` lines 123-130
    - `EnvironmentConfig.java` lines 50-76

Re-verify all of SONAR-97 on any bump of the scan action or `SCANNER_VERSION`, and check the scan's log for
`Using cached Sonar Scanner CLI` and that it holds no `configured but have no effect`: the engine is not pinned, so a
renamed key would bring automatic configuration back without a red.

The engine and the Java runtime it runs on come from SonarCloud and are not pinned by the CLI pin. SonarCloud's metadata
for either may name another download address, which the library fetches without the token, and both are checked against
the SHA-256 that metadata states. SonarSource's server-side code is an accepted trust boundary: the token's only purpose
is to authenticate to SonarCloud. Sources under the path above:
`internal/facade/forked/ScannerEngineLauncherFactory.java` lines 87-88 and 124-129,
`internal/facade/forked/JavaRunnerFactory.java` lines 146-147 and 254-259, `internal/http/ScannerHttpClient.java`
lines 77-79.

- SONAR-69: `quality sonar findings` is the SonarCloud zero-findings rule: every open finding counts. The
  scan itself excludes the rules of [quality's exclusions over every file](#qualitys-exclusions-over-every-file) and each
  `[[sonar.allow]]` entry's rule in its file.
- SONAR-70: It reads the scanner's `.scannerwork/report-task.txt`
  relative to the working directory (no other path can be given);
- SONAR-71: a missing or unreadable file is exit 2.

Ruled by the operator: every open finding counts, in every repository that runs SonarCloud; SonarCloud belongs to every repository's minimum gate, except a repository whose files the operator rules must not reach it, which sets `[gate] sonar = false`.

- SONAR-72: The project is the caller's repository: `GITHUB_REPOSITORY` gives the key `<owner>_<repo>` and the organization
  `<owner>`.
- SONAR-73: The task file must name that `projectKey`, `organization=<owner>` and
  `serverUrl=https://sonarcloud.io`;
- SONAR-74: the URLs inside it are never requested.
- SONAR-75: The task file and the
  environment are judged before the first request: anything there the command cannot use is exit `2`.
- SONAR-76: The
  command polls `api/ce/task` until its own analysis is `SUCCESS`
- SONAR-77: and bound to this component, organization and
  pull request (or branch),
- SONAR-78: then reads the open findings with `SONAR_TOKEN` (header only, never printed),
  which count only once they reach the analysis's own count (SONAR-110).
- SONAR-79: A task that ends `FAILED` or `CANCELED` (naming SonarCloud's reason
  where it gives one), stays pending past a bounded number of polls, or belongs to another analysis is exit `2`.
- SONAR-80: A scope SonarCloud does not resolve is exit `2` before the findings
  are read: its issue search would answer zero findings. The request that proves the scope resolves asks for
  the `violations` measure and hands its answer on.
- SONAR-29: Anything unreadable is exit `2`.
- SONAR-81: The command
  follows no redirect,
- SONAR-82: so the token reaches SonarCloud alone; an HTTP error, a redirect, a timeout or an
  unreachable host is exit `2` too.

The `violations` measure is the analysis's own count of unresolved issues in the scope, the same for a pull request and
the default branch.

- SONAR-110: The issue search is a separate index that can trail the analysis, so a read of
  the open findings is trusted only when its count is at least the measure. A count above the measure is
  normal, because the search also lists accepted and false-positive issues.
- SONAR-111: A read below the measure waits 5 seconds, then
  reads the measure and the findings again, up to 12 reads and 55 seconds of waiting, and prints nothing meanwhile; a
  read that agrees costs no wait and no extra request.
- SONAR-112: If the two never agree the run is exit `2`: `error:
  SonarCloud counts <n> open findings for <scope> but its issue search lists <m> after <k> reads`, then `next: re-run this
  run's failed jobs`, and nothing on stdout, never `new none`.
- SONAR-113: A missing or unreadable measure (not a
  non-negative integer, or an unexpected shape) is exit `2` before any finding is read. `quality merge` keeps
  a single read of the findings.

### New and legacy findings

Ruled by the operator:

- Every pull request prints both counts. "Legacy" means the open findings of the repository's default branch. They come
  from the same `issues/search` with the same open statuses. Legacy findings are only counted (`ps=1`, the answer's
  total), never listed. New findings are listed.
- A run whose scope is the repository's default branch fails on any open finding. It lists them. A run on any other
  branch stays report-only and exits 0.
- With `legacy = "fail"` under `[gate]` in `quality/config.toml`, a pull request fails while the default branch has any
  open finding, even when the pull request adds none. Any other value is a config error, exit 2. The config is read and
  validated before the first SonarCloud request.

- SONAR-30: `gate.yml` passes the repository's default branch (`github.event.repository.default_branch`) as `DEFAULT_BRANCH` to
  the properties step and the findings step, which both decide the run's kind;
- SONAR-31: it is never assumed to be `main`,
- SONAR-32: and a missing or empty value is exit
  `2` before any request.
- SONAR-33: "Legacy" means the open findings of that branch, counted by the same
  `issues/search` with the same open statuses, and only counted, never listed.
- SONAR-34: `quality sonar findings`
  counts them on a pull request only.
- SONAR-107: **Pull request:** the rows `· analysis  pull request  #<n> · <key>`, `new`, `legacy` and `quality gate`;
- SONAR-35: new findings are listed below `! new  N findings` and make the run exit `1`.
- SONAR-36: Both counts always stand in
  the closing line, for example `✓ clean · new 0 · legacy 17 · 3s`,
- SONAR-67: the legacy count as `legacy unknown`
  while the default branch is not analysed yet.
- SONAR-37: **Default branch:** a run on the default branch exits `1` on any open finding and lists them below
  `! open  N findings`.

- SONAR-108: A run on the default branch starts with `· analysis  default branch  <default> · <key>` and ends with
  `✓ clean · 0 open on <default> · <time>` or `! red · N open on <default> · <time>`.

### Runs SonarCloud serves

SonarCloud holds an analysis of a pull request and of the repository's default branch only: on the fleet's plan it
answers a read of any other branch with HTTP 403, though the scan of that branch succeeds.

- SONAR-130: The kind of a run is decided
  once, from `GITHUB_EVENT_NAME`, `GITHUB_REF_NAME` and `DEFAULT_BRANCH` alone: a `pull_request` event is a
  pull request, a run on the default branch is a default-branch run whatever started it (`push`, `schedule`,
  `workflow_dispatch`), and every other run is unserved: a `workflow_dispatch` or `push` on a lane branch, a
  `merge_group` ref, a tag. An unset or empty one of the three is exit `2` before any request. The pull request's number
  plays no part in the decision; it reaches the findings step alone (SONAR-87).

- SONAR-129: A run that is unserved is scanned and read by no one, and its `sonar` job is green. After its refusals and
  the `[gate] sonar = false` row, the properties step prints one note,
  `· sonar  unserved  <ref> · SonarCloud serves only pull requests and <default>`, ends with `✓ unserved · <time>` and
  appends `sonar=off`, so `gate.yml` skips the scanner install, the scan and the findings step on that output (CALLER-9).
  `quality sonar findings` run on such a run anyway prints the same note, makes no request and exits `0`, after its own
  refusals of the config, the task file and the token. This keeps the ruled sentence above: a run on any other branch
  reports and never fails; its findings stay unlisted because nothing of that branch can be read.

`[gate] legacy` in `quality/config.toml` decides whether legacy findings fail a pull request.

- SONAR-39: `quality sonar findings`
  reads that file like the verdict does: a missing file, or one without `[gate] mandatory_jobs`, is exit `2` before any
  request.

```toml
[gate]
mandatory_jobs = ["quality"]
legacy = "fail"
```

- SONAR-40: `"report"` (the default when the key is absent): legacy findings are printed and never fail a pull request.
- SONAR-41: `"fail"`: a pull request fails while the default branch has any open finding, even when it adds none.
- SONAR-42: Any other value is a config error (exit `2`), read before the first SonarCloud request.
- A pull request whose head config drops `legacy = "fail"` is a loosening the verdict judges
  ([the gate](gate.md#gateyml)).
- SONAR-109: `legacy = "fail"` beside `[gate] sonar = false` is a config error, exit `2`.

- SONAR-43: On pull requests and default-branch runs `quality sonar findings` reads `api/project_branches/list` once before the
  counts.
- SONAR-44: An unserved run reads nothing from SonarCloud.
- SONAR-45: The default branch has no entry, or one without `analysisDate` (a repository's first adoption pull request): the run
  prints `· legacy  unknown  <default> not analysed yet`. With `"report"` the run exits `0`; with `"fail"` it is exit
  `2` (`error: legacy unknown (<default> not analysed yet)`).
- SONAR-46: The default branch is not SonarCloud's main branch, analysed or not: exit `2` in both modes, with the fix
  `set SonarCloud's main branch to <default>`. A non-main SonarCloud branch counts only changed code, so the
  legacy count would be too low.

### The quality gate

- SONAR-1: On a pull request `quality sonar findings` also reads SonarCloud's quality gate for this run's own analysis,
- SONAR-2: by `api/qualitygates/project_status?analysisId=…` with the id of the finished task it waited for;
- SONAR-3: the token
  travels in the header only. `quality` names no gate and holds no threshold: the repository's gate in
  SonarCloud decides, and a move to another gate changes the verdict with no change here.
- SONAR-4: Default-branch runs make no gate
  request.

| ID | SonarCloud answers | Exit | Output |
| --- | --- | --- | --- |
| SONAR-5 | `OK` | by the findings, as before | `✓ quality gate  passed` |
| SONAR-6 | `ERROR` | `1` | `! quality gate  failed  N conditions`, each failed condition below it: `! new_coverage is 70.0, the gate needs at least 80` (`LT` reads "at least", `GT` "at most") |
| SONAR-7 | `NONE`, `WARN`, any other word, no `projectStatus`, an unreadable body, an `ERROR` that names no failed condition or a comparator other than `LT` and `GT` | `2` | `error:` and `next:` |
| SONAR-8 | the task has no `analysisId` | `2` | `error:` and `next:`, before the findings are read |
| SONAR-9 | HTTP 401, 403, 404 or 5xx, a timeout | `2` | `error:` and `next:`, before the findings are read |

- SONAR-10: A failed gate fails the `sonar` job whatever the findings count says,
- SONAR-11: and `legacy = "fail"` still fails it on
  its own; the verdict then prints the row `! quality / sonar  failure` ([the gate](gate.md#gateyml)).
- SONAR-99: `-Dsonar.qualitygate.wait=false` stays in `gate.yml`: the scanner does not wait for the gate, this command
  reads it.

- **What the gates check.** The gate set in SonarCloud for the repository; the organization's default is the built-in
  "Sonar way". It judges new code (coverage, duplication, ratings, reviewed security hotspots).
- **A new security hotspot** needs its review mark in the SonarCloud UI and a re-run before the gate is `OK`; unlike a
  finding, it is not fixed in code.
- SONAR-12: **A small change.** SonarCloud skips the coverage and duplication conditions for a change of fewer than 20 new lines.
  When its answer says so (`ignoredConditions`), the quality gate row's fact reads
  `coverage and duplication not judged: fewer than 20 new lines`, with `passed` and with `failed`; the exit is unchanged.
  Branch coverage of a small change is therefore not judged.
- **Joined coverage** ([proof standard](proof.md#joined-coverage)). The gate judges the coverage SonarCloud holds,
  so it measures the 100 % branch rule only for a repository whose report joins every test layer and carries
  branches. For a repository that has not joined its layers yet, the coverage gap is SonarCloud's figure.
  SonarCloud indexes no `.svelte` file, so a component's lines and branches stay outside the judge: a component keeps
  its logic in a module SonarCloud measures, and the end-to-end suites prove its markup.

Ruled by the operator: the verdict takes over the gate status, and the gate's result fails the job.

### The fix of a `dataclasses.replace` finding

Decided by the head.

Sonar reads what `dataclasses.replace` returns as `DataclassInstance`, the bound of typeshed's type variable, not as the
record's own class, so correct code is flagged. `copy.replace` does the same for a dataclass and Sonar reads its type rightly.

- SONAR-151: A finding whose message names `DataclassInstance` prints `fix: call copy.replace instead of dataclasses.replace,
  whose type Sonar misreads`; every other finding keeps the ordinary fix. It counts like every open finding (SONAR-25).
- **Ends** when Sonar reads the type of `dataclasses.replace` rightly.
- **Gaps:** `python:S5655` flags the same misreading of an argument with a message that names no type, so it prints the
  ordinary fix.

### Quality's exclusions over every file

Decided by the head.

`quality sonar properties` keeps one table of the rules the scan drops in every file: the rule, an optional file whose
existence it needs, and the fact its row prints. A row of the table is a multi-criteria exclusion over `**/*`, numbered with
the `[[sonar.allow]]` entries in the sorted order of `(rule, path)`.

- SONAR-146: **Only quality's table** holds an exception over every file: `docker:S8431` and `python:S7503`, each with its premise in its section.

A rule enters the table only when its premise is false for a class of code that Sonar's analyzer cannot tell apart, no code
change answers that class except a stand-in written for the scanner, and more than one repository holds the class; its
section names what the fleet loses by it. An exception of one rule in one file stays a `[[sonar.allow]]` entry. Admitting a
further rule is its own item with a plan review.

### A Dependabot exception for `docker:S8431`

Sonar's rule `docker:S8431` ("Use either the version tag or the digest for the image instead of both") flags the
`image:tag@sha256:...` form that Dependabot maintains. Sonar's own sensor drops the finding when its scanner has
indexed a Dependabot config
([DockerSensor.java](https://github.com/SonarSource/sonar-iac/blob/2bb050011ed1a224b74d23182edcc82afca8695b/iac-extensions/docker/src/main/java/org/sonar/iac/docker/plugin/DockerSensor.java#L204-L226),
SONARIAC-3096). A pull-request analysis does not see an unchanged `.github/dependabot.yml`, and a repository whose
`sonar.sources` leaves `.github` out keeps the finding on its default branch too. The gate therefore keeps the rule out
of the analysis:

- SONAR-17: **In the analysis:** with `.github/dependabot.yml`, the properties check hands the scan an exclusion of
  `docker:S8431` over every file, so no analysis raises it and its branch's next analysis closes an earlier one; without
  the file it hands no `docker:S8431` criterion.
- SONAR-139: The exclusions replace a multi-criteria exclusion set in SonarCloud's interface on every repository, because a value given to the scanner takes precedence over the
  interface's.
- SONAR-18: **The rule:** `quality sonar properties` tests whether `.github/dependabot.yml` exists. Its content is never read, so
  an empty or broken file counts as existing;
- SONAR-19: a link to a file counts and a link to nowhere does not;
- SONAR-20: a directory named `.github/dependabot.yml` counts too, unlike Sonar, which needs a file.
- SONAR-21: `.github/dependabot.yaml` is not looked at.
- SONAR-25: **What counts:** `quality sonar findings` and `quality merge` count every open finding (at merge)
- SONAR-26: and read no
  `dependabot.yml`.
- SONAR-24: A `docker:S8431` finding that an analysis raises anyway (no `.github/dependabot.yml`,
  only `.github/dependabot.yaml`, or an analysis that predates the exclusion) is an ordinary finding: it prints as its
  row with its `fix:` line, counts in `new` and in the legacy number,
- SONAR-23: and fails the run.
- SONAR-27: On the
  default branch it is as ordinary as on a pull request: listed, counted, and judged by the branch's own rule.
- SONAR-22: **An unreachable file:** a `.github` the filesystem refuses access to is exit `2` from `quality sonar properties`
  with a line naming the file, before it writes the step output.
- SONAR-28: Another rule's exception in one file is a `[[sonar.allow]]` entry
  ([below](#a-sonar-exception-for-one-rule-in-one-file)).
- SONAR-140: Every other finding and rule counts as before. There is no per-image entry in `quality/config.toml` and no reading
  of `dependabot.yml`: Sonar itself checks existence only.
- SONAR-141: A pull request is judged the way the default branch is. The Docker rule is no reason to move the zero rule to the
  hosted gate, because the scan's own exclusion keeps `docker:S8431` out where `dependabot.yml` exists.
- **Gaps:** the file's existence does not say that Dependabot maintains the Dockerfile's folder for Docker; a repository
  that has only `.github/dependabot.yaml` stays red on pull requests; Renovate is not judged.

Ruled by the operator: Sonar's exception applies on pull requests too, and it holds when `.github/dependabot.yml` exists.

### An async-port exception for `python:S7503`

Decided by the head.

Sonar's rule `python:S7503` ("async functions should use async features") flags every `async def` that awaits nothing. A
function that implements a port its caller awaits has nothing to await when it does no I/O, and making it synchronous
breaks the port. Sonar spares overrides and explicitly inherited protocol members, but cannot see a function handed to a
parameter that awaits it. A class that implements a `Protocol` names it as its base, which Sonar sees.

- SONAR-147: In every run SonarCloud serves, the properties check hands the scan a multi-criteria exclusion of `python:S7503`
  over every file, whatever the checkout holds; with `[gate] sonar = false`, or in an unserved run, it hands none.
- SONAR-149: It prints `· scan  excludes  python:S7503 · an awaited port's implementation may have nothing to await` after the
  Dependabot row, or first where there is none, and before every `[[sonar.allow]]` row.
- SONAR-148: A `python:S7503` finding that an analysis raises anyway is an ordinary finding: `quality sonar findings` and
  `quality merge` count it like every open finding (SONAR-25).
- **What the fleet loses:** Sonar types the rule a code smell of minor severity. It caught a function that awaited nothing and
  did a synchronous session lookup and opened SQLite on the event loop. ruff's `ASYNC` rules cover that class only partly. An
  `async def` with nothing to await outside any port is raised nowhere while the row stands; review judges it.
- **Gaps:** a `[[sonar.allow]]` entry for `python:S7503` is accepted and redundant. `ipython:S7503` may fall under the
  criterion too, since Sonar's rule-key match is unverified; no repository of the fleet tracks a notebook.

### A Sonar exception for one rule in one file

A Sonar finding with no code route is excluded in `quality/config.toml`, with its reason, instead of a `NOSONAR` comment in
the code. The scan drops the rule in that file, so no analysis raises the finding.

- SONAR-131: `[[sonar.allow]]` is a table of `quality/config.toml` with exactly `path`, `rule`, `until`, `item`, `date` and
  `reason`; one entry stands per `path` and `rule`.
- SONAR-132: `rule` is a Sonar key `<repository>:S<digits>` (digits `0` to `9`), like `python:S5332`; `until` is a TOML date;
  `item`, `date` and `reason` are the operator's ruling and one line, as for the other tables.
- SONAR-142: `path` is the exact tracked path of one file, of the characters `A-Za-z0-9._/@+-` only, so no space, `=`, newline
  or pattern reaches the scan's argument line or the step output.
- SONAR-133: A malformed entry is exit `2`, naming it by its position (`[[sonar.allow]] entry 2`) with an example; the
  verdict and the door refuse it too, since they read the whole config.
- SONAR-134: The properties check turns each entry into one multi-criteria criterion over its `rule` and `path` and merges
  them with quality's all-files criteria in the one `scanner-arguments` value, numbered `e1`, `e2`, ... in the sorted order of
  `(rule, path)`.
- SONAR-135: Each entry prints `· scan  excludes  <rule> in <path> · <item> of <date>` after the rows of the all-files exclusions, in the
  criteria's order.
- SONAR-136: An entry whose `path` is no tracked file is exit `2` naming the entry and the fix (delete the entry), and nothing is
  written to the step output.
- SONAR-144: An entry whose `until` has passed (today read once, in UTC) is exit `2` naming the entry and the fix (a later
  `until` with the operator's ruling, or delete the entry), and nothing is written to the step output.
- SONAR-145: From the day after `until`, every run scans nothing, the default branch's push included, and every pull request
  is red until a pull request moves `until` or deletes the entry.
- SONAR-137: With `[gate] sonar = false`, or on a run SonarCloud serves nothing of, entries are validated but neither checked
  against the tracked files nor against `until`.

`sonar-project.properties` stays refused for every multi-criteria key (SONAR-57), so no other source of one exists. An entry
fails loud on purpose: a criterion dropped silently would surface only as a legacy count on the default branch.
`quality sonar findings` is unchanged: it counts every open finding, and an excluded one is never raised.

Ruled by the operator: „kein noqa und kein nosonar“.

A new entry, and a later `until`, are loosenings the entry declares itself ([gate](gate.md#declared-loosenings), VERDICT-104
to VERDICT-107). `[[marker.allow]]` still reads a `sonar` entry and clears nothing (MARKERALLOW-14).

- **Gaps:** whether the rule would still fire in the file without the exclusion needs an analysis with the entry lifted;
  `until` bounds it. An entry also hides, in its file, a later second finding of its rule and every finding of a rule whose
  key contains its key (`python:S112` also hides `python:S1128`): the row and the verdict line name only the entry's rule, and
  the exact path, one rule and the ruling are the guard. For a rule still of type `SECURITY_HOTSPOT`, `quality sonar findings`
  reads no hotspot, and whether a criterion drops one is unverified.
