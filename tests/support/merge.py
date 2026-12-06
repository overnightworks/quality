import json
import signal
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import unquote

from quality import checkout, cli, pin
from quality.baseline_file import BASELINE_PATH
from quality.config import Declaration
from quality.config_entries import CONFIG_PATH
from quality.gh import GhFailed
from quality.installation import VcsOrigin
from quality.pin import RunningQuality
from quality.report import CannotJudge
from tests.support.door import RELEASE_ROW
from tests.support.sonar import GATE_OK

REPO = "acme/widgets"


SHA = "a" * 40


ABSENT = object()


BASE_SHA = "b" * 40


MERGE_SHA = "d" * 40


PINNED_COMMIT = "5e" * 20


LOGIN = "felix"


NEVER_ASKED = ("reviews", "membership")


def gate_workflow(release="v0.10.0", commit=PINNED_COMMIT, uses=None):
    """A workflow whose one job calls quality's gate at `commit`, its line naming `release`, or calls `uses` as written."""
    line = uses or f"{checkout.GATE_REPOSITORY}/.github/workflows/gate.yml@{commit} # {release}"
    return f"on: pull_request\njobs:\n  quality:\n    uses: {line}\n"


def running_at(version="0.10.0", commit=PINNED_COMMIT):
    """The running installation, built from `commit` as `version`."""
    return RunningQuality(version, Path(pin.__file__).parent, VcsOrigin(commit))


class Reexecuted(Exception):
    """The re-execution port was asked: the door would now become another quality."""


class ReexecutionPort:
    """Holds what the door would re-execute into and with which command and words."""

    def __init__(self):
        self.asked = []

    def __call__(self, reexecution, command, words, environment, live, monotonic):
        self.asked.append((reexecution, command, list(words)))
        raise Reexecuted


def never_reexecuted(reexecution, command, words, environment, live, monotonic):
    raise AssertionError(f"the door re-executed into {reexecution}")


def door_ports(running=None, reexecute=never_reexecuted):
    return cli.DoorPorts(running=lambda: running or running_at(), reexecute=reexecute)


GATE_CONFIG = '[gate]\nmandatory_jobs = ["checks"]\nlegacy = "fail"\n'


LEGACY_RED = {"quality / sonar": "failure", "quality / verdict": "failure"}


ALL_METHODS_ALLOWED = {"allow_merge_commit": True, "allow_squash_merge": True, "allow_rebase_merge": True}


ONE_JOB = '[gate]\nmandatory_jobs = ["checks"]\n'


SONAR_GREEN = {"quality / sonar": "success", "quality / verdict": "failure"}


TWO_JOBS = '[gate]\nmandatory_jobs = ["checks", "B"]\n'
B_REMOVED = 'mandatory job "B" removed'


def declaring(what, reason="ruled"):
    """A [[gate.loosened]] entry; JSON's string escapes are TOML's."""
    return (
        f'[[gate.loosened]]\nwhat = {json.dumps(what)}\nitem = "overnightworks/songmaker#1345"\ndate = 2026-10-20\n'
        f"reason = {json.dumps(reason)}\n"
    )


def loosened(what, reason="ruled", item="overnightworks/songmaker#1345", day=date(2026, 10, 20)):
    """The declaration a `[[gate.loosened]]` entry of `declaring` writes."""
    return Declaration(what, item, day, reason)


def declared_loosening(reason="ruled"):
    """The `FakeGh` arguments of a pull request that removes a mandatory job with one declaration, Sonar green."""
    return {"checks": SONAR_GREEN, "base_config": TWO_JOBS, "head_config": ONE_JOB + declaring(B_REMOVED, reason)}


