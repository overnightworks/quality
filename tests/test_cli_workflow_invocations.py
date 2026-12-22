from pathlib import Path

import pytest
import yaml

from quality import cli, run_script

pytestmark = pytest.mark.integration

WORKFLOWS = Path(__file__).parents[1] / ".github" / "workflows"


def quality_invocations() -> list[tuple[str, str, str, list[str]]]:
    """Every `quality ...` command of every workflow step as (workflow, step, line, argv after `quality`)."""
    invocations = []
    for workflow in sorted(WORKFLOWS.glob("*.yml")):
        for job in yaml.safe_load(workflow.read_text(encoding="utf-8")).get("jobs", {}).values():
            for step in job.get("steps", []):
                physical = [(text, number) for number, text in enumerate(step.get("run", "").splitlines(), 1)]
                for line in run_script.logical_lines(physical):
                    for segment in run_script.segments(line.text):
                        if "quality" in segment.words:
                            argv = list(segment.words[segment.words.index("quality") + 1 :])
                            invocations.append((workflow.name, step.get("name", ""), line.text.strip(), argv))
    return invocations


@pytest.mark.parametrize(
    ("workflow", "step", "line", "argv"),
    [pytest.param(*invocation, id=f"{invocation[0]}:{invocation[1]}") for invocation in quality_invocations()],
)
def test_every_quality_invocation_in_a_workflow_parses_with_the_current_parser(workflow, step, line, argv):
    """A workflow never calls quality with arguments the parser refuses."""
    cli.build_parser().parse_args(argv)


def test_the_gate_runs_the_whole_check():
    """CALLER-5: an extractor that matches nothing would pass every case above, and a gate that names an area is no whole check."""
    assert [argv for workflow, _, _, argv in quality_invocations() if workflow == "gate.yml" and argv[:1] == ["check"]] == [["check"]]


def test_no_workflow_runs_the_fix():
    """HELP-28: the gate judges and never rewrites the ceiling; a workflow that ran `--fix` would lower or record it
    unseen."""
    assert [line for _, _, line, argv in quality_invocations() if "--fix" in argv] == []
