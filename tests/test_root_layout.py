"""The root-layout rule: every root entry on quality's base list, accepted by its case or declared with a reason."""

import re
import subprocess

import pytest

from quality.config_allowances import ROOT_ALLOWANCE_EXAMPLE
from quality.config_entries import CONFIG_PATH
from quality.output import FIX_LABEL, Glyph
from quality.report import FindingEvent
from quality.root_layout import ROOT_BASE_DIRECTORIES, ROOT_BASE_ENTRIES, ROOT_BASE_FILES, ROOT_CASES
from quality.rules import Rule
from tests.support.allowances import RULED, RULING
from tests.support.check import check_output, copy_block, env_row_stands, finding_rows, rows_of, rule_findings
from tests.support.config_refusals import DATE_NEED, ENDS_NEED, KNOWN_KEYS, ONE_LINE_NEED, ROOT_KEYS_NEED
from tests.support.git_repositories import put
from tests.support.layout import (
    CONTROL_CHARACTERS,
    assert_fix_names_what_a_declaration_needs,
    assert_prints_as_kind,
    assert_prints_escaped_row,
    assert_row_is_kind,
    red,
    root_declaring,
    rule_ids_in,
)
from tests.support.merge import ONE_JOB
from tests.support.verdict import ONLY_DECLARED, declared, viewed

pytestmark = pytest.mark.integration

CONFIG = "quality/config.toml"
GUIDANCE = {"HEART.md": "# guidance\n"}


def test_two_strays_are_two_findings_and_a_directory_counts_once(build_repo, capsys):
    """ROOT-1, ROOT-2."""
    repo = build_repo({**GUIDANCE, "notes.txt": "x", "misc/a.py": "x", "misc/b.py": "x"})
    code = check_output(capsys, repo)[0]
    assert (code, red(repo, Rule.ROOT_LAYOUT)) == (1, ["misc/", "notes.txt"])


def test_an_untracked_file_is_green_until_it_is_added(build_repo):
    """ROOT-6."""
    repo = build_repo(GUIDANCE)
    (repo / "scratch.png").write_text("x")
    assert red(repo, Rule.ROOT_LAYOUT) == []
    subprocess.run(["git", "-C", str(repo), "add", "--", "scratch.png"], check=True)
    assert red(repo, Rule.ROOT_LAYOUT) == ["scratch.png"]


def test_every_base_list_entry_is_green_without_a_config(build_repo):
    """ROOT-1, ROOT-7."""
    files = {name: "x" for name in ROOT_BASE_FILES}
    files |= {"CLAUDE.md": "@AGENTS.md\n", "AGENTS.md": "# guidance\n", "compose.yaml": "services: {}\n"}
    files |= {"compose.yml": "services: {}\n", "docker-compose.yaml": "services: {}\n", "docker-compose.yml": "services: {}\n"}
    files |= {f"{directory}f": "x" for directory in ROOT_BASE_DIRECTORIES}
    assert red(build_repo(files), Rule.ROOT_LAYOUT) == []


PROJECTS_CONDITION = "holds folders and each holds a package.json or pyproject.toml"
PLUGINS_CONDITION = "holds folders and each holds a .claude-plugin/plugin.json or .codex-plugin/plugin.json"
FLUX_CONDITION = "clusters/<name>/flux-system/"
DOCKER_CONDITION = next(case.condition.sentence for case in ROOT_CASES if case.entry == "docker/")


def unlisted_facts(repo) -> dict[str, str]:
    """The root-layout rule's finding facts by entry, each one an `unlisted` finding."""
    findings = rule_findings(repo, Rule.ROOT_LAYOUT)
    assert {finding.event for finding in findings} <= {FindingEvent.UNLISTED}
    return {finding.path: finding.fact for finding in findings}


ROOT = f"{CONFIG_PATH} [[root.allow]]"
ROOT_NAME_NEED = "entry as one name directly in the root, a directory with a trailing /, not a path"


