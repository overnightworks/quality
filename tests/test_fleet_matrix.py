"""The `quality report` release matrix."""

from datetime import UTC, datetime, timedelta

import pytest

from quality import baseline_file, checkout, fleet, fleet_matrix
from quality.checkout import GATE_REPOSITORY, DatedReleases
from quality.config import LegacyMode
from quality.fleet import (
    ReleaseTagsError,
    read_release_tags,
)
from quality.fleet_matrix import FIXED_MATRIX_COLUMNS, MATRIX_COLUMNS
from quality.rules import Rule
from tests.support.architecture import FORBIDDEN, adapter_contract, contracts_toml, toml
from tests.support.baselines import ceiling
from tests.support.door import ROOT
from tests.support.fleet import (
    FIRST_RELEASE_COMMIT,
    FIRST_RELEASES,
    LITERAL_TEXT,
    NEWEST,
    OLDER,
    RELEASE_AGE,
    REPORT_NOW,
    UNRELEASED,
    cell,
    dated,
    matrix_row,
)
from tests.support.git_repositories import tag_release
from tests.support.layout import declaring, root_declaring

pytestmark = pytest.mark.integration

GATE = "overnightworks/quality/.github/workflows/gate.yml"
CODEQL = "overnightworks/quality/.github/workflows/codeql.yml"
CONFIG = "quality/config.toml"
TWO_IMPORT_CONFIGS = {"pyproject.toml": toml(FORBIDDEN), ".importlinter": "[importlinter]\nroot_package = shop\n"}
UNREAD_WORKFLOW = "cannot read .github/workflows/x.yml"
TWO_JOBS = '[gate]\nmandatory_jobs = ["checks", "tests"]\n'




def pinned_gate(ref: str | None) -> dict[str, str]:
    """A repository calling the gate at `ref`, or none at all."""
    return {} if ref is None else caller(f"{GATE}@{ref}")


def caller(uses: str) -> dict[str, str]:
    """A repository whose one workflow calls `uses` from a job."""
    return {".github/workflows/ci.yml": f"on: push\njobs:\n  gate:\n    uses: {uses}\n"}


@pytest.mark.parametrize(
    ("ref", "cell"),
    [
        (NEWEST, "v0.10.0"),
        (OLDER, f"v0.9.0 (behind {RELEASE_AGE.days} days)"),
        (UNRELEASED, "ccccccc (no release)"),
        ("main", "main (not a commit)"),
        ("v0.3.1", "v0.3.1 (not a commit)"),
    ],
    ids=["newest tag", "older tag", "no tag", "branch", "tag name"],
)
def test_the_gate_cell_names_the_release_the_pinned_commit_is(fleet_report, public, ref, cell):
    """FLEET-4, FLEET-5, FLEET-6, FLEET-10, FLEET-27, FLEET-132: the tag the SHA points at, `(behind D days)` when not the newest;
    the `# v` comment is not read."""
    code, output = fleet_report(public("pinned", caller(f"{GATE}@{ref} # v0.3.1")), now=REPORT_NOW)
    assert code == 0, output
    assert matrix_row(output, "o/pinned")[1:3] == [cell, "none"]


def test_without_a_caller_there_is_no_gate_and_a_step_level_uses_is_no_caller(fleet_report, public):
    """FLEET-3, FLEET-7: only a job-level `uses:` is a call."""
    steps = {".github/workflows/ci.yml": f"jobs:\n  build:\n    steps:\n      - uses: {GATE}@{NEWEST}\n"}
    _, output = fleet_report(public("bare", {}), public("stepped", steps))
    assert matrix_row(output, "o/bare")[1:3] == matrix_row(output, "o/stepped")[1:3] == ["no gate", "none"]




def test_a_commit_in_upper_case_is_a_commit(fleet_report, public):
    """FLEET-4."""
    _, output = fleet_report(public("shouting", caller(f"{GATE}@{NEWEST.upper()}")))
    assert matrix_row(output, "o/shouting")[1] == "v0.10.0"


