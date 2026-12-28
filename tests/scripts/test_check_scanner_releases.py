import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest
from check_scanner_releases import main

from quality import scanners
from quality.repository import parse_toml
from tests.support.workflow_steps import Answer, FakeGh

pytestmark = pytest.mark.integration

SCRIPT = Path(__file__).parents[2] / "scripts" / "check_scanner_releases.py"
REPOSITORY = "owner/name"
BOT = "github-actions[bot]"
ISSUES = f"repos/{REPOSITORY}/issues"
LISTING = ("api", "--paginate", "--slurp", f"{ISSUES}?state=all&per_page=100")
BOT_LISTING = ("api", "--paginate", "--slurp", f"{ISSUES}?state=all&creator=github-actions%5Bbot%5D&per_page=100")
CREATION = ("api", "-X", "POST", ISSUES, "--input", "-")
PINS = {"aqua:gitleaks/gitleaks": "8.30.1", "aqua:google/osv-scanner": "2.7.0"}
NOTICE_280 = "osv-scanner 2.8.0 is out; quality pins 2.7.0"
NOTICE_281 = "osv-scanner 2.8.1 is out; quality pins 2.7.0"


@dataclass(frozen=True)
class Issue:
    title: str
    state: str = "open"
    author: str = BOT


@dataclass(frozen=True)
class Watch:
    code: int
    output: str
    opened: list[dict[str, str]]

    def titles(self) -> list[str]:
        return [issue["title"] for issue in self.opened]


@pytest.fixture
def watch(tmp_path, monkeypatch, use_mise, capsys):
    """`watch(answers, issues)` runs the script's `main` over the pins of `PINS`, with a `mise` that answers each
    tool's `latest` as `answers` says (shell, by tool name; the pin where unnamed) and only when asked with the
    seven-day age, and a `gh` over `issues` that filters by creator as GitHub's list endpoint does."""
    manifest = "".join(f'"{key}" = "{pin}"\n' for key, pin in PINS.items())
    (tmp_path / scanners.MANIFEST_FILE).write_text(f"[tools]\n{manifest}")
    monkeypatch.setattr(scanners, "MANIFEST_DIRECTORY", tmp_path)
    monkeypatch.setenv("GITHUB_REPOSITORY", REPOSITORY)

    def run(answers: dict[str, str], issues: tuple[Issue, ...] = ()) -> Watch:
        cases = "".join(
            f"'latest {key}') {answers.get(key.rsplit('/', 1)[-1], f'echo {pin}')};;\n" for key, pin in PINS.items()
        )
        use_mise(f'[ "$MISE_MINIMUM_RELEASE_AGE" = 7d ] || exit 3\ncase "$*" in\n{cases}*) exit 4;;\nesac')
        listed = [{"title": issue.title, "state": issue.state, "user": {"login": issue.author}} for issue in issues]
        gh = FakeGh(
            tmp_path / "gh",
            {
                LISTING: Answer([listed]),
                BOT_LISTING: Answer([[issue for issue in listed if issue["user"]["login"] == BOT]]),
                CREATION: Answer({}),
            },
        )
        monkeypatch.setenv("PATH", f"{gh.directory}:{os.environ['PATH']}")
        code = main([])
        return Watch(code, capsys.readouterr().out, [json.loads(body) for body in gh.inputs()])

    return run


def test_a_newer_release_opens_one_issue_naming_tool_pin_and_release(watch):
    result = watch({"osv-scanner": "echo 2.8.1"})
    assert (result.code, result.titles()) == (0, [NOTICE_281])


def test_the_opened_issue_is_a_work_item_that_scopes_the_manifest_and_its_lock(watch):
    (opened,) = watch({"osv-scanner": "echo 2.8.1"}).opened
    (block,) = re.findall(r"^```aco\n(.*?)^```$", opened["body"], re.MULTILINE | re.DOTALL)
    item = parse_toml(block)
    assert item["version"] == 1
    assert item["size"] == "S"
    assert item["caller"] == {"kind": "ruling"}
    assert item["scope"] == ["src/quality/mise/mise.toml", "src/quality/mise/mise.lock"]
    assert item["now"]
    assert item["next"]
    assert item["done_when"]


def test_the_opened_issue_breaks_no_sentence_with_a_backslash(watch):
    (opened,) = watch({"osv-scanner": "echo 2.8.1"}).opened
    assert not [line for line in opened["body"].splitlines() if line.endswith("\\")]


@pytest.mark.parametrize(
    "answers",
    [{}, {"osv-scanner": "echo 2.6.9", "gitleaks": "echo 8.9.0"}],
    ids=["every tool at its newest", "a pin newer than the answer"],
)
def test_nothing_is_opened_without_a_higher_release(watch, answers):
    result = watch(answers)
    assert (result.code, result.titles()) == (0, [])


@pytest.mark.parametrize(
    ("answer", "failure"),
    [
        ("true", "not a release"),
        ("echo latest", "not a release"),
        ("echo 2.8", "not a release"),
        ("echo 2.9.0; exit 1", "exited 1"),
        ("echo Connection refused >&2", "Connection refused"),
    ],
    ids=["an empty answer", "no version", "two numbers", "mise fails", "mise names the cause"],
)
def test_a_tool_mise_cannot_answer_for_fails_by_name_and_opens_nothing_for_it(watch, answer, failure):
    result = watch({"gitleaks": answer, "osv-scanner": "echo 2.8.1"})
    assert (result.code, result.titles()) == (1, [NOTICE_281])
    assert re.search(f"gitleaks.*{failure}", result.output)


@pytest.mark.parametrize(
    "issue",
    [Issue(NOTICE_280), Issue(NOTICE_281, state="closed")],
    ids=["the bot's open issue for the tool", "the bot's closed issue for this release"],
)
def test_a_notice_the_bot_already_holds_opens_nothing(watch, issue):
    result = watch({"osv-scanner": "echo 2.8.1"}, (issue,))
    assert (result.code, result.titles()) == (0, [])


@pytest.mark.parametrize(
    "issue",
    [
        Issue(NOTICE_281, author="someone"),
        Issue(NOTICE_280, state="closed"),
        Issue("gitleaks 2.8.1 is out; quality pins 2.7.0"),
    ],
    ids=["another person's issue with the same title", "a closed notice of an older release", "another tool's notice"],
)
def test_an_issue_that_is_no_notice_of_this_release_leaves_it_to_be_opened(watch, issue):
    result = watch({"osv-scanner": "echo 2.8.1"}, (issue,))
    assert (result.code, result.titles()) == (0, [NOTICE_281])


def test_the_script_exits_2_for_an_unexpected_command_line_argument():
    done = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "osv-scanner"], capture_output=True, text=True, check=False
    )
    assert (done.returncode, done.stdout) == (2, "")


def test_the_script_exits_1_when_mise_answers_no_release(tmp_path, monkeypatch, use_mise):
    use_mise("true")
    gh = FakeGh(tmp_path / "gh", {BOT_LISTING: Answer([[]])})
    monkeypatch.setenv("PATH", f"{gh.directory}:{os.environ['PATH']}")
    monkeypatch.setenv("GITHUB_REPOSITORY", REPOSITORY)
    done = subprocess.run([sys.executable, "-I", str(SCRIPT)], capture_output=True, text=True, check=False)
    assert (done.returncode, gh.inputs()) == (1, [])
    assert done.stdout.startswith("FAIL ")
