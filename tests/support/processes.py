import subprocess
import time
from collections.abc import Callable
from pathlib import Path


def process_is_gone(pid):
    """True once the process has exited (a zombie waiting for its reaper counts as exited)."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except (FileNotFoundError, ProcessLookupError):
            return True
        if state == "Z":
            return True
        time.sleep(0.05)
    return False


def wait_for_the_child_record(child: Path, ended: Callable[[], bool] = lambda: False):
    """Returns once a pid stands in `child` or `ended` says no pid can follow; 30 seconds without either fail."""
    deadline = time.monotonic() + 30
    while not (ended() or (child.exists() and child.read_text().endswith("\n"))):
        if time.monotonic() > deadline:
            raise AssertionError(f"the child never started: no pid in {child} after 30 seconds")
        time.sleep(0.01)


def start_limits_once_the_child_is_recorded(monkeypatch, child: Path):
    """For the rest of the test a process counts as started only once it has ended or a pid stands in `child`, so a
    limit that begins with the start of the command under test cannot pass before that command has recorded its child."""

    class StartedOnceRecorded(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            try:
                wait_for_the_child_record(child, lambda: self.poll() is not None)
            except AssertionError:
                with self:
                    self.kill()
                raise

    monkeypatch.setattr(subprocess, "Popen", StartedOnceRecorded)