def test_two_callers_with_two_pins_are_both_named_and_joined(fleet_report, public):
    """FLEET-9."""
    files = {
        ".github/workflows/a.yml": f"jobs:\n  one:\n    uses: {GATE}@{NEWEST}\n",
        ".github/workflows/b.yaml": f"jobs:\n  two:\n    uses: {GATE}@{OLDER}\n",
    }
    _, output = fleet_report(public("both", files), now=REPORT_NOW)
    assert matrix_row(output, "o/both")[1] == f"v0.10.0 · v0.9.0 (behind {RELEASE_AGE.days} days)"


def unread_but_the_verdict(verdict: str) -> list[str]:
    """The cells after the name of a row whose workflow cannot be read: the `Verdict` cell needs no pin."""
    return [verdict if column == "Verdict" else UNREAD_WORKFLOW for column in MATRIX_COLUMNS[1:]]


@pytest.mark.parametrize(
    "content",
    [
        "jobs: [unclosed\n",
        "env:\n  nested: " + "[" * 100000 + "\njobs: {}\n",
        "? [a]\n: b\njobs: {}\n",
        'env:\n  escape: "\\UFFFFFFFF"\njobs: {}\n',
    ],
    ids=["not YAML", "nesting past the recursion limit", "an unhashable key", "a unicode escape past the last code point"],
)
def test_a_workflow_that_is_not_yaml_is_named_in_its_cells_and_the_other_rows_stand(fleet_report, public, content):
    """FLEET-23, FLEET-26: `cannot read <file>`, exit 2, and nothing about the broken file is run or guessed."""
    broken = {".github/workflows/x.yml": content}
    code, output = fleet_report(public("broken", broken), public("fine", caller(f"{GATE}@{NEWEST}")))
    assert code == 2, output
    assert matrix_row(output, "o/broken")[1:] == unread_but_the_verdict("no config")
    assert matrix_row(output, "o/fine")[1] == "v0.10.0"


@pytest.mark.parametrize(
    "scalar",
    [
        "BUILD_DATE: 2026-99-99",
        "BUILD_DATE: !!timestamp zz",
        "RETRIES: !!int ''",
        "FLAG: !!bool x",
        "RATIO: 1:" + ":".join(["1"] * 400) + ".5",
    ],
    ids=["an impossible date", "a timestamp tag on a non-timestamp", "an empty integer", "an unknown boolean", "a sexagesimal float too large for a float"],
)
def test_a_scalar_that_is_no_valid_value_parses_as_text_and_the_workflow_shows_its_pin(fleet_report, public, scalar):
    """FLEET-3: only the `uses` strings are read, so a scalar no type accepts does not make the file unreadable."""
    content = f"env:\n  {scalar}\njobs:\n  gate:\n    uses: {GATE}@{NEWEST}\n"
    code, output = fleet_report(public("odd", {".github/workflows/x.yml": content}))
    assert code == 0, output
    assert matrix_row(output, "o/odd")[1] == "v0.10.0"


def test_unreadable_release_tags_say_so_and_show_pins_as_commits(fleet_report, public):
    """FLEET-25, FLEET-26."""

    def unreadable() -> dict[str, str]:
        raise ReleaseTagsError("git exited 128")

    code, output = fleet_report(public("pinned", caller(f"{GATE}@{NEWEST}")), tags=unreadable)
    assert code == 2, output
    assert "**Repo × rule, newest release unreadable (git exited 128), pins shown as commits**" in output
    assert matrix_row(output, "o/pinned")[1] == "bbbbbbb"


def test_the_codeql_cell_reads_its_own_pin_or_says_none(fleet_report, public):
    """FLEET-2, FLEET-7."""
    gate = caller(f"{GATE}@{NEWEST}")
    scan = {".github/workflows/code.yml": f"jobs:\n  scan:\n    uses: {CODEQL}@{OLDER}\n", **gate}
    _, output = fleet_report(public("scanned", scan), public("unscanned", gate), now=REPORT_NOW)
    assert matrix_row(output, "o/scanned")[1:3] == ["v0.10.0", f"v0.9.0 (behind {RELEASE_AGE.days} days)"]
    assert matrix_row(output, "o/unscanned")[1:3] == ["v0.10.0", "none"]




