from pathlib import Path

A, B, C = "tests/test_a.py", "tests/test_b.py", "tests/test_c.py"


def joined(*sources: str) -> str:
    return "\n\n".join(sources)


def twin_test(name: str, literal: object = 1, passes: int = 3, decorator: str = "") -> str:
    """A test of `9 + passes` tokens once names are kept and literals folded.

    `arguments` (1), `Assign` (1), `Name`, `ID` (2), `Call` (1), `Name`, `ID` (2), `Constant`, `S` or `N` (2), each `pass` 1.
    The default is 12, the floor of a test twin.
    """
    return f"{decorator}def {name}():\n    result = run({literal!r})\n" + "    pass\n" * passes


def helper(name: str, literal: object = 1, passes: int = 1) -> str:
    """A helper of `7 + passes` tokens: `arguments` (1), `Return` (1), `Call` (1), `Name`, `ID` (2), `Constant`, `S` or `N` (2),
    each `pass` 1. The default is 8, the floor of a copied helper."""
    return f"def {name}():\n" + "    pass\n" * passes + f"    return run({literal!r})\n"


TWO_TWINS = joined(twin_test("test_a", 1), twin_test("test_b", 2))
THREE_TWINS = joined(twin_test("test_a", 1), twin_test("test_b", 2), twin_test("test_c", 3))


def deleted_from_disk(repo: Path, *names: str) -> None:
    """Remove the named tracked files from the working tree and leave them in the index."""
    for name in names:
        (repo / name).unlink()
