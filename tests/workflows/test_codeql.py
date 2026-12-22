import json

import pytest

from tests.support.workflow_steps import the_workflow_the_call_fits, workflow

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def codeql() -> dict:
    return workflow("codeql.yml")


def init_step(codeql: dict) -> dict:
    steps = codeql["jobs"]["analyze"]["steps"]
    return next(step for step in steps if step["uses"].startswith("github/codeql-action/init@"))


def test_quality_s_own_call_fits_the_interface_and_names_a_json_list_of_languages():
    """CODEQL-1: the call in code-scanning.yml passes every required input and only declared ones, and its languages are a non-empty JSON list."""
    jobs = workflow("code-scanning.yml")["jobs"].values()
    call = next(job for job in jobs if job.get("uses", "").endswith("/codeql.yml"))
    the_workflow_the_call_fits(call)
    languages = json.loads(call["with"]["languages"])
    assert isinstance(languages, list)
    assert languages


def test_init_hands_the_optional_input_to_codeql_as_its_config_file(codeql):
    """CODEQL-3: init receives the caller's optional input as the config file."""
    inputs = codeql[True]["workflow_call"]["inputs"]
    [optional] = [name for name, spec in inputs.items() if not spec.get("required", False)]
    assert init_step(codeql)["with"]["config-file"] == f"${{{{ inputs.{optional} }}}}"


def test_alerts_upload_under_the_category_the_default_setup_used(codeql):
    """CODEQL-2: the upload category is /language: and the language init analyses, the Default Setup's form, so alerts carry over."""
    steps = codeql["jobs"]["analyze"]["steps"]
    categories = [step["with"]["category"] for step in steps if "category" in step.get("with", {})]
    assert categories == [f"/language:{init_step(codeql)['with']['languages']}"]
