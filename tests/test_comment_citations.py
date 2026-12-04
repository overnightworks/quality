"""The `spec-citation` rule over the files that cite in a comment: shell scripts a workflow runs, OpenTofu tests and a CI job's script."""

from pathlib import Path

import pytest

from quality.rules import Rule
from tests.support.check import check_output, refusals
from tests.support.git_repositories import put
from tests.support.specs import found, spec_with, spec_without_authority, uncited_ids
from tests.support.workflow_scripts import BLOCK_LINE, WORKFLOW, block_run, folded_run, quoted_run, steps_of

pytestmark = pytest.mark.integration

IDS = ("X-1", "X-2", "X-3", "X-4")
SPEC = spec_with(*(f"- {identifier}: a rule." for identifier in IDS))
CELL = "tests/a/cell.sh"
OTHER_CELL = "tests/b/cell.sh"
TOFU_TEST = "infra/tests/a.tftest.hcl"
SHEBANG = "#!/usr/bin/env bash"


def script(*lines: str) -> str:
    return "".join(f"{line}\n" for line in lines)


def cell(head: str) -> str:
    """A shell script whose line 2 is `head`."""
    return script(SHEBANG, head, "set -e")


def cited_ids(repo: Path) -> set[str]:
    return set(IDS) - set(uncited_ids(repo))


def running_cell(head: str, *commands: str) -> dict[str, str]:
    return {**SPEC, WORKFLOW: block_run(*commands or (CELL,)), CELL: cell(head)}


def with_main(*tests: tuple[str, str]) -> dict[str, str]:
    """A repository with a tracked `infra/main.tf` and the OpenTofu tests `tests`, as (path, text)."""
    return {**SPEC, "infra/main.tf": "", **dict(tests)}


@pytest.mark.parametrize(
    "command",
    [
        CELL,
        f"./{CELL}",
        f"bash {CELL}",
        f"mise exec -- {CELL} --all",
        f'parts="$(mise exec -- {CELL})"',
        f"echo x > {CELL}",
    ],
    ids=["path", "leading dot and slash", "shell", "runner and argument", "substitution", "redirect"],
)
def test_a_shell_script_a_workflow_step_names_cites_at_its_first_comment(build_repo, command):
    """CITE-43, CITE-44: the path stands as a word anywhere in the step's script."""
    assert cited_ids(build_repo(running_cell("# Spec: X-1", "echo", "echo", command))) == {"X-1"}


def test_a_shell_script_outside_a_test_directory_cites_when_a_step_names_it(build_repo):
    """CITE-44: a CI job's script needs no test directory."""
    files = {**SPEC, WORKFLOW: block_run("scripts/check.sh"), "scripts/check.sh": cell("# Spec: X-1")}
    assert cited_ids(build_repo(files)) == {"X-1"}


def test_a_step_that_a_quote_runs_over_names_no_file_and_leaves_the_others_cited(build_repo):
    """CITE-44: a line the reader cannot split names no file, and the rule still judges."""
    files = {
        **SPEC,
        WORKFLOW: block_run(f'out="$({CELL}', ')"', OTHER_CELL),
        CELL: cell("# Spec: X-1"),
        OTHER_CELL: cell("# Spec: X-3"),
    }
    repo = build_repo(files)
    assert (cited_ids(repo), Rule.SPEC_CITATION in refusals(repo)) == ({"X-3"}, False)


@pytest.mark.parametrize(
    "files",
    [
        {"mise.toml": f'[tasks.t]\nrun = "{CELL}"\n', CELL: cell("# Spec: X-1")},
        {WORKFLOW: block_run(OTHER_CELL), OTHER_CELL: cell(f"source {CELL}"), CELL: cell("# Spec: X-1")},
        {CELL: cell("# Spec: X-1")},
        {WORKFLOW: block_run("tests/a/${{ matrix.area }}.sh", "tests/a/*.sh"), CELL: cell("# Spec: X-1")},
    ],
    ids=["a task of the task runner", "a script another script runs", "named nowhere", "named by a glob or an expression"],
)
def test_a_shell_script_no_step_names_cites_nothing(build_repo, files):
    """CITE-44: a task runner, another script or a composite action is not followed."""
    assert cited_ids(build_repo({**SPEC, **files})) == set()