@pytest.mark.parametrize(
    "entry",
    ["a/b", "/", ".", "..", ".git", "./", "", " ", "src/pkg/", "/abs"],
    ids=["inner slash", "slash only", "dot", "dot dot", "dot git", "dot slash", "empty", "blank", "deeper path", "leading slash"],
)
def test_an_invalid_declaration_cannot_be_judged_and_shows_an_example(build_repo, capsys, entry):
    """ROOT-15, REFUSAL-24."""
    repo = build_repo({**GUIDANCE, CONFIG: root_declaring(entry)})
    code, output = check_output(capsys, repo)
    assert code == 2
    assert f"{ROOT} entry 1 needs {ROOT_NAME_NEED}" in output
    assert output.count(copy_block(ROOT_ALLOWANCE_EXAMPLE)) == 1


@pytest.mark.parametrize(
    ("config", "fact"),
    [
        ('[[root.allow]]\nentry = "x/"\nreason = "two\\nlines"\nends = "#2"\n', f"{ROOT} entry 1 needs {ONE_LINE_NEED}"),
        ('[[root.allow]]\nentry = "x/"\nreason = "r"\nends = "#2"\nextra = 1\n', f"{ROOT} entry 1 needs {ROOT_KEYS_NEED}"),
        ('[[root.allow]]\nentry = "x/"\n', f"{ROOT} entry 1 needs {ROOT_KEYS_NEED}"),
        ('[[root.allow]]\nentry = "x/"\nreason = "r"\n', f"{ROOT} entry 1 needs {ENDS_NEED}"),
        ('[[root.allow]]\nentry = "x/"\nreason = "r"\nends = "#2"\nitem = "#3"\n', f"{ROOT} entry 1 needs {DATE_NEED}"),
        ('[[root.allow]]\nentry = 3\nreason = "r"\nends = "#2"\n', f"{ROOT} entry 1 needs {ROOT_NAME_NEED}"),
        ("[root]\nignore = []\n", f"{CONFIG_PATH} has unknown key ignore - {KNOWN_KEYS}"),
        ('[root]\nallow = "x"\n', f"{CONFIG_PATH} needs [[root.allow]] as an array of tables"),
    ],
    ids=[
        "multi-line reason", "unknown key", "no reason", "no ends", "an item without a date", "entry not text", "unknown table key",
        "allow not a list",
    ],
)
def test_a_malformed_root_table_cannot_be_judged(build_repo, capsys, config, fact):
    """ROOT-15, REFUSAL-24."""
    code, output = check_output(capsys, build_repo({**GUIDANCE, CONFIG: config}))
    assert code == 2
    assert fact in output
    assert output.count(copy_block(ROOT_ALLOWANCE_EXAMPLE)) == 1


def test_a_declared_collecting_directory_is_green(build_repo):
    """ROOT-1, ROOT-8."""
    repo = build_repo({**GUIDANCE, "misc/a.py": "x", CONFIG: root_declaring("misc/")})
    assert red(repo, Rule.ROOT_LAYOUT) == []


def test_a_wrongly_cased_name_is_unlisted_and_its_fact_names_the_base_list_spelling(build_repo):
    """ROOT-3, ROOT-11."""
    repo = build_repo({**GUIDANCE, "readme.md": "x", "SRC/a.py": "x"})
    found = {finding.path: finding for finding in rule_findings(repo, Rule.ROOT_LAYOUT)}
    assert {path: finding.event for path, finding in found.items()} == dict.fromkeys(["SRC/", "readme.md"], FindingEvent.UNLISTED)
    spelling = {path: next(entry for entry in ROOT_BASE_ENTRIES if entry.casefold() == path.casefold()) for path in found}
    assert [spelling[path] in found[path].fact for path in found] == [True, True]
    assert [spelling[path] in found[other].fact for path, other in (("SRC/", "readme.md"), ("readme.md", "SRC/"))] == [False, False]


def test_a_file_named_like_an_allowed_directory_is_red(build_repo):
    """ROOT-4."""
    repo = build_repo({**GUIDANCE, "src": "x"})
    assert red(repo, Rule.ROOT_LAYOUT) == ["src"]


def test_a_root_symlink_counts_by_its_own_name(build_repo):
    """ROOT-5."""
    repo = build_repo(GUIDANCE)
    (repo / "latest").symlink_to("HEART.md")
    subprocess.run(["git", "-C", str(repo), "add", "--", "latest"], check=True)
    assert red(repo, Rule.ROOT_LAYOUT) == ["latest"]


