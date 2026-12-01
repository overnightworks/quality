import json
import re

import pytest

from tests.support.workflow_steps import run_step, step, step_environment, step_names, step_script, workflow

pytestmark = pytest.mark.integration

NAME_STEP = "Refuse a malformed image, version or build-args"
CHECKOUT_STEP = "Check out the dispatched commit"
BUILD_STEP = "Build the image"
ATTEST_STEP = "Attest the image's build provenance"
LOGIN_STEP = "Log in to GHCR"
PUSHED_STEP = "Name the pushed image"


@pytest.fixture(scope="module")
def image() -> dict:
    return workflow("image.yml")


def run_job_step(image: dict, name: str, directory, **scenario: str):
    tools = directory / "tools"
    tools.mkdir()
    return run_step(
        step_script(image, "image", name), directory, step_environment(image, "image", name, **scenario), tools
    )


def test_every_input_and_secret_the_call_declares_reaches_the_job(image):
    """IMAGE-5, IMAGE-18: an input that reaches nothing would mislead its caller; callers read the outputs by name."""
    call = image[True]["workflow_call"]
    job = image["jobs"]["image"]
    used = json.dumps(job)
    for kind, declared in (("inputs", call["inputs"]), ("secrets", call["secrets"])):
        for name in declared:
            assert re.search(rf"{kind}\.{re.escape(name)}(?![\w-])", used), f"{kind}.{name} reaches no part of the job"
    pushed = step(image, "image", PUSHED_STEP)["id"]
    for name, output in call["outputs"].items():
        assert output["value"] == f"${{{{ jobs.image.outputs.{name} }}}}"
        assert job["outputs"][name] == f"${{{{ steps.{pushed}.outputs.{name} }}}}"


def test_the_refusal_runs_before_any_other_step(image):
    """IMAGE-3: nothing is checked out or built before a malformed image or version is refused."""
    assert step_names(image, "image")[0] == NAME_STEP


def test_the_checkout_is_the_commit_the_release_gate_judges_without_credentials(image):
    """IMAGE-8, IMAGE-12."""
    checkout = step(image, "image", CHECKOUT_STEP)["with"]
    assert checkout["ref"] == workflow("release-gate.yml")["jobs"]["gate"]["env"]["COMMIT"]
    assert checkout["persist-credentials"] is False
    assert checkout["submodules"] == "${{ inputs.submodules }}"


def test_the_push_uses_the_job_token_and_the_package_links_to_the_calling_repository(image):
    """IMAGE-14: no long-lived credential holds packages: write, and the package takes the access of the repository the job's REPOSITORY names."""
    assert step(image, "image", LOGIN_STEP)["with"]["password"] == "${{ github.token }}"
    labels = step(image, "image", BUILD_STEP)["with"]["labels"]
    assert labels.endswith(image["jobs"]["image"]["env"]["REPOSITORY"])


def test_only_the_image_job_holds_the_four_grants(image):
    """IMAGE-1."""
    assert image["permissions"] == {}
    assert list(image["jobs"]) == ["image"]
    assert image["jobs"]["image"]["permissions"] == {
        "attestations": "write",
        "contents": "read",
        "id-token": "write",
        "packages": "write",
    }


def test_the_build_records_max_provenance_and_an_sbom(image):
    """IMAGE-9: the image's supply-chain record."""
    build = step(image, "image", BUILD_STEP)["with"]
    assert build["provenance"] == "mode=max"
    assert build["sbom"] is True


def test_every_cache_and_the_fixed_layer_times_are_off_unless_their_input_turns_them_on(image):
    """IMAGE-11, IMAGE-16, IMAGE-17: a guard is `inputs.<x> && '<non-empty>' || ''`; an unquoted 0 is falsy in an expression and would turn the option off."""
    build = step(image, "image", BUILD_STEP)
    guarded = {
        "cache": [build["with"]["cache-from"], build["with"]["cache-to"]],
        "reproducible-layers": [build["with"]["outputs"], build["env"]["SOURCE_DATE_EPOCH"]],
    }
    inputs = image[True]["workflow_call"]["inputs"]
    for name, values in guarded.items():
        assert inputs[name]["default"] is False
        for value in values:
            assert re.fullmatch(rf"\$\{{\{{ inputs\.{name} && '[^']+' \|\| '' \}}\}}", value)
    assert step(image, "image", "Set up Buildx")["with"]["cache-binary"] is False