def test_a_pin_behind_counts_its_days_from_the_oldest_release_it_lacks(fleet_report, public):
    """FLEET-132: a later release does not restart the count."""
    committed = {"v0.9.0": REPORT_NOW - 30 * timedelta(days=1), "v0.10.0": REPORT_NOW - timedelta(days=4, hours=3), "v0.11.0": REPORT_NOW}
    releases = DatedReleases({"v0.9.0": OLDER, "v0.10.0": NEWEST, "v0.11.0": UNRELEASED}, committed)
    _, output = fleet_report(public("lagging", caller(f"{GATE}@{OLDER}")), tags=lambda: releases, now=REPORT_NOW)
    assert matrix_row(output, "o/lagging")[1] == "v0.9.0 (behind 4 days)"


def test_release_dates_git_cannot_fetch_make_the_release_tags_unreadable(gate_clone, remotes, fake_git):
    """FLEET-25: the tags are read with their dates, so a failed date read is an unreadable tag read."""
    directory = remotes / gate_clone({"a": "1\n"})
    tag_release(directory, "v0.1.0", datetime(2026, 11, 1, tzinfo=UTC))
    fake_git('case " $* " in *" fetch "*) exit 3;; esac')
    with pytest.raises(ReleaseTagsError, match="git exited 3"):
        read_release_tags()


def test_a_cannot_judge_row_keeps_its_label_in_the_matrix(fleet_report, public, missing):
    """FLEET-95: the matrix row of a repository that cannot be judged is its label and every other cell is empty."""
    code, output = fleet_report(missing, public("open", {}))
    assert code == 2, output
    label = "cannot judge: cannot clone (git exited 128)"
    assert matrix_row(output, "o/gone")[1:] == [label] + [""] * (len(MATRIX_COLUMNS) - 2)


def test_the_report_reads_the_commit_and_its_time_of_each_release_tag_of_the_gate_repository(gate_clone, remotes):
    """FLEET-1: a gate repository with a release tag is read as that tag's commit and the time it was committed."""
    directory = remotes / gate_clone({"a": "1\n"})
    committed = datetime(2026, 11, 1, 8, tzinfo=UTC)
    commit = tag_release(directory, "v0.1.0", committed)
    assert read_release_tags() == DatedReleases({"v0.1.0": commit}, {"v0.1.0": committed})


@pytest.mark.parametrize(
    ("git_preamble", "words"),
    [
        pytest.param('case " $* " in *" ls-remote "*) exit 3;; esac', "git exited 3", id="a listing git refuses"),
        pytest.param('case " $* " in *" ls-remote "*) sleep 30;; esac', "git did not finish within 1 seconds", id="a listing git does not finish"),
        pytest.param(
            "case \" $* \" in *\" ls-remote \"*) printf '\\377'; exit 0;; esac", "git printed output that is not UTF-8",
            id="a listing that is not text",
        ),
        pytest.param('case " $* " in *" ls-remote "*) exit 0;; esac', "no release tag", id="a listing that holds no tag"),
    ],
)
def test_release_tags_git_cannot_list_are_unreadable_in_their_words(fake_git, monkeypatch, git_preamble, words):
    """FLEET-1, FLEET-25: a listing that fails, does not finish in its bound, is no text or holds no release tag is
    unreadable, each in its own words."""
    monkeypatch.setattr(checkout, "RELEASE_TAGS_SECONDS", 1)
    fake_git(git_preamble)
    with pytest.raises(ReleaseTagsError) as unreadable:
        read_release_tags()
    assert str(unreadable.value) == words