@pytest.mark.parametrize(
    ("head", "cited"),
    [
        ("# Spec: X-1, X-3 and X-4", {"X-1", "X-3", "X-4"}),
        ("# X-1: a cell", {"X-1"}),
        ("#  Spec:  X-1,X-3", {"X-1", "X-3"}),
    ],
    ids=["a list after Spec", "an ID at the head", "uneven spaces"],
)
def test_a_comment_cites_by_its_head_as_a_docstring_does(build_repo, head, cited):
    """CITE-43."""
    assert cited_ids(build_repo(running_cell(head))) == cited


def test_a_comment_on_the_first_line_cites_when_no_shebang_stands_before_it(build_repo):
    """CITE-43."""
    files = {**SPEC, WORKFLOW: block_run(CELL), CELL: script("# Spec: X-1", "set -e")}
    assert cited_ids(build_repo(files)) == {"X-1"}


@pytest.mark.parametrize(
    "lines",
    [
        (SHEBANG, "set -e", "# Spec: X-1"),
        (SHEBANG, "echo x  # Spec: X-1"),
        (SHEBANG, "# see X-1"),
        (SHEBANG, "", "# Spec: X-1"),
        (SHEBANG, "// Spec: X-1"),
        (SHEBANG, "# Spec: nothing", "# Spec: X-1"),
        (SHEBANG,),
        (),
    ],
    ids=["third line", "trailing comment", "a mention", "a blank line", "a slash comment", "a second comment line", "a shebang alone", "no line"],
)
def test_nothing_but_the_first_comment_line_cites(build_repo, lines):
    """CITE-43."""
    files = {**SPEC, WORKFLOW: block_run(CELL), CELL: script(*lines)}
    assert cited_ids(build_repo(files)) == set()


def test_a_citation_is_a_finding_at_the_line_of_its_comment(build_repo):
    """CITE-43, CITE-25: the site of an undefined or a retired ID is the comment's line in its own file."""
    files = {
        **spec_without_authority("- X-9 (retired)."),
        WORKFLOW: block_run(CELL, OTHER_CELL),
        CELL: cell("# Spec: X-1, XX-2"),
        OTHER_CELL: cell("# Spec: X-9"),
    }
    assert [row for row in found(build_repo(files)) if row[0] != "uncited"] == [
        ("undefined", CELL, 2),
        ("undefined", CELL, 2),
        ("retired", OTHER_CELL, 2),
    ]


def test_a_literal_run_block_cites_at_its_first_line(build_repo):
    """CITE-46, CITE-25: the site of a citation in a step is the line of the comment in the workflow."""
    text = block_run("# Spec: X-1", "mise run x") + "      - run: |\n          # Spec: XX-9\n"
    repo = build_repo({**SPEC, WORKFLOW: text})
    assert (cited_ids(repo), [row for row in found(repo) if row[0] != "uncited"]) == (
        {"X-1"},
        [("undefined", WORKFLOW, BLOCK_LINE + 3)],
    )


def test_a_literal_run_block_cites_after_its_shebang_line(build_repo):
    """CITE-46, CITE-43."""
    assert cited_ids(build_repo({**SPEC, WORKFLOW: block_run(SHEBANG, "# Spec: X-1")})) == {"X-1"}


@pytest.mark.parametrize(
    "text",
    [
        folded_run("# Spec: X-1", "mise run x"),
        block_run("mise run x", "# Spec: X-1"),
        quoted_run("# Spec: X-1\nmise run x"),
        steps_of() + "      - run: # Spec: X-1\n          mise run x\n",
    ],
    ids=["folded", "second line", "double-quoted", "a comment after the key"],
)
def test_a_run_step_that_is_no_literal_block_with_a_comment_first_cites_nothing(build_repo, text):
    """CITE-46."""
    assert cited_ids(build_repo({**SPEC, WORKFLOW: text})) == set()


@pytest.mark.parametrize(
    ("files", "cited"),
    [
        (with_main((TOFU_TEST, "# Spec: X-1\n")), {"X-1"}),
        (with_main(("infra/b.tftest.hcl", "// Spec: X-3\n")), {"X-3"}),
        ({**SPEC, "main.tf": "", "tests/a.tftest.hcl": "# Spec: X-1\n"}, {"X-1"}),
        ({**SPEC, "main.tf": "", "a.tftest.hcl": "# Spec: X-1\n"}, {"X-1"}),
    ],
    ids=["hash comment in the tests directory", "slash comment beside the main file", "in the root's tests directory", "in the root"],
)
def test_an_opentofu_test_tofu_collects_cites_at_its_first_comment(build_repo, files, cited):
    """CITE-45, CITE-43."""
    assert cited_ids(build_repo(files)) == cited