def test_the_attestation_and_the_published_ref_name_the_digest_the_build_pushed(image):
    """IMAGE-10: the attestation and the published ref read the digest the build step outputs and the name the naming step outputs."""
    attest = step(image, "image", ATTEST_STEP)
    build = step(image, "image", BUILD_STEP)
    pushed = step(image, "image", PUSHED_STEP)
    name_id = step(image, "image", NAME_STEP)["id"]
    digest = f"${{{{ steps.{build['id']}.outputs.digest }}}}"
    name = f"${{{{ steps.{name_id}.outputs.name }}}}"
    assert attest["with"]["subject-digest"] == pushed["env"]["DIGEST"] == digest
    assert attest["with"]["subject-name"] == pushed["env"]["NAME"] == name
    assert build["with"]["tags"].startswith(name)
    assert build["with"]["push"] == f"${{{{ {attest['if']} }}}}"
    assert "env" not in step(image, "image", NAME_STEP)


def test_no_step_or_job_continues_on_error(image):
    """IMAGE-10: a failed attestation fails the job."""
    continuing = [
        candidate.get("name", candidate.get("id"))
        for candidate in image["jobs"]["image"]["steps"]
        if "continue-on-error" in candidate
    ]
    assert not continuing, f"steps that set continue-on-error: {continuing}"
    assert "continue-on-error" not in image["jobs"]["image"], "the image job sets continue-on-error"


@pytest.mark.parametrize(
    ("image_name", "expected"),
    [
        ("", "ghcr.io/overnightworks/songmaker"),
        ("worker", "ghcr.io/overnightworks/songmaker/worker"),
        ("scoring/worker-gpu", "ghcr.io/overnightworks/songmaker/scoring/worker-gpu"),
    ],
    ids=["repository itself", "sub-name", "nested sub-name"],
)
def test_the_image_is_named_after_the_calling_repository(image, tmp_path, image_name, expected):
    """IMAGE-2."""
    result = run_job_step(
        image,
        NAME_STEP,
        tmp_path,
        REPOSITORY="OvernightWorks/SongMaker",
        IMAGE=image_name,
        VERSION="1.2.3",
        BUILD_ARGS="",
    )
    assert result.returncode == 0
    assert result.outputs.splitlines()[0] == f"name={expected}"


@pytest.mark.parametrize(
    ("image_name", "version", "build_args", "refusal"),
    [
        ("Worker", "1.2.3", "", "Refused: the image Worker is not lowercase path components."),
        ("a//b", "1.2.3", "", "Refused: the image a//b is not lowercase path components."),
        ("../x", "1.2.3", "", "Refused: the image ../x is not lowercase path components."),
        ("-x", "1.2.3", "", "Refused: the image -x is not lowercase path components."),
        ("", "", "", "Refused: the version  is not a valid Docker tag."),
        ("", "a b", "", "Refused: the version a b is not a valid Docker tag."),
        ("", "-x", "", "Refused: the version -x is not a valid Docker tag."),
        ("", "a:b", "", "Refused: the version a:b is not a valid Docker tag."),
        ("", "a" * 129, "", f"Refused: the version {'a' * 129} is not a valid Docker tag."),
        ("", "a b", "SERVICE_VERSION=0.0.1", "Refused: the version a b is not a valid Docker tag."),
    ],
    ids=[
        "uppercase",
        "double slash",
        "dot dot",
        "leading dash",
        "empty version",
        "space",
        "leading dash version",
        "colon",
        "129 characters",
        "version before build-args",
    ],
)
def test_a_malformed_image_or_version_is_refused(image, tmp_path, image_name, version, build_args, refusal):
    """IMAGE-3, IMAGE-4."""
    result = run_job_step(
        image, NAME_STEP, tmp_path, REPOSITORY="o/r", IMAGE=image_name, VERSION=version, BUILD_ARGS=build_args
    )
    assert result.returncode == 1
    assert result.stderr == f"{refusal}\n"
    assert result.outputs == ""


def parsed_outputs(outputs: str) -> dict[str, str]:
    """The step outputs, read as GitHub reads a GITHUB_OUTPUT file: `key=value` lines and `key<<delimiter` entries."""
    parsed: dict[str, str] = {}
    lines = iter(outputs.splitlines())
    for line in lines:
        if "<<" in line and "=" not in line.split("<<", 1)[0]:
            key, delimiter = line.split("<<", 1)
            body = []
            for entry in lines:
                if entry == delimiter:
                    break
                body.append(entry)
            else:
                pytest.fail(f"the entry {key} is never closed by {delimiter}")
            parsed[key] = "\n".join(body)
        else:
            key, _, value = line.partition("=")
            parsed[key] = value
    return parsed