@pytest.mark.parametrize(
    ("uses", "cell"),
    [
        ("OvernightWorks/Quality/.github/workflows/gate.yml@" + NEWEST, "v0.10.0"),
        ("overnightworks/quality/.github/workflows/Gate.yml@" + NEWEST, "no gate"),
    ],
    ids=["owner and repository match in any case", "the workflow path matches exactly"],
)
def test_only_the_owner_and_repository_of_a_reusable_call_ignore_case(fleet_report, public, uses, cell):
    """FLEET-11."""
    _, output = fleet_report(public("cased", caller(uses)))
    assert matrix_row(output, "o/cased")[1] == cell


def first_releases(tags: dict[str, str] = FIRST_RELEASES):
    return lambda: dated(tags)


def unreadable_tags() -> dict[str, str]:
    raise ReleaseTagsError("git exited 128")


@pytest.mark.parametrize(
    ("files", "size"),
    [({baseline_file.BASELINE_PATH: baseline_file.render_baseline(ceiling({}, None))}, "enforced"), ({}, "report-only")],
    ids=["a baseline", "no baseline"],
)
def test_the_size_cell_is_enforced_with_a_baseline_and_report_only_without(fleet_report, public, files, size):
    """FLEET-15."""
    _, output = fleet_report(public("sized", {**caller(f"{GATE}@{NEWEST}"), **files}), tags=first_releases())
    assert cell(output, "o/sized", "size") == size


@pytest.mark.parametrize(
    ("refs", "tags", "code", "size"),
    [
        ([OLDER], first_releases(), 0, "not in v0.2.1"),
        ([NEWEST, OLDER], first_releases(), 0, "not in v0.2.1"),
        ([UNRELEASED], first_releases(), 0, "release unknown"),
        (["main"], first_releases(), 0, "release unknown"),
        (["v0.3.1"], first_releases(), 0, "release unknown"),
        ([NEWEST], unreadable_tags, 2, "release unknown"),
    ],
    ids=["older than the rule", "two pins, the oldest decides", "a commit without a tag", "a branch", "a tag name",
         "unreadable tags"],
)
def test_a_cell_never_claims_more_than_the_oldest_pinned_release(fleet_report, public, refs, tags, code, size):
    """FLEET-18, FLEET-22, FLEET-26, FLEET-27: only an unreadable tag list makes the run red."""
    files = {f".github/workflows/{n}.yml": f"jobs:\n  gate:\n    uses: {GATE}@{ref}\n" for n, ref in enumerate(refs)}
    result, output = fleet_report(public("pinned", files), tags=tags)
    assert result == code, output
    assert cell(output, "o/pinned", "size") == size
























@pytest.mark.parametrize(
    ("files", "words"),
    [
        ({"pyproject.toml": "", "src/p/x.py": ""}, "enforced"),
        ({"frontend/package.json": ""}, "enforced"),
        ({"pyproject.toml": "", "tests/fixtures/package.json": ""}, "no judged project"),
        ({"pyproject.toml": "", "tests/helpers.py": ""}, "no judged project"),
        ({"src/p/x.py": ""}, "no judged project"),
        ({"pyproject.toml": "", "tests/pyproject.toml": "", "tests/src/a/x.py": ""}, "no judged project"),
    ],
    ids=["a project with a package", "a frontend project", "a package.json only in tests", "a project without src",
         "a package without a project", "a package only in tests"],
)
def test_the_report_cell_for_test_layout_is_read_from_the_clone(fleet_report, gate_clone, files, words):
    """FLEET-20: the clone's tracked files decide the cell, on the gate's own repository."""
    result, output = fleet_report(gate_clone({**caller("./.github/workflows/gate.yml"), **files}), tags=first_releases())
    assert (result, cell(output, GATE_REPOSITORY, "test-layout")) == (0, words), output


def test_a_malformed_baseline_makes_the_gates_own_clone_cell_unreadable_and_the_run_red(fleet_report, gate_clone):
    """FLEET-24, FLEET-26: the cell owns the failure."""
    broken = {**caller("./.github/workflows/gate.yml"), baseline_file.BASELINE_PATH: "[clones\n"}
    result, output = fleet_report(gate_clone(broken), tags=first_releases())
    assert result == 2, output
    assert cell(output, GATE_REPOSITORY, "clone") == "cannot read quality/baseline.toml"






















































