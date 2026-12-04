"""The build's check: `release.yml`'s build job runs it at the gated commit, tagged in the runner's own checkout, before
the tag job creates the immutable tag. The gate judges the dispatch; this script judges what only the build can.

    <the wheel set's environment>/bin/python scripts/verify_release.py

It runs under the python of the environment `scripts/build_wheel_set.py` installed the wheel set into, so the installed
quality is the built wheel's. The release tag is read from git: the one tag `vX.Y.Z` that points at HEAD. Exit 0 only when
exactly one release tag is at HEAD, the installed version is that tag, the install action names it and every rule's release facts name a release;
one line per check says which, and the tag judged is in the first. It reads no remote.
A rule or switch new since the last release names the tag being cut in `src/quality/rules.py`, set in the release pull
request that moves the install action's release line. Exit 2 for an unexpected command-line argument;
`-h` and `--help` print the usage and exit 0 before any check.
"""

# ruff: noqa: T201 - this script prints its verdict lines as its one output

import argparse
import re
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import yaml

from quality import gate_calls
from quality.rules import Rule, RuleRelease

INSTALL_ACTION = Path(gate_calls.INSTALL_PATH) / "action.yml"
RELEASE_VARIABLE = "QUALITY_RELEASE"
RELEASE_TAG = re.compile(r"v(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)")


@dataclass(frozen=True)
class ReleaseFacts:
    release_tags_at_head: tuple[str, ...]
    installed_version: str
    action_releases: tuple[str, ...]
    rules_without_release: tuple[str, ...]


@dataclass(frozen=True)
class Verdict:
    check: str
    holds: bool

    def line(self) -> str:
        return f"{'ok  ' if self.holds else 'FAIL'} {self.check}"


def install_action_releases(action_text: str) -> list[str]:
    """The release the install action names in each step that sets `QUALITY_RELEASE`, in file order."""
    steps = yaml.safe_load(action_text)["runs"]["steps"]
    return [step["env"][RELEASE_VARIABLE] for step in steps if RELEASE_VARIABLE in step.get("env", {})]


def judge_release(facts: ReleaseFacts) -> list[Verdict]:
    """Without exactly one release tag at HEAD there is no tag to hold the version and the install action to, so those fail too."""
    found = ", ".join(facts.release_tags_at_head) or "none"
    tag = facts.release_tags_at_head[0] if len(facts.release_tags_at_head) == 1 else None
    return [
        Verdict(f"one release tag at HEAD (found: {found})", tag is not None),
        Verdict("installed version", tag is not None and facts.installed_version == tag.removeprefix("v")),
        Verdict("install action release", tag is not None and facts.action_releases == (tag,)),
        Verdict(
            f"rule release facts (missing: {', '.join(facts.rules_without_release) or 'none'})",
            not facts.rules_without_release,
        ),
    ]


def _git(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *arguments], capture_output=True, text=True, check=False)  # noqa: S603, S607 - argv is fixed words and never a shell


def release_tags_at_head() -> tuple[str, ...]:
    """Annotated and lightweight tags both point at HEAD; only the form vX.Y.Z is a release."""
    tags = _git("tag", "--points-at", "HEAD").stdout.split()
    return tuple(tag for tag in tags if RELEASE_TAG.fullmatch(tag))


def rules_without_release(releases: Iterable[RuleRelease]) -> tuple[str, ...]:
    """The rules, or later switches, that only main has."""
    return tuple(
        release.rule
        for release in releases
        if release.first_release is None or any(change.release is None for change in release.switched)
    )


def read_facts() -> ReleaseFacts:
    return ReleaseFacts(
        release_tags_at_head=release_tags_at_head(),
        installed_version=version("overnightworks-quality"),
        action_releases=tuple(install_action_releases(INSTALL_ACTION.read_text(encoding="utf-8"))),
        rules_without_release=rules_without_release(rule.release for rule in Rule),
    )


def main(arguments: list[str]) -> int:
    argparse.ArgumentParser(description="Check the tagged commit at HEAD before its tag is pushed.").parse_args(
        arguments
    )
    verdicts = judge_release(read_facts())
    print("\n".join(verdict.line() for verdict in verdicts))
    return 0 if all(verdict.holds for verdict in verdicts) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
