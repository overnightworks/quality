"""The release's wheel set: a wheel of quality and of each fleet package `uv.lock` takes from git, and a `requirements.txt`
that names every runtime package of the lock with its hashes and those wheels by their release download address.

    uv run --locked python scripts/build_wheel_set.py dist --venv "$RUNNER_TEMP/wheel-set"

`release.yml`'s build job and CI's `tests` job both run it at the commit under test. Every wheel is built by `uv build`
with the backends `uv.lock` pins by hash as its only build requirements (`--build-constraint` with `--require-hashes`),
so a backend the lock does not pin, or one that a package's `build-system` does not accept, stops the build. The set is
then installed into `--venv` from the built files, with each release address replaced by its file, exactly as a caller
installs it, and `uv pip check` judges the result. `dist` must be absent or empty; the version is the one the built quality
wheel carries, so a tagged checkout builds the tag's release. Exit 0 builds the set; a refusal prints `Refused:` and exits 1.
"""

# ruff: noqa: T201 - this script prints what it built and why it refuses as its one output

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from email.parser import Parser
from pathlib import Path

from packaging.utils import canonicalize_name

from quality import DISTRIBUTION, checkout

ROOT = Path(__file__).parents[1]
LOCK_EXPORT = ("uv", "export", "--locked", "--no-emit-project", "--no-header", "--no-annotate", "--format", "requirements-txt")
RUNTIME_PACKAGES = (*LOCK_EXPORT, "--no-dev")
BUILD_BACKENDS = (*LOCK_EXPORT, "--only-group", "build")
GIT_REQUIREMENT = re.compile(r"(?P<name>\S+) @ git\+(?P<url>\S+)@(?P<commit>[0-9a-f]{40})")
HASH = re.compile(r"--hash=(sha256:[0-9a-f]{64})")
REQUIREMENTS = "requirements.txt"


class Refused(Exception):
    """The set cannot be built or does not install; the message says why."""


@dataclass(frozen=True)
class LockedPackage:
    """One line of `uv export`: a requirement, with the hashes of its files unless the lock takes it from git."""

    name: str
    requirement: str
    hashes: tuple[str, ...]

    @property
    def git(self) -> re.Match[str] | None:
        return GIT_REQUIREMENT.fullmatch(self.requirement)


def run(command: Sequence[str | Path], cwd: Path | None = None) -> str:
    """The standard output of `command`; a command that does not exit 0 is a refusal with its own words."""
    done = subprocess.run([str(word) for word in command], cwd=cwd, capture_output=True, text=True, check=False)  # noqa: S603 - argv is built here and never a shell
    if done.returncode != 0:
        raise Refused(f"`{' '.join(str(word) for word in command[:3])}` exited {done.returncode}: {done.stderr.strip() or done.stdout.strip()}")
    return done.stdout


def locked_packages(export: str) -> list[LockedPackage]:
    logical_lines = export.replace("\\\n", " ").splitlines()
    return [
        LockedPackage(
            canonicalize_name(re.split(r"[\s=<>!~@;\[]", line)[0]), line.split(" --hash=")[0].strip(), tuple(HASH.findall(line))
        )
        for line in logical_lines
        if line.strip()
    ]


def wheel_version(wheel: Path) -> str:
    with zipfile.ZipFile(wheel) as archive:
        metadata = next(name for name in archive.namelist() if name.endswith(".dist-info/METADATA"))
        return Parser().parsestr(archive.read(metadata).decode())["Version"]


def checked_quality_wheel(wheel: Path) -> str:
    """The version `wheel` carries, once it is named as quality's release wheel of that version is."""
    version = wheel_version(wheel)
    if wheel.name != checkout.quality_wheel_name(version):
        raise Refused(f"quality's wheel is {wheel.name}, but its version {version} names {checkout.quality_wheel_name(version)}")
    return version


def requirements_text(locked: Sequence[LockedPackage], wheels: Mapping[str, Path], release: str) -> str:
    """Every locked package on one line with its hashes, the fleet packages by their release download address and the hash
    of their built file, sorted by name."""
    lines: dict[str, str] = {}
    for package in locked:
        if package.git is not None:
            lines[package.name] = _wheel_line(package.name, wheels, release)
        elif package.hashes:
            lines[package.name] = " ".join([package.requirement, *(f"--hash={digest}" for digest in package.hashes)])
        else:
            raise Refused(f"the lock holds no hash for {package.requirement}")
    lines[canonicalize_name(DISTRIBUTION)] = _wheel_line(canonicalize_name(DISTRIBUTION), wheels, release)
    return "".join(f"{lines[name]}\n" for name in sorted(lines))