def test_the_same_entry_declared_twice_cannot_be_judged_and_is_named(build_repo, capsys):
    """ROOT-15, REFUSAL-24."""
    repo = build_repo({**GUIDANCE, "plans/a.md": "x", CONFIG: root_declaring("plans/") + root_declaring("plans/", "again")})
    code, output = check_output(capsys, repo)
    assert code == 2
    assert f'{ROOT} declares entry = "plans/" twice; one entry per root entry' in output
    assert output.count(copy_block(ROOT_ALLOWANCE_EXAMPLE)) == 1


@pytest.mark.parametrize(("character", "escaped"), CONTROL_CHARACTERS)
def test_a_name_with_a_control_or_format_character_prints_escaped(build_repo, capsys, character, escaped):
    """MASK-2, MASK-6, MASK-7."""
    assert_prints_escaped_row(capsys, build_repo, Rule.ROOT_LAYOUT, character, escaped)


def test_no_key_of_the_root_table_switches_the_rule_off(build_repo, capsys):
    """ROOT-17."""
    repo = build_repo({**GUIDANCE, "notes.txt": "x", CONFIG: ONE_JOB + "[root]\nenabled = false\n"})
    assert check_output(capsys, repo)[0] == 2


def test_the_rule_is_on_in_a_repository_without_a_config(build_repo, capsys):
    """ROOT-17."""
    repo = build_repo({**GUIDANCE, "notes.txt": "x"})
    code = check_output(capsys, repo)[0]
    assert (code, red(repo, Rule.ROOT_LAYOUT)) == (1, ["notes.txt"])


def test_a_declared_entry_that_needs_it_is_green_and_a_base_list_entry_declared_is_unused(build_repo, capsys):
    """ROOT-8, ROOT-10."""
    repo = build_repo({**GUIDANCE, "notes.txt": "x", CONFIG: root_declaring("notes.txt") + root_declaring("HEART.md")})
    (finding,) = rule_findings(repo, Rule.ROOT_LAYOUT)
    assert (finding.path, finding.event, finding.fact) == ("HEART.md", FindingEvent.UNUSED, "on quality's base list")
    assert finding.fix == f"delete its [[root.allow]] entry from {CONFIG_PATH}"
    assert_prints_as_kind(capsys, repo, Rule.ROOT_LAYOUT, FindingEvent.UNUSED)


def test_a_declaration_matching_no_tracked_entry_is_red_and_names_it(build_repo, capsys):
    """ROOT-9, ROOT-13."""
    repo = build_repo({**GUIDANCE, CONFIG: root_declaring("plans/")})
    code = check_output(capsys, repo)[0]
    assert (code, red(repo, Rule.ROOT_LAYOUT)) == (1, ["plans/"])
    assert_prints_as_kind(capsys, repo, Rule.ROOT_LAYOUT, FindingEvent.UNUSED)


def test_a_directory_declared_without_its_slash_is_told_the_slash_is_what_is_tracked(build_repo, capsys):
    """ROOT-13."""
    repo = build_repo({**GUIDANCE, "frontend/a.js": "x", CONFIG: root_declaring("frontend")})
    stale = next(finding for finding in rule_findings(repo, Rule.ROOT_LAYOUT) if finding.event is FindingEvent.UNUSED)
    assert_row_is_kind(check_output(capsys, repo)[1], stale, FindingEvent.UNUSED, "frontend/")


def test_a_finding_names_the_entry_and_both_ways_out_without_a_local_path(build_repo, capsys):
    """ROOT-11, ROOT-12: the fix names what a declaration needs."""
    repo = build_repo({**GUIDANCE, "notes.txt": "x"})
    finding = assert_prints_as_kind(capsys, repo, Rule.ROOT_LAYOUT, FindingEvent.UNLISTED)
    assert_fix_names_what_a_declaration_needs(finding.fix)
    assert (finding.path, str(repo) in f"{finding.fact} {finding.fix}") == ("notes.txt", False)
    assert rule_ids_in(finding.fix) == set()
    put(repo / CONFIG, ONE_JOB + root_declaring(finding.path))
    assert red(repo, Rule.ROOT_LAYOUT) == []


