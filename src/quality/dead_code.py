"""The dead-code rule: a production name that no production line uses.

vulture's visitor runs over the trees quality parsed from the production half, with no scan, no repository setting and no
whitelist; `dead_reach` clears what Python, a framework or a declared entry point reads. This is the one module that
imports vulture.
"""

import ast
from collections import defaultdict
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from vulture.core import Vulture

from quality import dead_reach, layout, naming, python_imports, ratchet
from quality.dead_reach import DeadKind
from quality.report import Finding, FindingEvent, RuleResult, Unparsable
from quality.rules import Rule

FIX = "delete it or use it from production code"
SYNTHETIC_MODULE = "module.py"


class _CreditsNothing(Vulture):
    """vulture's visitor whose `__all__` handling credits no name: a listing in `__all__` is no use."""

    def visit_Assign_unused(self, node: ast.Assign) -> None:
        """Nothing: vulture's own visit credits the names of a list or tuple assigned to `__all__`."""


@dataclass(frozen=True, order=True)
class _Unused:
    path: str
    line: int
    name: str
    kind: DeadKind


def check_dead_code(modes: Mapping[str, str], contents: Mapping[str, bytes], pyprojects: Mapping[str, bytes]) -> RuleResult:
    """The production names of `contents` that no production file uses, which `modes` (the index) places among the modules
    of its repository and `pyprojects` name as `[project.scripts]` targets. A file Python cannot parse, or one nested too
    deeply to walk, is `Unparsable`. Findings are sorted by path, line and name; the extent counts the production files."""
    judged = sorted(path for path in contents if ratchet.area_of(path) is ratchet.Area.PRODUCTION)
    trees = {path: _parsed(path, contents[path]) for path in judged}
    unused = sorted(_unused(trees))
    classes = {(item.path, item.line) for item in unused if item.kind is DeadKind.CLASS}
    reach = dead_reach.Reach(trees, layout.module_names(modes), _script_targets(pyprojects), classes)
    findings = [_finding(item) for item in unused if not reach.reached(item.path, item.kind, item.name, item.line)]
    return RuleResult(findings, len(judged), False)


def _finding(item: _Unused) -> Finding:
    return Finding(Rule.DEAD_CODE, item.path, item.line, f"{item.kind.word} {item.name}", FIX, event=FindingEvent.DEAD)


def _too_deep(path: str) -> Unparsable:
    return Unparsable(f"{path} is nested too deeply to read")


def _parsed(path: str, content: bytes) -> ast.Module:
    try:
        return python_imports.parsed(path, content)
    except RecursionError as error:
        raise _too_deep(path) from error
    except ratchet.PARSE_ERRORS as error:
        raise Unparsable(f"{path} is not valid Python ({error})") from error


def _script_targets(pyprojects: Mapping[str, bytes]) -> Collection[naming.Target]:
    return {
        script.target
        for path, content in pyprojects.items()
        for script in naming.scripts(naming.parsed_pyproject(path, content))
        if script.target is not None
    }


def _unused(trees: Mapping[str, ast.Module]) -> list[_Unused]:
    """vulture's report over `trees`, each file under a synthetic rooted name, so neither where the checkout lies nor a
    `test*` folder or file name makes vulture take a production file for a test; only its `__init__.py` import convention
    stays."""
    vulture = _CreditsNothing()
    vulture.noqa_lines = defaultdict(set)
    paths: dict[Path, str] = {}
    for index, (path, tree) in enumerate(trees.items()):
        is_package = PurePosixPath(path).name == layout.INIT_FILE
        vulture.filename = Path("/", str(index), layout.INIT_FILE if is_package else SYNTHETIC_MODULE)
        paths[vulture.filename] = path
        try:
            vulture.visit(tree)
        except RecursionError as error:
            raise _too_deep(path) from error
    return [_Unused(paths[item.filename], item.first_lineno, item.name, DeadKind(item.typ)) for item in vulture.get_unused_code()]
