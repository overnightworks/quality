import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from verify_release import (
    INSTALL_ACTION,
    RELEASE_VARIABLE,
    ReleaseFacts,
    install_action_releases,
    judge_release,
    rules_without_release,
)

from quality.rules import RuleRelease, Switch, SwitchChange
from tests.support.git_repositories import git, make_repo

SCRIPT = Path(__file__).parents[2] / "scripts" / "verify_release.py"
RELEASE = ReleaseFacts(
    release_tags_at_head=("v1.2.3",),
    installed_version="1.2.3",
    action_releases=("v1.2.3",),
    rules_without_release=(),
)


def test_a_clean_checkout_at_the_tag_with_its_version_and_refs_is_a_release():
    """RELEASE-13, RELEASE-14, RELEASE-15, RELEASE-16: the install action names the tag in one line."""
    verdicts = judge_release(RELEASE)
    assert all(verdict.holds for verdict in verdicts)
    assert len(verdicts) == 4


@pytest.mark.parametrize(
    ("facts", "check"),
    [
        (replace(RELEASE, installed_version="1.2.4.dev1+gabc"), "installed version"),
        (replace(RELEASE, action_releases=("v1.2.2",)), "install action release"),
        (replace(RELEASE, action_releases=()), "install action release"),
        (replace(RELEASE, action_releases=("v1.2.3", "v1.2.3")), "install action release"),
        (replace(RELEASE, rules_without_release=("python-print",)), "rule release facts (missing: python-print)"),
    ],
    ids=["other metadata", "another release", "no release line", "two release lines", "a rule without a release"],
)
def test_a_release_is_refused_naming_the_check_that_fails(facts, check):
    """RELEASE-14, RELEASE-15, RELEASE-16: exactly one check fails, and it is named."""
    failed = [verdict.check for verdict in judge_release(facts) if not verdict.holds]
    assert failed == [check]


@pytest.mark.parametrize(
    ("release", "missing"),
    [
        (RuleRelease("alpha", None, Switch.ALWAYS), ("alpha",)),
        (RuleRelease("alpha", "v1.0.0", Switch.ALWAYS, (SwitchChange(None, Switch.REPORT_ONLY),)), ("alpha",)),
        (RuleRelease("alpha", "v1.0.0", Switch.ALWAYS, (SwitchChange("v1.1.0", Switch.REPORT_ONLY),)), ()),
        (RuleRelease("alpha", "v1.0.0", Switch.ALWAYS), ()),
    ],
    ids=["first release missing", "switch release missing", "switch released", "no switch"],
)
def test_the_rules_without_a_released_first_release_or_switch_are_named(release, missing):
    """RELEASE-16."""
    assert rules_without_release([release]) == missing


@pytest.mark.parametrize("tags", [(), ("v1.2.3", "v1.2.4")], ids=["none", "two"])
def test_a_release_without_exactly_one_tag_at_head_fails_every_check_that_needs_the_tag(tags):
    """RELEASE-13, RELEASE-14, RELEASE-15."""
    failed = [
        verdict.check for verdict in judge_release(replace(RELEASE, release_tags_at_head=tags)) if not verdict.holds
    ]
    assert failed[0].startswith("one release tag at HEAD (found: ")
    assert failed[1:] == ["installed version", "install action release"]


def test_the_release_of_the_install_action_is_read_from_the_steps_that_set_it():
    """INSTALL-7: a step that sets the release variable names it; the other steps name none."""
    action = (
        "runs:\n  steps:\n"
        "    - run: true\n"
        f"    - env:\n        OTHER: v1.0.0\n        {RELEASE_VARIABLE}: v9.9.9\n"
        "    - env:\n        OTHER: v1.0.0\n"
    )
    assert install_action_releases(action) == ["v9.9.9"]


def run_script(repo: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), *arguments], cwd=repo, capture_output=True, text=True, check=False
    )


@pytest.fixture
def release_checkout(tmp_path):
    """A repository with no remote whose one commit holds an install action."""
    return make_repo(tmp_path, {INSTALL_ACTION.as_posix(): f"runs:\n  steps:\n    - env:\n        {RELEASE_VARIABLE}: v0.0.1\n"})


def tag_head(repo: Path, *tags: str) -> None:
    for tag in tags:
        git(repo, "tag", tag)


@pytest.mark.integration
def test_the_script_names_the_release_tag_it_judges(release_checkout):
    """RELEASE-13."""
    tag_head(release_checkout, "v0.0.1")
    done = run_script(release_checkout)
    assert done.stdout.count("\n") == 4
    assert "rule release facts (missing: " in done.stdout
    assert "ok   one release tag at HEAD (found: v0.0.1)" in done.stdout


@pytest.mark.integration
@pytest.mark.parametrize(("tag", "verdict"), [("v0.0.1", "ok  "), ("v0.0.2", "FAIL")], ids=["the line is the tag", "the line is another release"])
def test_the_script_holds_the_install_actions_release_line_to_the_tag(release_checkout, tag, verdict):
    """RELEASE-15, INSTALL-7."""
    tag_head(release_checkout, tag)
    done = run_script(release_checkout)
    assert f"{verdict} install action release" in done.stdout


@pytest.mark.integration
def test_the_script_ignores_a_tag_that_is_not_of_the_release_form(release_checkout):
    """RELEASE-13."""
    tag_head(release_checkout, "v0.0.1", "v0.0.2-rc1", "latest")
    done = run_script(release_checkout)
    assert "ok   one release tag at HEAD (found: v0.0.1)" in done.stdout


@pytest.mark.integration
@pytest.mark.parametrize(
    ("tags", "found"),
    [(("latest",), "none"), (("v0.0.1", "v0.0.2"), "v0.0.1, v0.0.2")],
    ids=["none", "two"],
)
def test_the_script_refuses_a_head_without_exactly_one_release_tag(release_checkout, tags, found):
    """RELEASE-13."""
    tag_head(release_checkout, *tags)
    done = run_script(release_checkout)
    assert done.returncode == 1
    assert f"FAIL one release tag at HEAD (found: {found})" in done.stdout


@pytest.mark.integration
def test_the_script_exits_2_for_an_unexpected_command_line_argument(release_checkout):
    done = run_script(release_checkout, "v0.0.1")
    assert done.returncode == 2
    assert done.stdout == ""


@pytest.mark.integration
def test_the_script_fails_loudly_where_the_path_holds_no_git(release_checkout, tmp_path):
    """RELEASE-13: git is the executable `shutil.which` finds, so a PATH without it stops the build with its own words."""
    done = subprocess.run(
        [sys.executable, "-I", str(SCRIPT)], cwd=release_checkout, env={"PATH": str(tmp_path)}, capture_output=True, text=True, check=False
    )
    assert (done.returncode, "FileNotFoundError: git is not on PATH" in done.stderr) == (1, True)