@pytest.mark.parametrize(
    ("baseline", "words"),
    [("[test_twins]\n", "enforced"), ("[clones]\n", "report-only"), ("[test_twins\n", "cannot read quality/baseline.toml")],
    ids=["a table", "a baseline without it", "a baseline that cannot be read"],
)
def test_the_gates_own_clone_reads_the_test_twin_cell_from_its_baseline_on_main(fleet_report, gate_clone, baseline, words):
    """TWIN-25: the clone's tracked `quality/baseline.toml` decides the cell on main, an unreadable one is named."""
    files = {baseline_file.BASELINE_PATH: baseline}
    _, output = fleet_report(gate_clone({**caller("./.github/workflows/gate.yml"), **files}), tags=first_releases())
    assert cell(output, GATE_REPOSITORY, Rule.TEST_TWIN.value) == words, output


@pytest.mark.parametrize("baseline", ["[spec_citations]\n", "[clones]\n", "[spec_citations\n"], ids=["a table", "a baseline without it", "a baseline that cannot be read"])
def test_the_gates_own_clone_reads_the_spec_citation_cell_as_enforced_on_main_whatever_its_baseline_holds(fleet_report, gate_clone, baseline):
    """FLEET-144: no table switches the rule on main, and an unreadable baseline changes nothing."""
    files = {baseline_file.BASELINE_PATH: baseline}
    _, output = fleet_report(gate_clone({**caller("./.github/workflows/gate.yml"), **files}), tags=first_releases())
    assert cell(output, GATE_REPOSITORY, Rule.SPEC_CITATION.value) == "enforced", output


@pytest.mark.parametrize(
    ("pin", "words"),
    [(NEWEST, "not in v0.3.1"), (FIRST_RELEASE_COMMIT, "report-only")],
    ids=["an older tag", "the rule's first release"],
)
def test_literal_text_reads_the_pin_against_the_rules_first_release(fleet_report, public, pin, words):
    """FLEET-101, FLEET-135, FLEET-18: a pin before the rule's first release says so, and that release only reports it."""
    tags = {**FIRST_RELEASES, LITERAL_TEXT.first_release: FIRST_RELEASE_COMMIT}
    _, output = fleet_report(public("pinned", pinned_gate(pin)), tags=first_releases(tags))
    assert cell(output, "o/pinned", "literal-text") == words


@pytest.mark.parametrize(
    ("files", "words"),
    [
        ({"pyproject.toml": '[project]\ndependencies = ["overnightworks-design[catalogs]>=1"]\n'}, "enforced"),
        ({"pyproject.toml": '[project]\ndependencies = ["overnightworks-design>=1"]\n'}, "no catalogs declaration"),
        ({}, "no catalogs declaration"),
    ],
    ids=["a catalogs declaration", "the dependency without the extra", "no pyproject.toml"],
)
def test_the_gates_own_clone_reads_the_catalog_cell_from_its_pyproject(fleet_report, gate_clone, files, words):
    """FLEET-98, FLEET-99: the clone's tracked `pyproject.toml` decides the cell, on the gate's own repository."""
    result, output = fleet_report(gate_clone({**caller("./.github/workflows/gate.yml"), **files}), tags=first_releases())
    assert (result, cell(output, GATE_REPOSITORY, "catalog-check")) == (0, words), output


@pytest.mark.parametrize(
    ("files", "words"),
    [
        ({"pyproject.toml": '[project]\ndependencies = ["overnightworks-design[catalogs]>=1"]\n'}, "enforced"),
        ({"pyproject.toml": '[project]\ndependencies = ["overnightworks-design>=1"]\n'}, "no catalogs declaration"),
        ({baseline_file.BASELINE_PATH: "[literal_text]\n"}, "no catalogs declaration"),
    ],
    ids=["a catalogs declaration", "the dependency without the extra", "a table without a declaration"],
)
def test_the_gates_own_clone_reads_the_literal_text_cell_from_its_pyproject_on_main(fleet_report, gate_clone, files, words):
    """FLEET-99: on main the clone's tracked `pyproject.toml` decides the cell, as for `catalog-check`, and a held
    `[literal_text]` table does not."""
    _, output = fleet_report(gate_clone({**caller("./.github/workflows/gate.yml"), **files}), tags=first_releases())
    assert cell(output, GATE_REPOSITORY, "literal-text") == words, output


