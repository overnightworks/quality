"""A judged repository pinned at a release, the tag repository git puts in place of quality's remote, the fake uv first on
PATH and the environment it names, and the process that runs the pinned release's `quality` against them."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from quality import checkout, pin
from tests.support.door import LAUNCH_DRIVER, door_environment
from tests.support.git_repositories import git, head_commit, make_repo
from tests.support.wheels import tiny_wheel

RELEASE = "v0.31.0"
QUALITY_URL = "https://github.com/overnightworks/quality"
PINNED_IN = "pinned in .github/workflows/ci.yml"


def offline_pair(release: str) -> list[str]:
    return [f"error: cannot fetch quality {release}, which the gate pins · github.com did not answer", "next: quality check, once online"]


FAKE_UV = """#!{python}
import json, os, subprocess, sys, time
from pathlib import Path
scenario = json.loads(Path({scenario!r}).read_text())
records = Path(scenario["records"])
held = len(list(records.iterdir())) if records.is_dir() else 0
with open(scenario["log"], "a") as log:
    log.write(json.dumps({{"argv": sys.argv[1:], "records": held, "repository": [name for name in ("GIT_INDEX_FILE", "GIT_DIR") if name in os.environ]}}) + "\\n")
answer = scenario["offline" if "--offline" in sys.argv else "online"]
if answer.get("block"):
    Path(scenario["uv_group"]).write_text(str(os.getpid()))
    holder = os.open(scenario["held"], os.O_WRONLY)
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3600)"], pass_fds=(holder,))
    Path(scenario["ready"]).write_text("ready")
    time.sleep(3600)
if answer.get("real"):
    real = answer["real"]
    arguments = [real["requirements"] if word == real["address"] else word for word in sys.argv[1:]]
    if arguments[:2] == ["pip", "install"] and "plant" in real:
        planted = Path(real["plant"]["environment"])
        (planted / "bin").mkdir(parents=True)
        (planted / "bin" / "python").symlink_to(sys.executable)
        (planted / "bin" / "quality").write_text(real["plant"]["quality"])
        (planted / "bin" / "quality").chmod(0o755)
    os.execv(real["uv"], [real["uv"], *arguments])
if answer.get("print"):
    print(answer["print"])
sys.exit(answer.get("exit", 0))
"""

COVERAGE_CHILD_VARIABLES = ("COVERAGE_PROCESS_START", "COVERAGE_PROCESS_CONFIG")

RECORDING_QUALITY = """#!{python}
import json, os, signal, subprocess, sys
from pathlib import Path
def is_open(descriptor):
    try:
        os.fstat(descriptor)
    except OSError:
        return False
    return True
staged = subprocess.run(["git", "diff", "--cached", "--name-only"], capture_output=True, text=True).stdout.split()
Path({record!r}).write_text(json.dumps({{
    "argv": sys.argv[1:], "cwd": os.getcwd(), "guard": os.environ.get({guard!r}), "foo": os.environ.get("FOO"),
    "tty": os.isatty(0), "out_open": is_open(1), "err_open": is_open(2), "pid": os.getpid(), "ppid": os.getppid(),
    "index": os.environ.get("GIT_INDEX_FILE"), "staged": staged,
}}))
exit_as = os.environ.get("FAKE_EXIT", "0")
if exit_as == "SIGINT":
    os.kill(os.getpid(), signal.SIGINT)
