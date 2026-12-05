from pathlib import Path

import pytest

from quality import checkout, gate_calls
from quality.report import Instruction, Reason
from tests.support.git_repositories import git
from tests.support.workflow_calls import calling


@pytest.mark.parametrize("target", [gate_calls.GATE_PATH, gate_calls.CODEQL_PATH, gate_calls.INSTALL_PATH])
@pytest.mark.parametrize("prefix", ["./", "$/"])
def test_a_local_reference_to_the_gates_own_file_is_a_call_without_a_ref(prefix, target):
    """HELP-7, FLEET-8, INSTALL-9: `./` and `$/` both name the repository's own copy of a workflow or of the install action."""
    assert gate_calls.calls_of(f"{prefix}{target}", target, ".github/workflows/ci.yml", None) == [gate_calls.Call(None, ".github/workflows/ci.yml", None)]


def test_the_gates_owner_and_repository_names_are_read_whatever_their_case():
    """FLEET-11: GitHub reads `uses:` owner and repository case-insensitively."""
    uses = "OvernightWorks/Quality/.github/workflows/gate.yml@v1"
    assert gate_calls.calls_of(uses, gate_calls.GATE_PATH, ".github/workflows/ci.yml", "v1.0.0") == [gate_calls.Call("v1", ".github/workflows/ci.yml", "v1.0.0")]


@pytest.mark.parametrize("slash", ["", "/"])
def test_a_slash_after_the_action_path_is_still_the_action(slash):
    """INSTALL-8: a `uses:` path with a trailing slash is read as the action, so a release disagreement through it is named."""
    uses = f"{checkout.GATE_REPOSITORY}/{gate_calls.INSTALL_PATH}{slash}@{'5e' * 20}"
    assert gate_calls.calls_of(uses, gate_calls.INSTALL_PATH, ".github/workflows/ci.yml", "v0.10.0") == [
        gate_calls.Call("5e" * 20, ".github/workflows/ci.yml", "v0.10.0")
    ]


def gate_uses(ref: str) -> str:
    return f"{checkout.GATE_REPOSITORY}/.github/workflows/gate.yml@{ref}"


def install_uses(ref: str) -> str:
    return f"{checkout.GATE_REPOSITORY}/{gate_calls.INSTALL_PATH}@{ref}"


def jobs(*uses_lines: str) -> str:
    return calling(*uses_lines, on="on: push\n")


def jobs_and_install_step(install_line: str, *gate_lines: str) -> str:
    """Workflow text with a gate call per line of `gate_lines` and a job whose one step uses the install action."""
    return jobs(*gate_lines) + f"  build:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: {install_line}\n"


def gate_calls_of(repo: Path, name: str) -> tuple[gate_calls.Call, ...]:
    return gate_calls.read_workflows(repo, [name]).gate


@pytest.mark.integration
@pytest.mark.parametrize(
    ("line", "ref", "release"),
    [
        pytest.param("{uses} # v0.10.0", "{commit}", "v0.10.0", id="one space before the comment"),
        pytest.param("{uses}  # v0.10.0", "{commit}", "v0.10.0", id="two spaces before the comment"),
        pytest.param("{uses} #v0.10.0", "{commit}", "v0.10.0", id="no space after the hash"),
        pytest.param("{uses} # v0.10.0   ", "{commit}", "v0.10.0", id="trailing spaces"),
        pytest.param('"{uses}" # v0.10.0', "{commit}", "v0.10.0", id="a quoted scalar"),
        pytest.param("{upper} # v0.10.0", "{upper_commit}", "v0.10.0", id="upper-case hex"),
        pytest.param("{uses}\n      continued # v0.10.0", "{commit} continued", "v0.10.0", id="the last line of a scalar that goes on"),
    ],
)
def test_a_gate_call_is_its_ref_its_file_and_the_release_its_line_names(build_repo, line, ref, release):
    """HELP-5: the release of a gate call is the tag the comment after its `uses:` value names, in each form written."""
    commit = "5e" * 20
    words = {"uses": gate_uses(commit), "upper": gate_uses(commit.upper()), "commit": commit, "upper_commit": commit.upper()}
    repo = build_repo({".github/workflows/ci.yml": jobs(line.format(**words))})
    assert gate_calls_of(repo, ".github/workflows/ci.yml") == (gate_calls.Call(ref.format(**words), ".github/workflows/ci.yml", release),)