def test_removing_a_declaration_makes_the_entry_red(build_repo):
    """ROOT-8."""
    repo = build_repo({**GUIDANCE, "misc/a.py": "x", CONFIG: root_declaring("misc/")})
    assert red(repo, Rule.ROOT_LAYOUT) == []
    put(repo / CONFIG, None)
    assert red(repo, Rule.ROOT_LAYOUT) == ["misc/"]


def test_moving_an_entry_without_its_declaration_leaves_the_declaration_red(build_repo):
    """ROOT-9."""
    repo = build_repo({**GUIDANCE, "docs/misc/a.py": "x", CONFIG: root_declaring("misc/")})
    assert red(repo, Rule.ROOT_LAYOUT) == ["misc/"]


def test_the_rule_writes_nothing_and_prints_no_command(build_repo, capsys):
    """ROOT-12, ROOT-16."""
    repo = build_repo({**GUIDANCE, "notes.txt": "x"})
    before = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, check=True).stdout
    output = check_output(capsys, repo)[1]
    after = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, check=True).stdout
    assert (before, after) == (b"", b"")
    assert ["git " in row.fix for finding in rule_findings(repo, Rule.ROOT_LAYOUT) for row in rows_of(output, finding)] == [False]


def test_a_tracked_env_file_is_red_under_env_file_and_under_root_layout(build_repo, capsys):
    """ROOT-1, ENV-1."""
    repo = build_repo({**GUIDANCE, ".env": "A=1\n"})
    assert (red(repo, Rule.ROOT_LAYOUT), env_row_stands(check_output(capsys, repo)[1])) == ([".env"], True)


def test_a_hundred_strays_print_a_hundred_sorted_findings(build_repo, capsys):
    """ROOT-14."""
    names = [f"stray{number:03d}.txt" for number in range(100)]
    repo = build_repo({**GUIDANCE, **{name: "x" for name in reversed(names)}})
    output = check_output(capsys, repo)[1]
    printed = [match[0] for line in output.splitlines() if Glyph.NEEDS_YOU in line and (match := re.search(r"stray\d{3}\.txt", line))]
    rows = [row for name in names for row in finding_rows(output, name)]
    assert (red(repo, Rule.ROOT_LAYOUT), printed, len(rows), [row.fix_follows for row in rows]) == (names, names, 100, [False] * 99 + [True])
    assert output.count(f" {FIX_LABEL} {rule_findings(repo, Rule.ROOT_LAYOUT)[0].fix}") == 1


@pytest.mark.parametrize("ruled", [True, False], ids=["with its ruling", "without a ruling"])
def test_an_added_declaration_is_a_loosening_at_the_verdict(pull_request, capsys, ruled):
    """ROOT-22, VERDICT-76: a pull request that adds a declaration is red; with the ruling written on it only the
    door lands it, without it nothing does."""
    repo, commit_base = pull_request
    commit_base(None, ONE_JOB)
    put(repo / CONFIG, ONE_JOB + root_declaring("frontend/", ruling=RULING if ruled else None))
    what = "root allowance adds frontend/ until #2"
    expected = [declared(what, RULED), ONLY_DECLARED] if ruled else [f"    ! {what}", "! red"]
    commit_base.merge()
    assert viewed(repo, capsys) == (1, expected)


@pytest.mark.parametrize(
    "files",
    [
        {"frontend/package.json": "{}"},
        {"packages/client/pyproject.toml": "x", "packages/web/package.json": "{}"},
        {"legal/datenschutz.html": "x", "legal/nutzungsbedingungen.html": "x"},
        {"clusters/pc/flux-system/gotk-sync.yaml": "x", "apps/x.yaml": "x", "infrastructure/y.yaml": "x"},
        {"packages/a/pyproject.toml": "x", "packages/README.md": "x"},
        {"plugins/atelier/.claude-plugin/plugin.json": "{}", "plugins/atelier/.codex-plugin/plugin.json": "{}"},
        {"plugins/a/.claude-plugin/plugin.json": "{}", "plugins/b/.codex-plugin/plugin.json": "{}"},
        {"src/frontend/package.json": "{}"},
        {f"docker/{name}.Dockerfile": "x" for name in ("build", "lint", "test")},
        {
            "Dockerfile": "x",
            "docker/music-worker.Dockerfile": "x",
            "docker/docker-compose.test.yml": "x",
            "docker/scripts/start.sh": "x",
        },
    ],
    ids=[
        "frontend with its package.json",
        "packages of two projects",
        "legal with its privacy page",
        "the three Flux directories",
        "packages with a project and a file beside it",
        "a plugin with both hosts' manifests",
        "plugins each with the manifest of one host",
        "frontend below the root",
        "docker with three named Dockerfiles and no root Dockerfile",
        "docker with a named Dockerfile, a compose file and a script beside a root Dockerfile",
    ],
)
def test_a_directory_whose_case_condition_is_met_is_green_without_a_declaration(build_repo, files):
    """ROOT-1, ROOT-18, ROOT-19, ROOT-20, ROOT-21, ROOT-23, ROOT-24."""
    assert red(build_repo({**GUIDANCE, **files}), Rule.ROOT_LAYOUT) == []