def _wheel_line(name: str, wheels: Mapping[str, Path], release: str) -> str:
    wheel = wheels.get(name)
    if wheel is None:
        raise Refused(f"no wheel was built for {name}, which the lock takes from git")
    return f"{name} @ {checkout.release_download_address(release, wheel.name)} --hash=sha256:{hashlib.sha256(wheel.read_bytes()).hexdigest()}"


def build_wheel(source: Path, destination: Path, constraints: Path, backends: Sequence[str], scratch: Path) -> Path:
    """The wheel `uv build` makes of `source` into `destination`, built with the pinned backends as wheels only."""
    built = Path(tempfile.mkdtemp(dir=scratch))
    only_wheels = [word for name in backends for word in ("--no-build-package", name)]
    run(["uv", "build", "--wheel", "--out-dir", built, "--build-constraint", constraints, "--require-hashes", *only_wheels, source])
    files = list(built.glob("*.whl"))
    if len(files) != 1:
        raise Refused(f"uv built {len(files)} wheels of {source.name}, not one")
    return Path(shutil.move(files[0], destination / files[0].name))


def fetch_source(pinned: re.Match[str], directory: Path) -> Path:
    """The commit the lock pins of a package from git, checked out in `directory`."""
    run(["git", "init", "--quiet", directory])
    run(["git", "-C", directory, "fetch", "--quiet", "--depth=1", pinned["url"], pinned["commit"]])
    run(["git", "-C", directory, "checkout", "--quiet", "FETCH_HEAD"])
    return directory


def install_from_files(dist: Path, venv: Path, wheels: Mapping[str, Path], release: str, scratch: Path) -> None:
    """The set as a caller installs it, each release address replaced by the file built here."""
    text = (dist / REQUIREMENTS).read_text(encoding="utf-8")
    for wheel in wheels.values():
        text = text.replace(checkout.release_download_address(release, wheel.name), str(wheel))
    from_files = scratch / "requirements-from-files.txt"
    from_files.write_text(text, encoding="utf-8")
    python = venv / "bin" / "python"
    run(["uv", "venv", "--clear", "--no-config", venv])
    run(["uv", "pip", "install", "--python", python, "--no-deps", "--no-build", "--require-hashes", "--no-config", "-r", from_files])
    run(["uv", "pip", "check", "--python", python])


def build(dist: Path, venv: Path) -> None:
    if dist.exists() and any(dist.iterdir()):
        raise Refused(f"{dist} is not empty")
    dist.mkdir(parents=True, exist_ok=True)
    locked = locked_packages(run(RUNTIME_PACKAGES, cwd=ROOT))
    backends = run(BUILD_BACKENDS, cwd=ROOT)
    with tempfile.TemporaryDirectory() as scratch_name:
        scratch = Path(scratch_name)
        constraints = scratch / "build-constraints.txt"
        constraints.write_text(backends, encoding="utf-8")
        names = [package.name for package in locked_packages(backends)]
        wheels = {canonicalize_name(DISTRIBUTION): build_wheel(ROOT, dist, constraints, names, scratch)}
        release = f"v{checked_quality_wheel(wheels[canonicalize_name(DISTRIBUTION)])}"
        for package in locked:
            if (pinned := package.git) is not None:
                wheels[package.name] = build_wheel(fetch_source(pinned, scratch / package.name), dist, constraints, names, scratch)
        (dist / REQUIREMENTS).write_text(requirements_text(locked, wheels, release), encoding="utf-8")
        install_from_files(dist, venv, wheels, release, scratch)
    print("\n".join(sorted(file.name for file in dist.iterdir())))


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Build the release's wheel set into DIST and install it into VENV from the built files.")
    parser.add_argument("dist", type=Path)
    parser.add_argument("--venv", type=Path, required=True)
    parsed = parser.parse_args(arguments)
    try:
        build(parsed.dist.resolve(), parsed.venv.resolve())
    except Refused as refusal:
        print(f"Refused: {refusal}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
