"""The release's wheel set: a wheel of quality and of each fleet package `uv.lock` takes from git, and a `requirements.txt`
that names every runtime package of the lock with its hashes and those wheels by their release download address.

    uv run --isolated --no-project python scripts/build_wheel_set.py dist --venv "$RUNNER_TEMP/wheel-set"

`release.yml`'s build job and CI's `tests` job both run it at the commit under test. The script uses only the standard
library and runs in an empty environment, so the job that writes `dist` never syncs the project, which would build
quality, design and logline with backends fetched without a hash. Every wheel is built by `uv build` with the backends
`uv.lock` pins by hash as its only build requirements (`--build-constraint` with `--require-hashes`), so a backend the lock
does not pin, or one that a package's `build-system` does not accept, stops the build. The set is then installed into
`--venv` from the built files, exactly as a caller installs it with each release address replaced by its file, and
`uv pip check` judges the result. What only quality's code knows, its wheel's file name, the release download address and the name of `requirements.txt`,
is asked of the quality installed in that environment, and `requirements.txt` is written with the answers. `dist` must be
absent or empty; the version is the one the built quality wheel carries, so a tagged checkout builds the tag's release.
Exit 0 builds the set; a refusal prints `Refused:` with the command that failed, leaves `dist` as it found it and exits 1.
"""

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from email.message import Message
from email.parser import Parser
from pathlib import Path

ROOT = Path(__file__).parents[1]
LOCK_EXPORT = ("uv", "export", "--locked", "--no-emit-project", "--no-header", "--no-annotate", "--format", "requirements-txt")
RUNTIME_PACKAGES = (*LOCK_EXPORT, "--no-dev")
BUILD_BACKENDS = (*LOCK_EXPORT, "--only-group", "build")
GIT_REQUIREMENT = re.compile(r"(?P<name>\S+) @ git\+(?P<url>\S+)@(?P<commit>[0-9a-f]{40})")
HASH = re.compile(r"--hash=(sha256:[0-9a-f]{64})")
ASK_THE_SET = (
    "import sys; from quality import checkout; answer = getattr(checkout, sys.argv[1]); "
    "print(answer(*sys.argv[2:]) if callable(answer) else answer)"
)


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


def canonical(name: str) -> str:
    """The name as PEP 503 normalises it; the script runs in an empty environment and cannot import quality's normaliser."""
    return re.sub(r"[-_.]+", "-", name).lower()