@pytest.mark.parametrize(
    ("files", "facts"),
    [
        ({"frontend/index.html": "x"}, {"frontend/": "frontend/package.json"}),
        ({"frontend/Package.json": "{}"}, {"frontend/": "frontend/package.json"}),
        ({"frontend/app/package.json": "{}"}, {"frontend/": "frontend/package.json"}),
        ({"legal/impressum.html": "x"}, {"legal/": "legal/datenschutz.html"}),
        ({"providers/a/pyproject.toml": "x", "providers/b/readme.md": "x"}, {"providers/": PROJECTS_CONDITION}),
        ({"packages/readme.md": "x"}, {"packages/": PROJECTS_CONDITION}),
        (
            {"plugins/a/.claude-plugin/plugin.json": "{}", "plugins/b/skills/x/SKILL.md": "x"},
            {"plugins/": PLUGINS_CONDITION},
        ),
        ({"plugins/a/skills/x/SKILL.md": "x"}, {"plugins/": PLUGINS_CONDITION}),
        ({"plugins/a/plugin.json": "{}"}, {"plugins/": PLUGINS_CONDITION}),
        ({"plugins/a/pyproject.toml": "x"}, {"plugins/": PLUGINS_CONDITION}),
        ({"packages/a/.claude-plugin/plugin.json": "{}"}, {"packages/": PROJECTS_CONDITION}),
        (
            {"apps/x.yaml": "x", "infrastructure/y.yaml": "x"},
            {"apps/": FLUX_CONDITION, "infrastructure/": FLUX_CONDITION},
        ),
        ({"clusters/pc/apps.yaml": "x"}, {"clusters/": FLUX_CONDITION}),
        ({"apps/x/flux-system/y.yaml": "x"}, {"apps/": FLUX_CONDITION}),
        ({"clusters/pc/flux-system": "x"}, {"clusters/": FLUX_CONDITION}),
        ({"Dockerfile": "x", "docker/app.toml": "x"}, {"docker/": DOCKER_CONDITION}),
        ({"docker/images/app.Dockerfile": "x"}, {"docker/": DOCKER_CONDITION}),
        ({"docker/app.Dockerfile.bak": "x"}, {"docker/": DOCKER_CONDITION}),
        ({"docker/.Dockerfile": "x"}, {"docker/": DOCKER_CONDITION}),
        ({"docker/app.dockerfile": "x"}, {"docker/": DOCKER_CONDITION}),
        ({"app.Dockerfile": "x", "docker/app.toml": "x"}, {"docker/": DOCKER_CONDITION, "app.Dockerfile": ""}),
    ],
    ids=[
        "frontend without a package.json",
        "frontend with a wrongly cased package.json",
        "frontend whose package.json lies deeper",
        "legal without the privacy page",
        "providers with a folder that is no project",
        "packages with files only directly inside",
        "plugins with a folder that holds no manifest beside one that does",
        "plugins with no manifest at all",
        "plugins whose plugin.json lies at the plugin's own root",
        "plugins holding a project manifest",
        "packages holding a plugin manifest",
        "apps and infrastructure without clusters",
        "clusters without flux-system",
        "flux-system below another root directory than clusters",
        "a file named flux-system directly in a cluster",
        "docker with a root Dockerfile and no Dockerfile in it",
        "docker whose only Dockerfile lies in a subfolder",
        "docker whose only file merely begins with a Dockerfile name",
        "docker whose only Dockerfile has no name",
        "docker whose only Dockerfile is spelled in lower case",
        "docker beside a named Dockerfile at the root",
    ],
)
def test_a_directory_whose_case_condition_fails_is_unlisted_and_its_fact_names_the_condition(build_repo, files, facts):
    """ROOT-3, ROOT-11, ROOT-18, ROOT-19, ROOT-20, ROOT-21, ROOT-23, ROOT-24."""
    found = unlisted_facts(build_repo({**GUIDANCE, **files}))
    assert {entry: condition in found[entry] for entry, condition in facts.items()} == dict.fromkeys(facts, True)
    assert set(found) == set(facts)