def composed_build_args(outputs: str) -> list[str]:
    """The lines of the `build-args` step output."""
    return parsed_outputs(outputs)["build-args"].splitlines()


@pytest.mark.parametrize(
    ("caller_lines", "expected"),
    [
        ("", []),
        ("A=1\nB=two words", ["A=1", "B=two words"]),
        ("SERVICE_VERSION_X=1", ["SERVICE_VERSION_X=1"]),
        ("X_SERVICE_VERSION=1", ["X_SERVICE_VERSION=1"]),
        ("A=1\nEOF\nname=evil", ["A=1", "EOF", "name=evil"]),
        ("build-args<<EOF\nname=evil", ["build-args<<EOF", "name=evil"]),
    ],
    ids=[
        "empty",
        "caller lines",
        "name that starts with it",
        "name that ends with it",
        "output assignment after a delimiter-like line",
        "output entry header",
    ],
)
def test_the_build_arguments_hold_every_caller_line_then_the_version(image, tmp_path, caller_lines, expected):
    """IMAGE-6, IMAGE-19."""
    result = run_job_step(
        image, NAME_STEP, tmp_path, REPOSITORY="o/r", IMAGE="", VERSION="1.2.3", BUILD_ARGS=caller_lines
    )
    assert result.returncode == 0
    outputs = parsed_outputs(result.outputs)
    assert outputs["name"] == "ghcr.io/o/r"
    assert composed_build_args(result.outputs) == [*expected, "SERVICE_VERSION=1.2.3"]
    assert outputs.keys() == {"name", "build-args"}


@pytest.mark.parametrize(
    "caller_lines",
    [
        "SERVICE_VERSION=0.0.1",
        "A=1\nSERVICE_VERSION=",
        "  SERVICE_VERSION=2",
        "SERVICE_VERSION",
        '"SERVICE_VERSION=9"',
        '"SERVICE_VERSION',
    ],
    ids=[
        "alone",
        "after another line",
        "indented",
        "without a value",
        "double-quoted",
        "double-quoted without a value",
    ],
)
def test_a_caller_build_argument_named_service_version_is_refused(image, tmp_path, caller_lines):
    """IMAGE-19."""
    result = run_job_step(
        image, NAME_STEP, tmp_path, REPOSITORY="o/r", IMAGE="", VERSION="1.2.3", BUILD_ARGS=caller_lines
    )
    assert result.returncode == 1
    assert result.stderr == "Refused: build-args sets SERVICE_VERSION, which image.yml sets from version.\n"
    assert result.outputs == ""


def test_the_build_reads_the_composed_build_arguments(image):
    """IMAGE-19."""
    name_id = step(image, "image", NAME_STEP)["id"]
    assert step(image, "image", BUILD_STEP)["with"]["build-args"] == f"${{{{ steps.{name_id}.outputs.build-args }}}}"


@pytest.mark.parametrize("version", ["v2026.11.06.2", "1.2.3", "a" * 128], ids=["dated", "semantic", "128 characters"])
def test_a_dated_or_semantic_version_is_accepted(image, tmp_path, version):
    """IMAGE-4."""
    result = run_job_step(image, NAME_STEP, tmp_path, REPOSITORY="o/r", IMAGE="", VERSION=version, BUILD_ARGS="")
    assert result.returncode == 0


def test_the_pushed_image_is_referred_to_by_tag_and_digest(image, tmp_path):
    """IMAGE-13."""
    digest = f"sha256:{'ab' * 32}"
    result = run_job_step(
        image,
        PUSHED_STEP,
        tmp_path,
        REPOSITORY="o/r",
        IMAGE="",
        NAME="ghcr.io/o/r/worker",
        DIGEST=digest,
        VERSION="v2026.11.06.2",
        BUILD_ARGS="",
    )
    assert result.returncode == 0
    assert result.outputs == f"digest={digest}\nref=ghcr.io/o/r/worker:v2026.11.06.2@{digest}\n"


def test_no_run_value_interpolates_an_expression(image):
    """IMAGE-15."""
    assert all("${{" not in candidate["run"] for candidate in image["jobs"]["image"]["steps"] if "run" in candidate)
