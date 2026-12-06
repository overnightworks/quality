import io
import tarfile
import zipfile
from pathlib import Path

RECORDING_COMMAND = """\
import json, os, sys
from pathlib import Path


def main():
    Path(os.environ["CHILD_RECORD"]).write_text(json.dumps({
        "argv": sys.argv[1:], "guard": os.environ.get("QUALITY_RUN_AT_PIN"), "python": sys.executable,
    }))
"""


def tiny_wheel(directory: Path, *, quality_command: bool = False) -> Path:
    """A wheel that asks for a distribution nothing provides, so installing it without its dependencies is the proof.
    With `quality_command` it also provides a `quality` command that records how it was run in `$CHILD_RECORD`."""
    wheel = directory / "tiny-1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("tiny.py", RECORDING_COMMAND if quality_command else "ANSWER = 1\n")
        archive.writestr("tiny-1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: tiny\nVersion: 1.0\nRequires-Dist: absent-distribution\n")
        archive.writestr("tiny-1.0.dist-info/WHEEL", "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        archive.writestr("tiny-1.0.dist-info/RECORD", "")
        if quality_command:
            archive.writestr("tiny-1.0.dist-info/entry_points.txt", "[console_scripts]\nquality = tiny:main\n")
    return wheel


def sdist_with_local_backend(directory: Path) -> Path:
    """A source distribution whose in-tree build backend needs no network, so building it succeeds offline unless the
    install forbids builds."""
    backend = (
        "import zipfile\n"
        "def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):\n"
        "    name = 'built-1.0-py3-none-any.whl'\n"
        "    with zipfile.ZipFile(wheel_directory + '/' + name, 'w') as archive:\n"
        "        archive.writestr('built.py', 'ANSWER = 1\\n')\n"
        "        archive.writestr('built-1.0.dist-info/METADATA', 'Metadata-Version: 2.1\\nName: built\\nVersion: 1.0\\n')\n"
        "        archive.writestr('built-1.0.dist-info/WHEEL', 'Wheel-Version: 1.0\\nGenerator: test\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n')\n"
        "        archive.writestr('built-1.0.dist-info/RECORD', '')\n"
        "    return name\n"
        "def get_requires_for_build_wheel(config_settings=None):\n"
        "    return []\n"
    )
    files = {
        "built-1.0/pyproject.toml": '[project]\nname = "built"\nversion = "1.0"\n[build-system]\nrequires = []\nbuild-backend = "backend"\nbackend-path = ["."]\n',
        "built-1.0/backend.py": backend,
    }
    source = directory / "built-1.0.tar.gz"
    with tarfile.open(source, "w:gz") as archive:
        for name, text in files.items():
            data = text.encode()
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    return source
