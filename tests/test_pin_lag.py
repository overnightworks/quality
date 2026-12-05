"""The `pin-lag` rule."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from quality import checkout, pin, pin_lag
from quality.deadline import RunDeadline
from quality.gate_calls import INSTALL_PATH
from quality.report import CannotJudge, Finding, FindingEvent
from quality.rules import Area, Rule
from tests.support.check import area_finding_rows, is_clean, refused, rule_findings
from tests.support.door import STAGED_WORDS, fixed
from tests.support.git_repositories import make_repo, stage, tag_release
from tests.support.github_remote import with_github_remote
from tests.support.workflow_calls import DEPENDABOT_OF_A_CALLER

pytestmark = pytest.mark.integration

DAY = timedelta(days=1)
BOUND = pin_lag.BOUND_DAYS * DAY
WORKFLOW_FILE = ".github/workflows/ci.yml"
CHECK_WORKFLOWS = ("check", "workflows")
HOURS_OF_MARGIN = timedelta(hours=5)


def gate_call(release: str) -> dict[str, str]:
    uses = f"{checkout.GATE_REPOSITORY}/.github/workflows/gate.yml@{'5e' * 20} # {release}"
    return {WORKFLOW_FILE: f"on: push\npermissions: {{}}\njobs:\n  gate:\n    uses: {uses}\n", **DEPENDABOT_OF_A_CALLER}


def install_call(release: str) -> str:
    uses = f"{checkout.GATE_REPOSITORY}/{INSTALL_PATH}@{'5e' * 20} # {release}"
    return f"on: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: {uses}\n"


@pytest.fixture
def caller(tmp_path):
    """A repository of its own beside the served gate, tracking `files`."""

    def build(files: dict[str, str]) -> Path:
        directory = tmp_path / "caller"
        directory.mkdir()
        return make_repo(directory, files)

    return build


def committed_ago(age: timedelta) -> datetime:
    return (datetime.now(UTC) - age).replace(microsecond=0)


@pytest.fixture
def released(gate_clone, remotes):
    """Serves the gate repository with a release tag per `(tag, age)` given, each at a commit committed `age` ago; returns
    the commit times by tag."""

    def serve(*releases: tuple[str, timedelta]) -> dict[str, datetime]:
        directory = remotes / gate_clone({"a": "1\n"})
        return {tag: committed_for(directory, tag, age) for tag, age in releases}

    def committed_for(directory, tag: str, age: timedelta) -> datetime:
        committed = committed_ago(age)
        tag_release(directory, tag, committed)
        return committed

    return serve


def findings_of(repo) -> list[Finding]:
    return rule_findings(repo, Rule.PIN_LAG, named=[Area.WORKFLOWS])


@pytest.mark.parametrize(
    ("releases", "pinned"),
    [
        ((("v0.9.0", 20 * DAY), ("v0.10.0", 10 * DAY)), "v0.10.0"),
        ((("v0.9.0", 20 * DAY), ("v0.10.0", BOUND - HOURS_OF_MARGIN)), "v0.9.0"),
    ],
    ids=["a pin at the newest release", "a pin lacking a release younger than the bound"],
)
def test_a_pin_within_the_bound_is_clean(caller, released, releases, pinned):
    """PINLAG-1, PINLAG-2."""
    released(*releases)
    assert findings_of(caller(gate_call(pinned))) == []


def test_a_pin_lacking_a_release_older_than_the_bound_is_red_naming_the_pin_the_release_and_its_date(caller, released, capsys):
    """PINLAG-1."""
    committed = released(("v0.9.0", 20 * DAY), ("v0.10.0", BOUND + 2 * DAY))["v0.10.0"]
    code, out, _ = fixed(capsys, caller(gate_call("v0.9.0")), *CHECK_WORKFLOWS)
    ((location, row),) = area_finding_rows(out, Area.WORKFLOWS)
    assert (code, location, row.event) == (1, WORKFLOW_FILE, FindingEvent.BEHIND), out
    assert all(word in row.fact for word in ("v0.9.0", "v0.10.0", f"{committed:%Y-%m-%d}")), row.fact


def test_the_clock_starts_at_the_oldest_release_the_pin_lacks_and_no_later_release_restarts_it(caller, released):
    """PINLAG-2."""
    committed = released(("v0.9.0", 20 * DAY), ("v0.10.0", BOUND + 2 * DAY), ("v0.11.0", HOURS_OF_MARGIN))["v0.10.0"]
    (finding,) = findings_of(caller(gate_call("v0.9.0")))
    assert ("v0.10.0" in finding.fact, "v0.11.0" in finding.fact, f"{committed:%Y-%m-%d}" in finding.fact) == (True, False, True), finding.fact
    assert "v0.11.0" in finding.fix


@pytest.mark.parametrize(
    ("age", "over_the_bound"),
    [(BOUND, False), (BOUND + timedelta(seconds=1), True)],
    ids=["exactly the bound is clean", "one second more is red"],
)
def test_a_day_is_twenty_four_hours_from_the_commits_timestamp(age, over_the_bound):
    """PINLAG-7, PINLAG-1."""
    now = datetime(2026, 12, 5, 12, tzinfo=UTC)
    lag = pin_lag.lag_of("v0.1.0", {"v0.2.0": now - age}, now)
    assert (lag.release, lag.days, lag.over_the_bound) == ("v0.2.0", pin_lag.BOUND_DAYS, over_the_bound)


def test_the_lag_counts_whole_days_of_the_oldest_release_the_pin_lacks():
    """PINLAG-2, FLEET-132."""
    now = datetime(2026, 12, 5, 12, tzinfo=UTC)
    committed = {"v0.2.0": now - 5 * DAY - HOURS_OF_MARGIN, "v0.3.0": now - HOURS_OF_MARGIN}
    assert (pin_lag.lag_of("v0.1.0", committed, now).days, pin_lag.lag_of("v0.3.0", committed, now)) == (5, None)


def test_a_repository_pinning_its_gate_in_two_workflows_at_one_release_is_judged_once(caller, released):
    """PINLAG-5."""
    released(("v0.9.0", 20 * DAY), ("v0.10.0", BOUND + 2 * DAY))
    second = gate_call("v0.9.0")[WORKFLOW_FILE]
    repo = caller({**gate_call("v0.9.0"), ".github/workflows/other.yml": second})
    assert len(findings_of(repo)) == 1


@pytest.mark.parametrize(
    "other", [gate_call("v0.10.0")[WORKFLOW_FILE], install_call("v0.10.0")], ids=["the gate at the other release", "the install action at the other release"]
)
def test_workflows_pinning_two_releases_give_no_lag_finding_and_the_unknown_pin_is_refused(caller, released, capsys, other):
    """PINLAG-5, INSTALL-8."""
    released(("v0.9.0", 20 * DAY), ("v0.10.0", BOUND + 2 * DAY))
    repo = caller({**gate_call("v0.9.0"), ".github/workflows/other.yml": other})
    code, _, err = fixed(capsys, repo, *CHECK_WORKFLOWS, judging=pin.judge_here)
    assert (code, findings_of(repo), "pin one release in every workflow" in err) == (2, [], True), err


def test_quality_s_own_checkout_is_not_judged_and_reads_nothing(caller, monkeypatch, capsys):
    """PINLAG-5: a read of the unserved gate repository would refuse the area."""
    monkeypatch.setattr(pin_lag, "RETRY_DELAYS_SECONDS", (0, 0, 0))
    own = {WORKFLOW_FILE: "on: push\njobs:\n  gate:\n    uses: ./.github/workflows/gate.yml\n"}
    repo = with_github_remote(caller(own), checkout.GATE_REPOSITORY)
    _, out, _ = fixed(capsys, repo, *CHECK_WORKFLOWS)
    assert (refused(out, "workflows"), findings_of(repo)) == (False, [])


def test_a_read_that_fails_once_is_tried_again_and_judged(caller, released, fake_git, tmp_path):
    """PINLAG-4."""
    released(("v0.9.0", 20 * DAY), ("v0.10.0", BOUND + 2 * DAY))
    marker = tmp_path / "failed-once"
    fake_git(f'case " $* " in *" ls-remote "*) if [ ! -e {marker} ]; then touch {marker}; exit 3; fi;; esac')
    sleeps: list[float] = []
    result = pin_lag.check_pin_lag(caller(gate_call("v0.9.0")), RunDeadline.starting(lambda: 0.0), datetime.now(UTC), sleeps.append)
    assert (len(result.findings), sleeps) == (1, [3])


def test_a_read_that_never_answers_is_tried_after_3_9_and_27_seconds_and_then_cannot_judge(caller, public):
    """PINLAG-4."""
    root = caller(gate_call("v0.9.0"))
    sleeps: list[float] = []
    with pytest.raises(CannotJudge):
        pin_lag.check_pin_lag(root, RunDeadline.starting(lambda: 0.0), datetime.now(UTC), sleeps.append)
    assert sleeps == [3, 9, 27]


def test_a_gate_repository_without_a_release_tag_cannot_judge(caller, released):
    """PINLAG-4."""
    released()
    root = caller(gate_call("v0.9.0"))
    with pytest.raises(CannotJudge):
        pin_lag.check_pin_lag(root, RunDeadline.starting(lambda: 0.0), datetime.now(UTC), lambda _: None)


def test_a_remote_that_never_answers_is_exit_two_through_the_door(caller, public, monkeypatch, capsys):
    """PINLAG-4."""
    monkeypatch.setattr(pin_lag, "RETRY_DELAYS_SECONDS", (0, 0, 0))
    code, out, _ = fixed(capsys, caller(gate_call("v0.9.0")), *CHECK_WORKFLOWS)
    assert (code, refused(out, "workflows")) == (2, True), out


@pytest.mark.parametrize("words", [("check", "imports"), STAGED_WORDS], ids=["another area", "the staged secret scan"])
def test_a_run_that_does_not_judge_the_workflows_area_reads_no_remote(caller, public, capsys, words):
    """PINLAG-3."""
    repo = caller(gate_call("v0.9.0"))
    stage(repo, {"note.txt": "x\n"})
    code, out, _ = fixed(capsys, repo, *words)
    assert (code, is_clean(out)) == (0, True), out


def test_a_configuration_key_for_the_bound_moves_nothing(caller, released, capsys):
    """PINLAG-6."""
    released(("v0.9.0", 20 * DAY), ("v0.10.0", BOUND + 2 * DAY))
    config = {"quality/config.toml": '[gate]\nmandatory_jobs = ["checks"]\npin_lag_days = 30\n'}
    code, out, _ = fixed(capsys, caller({**gate_call("v0.9.0"), **config}), *CHECK_WORKFLOWS)
    assert (code, "behind" in out) == (1, True), out