@pytest.mark.parametrize(
    ("files", "words"),
    [
        ({"pyproject.toml": '[project]\ndependencies = ["overnightworks-logline>=1"]\n'}, "enforced"),
        ({"pyproject.toml": '[project]\ndependencies = ["structlog"]\n'}, "no logline declaration"),
        ({}, "no logline declaration"),
    ],
    ids=["a logline declaration", "no declaration", "no pyproject.toml"],
)
def test_the_gates_own_clone_reads_the_logging_cell_from_its_pyproject_on_main(fleet_report, gate_clone, files, words):
    """FLEET-175: the clone's tracked `pyproject.toml` decides the cell on main."""
    result, output = fleet_report(gate_clone({**caller("./.github/workflows/gate.yml"), **files}), tags=first_releases())
    assert (result, cell(output, GATE_REPOSITORY, Rule.LOGGING.value)) == (0, words), output


def test_a_malformed_pyproject_makes_the_gates_own_clone_cell_unreadable_and_the_run_red(fleet_report, gate_clone):
    """FLEET-24, FLEET-26, FLEET-100: the cell owns the failure, as for the baseline."""
    broken = {**caller("./.github/workflows/gate.yml"), "pyproject.toml": "[project\n"}
    result, output = fleet_report(gate_clone(broken), tags=first_releases())
    assert result == 2, output
    assert [cell(output, GATE_REPOSITORY, rule.value) for rule in (Rule.CATALOG_CHECK, Rule.LOGGING)] == ["cannot read pyproject.toml"] * 2


@pytest.mark.parametrize(
    ("files", "pin", "code", "cell_words"),
    [
        ({"pyproject.toml": toml(FORBIDDEN)}, NEWEST, 0, "enforced"),
        ({}, NEWEST, 0, "report-only"),
        (TWO_IMPORT_CONFIGS, NEWEST, 2, "cannot read import-linter config"),
        (TWO_IMPORT_CONFIGS, None, 0, "—"),
        (TWO_IMPORT_CONFIGS, OLDER, 0, "not in v0.2.1"),
        (TWO_IMPORT_CONFIGS, UNRELEASED, 0, "release unknown"),
    ],
    ids=["a config", "no config", "two configs", "two configs, no gate", "two configs, older pin",
         "two configs, no release"],
)
def test_the_import_contract_cell_follows_the_import_linter_config(fleet_report, public, files, pin, code, cell_words):
    """FLEET-16, FLEET-18, FLEET-21, FLEET-22, FLEET-24, FLEET-26, FLEET-27: two configs leave it open which one the
    gate runs, but only where the cell shows it."""
    result, output = fleet_report(public("layered", {**pinned_gate(pin), **files}), tags=first_releases())
    assert result == code, output
    assert cell(output, "o/layered", "import-contract") == cell_words


ADAPTER_CONTRACT_COLUMNS = pytest.mark.parametrize("column", ["adapter-import", "integration-marker"])


@pytest.mark.parametrize(
    ("files", "code", "adapter_import", "integration_marker"),
    [
        ({"pyproject.toml": toml(adapter_contract())}, 0, "enforced", "enforced"),
        ({"pyproject.toml": toml(FORBIDDEN)}, 0, "enforced", "no adapter contract"),
        ({}, 0, "report-only", "no adapter contract"),
        (TWO_IMPORT_CONFIGS, 2, "cannot read import-linter config", "cannot read import-linter config"),
        (
            {"pyproject.toml": contracts_toml({"a": adapter_contract(), "b": adapter_contract()})},
            2, "cannot read import-linter config", "cannot read import-linter config",
        ),
    ],
    ids=["the contract with the id", "a contract without it", "no config", "two configs", "two contracts with the id"],
)
def test_the_adapter_contract_cells_follow_the_config(fleet_report, gate_clone, files, code, adapter_import, integration_marker):
    """FLEET-13, FLEET-16, FLEET-136, ADAPTERIMPORT-21, INTEGRATION-11: on main `adapter-import` follows the config and
    `integration-marker` the contract with the id."""
    result, output = fleet_report(gate_clone({**caller("./.github/workflows/gate.yml"), **files}), tags=first_releases())
    assert result == code, output
    assert (cell(output, GATE_REPOSITORY, "adapter-import"), cell(output, GATE_REPOSITORY, "integration-marker")) == (
        adapter_import, integration_marker,
    )