def run(command: Sequence[str | Path], cwd: Path | None = None) -> str:
    """The standard output of `command`; a command that does not exit 0 is a refusal with its own words."""
    words = [str(word) for word in command]
    try:
        done = subprocess.run(words, cwd=cwd, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        raise Refused(f"`{words[0]}` is not on PATH") from None
    if done.returncode != 0:
        raise Refused(f"`{' '.join(words)}` exited {done.returncode}: {done.stderr.strip() or done.stdout.strip()}")
    return done.stdout


def locked_packages(export: str) -> list[LockedPackage]:
    logical_lines = export.replace("\\\n", " ").splitlines()
    return [
        LockedPackage(
            canonical(re.split(r"[\s=<>!~@;\[]", line)[0]), line.split(" --hash=")[0].strip(), tuple(HASH.findall(line))
        )
        for line in logical_lines
        if line.strip()
    ]


def wheel_metadata(wheel: Path) -> Message:
    with zipfile.ZipFile(wheel) as archive:
        metadata = next(name for name in archive.namelist() if name.endswith(".dist-info/METADATA"))
        return Parser().parsestr(archive.read(metadata).decode())


def ask_the_set(python: Path, function: str, *arguments: str) -> str:
    """The answer of `quality.checkout.<function>`, or the value of `quality.checkout.<function>` where it is no function,
    from the quality installed in `python`'s environment: the one owner of quality's wheel file name, the release download
    address and the name of the set's requirements file."""
    return run([python, "-I", "-c", ASK_THE_SET, function, *arguments]).strip()


def check_quality_wheel(python: Path, wheel: Path, version: str) -> None:
    named = ask_the_set(python, "quality_wheel_name", version)
    if wheel.name != named:
        raise Refused(f"quality's wheel is {wheel.name}, but its version {version} names {named}")


def release_address(python: Path, release: str) -> Callable[[Path], str]:
    return lambda wheel: ask_the_set(python, "release_download_address", release, wheel.name)


def requirements_text(locked: Sequence[LockedPackage], wheels: Mapping[str, Path], address: Callable[[Path], str]) -> str:
    """Every locked package on one line with its hashes, each built wheel at its `address` with the hash of its file,
    sorted by name. A package the lock takes from git is written by its wheel."""
    lines: dict[str, str] = {}
    for package in locked:
        if package.git is not None:
            if package.name not in wheels:
                raise Refused(f"no wheel was built for {package.name}, which the lock takes from git")
        elif package.hashes:
            lines[package.name] = " ".join([package.requirement, *(f"--hash={digest}" for digest in package.hashes)])
        else:
            raise Refused(f"the lock holds no hash for {package.requirement}")
    for name, wheel in wheels.items():
        lines[name] = f"{name} @ {address(wheel)} --hash=sha256:{hashlib.sha256(wheel.read_bytes()).hexdigest()}"
    return "".join(f"{lines[name]}\n" for name in sorted(lines))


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


def install_from_files(venv: Path, locked: Sequence[LockedPackage], wheels: Mapping[str, Path], scratch: Path) -> Path:
    """The set as a caller installs it, each release address replaced by the file built here; the python of `venv`."""
    from_files = scratch / "requirements-from-files.txt"
    from_files.write_text(requirements_text(locked, wheels, str), encoding="utf-8")
    python = venv / "bin" / "python"
    run(["uv", "venv", "--clear", "--no-config", venv])
    run(["uv", "pip", "install", "--python", python, "--no-deps", "--no-build", "--require-hashes", "--no-config", "-r", from_files])
    run(["uv", "pip", "check", "--python", python])
    return python


def build(dist: Path, venv: Path) -> None:
    if dist.exists() and any(dist.iterdir()):
        raise Refused(f"{dist} is not empty")
    locked = locked_packages(run(RUNTIME_PACKAGES, cwd=ROOT))
    backends = run(BUILD_BACKENDS, cwd=ROOT)
    created = not dist.exists()
    dist.mkdir(parents=True, exist_ok=True)
    try:
        build_into(dist, venv, locked, backends)
    except Refused:
        for file in dist.iterdir():
            file.unlink()
        if created:
            dist.rmdir()
        raise
    print("\n".join(sorted(file.name for file in dist.iterdir())))


def build_into(dist: Path, venv: Path, locked: Sequence[LockedPackage], backends: str) -> None:
    with tempfile.TemporaryDirectory() as scratch_name:
        scratch = Path(scratch_name)
        constraints = scratch / "build-constraints.txt"
        constraints.write_text(backends, encoding="utf-8")
        names = [package.name for package in locked_packages(backends)]
        quality_wheel = build_wheel(ROOT, dist, constraints, names, scratch)
        quality_metadata = wheel_metadata(quality_wheel)
        wheels = {canonical(quality_metadata["Name"]): quality_wheel}
        for package in locked:
            if (pinned := package.git) is not None:
                wheels[package.name] = build_wheel(fetch_source(pinned, scratch / package.name), dist, constraints, names, scratch)
        python = install_from_files(venv, locked, wheels, scratch)
        release = f"v{quality_metadata['Version']}"
        check_quality_wheel(python, quality_wheel, quality_metadata["Version"])
        (dist / ask_the_set(python, "WHEEL_SET_REQUIREMENTS")).write_text(requirements_text(locked, wheels, release_address(python, release)), encoding="utf-8")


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