class FakeGh:
    """Answers the gh calls the command makes and records every one; `fail_on` names a call to break. `base_sha` is the
    live tip of the base branch, `pull_base_sha` the base sha the pull request still names (the tip when None), and
    `later_compare` the (tip, behind_by) the comparison answers from its second read on. `signal_on` maps a moment to
    the signal the call raises on the process, in that call, before it answers. It answers no review and no
    membership request: a run that asks fails."""

    def __init__(
        self, admin=True, checks=None, statuses=None, state="open", fail_on=(), interrupt_on=(), merge_lands=False,
        head_config=GATE_CONFIG, base_config=GATE_CONFIG, merge_config=None, merge_sha=MERGE_SHA,
        base_baseline=None, merge_baseline=None, base_sha=BASE_SHA, remote=None, extra_runs=(), settings=None, rules=((),), base_ref="main", rules_error=None, rules_raw=None,
        signal_on=None,
        body="Work-Item: #3\n\nCloses #3", later_body=None, draft=False, raw_answers=None, workflows=None, listing=None,
        behind_by=0, pull_base_sha=None, later_compare=None,
    ):
        self.admin, self.state, self.fail_on, self.merge_lands = admin, state, set(fail_on), merge_lands
        self.interrupt_on, self.signal_on = list(interrupt_on), signal_on or {}
        self.settings = ALL_METHODS_ALLOWED if settings is None else settings
        self.rules, self.base_ref, self.rules_error, self.rules_raw = rules, base_ref, rules_error, rules_raw
        self.merge_sha, self.base_sha, self.remote = merge_sha, base_sha, remote
        self.behind_by, self.pull_base_sha, self.later_compare, self.compares_read = behind_by, pull_base_sha or base_sha, later_compare, 0
        self.files = {
            (CONFIG_PATH, SHA): head_config,
            (CONFIG_PATH, base_sha): base_config,
            (CONFIG_PATH, merge_sha): head_config if merge_config is None else merge_config,
            (BASELINE_PATH, base_sha): base_baseline,
            (BASELINE_PATH, merge_sha): merge_baseline,
        }
        self.checks = {"checks": "success", **(LEGACY_RED if checks is None else checks)}
        self.extra_runs = list(extra_runs)
        self.statuses = statuses or {}
        self.body, self.later_body, self.draft, self.pulls_read = body, later_body, draft, 0
        self.merged = False
        self.raw_answers = raw_answers or {}
        # the workflow files by commit and name; `listing` stands for the merge commit's listing as GitHub answers it
        self.workflows = {merge_sha: {"ci.yml": gate_workflow()}} if workflows is None else workflows
        self.listing = listing
        self.requests: list[tuple[tuple[str, ...], str | None]] = []
        self.sequence: list[str] = []
        self.gate_values: list[str] = []
        self.comments: list[str] = []
        self.merge_messages: list[str | None] = []

    def __call__(self, arguments, stdin=None):
        self.requests.append((tuple(arguments), stdin))
        step = self.step_of(arguments)
        moment = self.moment_of(arguments, stdin)
        if step == "merge" and self.merge_lands:
            self.merged = True
        if moment in self.interrupt_on:
            raise KeyboardInterrupt
        if moment in self.signal_on:
            signal.raise_signal(self.signal_on[moment])
        if moment in self.fail_on:
            raise GhFailed(f"{moment} broke")
        return self.answer(step, arguments, stdin, moment)

    def moment_of(self, arguments, stdin):
        """The step a call belongs to, a gate request switching it on `restore`, a pull read after a merge `read back` and a
        comparison after the first `recheck`."""
        step = self.step_of(arguments)
        if step == "compare" and self.compares_read:
            return "recheck"
        if step == "gate" and json.loads(stdin)["properties"][0]["value"] == "true":
            return "restore"
        if step == "pull" and self.merge_calls:
            return "read back"
        return step

    @staticmethod
    def step_of(arguments):
        text = " ".join(arguments)
        if "/contents/.github/workflows" in text:
            return "listing" if "/contents/.github/workflows?" in text else "workflow"
        for marker, step in (
            ("/compare/", "compare"), ("-X PUT", "merge"), ("/reviews", "reviews"), ("/memberships/", "membership"), ("check-runs", "checks"), ("/status", "statuses"), ("contents/", "config"), ("/pulls/", "pull"),
            ("/rules/branches/", "rules"), ("properties/values", "gate"), ("/comments", "comment"),
        ):
            if marker in text:
                return step
        return "login" if list(arguments) == ["api", "user", "--jq", ".login"] else "repository"

    @staticmethod
    def file_of(arguments):
        """The (path, sha) a contents call asks for; a file the fake does not hold answers 404."""
        path, _, sha = arguments[-1].partition("/contents/")[2].partition("?ref=")
        return path, sha

    def answer(self, step, arguments, stdin, moment):
        fixed = self.fixed_answer(step, moment, arguments)
        if fixed is not None:
            return fixed
        if step == "pull":
            return self.pull_answer()
        if step == "checks":
            return "\n".join(
                json.dumps({"name": name, "status": "in_progress" if result is None else "completed", "conclusion": result})
                for name, result in [*self.checks.items(), *self.extra_runs]
            )
        if step == "statuses":
            return "\n".join(json.dumps({"context": context, "state": state}) for context, state in self.statuses.items())
        if step in ("listing", "workflow", "config"):
            return self.contents_answer(step, *self.file_of(arguments))
        if step == "repository":
            return json.dumps({"default_branch": "main", "permissions": {"admin": self.admin}, **self.settings})
        if step == "rules":
            return self.rules_answer()
        if step == "compare":
            return self.compare_answer()
        if step == "merge":
            self.record(step, arguments, stdin)
            return json.dumps({"merged": True, "sha": self.merge_sha, "message": "Pull Request successfully merged"})
        if step == "login":
            return f"{LOGIN}\n"
        if step in NEVER_ASKED:
            raise AssertionError(f"the door asked for the {step} of the pull request: {' '.join(arguments)}")
        self.record(step, arguments, stdin)
        return ""

    def fixed_answer(self, step, moment, arguments):
        """A raw answer the test planted, or nothing for a check or status read of any commit but the head's own."""
        if moment in self.raw_answers:
            return self.raw_answers[moment]
        if step in ("checks", "statuses") and f"/commits/{SHA}/" not in " ".join(arguments):
            return ""
        return None

    def contents_answer(self, step, path, sha):
        """A file at a commit, or the merge commit's workflow listing; what the fake does not hold answers 404."""
        if step == "listing":
            return self.listing_answer(sha)
        if step == "workflow":
            content = self.workflows.get(sha, {}).get(unquote(path).removeprefix(".github/workflows/"))
        else:
            content = self.files.get((path, sha))
        if isinstance(content, GhFailed):
            raise content
        if content is None:
            raise GhFailed("gh api failed: HTTP 404", not_found=True)
        return content

    def listing_answer(self, sha):
        if self.listing is not None:
            return json.dumps(self.listing)
        if sha not in self.workflows:
            raise GhFailed("gh api failed: HTTP 404", not_found=True)
        return json.dumps([{"name": name, "type": "file"} for name in self.workflows[sha]])

    def pull_answer(self):
        body = self.later_body if self.pulls_read and self.later_body is not None else self.body
        self.pulls_read += 1
        pull = {"state": self.state, "merged": self.merged, "head": {"sha": SHA}, "base": {"sha": self.pull_base_sha, "ref": self.base_ref}, "merge_commit_sha": self.merge_sha}
        for name, value in (("body", body), ("draft", self.draft)):
            if value is not ABSENT:
                pull[name] = value
        return json.dumps(pull)

    def compare_answer(self):
        tip, behind_by = self.later_compare if self.compares_read and self.later_compare else (self.base_sha, self.behind_by)
        self.compares_read += 1
        return json.dumps({"status": "behind" if behind_by else "ahead", "behind_by": behind_by, "base_commit": {"sha": tip}})

    def rules_answer(self):
        if self.rules_error:
            raise GhFailed(self.rules_error)
        if self.rules_raw is not None:
            return self.rules_raw
        return json.dumps(self.rules)

    def record(self, step, arguments, stdin):
        if step == "merge":
            self.merged = True
            self.merge_messages.append(json.loads(stdin)["commit_message"])
            self.sequence.append("merge")
        if step == "gate":
            self.gate_values.append(json.loads(stdin)["properties"][0]["value"])
            self.sequence.append(f"gate {self.gate_values[-1]}")
        if step == "comment":
            self.comments.append(next(a for a in arguments if a.startswith("body=")))
            self.sequence.append("comment")

    @property
    def calls(self):
        return [argv for argv, _ in self.requests]

    @property
    def merge_calls(self):
        return [call for call in self.calls if call[:3] == ("api", "-X", "PUT")]

    @property
    def merge_bodies(self):
        """The JSON each merge request sent on its stdin."""
        return [json.loads(stdin) for argv, stdin in self.requests if argv[:3] == ("api", "-X", "PUT")]


