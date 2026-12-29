"""A fake osv-scanner that answers by what each lock lists, so two locks of one tracked name can differ:
`lock_scanner.py TABLE ARGUMENT...`, where TABLE is a JSON object of `<ecosystem> <name> <version>` to the osv records of
that package, a PyPI name canonical. It names each path it read on stderr, as osv-scanner does."""

import json
import re
import sys
import tomllib
from pathlib import Path

from packaging.utils import canonicalize_name

LOCKFILE_ARGUMENT = "--lockfile="


def listed(parse_as: str, text: str) -> list[tuple[str, str, str]]:
    """The ecosystem, name and version of every package the lock text lists."""
    if parse_as == "uv.lock":
        packages = tomllib.loads(text).get("package", [])
        return [("PyPI", package["name"], package["version"]) for package in packages if "registry" in package["source"]]
    if parse_as == "pnpm-lock.yaml":
        return [("npm", name, version) for name, version in re.findall(r"^  (@?[^@\s]+)@([^:\s]+):", text, re.MULTILINE)]
    return [("PyPI", name, version) for name, version in re.findall(r"^([A-Za-z0-9._-]+)==([^\s;]+)", text, re.MULTILINE)]


def reported(ecosystem: str, name: str, version: str, table: dict[str, list[dict]]) -> dict:
    compared = canonicalize_name(name) if ecosystem == "PyPI" else name
    records = table.get(f"{ecosystem} {compared} {version}", [])
    package: dict = {"package": {"name": name, "version": version, "ecosystem": ecosystem}}
    if records:
        package["groups"] = [{"ids": [record["id"]], "aliases": sorted({record["id"], *record["aliases"]})} for record in records]
        package["vulnerabilities"] = records
    return package


def main(table_path: str, arguments: list[str]) -> int:
    table = json.loads(Path(table_path).read_text())
    results = []
    for argument in arguments:
        if argument.startswith(LOCKFILE_ARGUMENT):
            parse_as, _, path = argument.removeprefix(LOCKFILE_ARGUMENT).partition(":")
            sys.stderr.write(f"Scanned {path} file\n")
            packages = [reported(*package, table) for package in listed(parse_as, Path(path).read_text())]
            results.append({"source": {"path": path, "type": "lockfile"}, "packages": packages})
    json.dump({"results": results}, sys.stdout)
    return int(any("vulnerabilities" in package for result in results for package in result["packages"]))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))