def test_an_opentofu_file_with_a_shebang_style_first_line_cites_after_it(build_repo):
    """CITE-43."""
    assert cited_ids(build_repo(with_main((TOFU_TEST, "#!tofu\n# Spec: X-1\n")))) == {"X-1"}


def test_a_comment_after_the_first_line_of_an_opentofu_test_cites_nothing(build_repo):
    """CITE-45, CITE-43."""
    assert cited_ids(build_repo(with_main((TOFU_TEST, 'run "a" {}\n# Spec: X-1\n')))) == set()


@pytest.mark.parametrize(
    "files",
    [
        {**SPEC, "docs/a.tftest.hcl": "# Spec: X-1\n"},
        with_main(("infra/tests/deep/a.tftest.hcl", "# Spec: X-1\n")),
        with_main(("other/a.tftest.hcl", "# Spec: X-1\n")),
        {**SPEC, "infra/tests/a.tftest.hcl": "# Spec: X-1\n", "infra/main.tf.json": ""},
    ],
    ids=["no main file beside it", "two directories below", "a directory with no main file", "only a JSON main file"],
)
def test_an_opentofu_test_tofu_does_not_collect_cites_nothing(build_repo, files):
    """CITE-45."""
    assert cited_ids(build_repo(files)) == set()


def test_an_opentofu_test_beside_an_untracked_main_file_cites_nothing(build_repo):
    """CITE-45: only a tracked `.tf` file makes a directory a root."""
    repo = build_repo({**SPEC, TOFU_TEST: "# Spec: X-1\n"})
    put(repo / "infra/main.tf", "")
    assert cited_ids(repo) == set()


UNREAD = {
    "a named shell script that is not UTF-8": (running_cell("# Spec: X-1"), CELL, b"\xff"),
    "a named shell script gone from the tree": (running_cell("# Spec: X-1"), CELL, None),
    "a collected OpenTofu test that is not UTF-8": (with_main((TOFU_TEST, "# Spec: X-1\n")), TOFU_TEST, b"\xff"),
    "a collected OpenTofu test gone from the tree": (with_main((TOFU_TEST, "# Spec: X-1\n")), TOFU_TEST, None),
}


@pytest.mark.parametrize(("files", "name", "content"), UNREAD.values(), ids=UNREAD.keys())
def test_a_file_the_rule_reads_that_it_cannot_read_makes_it_cannot_judge(build_repo, capsys, files, name, content):
    """CITE-47: the file could hide a citation, so the rule names it and the run exits 2."""
    repo = build_repo(files)
    put(repo / name, content)
    assert refusals(repo)[Rule.SPEC_CITATION] == f"spec IDs cannot be judged, 1 file not read: {name}"
    assert check_output(capsys, repo)[0] == 2


@pytest.mark.parametrize(
    "name",
    ["tests/unrun.sh", "docs/a.tftest.hcl"],
    ids=["a shell script no step names", "an OpenTofu test tofu does not collect"],
)
def test_a_file_the_rule_does_not_read_is_never_a_refusal(build_repo, name):
    """CITE-44, CITE-45, CITE-47."""
    repo = build_repo({**SPEC, name: ""})
    put(repo / name, b"\xff")
    assert Rule.SPEC_CITATION not in refusals(repo)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("on: [push\n", "it is no YAML quality can read"),
        (steps_of() + "      - run: &script x\n      - run: *script\n", "an alias or a merge key can hide what the rule reads"),
        (steps_of() + "      - run:\n          - x\n", "run is not a string"),
    ],
    ids=["no YAML", "an alias as the script", "a list as the script"],
)
def test_a_workflow_quality_cannot_read_makes_the_rule_cannot_judge_naming_it(build_repo, capsys, text, reason):
    """CITE-48: the refusal names the workflow and the reason, and the run exits 2."""
    repo = build_repo({**SPEC, WORKFLOW: text})
    code = check_output(capsys, repo)[0]
    refusal = refusals(repo)[Rule.SPEC_CITATION]
    assert code == 2
    assert refusal.startswith(f"cannot read {WORKFLOW}: {reason}")