@ADAPTER_CONTRACT_COLUMNS
def test_the_adapter_contract_cells_say_not_in_the_tag_under_a_pin_below_their_release(fleet_report, public, column):
    """FLEET-18, ADAPTERIMPORT-69, INTEGRATION-11: a gate pinned below the release that names the rule has no such rule."""
    _, output = fleet_report(public("tagged", pinned_gate(NEWEST)), tags=first_releases())
    assert cell(output, "o/tagged", column) == "not in v0.3.1"


def test_without_a_gate_every_cell_that_needs_one_is_a_dash_and_an_unreadable_workflow_makes_each_unreadable(
    fleet_report, public
):
    """FLEET-21, FLEET-23, FLEET-26."""
    broken = {".github/workflows/x.yml": "jobs: [unclosed\n"}
    code, output = fleet_report(public("bare", {CONFIG: TWO_JOBS}), public("broken", broken), tags=first_releases())
    assert code == 2, output
    assert matrix_row(output, "o/bare")[3:] == ["required" if column == "Verdict" else "—" for column in MATRIX_COLUMNS[3:]]
    assert matrix_row(output, "o/broken")[1:] == unread_but_the_verdict("no config")


@pytest.mark.parametrize(
    ("files", "pin", "code", "jobs", "legacy"),
    [
        ({CONFIG: TWO_JOBS}, NEWEST, 0, "2", "report"),
        ({CONFIG: TWO_JOBS + 'legacy = "fail"\n'}, NEWEST, 0, "2", "fail"),
        ({}, NEWEST, 0, "no config", "no config"),
        ({CONFIG: TWO_JOBS + root_declaring("Makefile", ends=None) + declaring("tests/a.py", ends=None)}, NEWEST, 0, "2", LegacyMode.REPORT.value),
        ({CONFIG: "[gate\n"}, NEWEST, 2, "cannot read quality/config.toml", "cannot read quality/config.toml"),
        ({CONFIG: TWO_JOBS + 'legacy = "sometimes"\n'}, NEWEST, 2, "cannot read quality/config.toml", "cannot read quality/config.toml"),
        ({CONFIG: TWO_JOBS + 'legasy = "fail"\n'}, NEWEST, 2, "cannot read quality/config.toml", "cannot read quality/config.toml"),
        ({CONFIG: TWO_JOBS + 'sonar = "yes"\n'}, NEWEST, 2, "cannot read quality/config.toml", "cannot read quality/config.toml"),
        ({CONFIG: TWO_JOBS + 'legacy = "fail"\nsonar = false\n'}, NEWEST, 2, "cannot read quality/config.toml", "cannot read quality/config.toml"),
        ({CONFIG: TWO_JOBS + "[[gate.loosened]]\n"}, NEWEST, 2, "cannot read quality/config.toml", "cannot read quality/config.toml"),
        ({CONFIG: "[gate]\nmandatory_jobs = []\n"}, NEWEST, 2, "cannot read quality/config.toml", "cannot read quality/config.toml"),
        ({CONFIG: "[secrets]\nignore = []\n"}, NEWEST, 2, "cannot read quality/config.toml", "cannot read quality/config.toml"),
        ({CONFIG: "[gate\n"}, None, 0, "—", "—"),
    ],
    ids=[
        "jobs counted", "legacy fail", "no config", "entries a newer release requires ends on", "malformed config",
        "malformed legacy", "unknown gate key", "malformed sonar", "legacy fail with sonar off", "malformed loosened entry",
        "malformed mandatory jobs", "no gate table", "malformed config, no gate",
    ],
)
def test_the_jobs_cell_counts_and_the_legacy_cell_names_the_mode(fleet_report, public, files, pin, code, jobs, legacy):
    """FLEET-12, FLEET-21, FLEET-24, FLEET-26, FLEET-131: an unreadable config counts only where a cell shows it."""
    result, output = fleet_report(public("gated", {**pinned_gate(pin), **files}), tags=first_releases())
    assert result == code, output
    assert (cell(output, "o/gated", "Mandatory jobs"), cell(output, "o/gated", "Sonar legacy")) == (jobs, legacy)


