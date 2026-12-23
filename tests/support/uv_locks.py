"""The uv.lock a test hands to a rule that reads locked packages and their sources."""


def lock_of(sources: dict[str, str]) -> str:
    """A uv.lock of the packages, each named with its source (a TOML inline table body)."""
    packages = "".join(f'\n[[package]]\nname = "{name}"\nversion = "0.2.1"\nsource = {{ {source} }}\n' for name, source in sources.items())
    return f"version = 1\n{packages}"