@pytest.mark.integration
@pytest.mark.parametrize(
    "text",
    [
        pytest.param("on: push\njobs:\n  gate:\n    uses: {uses}\n    # v0.10.0\n", id="on the next line"),
        pytest.param('on: push\njobs:\n  gate:\n    uses: "{uses} # v0.10.0"\n', id="inside a quoted value"),
        pytest.param("on: push\njobs:\n  gate:\n    uses: {uses} # pinned at v0.10.0\n", id="after other words"),
        pytest.param("on: push\njobs:\n  gate:\n    uses: {uses} # v0.10.0 (old)\n", id="words after the tag"),
        pytest.param("on: push\njobs:\n  gate:\n    uses: {uses} # v1.2\n", id="no release tag"),
        pytest.param("on: push\njobs:\n  gate:\n    uses: |\n      {uses}\n    # v0.10.0\n", id="the line after a block scalar"),
    ],
)
def test_a_comment_elsewhere_names_no_release(build_repo, text):
    """HELP-5: a comment anywhere but after the value on its line names no release."""
    repo = build_repo({".github/workflows/ci.yml": text.format(uses=gate_uses("5e" * 20))})
    assert [call.release for call in gate_calls_of(repo, ".github/workflows/ci.yml")] == [None]


def unknown(fact: str, step: str) -> gate_calls.UnknownGatePin:
    return gate_calls.UnknownGatePin(Reason(fact, (Instruction(step),)))


def not_pinned(workflow: str) -> gate_calls.UnknownGatePin:
    return unknown(f"the gate pin in {workflow} is not @<commit sha> # v<tag>", "pin the gate as docs/gate.md shows: @<commit sha> # v<tag>")


def unreadable(workflow: str) -> gate_calls.UnknownGatePin:
    return unknown(f"cannot read {workflow}, so the gate pin is unknown", f"fix {workflow}")