sys.exit(int(exit_as))
"""

COMPOSED_QUALITY = """#!{python}
import os, sys
os.execv(sys.executable, [sys.executable, "-c", {driver!r}, *{words!r}, *sys.argv[1:]])
"""


@dataclass
class Scene:
    """A judged repository pinned `<P> # v0.31.0`, the tag repository git puts in place of quality's remote, the fake
    uv first on PATH and the environment its release's wheel set makes."""

    root: Path
    tags: Path
    commit: str
    judged: Path
    release: str = RELEASE

    @property
    def records(self) -> Path:
        return pin.release_records({"XDG_CACHE_HOME": str(self.root / "cache")})

    @property
    def environments(self) -> Path:
        return self.records.parent / pin.ENVIRONMENTS

    @property
    def placed(self) -> Path:
        return pin.release_environment(self.records.parent, self.release)

    def staged(self) -> list[str]:
        """What stands in the directory of the environments."""
        return sorted(entry.name for entry in self.environments.iterdir()) if self.environments.exists() else []

    def scripts(self) -> Path:
        return self.root / "env" / "bin"

    def real_uv(self, **extra: object) -> dict:
        """The answer that hands uv's call to the real uv, with the release's `requirements.txt` address served from a file."""
        address = checkout.release_download_address(self.release, checkout.WHEEL_SET_REQUIREMENTS)
        return {"real": {"uv": shutil.which("uv"), "address": address, "requirements": str(self.root / "requirements.txt"), **extra}}

    def serve(self, requirements: str) -> None:
        (self.root / "requirements.txt").write_text(requirements)

    def serve_wheel(self, wheel: Path) -> None:
        self.serve(f"tiny @ {wheel.as_uri()} --hash=sha256:{hashlib.sha256(wheel.read_bytes()).hexdigest()}\n")

    def answer(self, offline: dict | None = None, online: dict | None = None) -> None:
        valid = self.real_uv()
        scenario = {
            "records": str(self.records), "log": str(self.root / "uv.log"), "held": str(self.root / "held"), "uv_group": str(self.root / "uv_group"), "ready": str(self.root / "ready"),
            "offline": valid if offline is None else offline, "online": valid if online is None else online,
        }
        (self.root / "scenario.json").write_text(json.dumps(scenario))

    def recording_quality(self) -> str:
        return RECORDING_QUALITY.format(python=sys.executable, record=str(self.root / "child.json"), guard=pin.RUN_AT_PIN_VARIABLE)

    def recording_checkout_child(self) -> None:
        """The `quality` a `uv run` of quality's checkout leaves in the scripts directory its fake answers with."""
        quality = self.scripts() / "quality"
        quality.write_text(self.recording_quality())
        quality.chmod(0o755)

    def serve_quality(self, text: str) -> None:
        """The wheel set's install leaves a `quality` that is `text` in the environment where quality places it."""
        self.answer(online=self.real_uv(plant={"environment": str(self.placed), "quality": text}))

    def child(self) -> dict:
        return json.loads((self.root / "child.json").read_text())

    def uv_calls(self) -> list[dict]:
        log = self.root / "uv.log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def asks(self) -> int:
        """How many times quality asked its remote for the release tags."""
        trace = self.root / "trace"
        return trace.read_text().count("ls-remote") if trace.exists() else 0

    def queried_tags(self) -> bool:
        return self.asks() > 0

    def environment(self, **extra: str) -> dict[str, str]:
        kept = {key: value for key, value in door_environment().items() if key != pin.RUN_AT_PIN_VARIABLE}
        return kept | {
            "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "XDG_CACHE_HOME": str(self.root / "cache"), "GIT_TRACE": str(self.root / "trace"),
            "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"url.{self.tags}.insteadOf", "GIT_CONFIG_VALUE_0": QUALITY_URL,
            "UV_CACHE_DIR": str(self.root / "uv-cache"), "UV_OFFLINE": "1", "UV_PYTHON_DOWNLOADS": "never",
            "CHILD_RECORD": str(self.root / "child.json"),
        } | extra

    def place(self, quality: str, *, python: bool = True) -> Path:
        """An environment of the release where quality puts it, whose `quality` is `quality`; with no `python` that still
        resolves it is stale."""
        (self.placed / "bin").mkdir(parents=True)
        (self.placed / "bin" / "python").symlink_to(sys.executable if python else self.root / "no-python")
        executable = self.placed / "bin" / "quality"
        executable.write_text(quality)
        executable.chmod(0o755)
        return executable

    @property
    def version(self) -> str:
        return self.release.removeprefix("v")

    def judging_quality(self, *words: str, running: str | None = None) -> str:
        """A `quality` that judges as `running`, by default the release at its commit, with `words` before the run's own."""
        return COMPOSED_QUALITY.format(
            python=sys.executable, driver=LAUNCH_DRIVER, words=["--running", running or f"{self.version}:vcs:{self.commit}", *words]
        )

    def parent(self, *words: str, running: str | None = None) -> list[str]:
        return [sys.executable, "-c", LAUNCH_DRIVER, "--running", running or f"{self.version}:vcs:{'4d' * 20}", *words]

    def run(
        self, *words: str, running: str | None = None, cwd: Path | None = None, wrap: tuple[str, ...] = (), unmeasured: bool = False, **extra: str
    ):
        environment = self.environment(**extra)
        if unmeasured:
            environment = {key: value for key, value in environment.items() if key not in COVERAGE_CHILD_VARIABLES}
        return subprocess.run(
            [*wrap, *self.parent(*words, running=running)], cwd=cwd or self.judged, env=environment, capture_output=True, text=True,
            check=False, timeout=120,
        )


def new_repo(directory: Path, files: dict[str, str]) -> Path:
    directory.mkdir()
    return make_repo(directory, files)


def gate_ci(commit: str, release: str = RELEASE) -> dict[str, str]:
    uses = f"overnightworks/quality/.github/workflows/gate.yml@{commit} # {release}"
    return {".github/workflows/ci.yml": f"on: push\njobs:\n  gate:\n    uses: {uses}\n"}


def build_scene(tmp_path: Path, release: str) -> Scene:
    tags = new_repo(tmp_path / "tags", {"src/quality/__init__.py": "VERSION = 1\n"})
    git(tags, "tag", release)
    commit = head_commit(tags)
    judged = new_repo(tmp_path / "shop", {**gate_ci(commit, release), "README.md": "shop\n"})
    git(judged, "remote", "add", "origin", "https://github.com/acme/shop")
    built = Scene(tmp_path, tags, commit, judged, release)
    (tmp_path / "bin").mkdir()
    fake_uv = tmp_path / "bin" / "uv"
    fake_uv.write_text(FAKE_UV.format(python=sys.executable, scenario=str(tmp_path / "scenario.json")))
    fake_uv.chmod(0o755)
    built.scripts().mkdir(parents=True)
    built.serve_wheel(tiny_wheel(tmp_path, quality_command=True))
    built.answer()
    return built


def release_row(fact: str, release: str = RELEASE) -> str:
    return f"  · release       {release}        {fact}"


def path_without_uv(scene: Scene) -> str:
    """A PATH that holds git and sh and no uv."""
    bin_directory = scene.root / "uv-free-bin"
    bin_directory.mkdir()
    for tool in ("git", "sh"):
        (bin_directory / tool).symlink_to(shutil.which(tool))
    return str(bin_directory)
