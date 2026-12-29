"""The pnpm-lock.yaml a test hands to a rule that reads locked packages and their addresses."""


def release_entry(repository: str, tag: str, package: str) -> str:
    """The entry `<name>@<address>` of the package pnpm locks at its release tarball of `tag` in the fleet repository."""
    archive = f"{package}-{tag.removeprefix('v')}.tgz"
    return f"{package}@https://github.com/overnightworks/{repository}/releases/download/{tag}/{archive}"


def pnpm_lock_of(*entries: str, version: str | None = "9.0") -> str:
    """A pnpm-lock.yaml of the entries, each `<name>@<address>` as pnpm writes it under `packages:`, at the
    `lockfileVersion` or with none."""
    header = "" if version is None else f"lockfileVersion: '{version}'\n"
    packages = "".join(f"\n  {entry}:\n    resolution: {{integrity: sha512-x}}\n" for entry in entries)
    return f"{header}\npackages:\n{packages}"
