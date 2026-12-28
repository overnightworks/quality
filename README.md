# quality

`quality` is the one door for the fleet's quality checks: repository rules, secret and advisory scans, the
SonarCloud findings, and the fail-closed pull request verdict. It is for the engineer who adds the gate to a
repository and for the agent that lands a pull request past it.

    quality check [AREA ...] [--staged] [--fix] [--dry-run] [-v]
    quality loosenings [-v]
    quality secrets --files0-from - [-v]
    quality sonar properties [-v]
    quality sonar scanner [-v]
    quality sonar findings [-v]
    quality verdict [-v]
    quality report
    quality merge OWNER/REPO#N --head SHA [--dry-run]
    quality restore-gate OWNER/REPO

[Exit codes](docs/output.md#exit-codes): `0` clean, `1` findings, `2` cannot judge (never clean), `130` interrupted
(Ctrl-C).

## Install

quality installs from a release's wheel set, the wheels its `requirements.txt` names by hash. On the operator's machines
platform's `bootstrap:hook` installs it, and in CI `.github/actions/install` does. Where the gate pins another release
than the installed one, quality prepares that release itself from the release's wheel set and runs as it.

The gitleaks paths (`check`, `check secrets --staged`) need git 2.41 or newer; with an older git they exit `2`.

gitleaks, actionlint and osv-scanner come through [mise](https://mise.jdx.dev/installing-mise.html), from the manifest
and lock inside quality's installation; a scanner that is missing exits `2` and names the command that installs it:

    mise --cd <quality's installation>/quality/mise install --locked

## Quick start

A repository adopts the gate with one caller job of `gate.yml` and a `quality/config.toml` that names the mandatory
jobs; [docs/gate.md](docs/gate.md#gateyml) has the snippet and the reason for each line. The gate's `sonar` job also
needs a SonarCloud project with automatic analysis off, a root `sonar-project.properties` and the `SONAR_TOKEN` secret
(a missing token is red), unless `quality/config.toml` sets `[gate] sonar = false`; see [docs/sonar.md](docs/sonar.md#quality-sonar-findings).

Locally, `quality check` runs every rule the gate runs, the secret, workflow and advisory scans included; `quality check <area>` runs only that area.

## Read on

- [docs/VISION.md](docs/VISION.md): what quality is, who uses it and what it deliberately does not do.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): the parts, who talks to whom, the trust boundaries and the reasons behind the constraints.
- [docs/rules.md](docs/rules.md): the `check` rules, the secret and advisory scans.
- [docs/output.md](docs/output.md): the output contract: what every command prints and why it may.
- [docs/commands.md](docs/commands.md): `check secrets --staged`, the scanners, `report` and `merge`.
- [docs/gate.md](docs/gate.md): the `gate.yml` caller contract, the verdict, declared loosenings, startup failures.
- [docs/codeql.md](docs/codeql.md): the `codeql.yml` caller contract.
- [docs/release.md](docs/release.md): the release path (`release-gate.yml`, `release-tag.yml`, `image.yml`), its caller contract, how quality releases itself and the standard.
- [docs/sonar.md](docs/sonar.md): `sonar findings`, coverage on new code, new and legacy findings, the quality gate, the Dependabot exception.
- [docs/runbooks/merge.md](docs/runbooks/merge.md): the door past a red gate, for the agent that lands the pull request.
- [AGENTS.md](AGENTS.md): the contract for agents working in this repository.
