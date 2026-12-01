"""A baseline a test holds as `quality check --fix` would write it."""

from quality.baseline_file import (
    Baseline,
    ClonePair,
    JobMinutes,
    Place,
    SizeEntries,
    TwinKey,
    load_baseline,
    render_baseline,
)


def rendered(tables: str) -> str:
    """`tables` as the rendering of the ceiling they hold: header, order and quoting as the fix writes them."""
    return render_baseline(load_baseline(tables))


def rendered_with_clones(tables: str) -> str:
    """`tables` and an empty `[clones]` table as the rendering of the ceiling they hold."""
    return rendered(tables + "\n[clones]\n")


def ceiling(
    size: SizeEntries,
    clones: frozenset[ClonePair] | None = None,
    job_minutes: JobMinutes | None = None,
    spec_citations: frozenset[str] | None = None,
    adapter_imports: dict[str, int] | None = None,
    test_twins: dict[TwinKey, int] | None = None,
) -> Baseline:
    """The baseline a test holds, every table named by keyword so a table the test leaves out is absent."""
    return Baseline(size, clones, job_minutes, spec_citations, adapter_imports, test_twins)


SIZE_AND_CLONES = "[file_lines]\n\n[clones]\n"


def spec_table(*identifiers: str) -> str:
    """The `[spec_citations]` table, as TOML text, that holds `identifiers` as uncited."""
    listed = "".join(f'"{identifier}", ' for identifier in identifiers)
    return f"[spec_citations]\nuncited = [{listed}]\n"


def adapter_table(counts: dict[str, int]) -> str:
    """The `[adapter_imports]` table, as TOML text, that holds `counts` of marked modules per directory."""
    return "[adapter_imports]\n" + "".join(f'"{directory}" = {count}\n' for directory, count in counts.items())


def twin_table(counts: dict[str, dict[str, int]]) -> str:
    """The `[test_twins]` table, as TOML text, that holds `counts` (`twins` and `helpers` per test file); `{}` is its
    header alone."""
    lines = "".join(
        f'"{path}" = {{ {", ".join(f"{kind} = {count}" for kind, count in held.items())} }}\n' for path, held in counts.items()
    )
    return f"[test_twins]\n{lines}"


def held_twin_baseline(counts: dict[str, dict[str, int]]) -> str:
    """The rendered baseline file that holds the size and clone tables and `counts` as its `[test_twins]` table."""
    return rendered(SIZE_AND_CLONES + twin_table(counts))


def holding_spec_ids(*identifiers: str) -> str:
    """The rendered baseline of a repository whose `[spec_citations]` table holds `identifiers` as uncited."""
    return rendered(f"[file_lines]\n\n[clones]\n\n{spec_table(*identifiers)}")


# Every state of the baseline a report-only debt rule must leave as it is; None is no baseline file.
DEBT_BASELINE_STATES = {
    "a baseline held": render_baseline(ceiling({}, frozenset())),
    "no baseline": None,
    "a baseline without clones": render_baseline(ceiling({})),
    "a red area": render_baseline(ceiling({}, frozenset({ClonePair.of(Place("tests/a.py", "x"), Place("tests/b.py", "y"))}))),
    "a baseline that cannot be read": "[size\n",
}


# A baseline a merge left with its conflict markers: no parser reads it, and it names no table.
CONFLICT_MARKERS = b"[file_lines]\n<<<<<<< ours\n\"a.py\" = 900\n=======\n\"a.py\" = 800\n>>>>>>> theirs\n"