@pytest.mark.parametrize(
    "files",
    [{"Frontend/package.json": "{}"}, {"Frontend/index.html": "x", "frontend/package.json": "{}"}],
    ids=["its condition fails too", "its condition is met by the exactly spelled entry"],
)
def test_a_case_directory_in_another_case_names_its_case_spelling_and_condition(build_repo, files):
    """ROOT-3, ROOT-11, ROOT-18."""
    found = unlisted_facts(build_repo({**GUIDANCE, **files}))
    fact = found["Frontend/"]
    hint = "its case spells it frontend/"
    assert (list(found), hint in fact, "the list spells" in fact, fact.index(hint) < fact.index("frontend/package.json")) == (
        ["Frontend/"], True, False, True,
    )


def test_a_root_symlink_named_like_a_case_directory_is_a_file_entry_and_unlisted(build_repo):
    """ROOT-4, ROOT-5, ROOT-18."""
    repo = build_repo({**GUIDANCE, "frontend/package.json": "{}"})
    subprocess.run(["git", "-C", str(repo), "rm", "-rq", "--", "frontend"], check=True)
    (repo / "frontend").symlink_to("HEART.md")
    subprocess.run(["git", "-C", str(repo), "add", "--", "frontend"], check=True)
    facts = unlisted_facts(repo)
    assert (list(facts), "accepted where" in facts["frontend"]) == (["frontend"], False)


@pytest.mark.parametrize(
    ("entry", "files"),
    [
        ("frontend/", {"frontend/package.json": "{}"}),
        ("legal/", {"legal/datenschutz.html": "x"}),
        ("packages/", {"packages/a/pyproject.toml": "x"}),
        ("plugins/", {"plugins/a/.claude-plugin/plugin.json": "{}"}),
        ("docker/", {"docker/build.Dockerfile": "x"}),
        ("clusters/", {"clusters/pc/flux-system/gotk-sync.yaml": "x"}),
    ],
    ids=["frontend", "legal", "packages", "plugins", "docker", "clusters"],
)
def test_a_declared_case_entry_whose_condition_is_met_is_unused_with_its_own_condition(build_repo, entry, files):
    """ROOT-10, ROOT-18, ROOT-19, ROOT-20, ROOT-21, ROOT-23, ROOT-24."""
    repo = build_repo({**GUIDANCE, **files, CONFIG: root_declaring(entry)})
    (finding,) = rule_findings(repo, Rule.ROOT_LAYOUT)
    sentence = next(case.condition.sentence for case in ROOT_CASES if case.entry == entry)
    assert (finding.path, finding.event, finding.fact) == (entry, FindingEvent.UNUSED, f"accepted where {sentence}")


@pytest.mark.parametrize(
    "files",
    [{"frontend/index.html": "x"}, {"Frontend/package.json": "{}"}],
    ids=["a case entry whose condition fails", "a spelling no case names"],
)
def test_a_declared_entry_whose_case_condition_fails_or_is_no_case_is_green(build_repo, files):
    """ROOT-3, ROOT-10, ROOT-18."""
    entry = next(iter(files)).partition("/")[0] + "/"
    repo = build_repo({**GUIDANCE, **files, CONFIG: root_declaring(entry)})
    assert red(repo, Rule.ROOT_LAYOUT) == []


def test_a_declared_entry_whose_ends_names_a_closed_item_is_judged_by_its_need_alone(build_repo):
    """ROOT-10: the form of `ends` is judged, never the state of the item it names."""
    repo = build_repo({**GUIDANCE, "specs/a.md": "x", CONFIG: root_declaring("specs/", ends="#1")})
    assert red(repo, Rule.ROOT_LAYOUT) == []