class SignalNotHeld(Exception):
    """The guard handler ran: the code under test left a signal to the process's own handler."""


@contextmanager
def guarded(*signals, instead=None):
    """Each of `signals` has a handler that raises `SignalNotHeld` (or `instead`, such as `signal.SIG_IGN`) for the run
    inside, so a code path that leaves a signal unheld fails the test and never ends the worker. The worker's own
    handlers are back on every exit, and a clean exit asserts the guard is back too."""
    guard = instead if instead is not None else _raise_not_held
    own = {caught: signal.signal(caught, guard) for caught in signals}
    try:
        yield
        assert [signal.getsignal(caught) for caught in signals] == [guard] * len(signals)
    finally:
        for caught, handler in own.items():
            signal.signal(caught, handler)


def _raise_not_held(signal_number, _frame):
    raise SignalNotHeld(signal.Signals(signal_number).name)


def no_network(repository):
    raise AssertionError(f"the door reached for {repository}'s remote")


def sonar(new=0, legacy=4, main_analysed=True, analysed=SHA, unreachable=False, added=None, pull_requests=None, gate=GATE_OK):
    """`added` lists the pull request's open issues (`new` makes that many alike); `pull_requests` replaces the analyses
    SonarCloud lists for the project; `gate` is the pull request's quality gate answer, or the error its read raises."""
    def transport(url, authorization):
        if unreachable:
            raise CannotJudge("SonarCloud is down")
        if "qualitygates/project_status" in url:
            if isinstance(gate, Exception):
                raise gate
            return gate
        if "project_branches" in url:
            return {"branches": [{"name": "main", "isMain": True, **({"analysisDate": "x"} if main_analysed else {})}]}
        if "project_pull_requests" in url:
            return {"pullRequests": pull_requests if pull_requests is not None else [
                {"key": "6", "commit": {"sha": "0" * 40}}, {"key": "7", "commit": {"sha": analysed}}]}
        if "measures" in url:
            return {}
        if "pullRequest=" in url:
            issues = added if added is not None else [{"component": "k:a.py", "line": 3, "rule": "s1", "message": "bad"}][:new]
            return {"total": len(issues), "issues": issues}
        return {"total": legacy, "issues": []}

    return transport


