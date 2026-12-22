"""The local name an import alias binds, for every reader of an import, in the syntax tree or in a statement read off it."""


def local_name(name: str, asname: str | None) -> str:
    """The alias when there is one, else the first part of the imported name: `import a.b` binds `a`."""
    return asname or name.partition(".")[0]
