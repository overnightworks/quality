import os
import subprocess
import sys

import pytest

from quality import gh
from quality.gh import GhFailed, run_gh


def fake_gh(tmp_path, monkeypatch, script):
    """A `gh` that runs `script` (a shell script), first on the PATH."""
    executable = tmp_path / "gh"
    executable.write_text(f"#!/bin/sh\n{script}\n")
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")


@pytest.mark.integration
def test_run_gh_returns_what_gh_printed_and_passes_its_standard_input_on(tmp_path, monkeypatch):
    fake_gh(tmp_path, monkeypatch, 'echo "args: $*"\ncat')
    assert run_gh(["api", "user"], "body") == "args: api user\nbody"


@pytest.mark.integration
def test_a_gh_call_that_does_not_finish_within_its_bound_fails(tmp_path, monkeypatch):
    """MERGE-142: a `gh` call still running at its bound is stopped and fails as `gh did not finish within` the bound."""
    fake_gh(tmp_path, monkeypatch, "exec sleep 5")
    monkeypatch.setattr(gh, "GH_TIMEOUT_SECONDS", 0.2)
    with pytest.raises(GhFailed, match="did not finish within"):
        run_gh(["api", "user"])


@pytest.mark.integration
def test_a_gh_call_runs_in_a_session_of_its_own(tmp_path, monkeypatch):
    """MERGE-143: each `gh` call runs in a process group of its own, so a signal to the door's group never reaches it."""
    fake_gh(tmp_path, monkeypatch, "ps -o sid= -p $$")
    assert int(run_gh(["api", "user"])) != os.getsid(0)


@pytest.mark.integration
def test_a_gh_call_without_a_body_reads_nothing_from_the_doors_standard_input(tmp_path, monkeypatch):
    """MERGE-143: a `gh` call reads nothing from stdin but a request's body."""
    fake_gh(tmp_path, monkeypatch, "cat")
    program = "from quality.gh import run_gh; print(repr(run_gh(['api', 'user'])))"
    done = subprocess.run([sys.executable, "-I", "-c", program], input="a line the door must keep\n", capture_output=True, text=True, check=True)
    assert done.stdout == "''\n"


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        ({"GH_CONFIG_DIR": "/g", "XDG_CONFIG_HOME": "/x", "HOME": "/h"}, "/g"),
        ({"XDG_CONFIG_HOME": "/x", "HOME": "/h"}, "/x/gh"),
        ({"HOME": "/h"}, "/h/.config/gh"),
    ],
    ids=["GH_CONFIG_DIR", "XDG_CONFIG_HOME", "home"],
)
def test_gh_keeps_the_login_it_would_use_without_the_changed_home(environment, expected):
    """MERGE-95: gh keeps the login it would use without the changed home: GH_CONFIG_DIR, else XDG_CONFIG_HOME/gh, else
    the home's."""
    assert gh.git_access(environment).settings == {"GH_CONFIG_DIR": expected}