@pytest.mark.integration
@pytest.mark.parametrize(
    ("files", "remotes", "settings", "deleted", "expected"),
    [
        pytest.param({"ci.yml": "on: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n"}, (), (), (), lambda commit: gate_calls.NoGatePin(), id="no gate call"),
        pytest.param(
            {"ci.yml": "on: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: {pin}\n"}, (), (), (),
            lambda commit: gate_calls.NoGatePin(), id="a step-level uses",
        ),
        pytest.param(
            {"ci.yml": "{own}"}, ("https://github.com/{gate}",), (), (), lambda commit: gate_calls.OwnGate(), id="quality's checkout, its own gate.yml",
        ),
        pytest.param(
            {"ci.yml": "{own}"}, ("git@github.com:{gate}.git",), (), (), lambda commit: gate_calls.OwnGate(), id="quality's checkout by an ssh remote",
        ),
        pytest.param(
            {"ci.yml": "{own_and_pin}"}, ("https://github.com/{gate}",), (), (), lambda commit: gate_calls.OwnGate(),
            id="quality's checkout, own and remote",
        ),
        pytest.param(
            {"ci.yml": "{own}"}, ("https://github.com/acme/shop",), (), (), lambda commit: gate_calls.NoGatePin(),
            id="an unrelated repository's own gate.yml",
        ),
        pytest.param(
            {"ci.yml": "{own_and_pin}"}, ("https://github.com/acme/shop",), (), (),
            lambda commit: gate_calls.GatePin(commit, "v0.10.0", (".github/workflows/ci.yml",)), id="an unrelated own gate.yml beside a remote pin",
        ),
        pytest.param(
            {"ci.yml": "{own}"}, ("https://github.com/someone/quality",), (), (), lambda commit: gate_calls.NoGatePin(), id="a fork's own gate.yml",
        ),
        pytest.param({"ci.yml": "{own}"}, (), (), (), lambda commit: gate_calls.NoGatePin(), id="no remote, own gate.yml"),
        pytest.param(
            {"ci.yml": "{own}"}, ("https://github.com/{gate}",), (("url./srv/mirror/quality.insteadOf", "https://github.com/{gate}"),), (),
            lambda commit: gate_calls.OwnGate(), id="a remote rewritten by insteadOf",
        ),
        pytest.param(
            {"ci.yml": "{pinned}"}, (), (), (), lambda commit: gate_calls.GatePin(commit, "v0.10.0", (".github/workflows/ci.yml",)), id="one pin",
        ),
        pytest.param(
            {"nightly.yml": "{pinned}", "ci.yml": "{pinned}"}, (), (), (),
            lambda commit: gate_calls.GatePin(commit, "v0.10.0", (".github/workflows/ci.yml", ".github/workflows/nightly.yml")),
            id="one pin in two files",
        ),
        pytest.param(
            {"ci.yml": "{pinned}", "nightly.yml": "{upper_pinned}"}, (), (), (),
            lambda commit: gate_calls.GatePin(commit, "v0.10.0", (".github/workflows/ci.yml", ".github/workflows/nightly.yml")),
            id="one pin in upper and lower case",
        ),
        pytest.param(
            {"ci.yml": "{pinned}", "nightly.yml": "{older}"}, (), (), (),
            lambda commit: unknown(
                "the workflows pin v0.9.2 in .github/workflows/nightly.yml and v0.10.0 in .github/workflows/ci.yml", "pin one release in every workflow"
            ),
            id="two pins",
        ),
        pytest.param(
            {"ci.yml": "{pinned}", "nightly.yml": "{same_release_other_commit}"}, (), (), (),
            lambda commit: unknown(
                "the workflows pin v0.10.0 (4d4d4d4) in .github/workflows/nightly.yml and v0.10.0 (5e5e5e5) in .github/workflows/ci.yml",
                "pin one release in every workflow",
            ),
            id="two commits under one release comment name both commits",
        ),
        pytest.param(
            {"ci.yml": "{pinned_with_action}"}, (), (), (), lambda commit: gate_calls.GatePin(commit, "v0.10.0", (".github/workflows/ci.yml",)),
            id="the install action at the gate's commit and release",
        ),
        pytest.param(
            {"ci.yml": "{pinned_with_older_action}"}, (), (), (),
            lambda commit: unknown(
                "the workflows pin v0.9.2 in .github/workflows/ci.yml and v0.10.0 in .github/workflows/ci.yml", "pin one release in every workflow"
            ),
            id="the install action at another release than the gate",
        ),
        pytest.param(
            {"ci.yml": "{pinned_with_slashed_older_action}"}, (), (), (),
            lambda commit: unknown(
                "the workflows pin v0.9.2 in .github/workflows/ci.yml and v0.10.0 in .github/workflows/ci.yml", "pin one release in every workflow"
            ),
            id="the install action through a slashed path at another release than the gate",
        ),
        pytest.param({"ci.yml": "{action_only}"}, (), (), (), lambda commit: gate_calls.NoGatePin(), id="the install action pinned and no gate call"),
        pytest.param(
            {"ci.yml": "{own_with_own_action}"}, ("https://github.com/{gate}",), (), (), lambda commit: gate_calls.OwnGate(),
            id="quality's own gate.yml and install action",
        ),
        pytest.param(
            {"ci.yml": "{pinned_with_tagged_action}"}, (), (), (), lambda commit: not_pinned(".github/workflows/ci.yml"), id="the install action pinned by tag",
        ),
        pytest.param(
            {"ci.yml": "{pinned_with_bare_action}"}, (), (), (), lambda commit: not_pinned(".github/workflows/ci.yml"),
            id="the install action pinned without its comment",
        ),
        pytest.param({"ci.yml": "{branch}"}, (), (), (), lambda commit: not_pinned(".github/workflows/ci.yml"), id="a branch ref"),
        pytest.param({"ci.yml": "{bare}"}, (), (), (), lambda commit: not_pinned(".github/workflows/ci.yml"), id="no comment"),
        pytest.param(
            {"bad.yml": "jobs: [\n"}, (), (), (), lambda commit: unreadable(".github/workflows/bad.yml"), id="a workflow YAML cannot read",
        ),
        pytest.param(
            {"bad.yml": "jobs: [\n", "ci.yml": "{own}"}, ("https://github.com/{gate}",), (), (),
            lambda commit: unreadable(".github/workflows/bad.yml"), id="quality's checkout beside a workflow YAML cannot read",
        ),
        pytest.param({"ci.yml": "{pinned}"}, (), (), ("ci.yml",), lambda commit: unreadable(".github/workflows/ci.yml"), id="a workflow deleted from disk"),
        pytest.param(
            {"ci.yml": "{aliased}"}, (), (), (),
            lambda commit: unknown(
                "the workflows pin v0.9.2 in .github/workflows/ci.yml and v0.10.0 in .github/workflows/ci.yml", "pin one release in every workflow"
            ),
            id="an alias beside its anchor names its own release",
        ),
        pytest.param(
            {"ci.yml": "{block_aliased}"}, (), (), (), lambda commit: gate_calls.GatePin(commit, "v0.9.2", (".github/workflows/ci.yml",)),
            id="an alias of a block scalar names its own release",
        ),
    ],
)
def test_the_gate_pin_of_a_checkout_is_one_state(build_repo, files, remotes, settings, deleted, expected):
    """PIN-8, PIN-9, HELP-5, HELP-7, INSTALL-8, INSTALL-9: the tracked workflows pin no gate, quality's own, one release
    (the gate's and the install action's), or an unknown pin with its reason."""
    commit, older = "5e" * 20, "4d" * 20
    words = {
        "gate": checkout.GATE_REPOSITORY,
        "pin": gate_uses(commit),
        "own": jobs("./.github/workflows/gate.yml"),
        "own_and_pin": jobs("$/.github/workflows/gate.yml", f"{gate_uses(commit)} # v0.10.0"),
        "pinned": jobs(f"{gate_uses(commit)} # v0.10.0"),
        "pinned_with_action": jobs_and_install_step(f"{install_uses(commit)} # v0.10.0", f"{gate_uses(commit)} # v0.10.0"),
        "pinned_with_older_action": jobs_and_install_step(f"{install_uses(older)} # v0.9.2", f"{gate_uses(commit)} # v0.10.0"),
        "pinned_with_slashed_older_action": jobs_and_install_step(
            f"{checkout.GATE_REPOSITORY}/{gate_calls.INSTALL_PATH}/@{older} # v0.9.2", f"{gate_uses(commit)} # v0.10.0"
        ),
        "pinned_with_tagged_action": jobs_and_install_step(f"{install_uses('v0.10.0')} # v0.10.0", f"{gate_uses(commit)} # v0.10.0"),
        "pinned_with_bare_action": jobs_and_install_step(install_uses(commit), f"{gate_uses(commit)} # v0.10.0"),
        "action_only": jobs_and_install_step(f"{install_uses(commit)} # v0.10.0"),
        "own_with_own_action": jobs_and_install_step(f"$/{gate_calls.INSTALL_PATH}", f"$/{gate_calls.GATE_PATH}"),
        "upper_pinned": jobs(f"{gate_uses(commit.upper())} # v0.10.0"),
        "aliased": jobs(f"&pin {gate_uses(commit)} # v0.10.0", "*pin # v0.9.2"),
        "block_aliased": f"on: push\nx-pin: &pin |-\n  {gate_uses(commit)}\njobs:\n  job0:\n    uses: *pin # v0.9.2\n",
        "same_release_other_commit": jobs(f"{gate_uses(older)} # v0.10.0"),
        "older": jobs(f"{gate_uses(older)} # v0.9.2"),
        "branch": jobs(f"{gate_uses('main')} # v0.10.0"),
        "bare": jobs(gate_uses(commit)),
    }
    repo = build_repo({f".github/workflows/{name}": text.format(**words) for name, text in files.items()})
    for number, url in enumerate(remotes):
        git(repo, "remote", "add", f"remote{number}", url.format(**words))
    for key, value in settings:
        git(repo, "config", key, value.format(**words))
    for name in deleted:
        (repo / ".github/workflows" / name).unlink()
    assert gate_calls.gate_pin(repo) == expected(commit)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("remote", "is_quality"), [(f"https://github.com/{checkout.GATE_REPOSITORY}", True), ("https://github.com/acme/shop", False)],
    ids=["quality", "another repository"],
)
@pytest.mark.parametrize(
    "uses_lines",
    [
        pytest.param(("./.github/workflows/gate.yml",), id="its own gate.yml"),
        pytest.param(("$/.github/workflows/gate.yml", f"{gate_uses('5e' * 20)} # v0.10.0"), id="its own gate.yml beside a pin"),
        pytest.param((f"{gate_uses('5e' * 20)} # v0.10.0",), id="a pin"),
    ],
)
def test_the_gate_pin_of_workflow_texts_is_the_gate_pin_of_the_same_files(build_repo, remote, is_quality, uses_lines):
    texts = {".github/workflows/ci.yml": jobs(*uses_lines)}
    repo = build_repo(texts)
    git(repo, "remote", "set-url", "origin", remote)
    assert gate_calls.gate_pin_of(texts, is_quality) == gate_calls.gate_pin(repo)


@pytest.mark.parametrize("unread", list(checkout.Unread))
def test_a_workflow_without_a_text_is_the_unknown_pin(unread):
    """PIN-9, HELP-5: a workflow without a text makes the gate pin unknown."""
    texts = {".github/workflows/ci.yml": jobs(f"{gate_uses('5e' * 20)} # v0.10.0"), ".github/workflows/nightly.yml": unread}
    assert gate_calls.gate_pin_of(texts, False) == unreadable(".github/workflows/nightly.yml")


@pytest.mark.parametrize(
    "text",
    ["x: &a [*a]\n", "concurrency: &c\n  group: g\n  again: *c\n", 'name: "\\U00110000"\n'],
    ids=["a sequence that aliases itself", "a mapping that aliases itself", "an escape past the last code point"],
)
def test_a_workflow_text_the_loader_refuses_is_listed_as_unreadable(text):
    """PIN-8: a text the loader refuses, a recursive alias among them, is unreadable and never read through a partial copy."""
    assert gate_calls.workflows_of({".github/workflows/w.yml": text}).unreadable == (".github/workflows/w.yml",)