@pytest.mark.parametrize(
    ("pin", "code", "size"),
    [
        (NEWEST, 2, "cannot read quality/baseline.toml"),
        (None, 0, "—"),
        (OLDER, 0, "not in v0.2.1"),
        (UNRELEASED, 0, "release unknown"),
    ],
    ids=["newest pin", "no gate", "older pin", "no release"],
)
def test_a_malformed_size_baseline_is_named_in_the_size_cell_only_where_the_cell_shows_it(
    fleet_report, public, pin, code, size
):
    """FLEET-18, FLEET-21, FLEET-22, FLEET-24, FLEET-26."""
    broken = {**pinned_gate(pin), baseline_file.BASELINE_PATH: "[clones\n"}
    result, output = fleet_report(public("sized", broken), tags=first_releases())
    assert result == code, output
    assert cell(output, "o/sized", "size") == size


@pytest.mark.parametrize(
    ("pin", "words"),
    [(NEWEST, "not in v0.3.1"), (FIRST_RELEASE_COMMIT, "enforced")],
    ids=["an older tag", "the rule's first release"],
)
def test_the_job_timeout_column_reads_the_pin_against_the_rules_first_release(fleet_report, public, pin, words):
    """TIMEOUT-11, FLEET-18: a pin before the rule's first release says so, and that release enforces it."""
    tags = {**FIRST_RELEASES, Rule.JOB_TIMEOUT.release.first_release: FIRST_RELEASE_COMMIT}
    _, output = fleet_report(public("pinned", pinned_gate(pin)), tags=first_releases(tags))
    assert cell(output, "o/pinned", "job-timeout") == words


def test_the_heading_sentence_names_the_rules_the_oldest_release_always_enforces(fleet_report, public):
    """FLEET-13, FLEET-14: the five rules get a sentence, not five columns."""
    _, output = fleet_report(public("any", {}), tags=first_releases())
    assert "Every gate release enforces env-file, compose-port, secret, workflow-lint and workflow-security." in output
    every_release = {Rule.ENV_FILE, Rule.COMPOSE_PORT, Rule.LEAK, Rule.WORKFLOW_LINT, Rule.WORKFLOW_SECURITY}
    assert MATRIX_COLUMNS[len(FIXED_MATRIX_COLUMNS):] == tuple(rule.value for rule in Rule if rule not in every_release)


def test_quality_holds_no_table_whose_switch_no_release_names_yet():
    """A gate older than the release that names a table's switch refuses the table as unknown (BASELINE-25), so a table
    whose switch is main only stays out of quality's own baseline until that release."""
    declared = fleet.read_declared(ROOT, [])
    assert baseline_file.BASELINE_PATH not in declared.unreadable
    held = sorted(
        {
            fleet_matrix.TABLE_OF_SWITCH[switch]
            for rule in Rule
            for switch in [
                *([rule.release.switch] if rule.release.first_release is None else []),
                *(change.switch for change in rule.release.switched if change.release is None),
            ]
            if switch in fleet_matrix.TABLE_OF_SWITCH and fleet_matrix.switch_words(switch, declared) == fleet_matrix.ENFORCED
        }
    )
    assert held == [], f"{baseline_file.BASELINE_PATH} holds [{', '.join(held)}], whose switch no release names yet: strip it before committing"
