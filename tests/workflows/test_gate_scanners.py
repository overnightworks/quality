import re

import pytest

from tests.support.workflow_steps import the_install_action_step_using

pytestmark = pytest.mark.integration

MISE_ACTION_NAME = "jdx/mise-action"
MISE_ACTION = re.compile(rf"{re.escape(MISE_ACTION_NAME)}@[0-9a-f]{{40}}")
GIVEN_FALSE = ("cache", "env", "export_path", "add_shims_to_path")


def test_the_install_action_installs_the_scanners_through_one_pinned_mise_step():
    """CALLER-1, CALLER-2: one mise-action pinned by commit, a release and its binary's checksum, installing from the lock."""
    mise_step = the_install_action_step_using(MISE_ACTION_NAME)
    given = mise_step["with"]
    assert MISE_ACTION.fullmatch(mise_step["uses"].split(" ")[0]), mise_step["uses"]
    assert re.fullmatch(r"[0-9a-f]{64}", given["sha256"])
    assert given["version"]
    assert given["install_args"] == "--locked"
    assert [given[name] for name in GIVEN_FALSE] == [False] * len(GIVEN_FALSE)


def test_the_install_step_lets_mise_retry_a_download_a_whole_number_of_times():
    """CALLER-11: the step carries a `MISE_HTTP_RETRIES` of at least 1."""
    assert int(the_install_action_step_using(MISE_ACTION_NAME)["env"]["MISE_HTTP_RETRIES"]) >= 1