def gate_body(value):
    return f'{{"properties":[{{"property_name":"quality_gate","value":"{value}"}}]}}'


def gate_request(repository, value):
    return (("api", "-X", "PATCH", f"repos/{repository}/properties/values", "--input", "-"), gate_body(value))


def merge_request(pull_request=7, repository=REPO, method="merge", message="Closes #3\n\nWork-Item: #3"):
    """The merge request the door sends: gh's arguments and the JSON on its stdin."""
    argv = ("api", "-X", "PUT", f"repos/{repository}/pulls/{pull_request}/merge", "--input", "-")
    return argv, json.dumps({"sha": SHA, "merge_method": method, "commit_message": message}, separators=(",", ":"))


def pull_row():
    return "  · #7            open           head aaaaaaa · into main\n"


def base_row(tip=BASE_SHA, base="main"):
    return f"  ✓ base          up to date     {base} at {tip[:7]}\n"


def landing_row(item="#3"):
    return f"  · landing       work item      {item}\n"


def head_row(head=SHA):
    return f"  ✓ head          as named       {head[:7]}\n"


def rows_before_the_attempt():
    """What the default `FakeGh` shows before the gate is touched, the landing row last."""
    return (
        RELEASE_ROW
        + pull_row()
        + head_row()
        + base_row()
        + "  ✓ checks        ok             only quality / sonar and quality / verdict are red\n"
        + "  ✓ loosenings    none\n"
        + "  ! sonar         4 legacy findings on main\n"
        + "  · merge         merge commit   allowed on main\n"
        + landing_row()
    )


def landing_pair(pull_request=7, repository=REPO):
    return (
        "error: not merged · the door ends the merge commit with the pull request body's one Work-Item: or No-Item: line · nothing changed\n"
        f"next: give the pull request body exactly one Work-Item: or No-Item: line outside code blocks, then run quality merge {repository}#{pull_request} again\n"
    )


def not_judged_pair():
    return (
        "error: could not judge · nothing changed\n"
        "next: fix what the ✗ row names, then run quality merge acme/widgets#7 again\n"
    )


def frozen_now():
    return datetime(2026, 11, 6, 12, 0, tzinfo=UTC)


def attempt_rows(method="merge commit"):
    """The four step rows of a merge that goes through, on `acme/widgets#7`."""
    return (
        "  ✓ quality_gate  off            acme/widgets\n"
        f"  ✓ #7            merged         {method}\n"
        "  ✓ quality_gate  on\n"
        "  ✓ log comment   posted         on #7\n"
    )


def closing_line():
    return "✓ merged #7 · quality_gate on again · <1s\n"


def restore_line():
    return "    quality restore-gate acme/widgets\n"


def log_body(
    switched="off", outcome="merge", restored="on", method="merge commit", findings="4 legacy finding(s); ", rulings="", head=SHA
):
    return (
        f"body=quality merge run by @{LOGIN} at 2026-11-06T12:00:00+00:00: head {head}; {findings}{rulings}merges with a {method}; "
        f"quality_gate {switched} → {outcome} → {restored}."
    )


def comment_line(**arguments):
    return f"    gh api -X POST repos/acme/widgets/issues/7/comments -f '{log_body(**arguments)}'\n"


def drive(gh, transport=None, repo=REPO, pull_request="7", clock=lambda: 0.0, words=(), ports=None, environment=None, head=SHA):
    """The door's exit on `repo#pull_request` through `cli.main`, naming `head` unless it is None; an exception is raised."""
    remote = getattr(gh, "remote", None)
    return cli.main(
        ["merge", f"{repo}#{pull_request}", *(() if head is None else ("--head", head)), *words], gh=gh, transport=transport or sonar(), remote_for=no_network if remote is None else lambda repository: remote,
        clock=clock, now=frozen_now, ports=ports or door_ports(), **({} if environment is None else {"environment": environment}),
    )


def run(gh, capsys, **arguments):
    """The door's exit, stdout and stderr on a run through `drive`."""
    code = drive(gh, **arguments)
    streams = capsys.readouterr()
    return code, streams.out, streams.err


def changed_nothing(gh):
    assert gh.gate_values == []
    assert gh.merge_calls == []
