import re
from pathlib import Path
from textwrap import indent

import pytest

from quality import checkout
from quality.report import Example, FindingEvent
from quality.rules import Rule
from tests.support.check import assert_finding_vocabulary, check_result, fix_label_and_lines, refusals, rule_findings
from tests.support.git_repositories import git

pytestmark = pytest.mark.integration

INDEX = 'registry = "https://pypi.org/simple"'
WHEEL_URL = (
    "https://github.com/overnightworks/design/releases/download/v1.2.0/overnightworks_design-1.2.0-py3-none-any.whl"
)
COMMIT = "0123456789abcdef" * 2 + "01234567"
REPOSITORY = "https://github.com/overnightworks/logline"
TAG = f'git = "{REPOSITORY}?tag=v0.2.1#{COMMIT}"'
DEPENDABOT = checkout.DEPENDABOT_CONFIG
SOURCES = {
    "git": f'git = "{REPOSITORY}?rev={COMMIT}#{COMMIT}"',
    "url": f'url = "{WHEEL_URL}"',
    "editable": 'editable = "."',
    "virtual": 'virtual = "."',
    "directory": 'directory = "packages/client"',
    "path": 'path = "../client"',
}


def lock(name: str, source: str | None, version: str = "0.2.1") -> str:
    """A uv.lock of the package `name` resolved from `source` (a TOML inline table body), or from none."""
    resolved = "" if source is None else f"source = {{ {source} }}\n"
    return f'version = 1\n\n[[package]]\nname = "{name}"\nversion = "{version}"\n{resolved}'


def lock_of(sources: dict[str, str]) -> str:
    """A uv.lock of the packages, each named with its source (a TOML inline table body)."""
    packages = "".join(f'\n[[package]]\nname = "{name}"\nversion = "0.2.1"\nsource = {{ {source} }}\n' for name, source in sources.items())
    return f"version = 1\n{packages}"


def findings_of(files: dict[str, str], build_repo):
    return rule_findings(build_repo(files), Rule.FLEET_SOURCE)


def test_a_fleet_package_resolved_from_an_index_is_a_finding_at_its_lock(build_repo):
    """SOURCE-1: a fleet package a tracked uv.lock resolves from an index is `from index`, once, at the lock."""
    (finding,) = findings_of({"uv.lock": lock("overnightworks-logline", INDEX)}, build_repo)
    assert (finding.path, finding.event) == ("uv.lock", FindingEvent.FROM_INDEX)
    assert all(word in finding.fact for word in ("overnightworks-logline", "0.2.1", "https://pypi.org/simple"))
    assert_the_sources_form(finding.fix)


def assert_the_sources_form(fix: object) -> None:
    """The fix is the host's `[tool.uv.sources]` table with a git tag, and names the standard."""
    assert isinstance(fix, Example)
    assert "Depending on a fleet package" in fix.label
    assert fix.lines[0] == "[tool.uv.sources]"
    assert 'git = "https://github.com/overnightworks/' in fix.lines[1]
    assert 'tag = "v' in fix.lines[1]


def test_a_nested_lock_names_its_tracked_path(build_repo):
    """SOURCE-1: the finding sits at the tracked path of a lock below the root."""
    (finding,) = findings_of({"service/uv.lock": lock("overnightworks-tandem", INDEX)}, build_repo)
    assert finding.path == "service/uv.lock"


@pytest.mark.parametrize("kind", SOURCES)
def test_a_fleet_package_from_any_source_but_an_index_is_clean(build_repo, kind):
    """SOURCE-2: a git source at a commit, a url, editable, virtual, directory or path source is allowed."""
    assert findings_of({"uv.lock": lock("overnightworks-design", SOURCES[kind])}, build_repo) == []


@pytest.mark.parametrize("name", ["pyyaml", "my-overnightworks-tool", "overnightworks"])
def test_a_package_outside_the_fleet_prefix_from_an_index_is_clean(build_repo, name):
    """SOURCE-3: only a package named overnightworks-* is judged."""
    assert findings_of({"uv.lock": lock(name, INDEX)}, build_repo) == []


def test_the_prefix_is_read_in_its_canonical_spelling(build_repo):
    """SOURCE-3: `Overnightworks_Logline` is the package `overnightworks-logline`."""
    (finding,) = findings_of({"uv.lock": lock("Overnightworks_Logline", INDEX)}, build_repo)
    assert finding.event is FindingEvent.FROM_INDEX


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("version = [\n", "uv.lock is not UTF-8 TOML"),
        (lock("overnightworks-logline", None), "overnightworks-logline has no source"),
        ("version = 1\npackage = [1]\n", "uv.lock is not a uv lock"),
        ('version = 1\n[package]\nname = "overnightworks-x"\n', "uv.lock is not a uv lock"),
        (
            lock("overnightworks-logline", 'ftp = "x"'),
            "overnightworks-logline has a source of a kind quality does not know",
        ),
    ],
    ids=["unreadable lock", "no source", "packages not a list", "package a table", "unknown source kind"],
)
def test_a_lock_that_cannot_be_read_as_a_judgement_refuses_the_rule(build_repo, content, reason):
    """SOURCE-4: an unreadable lock, a fleet package without a source and an unknown source kind are exit 2, never clean."""
    assert reason in refusals(build_repo({"uv.lock": content}))[Rule.FLEET_SOURCE]


def test_a_tracked_lock_gone_from_disk_is_skipped(build_repo):
    """SOURCE-5: a lock the index tracks and the tree no longer holds is not judged."""
    repo = build_repo({"uv.lock": lock("overnightworks-logline", INDEX)})
    (repo / "uv.lock").unlink()
    assert rule_findings(repo, Rule.FLEET_SOURCE) == []
    assert Rule.FLEET_SOURCE not in refusals(repo)


def test_a_lock_linking_out_of_the_repository_refuses_the_rule(build_repo, tmp_path):
    """SOURCE-5: a lock that resolves outside the repository cannot be judged."""
    repo = build_repo({"uv.lock": "x\n"})
    outside = tmp_path.parent / f"{tmp_path.name}-outside.lock"
    outside.write_text(lock("overnightworks-logline", INDEX))
    (repo / "uv.lock").unlink()
    (repo / "uv.lock").symlink_to(outside)
    assert "uv.lock resolves outside the repository" in refusals(repo)[Rule.FLEET_SOURCE]


def test_a_lock_tracked_under_two_names_is_one_finding_named_by_its_first(build_repo):
    """SOURCE-6: `speech/uv.lock -> ../uv.lock` and `uv.lock` are one file, judged and named once."""
    repo = build_repo({"uv.lock": lock("overnightworks-logline", INDEX)})
    (repo / "speech").mkdir()
    (repo / "speech/uv.lock").symlink_to("../uv.lock")
    git(repo, "add", "speech/uv.lock")
    git(repo, "commit", "-q", "-m", "link")
    (finding,) = rule_findings(repo, Rule.FLEET_SOURCE)
    assert finding.path == "speech/uv.lock"


@pytest.mark.parametrize(
    ("files", "locks"),
    [({"README.md": "x\n"}, 0), ({"uv.lock": lock("pyyaml", INDEX), "a/uv.lock": lock("pyyaml", INDEX)}, 2)],
    ids=["no lock", "two locks"],
)
def test_the_extent_is_the_count_of_locks_read(build_repo, files, locks):
    """SOURCE-7: a repository without a uv.lock is clean at extent 0; each lock read counts."""
    (verdict,) = (v for v in check_result(build_repo(files)).verdicts if v.rule is Rule.FLEET_SOURCE)
    assert (verdict.findings, verdict.extent) == ((), locks)


def test_the_rule_judges_when_the_advisory_rule_cannot(build_repo):
    """SOURCE-8: a refused config refuses the advisory rule, and the fleet sources are still judged."""
    repo = build_repo(
        {"uv.lock": lock("overnightworks-logline", INDEX), "quality/config.toml": "[advisories]\nignore = []\n"}
    )
    result = check_result(repo)
    assert Rule.ADVISORY in refusals(repo)
    assert [finding.event for finding in result.findings if finding.rule == Rule.FLEET_SOURCE] == [
        FindingEvent.FROM_INDEX
    ]


def test_the_advisory_rule_judges_when_the_rule_cannot(build_repo):
    """SOURCE-8: a fleet package without a source refuses only this rule; the advisory rule still judges the lock."""
    reasons = refusals(build_repo({"uv.lock": lock("overnightworks-logline", None)}))
    assert Rule.FLEET_SOURCE in reasons
    assert Rule.ADVISORY not in reasons


@pytest.mark.parametrize(
    ("source", "fact"),
    [
        pytest.param(f'git = "{REPOSITORY}?rev=v1.2.3#{COMMIT}"', "by rev v1.2.3, which uv keeps as a revision; the sources table's tag key pins a tag", id="an inline pin by a tag, which the lock records as a revision"),
        pytest.param(f'git = "{REPOSITORY}?rev={COMMIT[:39]}#{COMMIT}"', f"by rev {COMMIT[:39]}, which uv keeps as a revision; the sources table's tag key pins a tag", id="a revision one character short of a commit"),
        pytest.param(f'git = "{REPOSITORY}?rev={COMMIT.upper()}#{COMMIT}"', f"by rev {COMMIT.upper()}, which uv keeps as a revision; the sources table's tag key pins a tag", id="a revision of 40 uppercase hex characters"),
        pytest.param(f'git = "{REPOSITORY}?branch=main#{COMMIT}"', "at branch main, not at a tag or a commit", id="a branch"),
        pytest.param(f'git = "{REPOSITORY}#{COMMIT}"', "at no ref, not at a tag or a commit", id="no ref"),
    ],
)
def test_a_fleet_git_source_that_is_neither_a_tag_nor_a_commit_is_an_unpinned_finding_at_its_lock(build_repo, source, fact):
    """SOURCE-10: any `rev` that is not 40 hex, a `branch` and no ref are `unpinned`, once per package and lock, the fix the sources form."""
    (finding,) = findings_of({"uv.lock": lock("overnightworks-logline", source)}, build_repo)
    assert (finding.path, finding.line, finding.event) == ("uv.lock", None, FindingEvent.UNPINNED)
    assert finding.fact == f"overnightworks-logline 0.2.1 is locked {fact}"
    assert_the_sources_form(finding.fix)
    assert_finding_vocabulary(finding)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(TAG, id="a tag"),
        pytest.param(f'git = "{REPOSITORY}?subdirectory=packages/x&tag=v0.2.1#{COMMIT}"', id="a tag of a package outside the root"),
        pytest.param(f'git = "{REPOSITORY}?rev={COMMIT}#{COMMIT}"', id="a commit of 40 hex characters"),
    ],
)
def test_a_fleet_git_source_at_a_tag_or_a_commit_has_no_form_finding(build_repo, source):
    """SOURCE-9: a `?tag=` source and a `?rev=` of a 40-character commit pass the form."""
    repo = build_repo({"uv.lock": lock("overnightworks-logline", source)})
    assert [finding for finding in rule_findings(repo, Rule.FLEET_SOURCE) if finding.event is FindingEvent.UNPINNED] == []


def test_a_package_outside_the_fleet_prefix_from_a_branch_is_not_read(build_repo):
    """SOURCE-3: the form is judged for packages named overnightworks-* only."""
    assert findings_of({"uv.lock": lock("pyyaml", f'git = "{REPOSITORY}?branch=main#{COMMIT}"')}, build_repo) == []


def test_each_package_of_a_lock_with_a_wrong_form_is_its_own_finding(build_repo):
    """SOURCE-10: one finding per package and lock."""
    branch = f'git = "{REPOSITORY}?branch=main#{COMMIT}"'
    files = {"uv.lock": lock_of({"overnightworks-logline": branch, "overnightworks-design": branch})}
    assert len(findings_of(files, build_repo)) == 2


UV_ENTRY = {
    "directory": "directory: /\n",
    "schedule": 'schedule:\n  interval: cron\n  cronjob: "0 5 * * *"\n',
    "groups": 'groups:\n  fleet:\n    patterns:\n      - "overnightworks-*"\n',
    "cooldown": 'cooldown:\n  default-days: 7\n  exclude:\n    - "overnightworks-*"\n',
}
ENTRY_LINE = 3
GITHUB_ACTIONS_ENTRY = "  - package-ecosystem: github-actions\n    directory: /\n"


def dependabot(**changes: str | None) -> str:
    """A `.github/dependabot.yml` whose one `uv` entry holds the compliant sections, each replaced or, with None, dropped by `changes`."""
    sections = {**UV_ENTRY, **changes}
    return "version: 2\nupdates:\n  - package-ecosystem: uv\n" + indent("".join(text for text in sections.values() if text), "    ")


def tag_lock_repo(build_repo, text: str | None, lock_text: str | None = None) -> Path:
    files = {"uv.lock": lock_text or lock("overnightworks-logline", TAG)}
    return build_repo(files if text is None else {**files, DEPENDABOT: text})


def entry_findings(repo: Path):
    return [finding for finding in rule_findings(repo, Rule.FLEET_SOURCE) if finding.path == DEPENDABOT]


FLEET_GROUP = 'groups:\n  fleet:\n    patterns:\n      - "overnightworks-*"\n'
PATTERNLESS_GROUP = "  everything:\n    update-types:\n      - minor\n"

BREACHES = [
    pytest.param({"schedule": "schedule:\n  interval: daily\n"}, "does not update every day of the week", id="daily"),
    pytest.param({"schedule": "schedule:\n  interval: weekly\n"}, "does not update every day of the week", id="weekly"),
    pytest.param({"schedule": 'schedule:\n  interval: cron\n  cronjob: "0 5 * * 1"\n'}, "does not update every day of the week", id="a cron on one weekday"),
    pytest.param({"cooldown": "cooldown:\n  default-days: 7\n"}, "in a cooldown", id="no cooldown exclusion of the fleet names"),
    pytest.param({"cooldown": None}, "no cooldown", id="no cooldown, which Dependabot gives a default that holds every name"),
    pytest.param({"groups": None}, "no group", id="no group"),
    pytest.param(
        {"groups": FLEET_GROUP + PATTERNLESS_GROUP},
        "groups other than fleet that contain names of overnightworks-* (everything)", id="a later group of every name by its update-types alone",
    ),
    pytest.param(
        {"groups": FLEET_GROUP + '  minor:\n    patterns:\n      - "overnightworks-log*"\n'},
        "(minor)", id="a later group of a wildcard that matches a locked name",
    ),
    pytest.param(
        {"groups": 'groups:\n  fleet:\n    patterns:\n      - "overnightworks-*"\n      - "pytest"\n'}, "no group", id="a non-fleet name in the fleet group"
    ),
    pytest.param(
        {"groups": 'groups:\n  fleet:\n    patterns:\n      - "*"\n'}, "no group", id="a group of every name"
    ),
    pytest.param(
        {"groups": 'groups:\n  fleet:\n    patterns:\n      - "overnightworks-logline"\n'}, "no group", id="a group of the locked names only"
    ),
    pytest.param(
        {"groups": 'groups:\n  fleet:\n    patterns:\n      - "overnightworks-*"\n    update-types:\n      - patch\n'}, "no group", id="update-types on the group"
    ),
    pytest.param(
        {"groups": 'groups:\n  fleet:\n    patterns:\n      - "overnightworks-*"\n    dependency-type: production\n'}, "no group", id="dependency-type on the group"
    ),
    pytest.param(
        {"groups": 'groups:\n  fleet:\n    patterns:\n      - "overnightworks-*"\n    exclude-patterns:\n      - "overnightworks-logline"\n'},
        "no group", id="exclude-patterns that leave a locked fleet name out",
    ),
    pytest.param(
        {"groups": 'groups:\n  fleet:\n    patterns:\n      - "overnightworks-*"\n    applies-to: security-updates\n'},
        "no group", id="a group that applies to security updates only",
    ),
    pytest.param({"strategy": "versioning-strategy: lockfile-only\n"}, "lockfile-only", id="lockfile-only"),
    pytest.param({"limit": "open-pull-requests-limit: 0\n"}, "open-pull-requests-limit", id="no pull requests"),
    pytest.param({"allow": "allow:\n  - dependency-name: pytest\n"}, "allow list", id="an allow list without the fleet"),
    pytest.param({"ignore": 'ignore:\n  - dependency-name: "overnightworks-*"\n'}, "by a pattern", id="a prefix ignore"),
    pytest.param({"ignore": 'ignore:\n  - dependency-name: "*"\n'}, "by a pattern", id="an ignore of every name"),
    pytest.param(
        {"ignore": 'ignore:\n  - dependency-name: "overnightworks-log*"\n'}, "by a pattern", id="a pattern ignore narrower than the fleet prefix that matches a locked name"
    ),
    pytest.param({"ignore": "ignore:\n  - dependency-name: overnightworks-logline\n"}, "neither a package of its own workspace", id="a name ignore of a package that is no workspace member"),
]


@pytest.mark.parametrize(("changes", "fact"), BREACHES)
def test_a_uv_entry_that_breaches_the_standard_is_one_finding_at_its_line(build_repo, changes, fact):
    """SOURCE-13, SOURCE-14, SOURCE-15, SOURCE-16, SOURCE-17, SOURCE-18, SOURCE-19, SOURCE-22: each way an entry stops the fleet pins from moving is one `missing` finding at the entry's line, naming the standard."""
    (finding,) = entry_findings(tag_lock_repo(build_repo, dependabot(**changes)))
    assert (finding.line, finding.event) == (ENTRY_LINE, FindingEvent.MISSING)
    assert fact in finding.fact
    label, _ = fix_label_and_lines(finding)
    assert "Depending on a fleet package" in label
    assert_finding_vocabulary(finding)


@pytest.mark.parametrize(
    ("groups", "clause", "lines"),
    [
        pytest.param(
            'groups:\n  early:\n    patterns:\n      - "overnightworks-log*"\n' + FLEET_GROUP.removeprefix("groups:\n") + PATTERNLESS_GROUP,
            "groups other than fleet that contain names of overnightworks-* (early, everything)",
            ("groups:", "  early:", "    exclude-patterns:", '      - "overnightworks-*"', "  everything:", "    exclude-patterns:", '      - "overnightworks-*"'),
            id="a containing group before and one after the fleet group",
        ),
        pytest.param(
            "groups:\n" + PATTERNLESS_GROUP,
            "every bump and has groups other than fleet that contain names of overnightworks-* (everything)",
            ("groups:", "  fleet:", "    patterns:", '      - "overnightworks-*"', "  everything:", "    exclude-patterns:", '      - "overnightworks-*"'),
            id="no fleet group beside a patternless one",
        ),
    ],
)
def test_a_uv_entry_names_each_other_group_that_contains_a_fleet_name_and_prints_its_exclude(build_repo, groups, clause, lines):
    """SOURCE-22: the fact names each other group that contains a fleet name, and the fix adds the fleet pattern to each one's `exclude-patterns`."""
    (finding,) = entry_findings(tag_lock_repo(build_repo, dependabot(groups=groups)))
    assert clause in finding.fact
    assert fix_label_and_lines(finding)[1] == lines


def test_an_entry_with_several_breaches_names_each_in_one_finding(build_repo):
    """SOURCE-13: the entry's finding holds one clause per breach."""
    changes = {"schedule": "schedule:\n  interval: daily\n", "strategy": "versioning-strategy: lockfile-only\n"}
    (finding,) = entry_findings(tag_lock_repo(build_repo, dependabot(**changes)))
    assert "every day" in finding.fact
    assert "lockfile-only" in finding.fact


@pytest.mark.parametrize(
    ("text", "lock_text"),
    [
        pytest.param(dependabot(), None, id="the compliant entry"),
        pytest.param(dependabot(groups='groups:\n  tools:\n    patterns:\n      - "pytest*"\n  fleet:\n    patterns:\n      - "overnightworks-*"\n'), None, id="the fleet group after a group of other names"),
        pytest.param(dependabot(groups=FLEET_GROUP + '  everything:\n    update-types:\n      - minor\n    exclude-patterns:\n      - "overnightworks-*"\n'), None, id="a later group of every name that excludes the fleet"),
        pytest.param(dependabot(groups=FLEET_GROUP + '  security:\n    applies-to: security-updates\n    update-types:\n      - minor\n'), None, id="a later group of security updates, which contains no version update"),
        pytest.param(dependabot(strategy="versioning-strategy: auto\n", limit="open-pull-requests-limit: 5\n"), None, id="auto strategy and a pull request limit"),
        pytest.param(dependabot(allow='allow:\n  - dependency-name: "overnightworks-*"\n'), None, id="an allow list of the fleet"),
        pytest.param(dependabot(ignore="ignore:\n  - dependency-name: pytest\n"), None, id="an ignore of a name outside the fleet"),
        pytest.param(
            dependabot(ignore="ignore:\n  - dependency-name: overnightworks-app\n"),
            lock_of({"overnightworks-logline": TAG, "overnightworks-app": 'editable = "."'}),
            id="an ignore of a package of its own workspace",
        ),
        *(
            pytest.param(
                dependabot(ignore=f"ignore:\n  - dependency-name: {client}\n"),
                lock_of({"overnightworks-logline": TAG, client: f'git = "{REPOSITORY}?tag=v0.2.1#{COMMIT}"'}),
                id=f"an ignore of {client}, by name",
            )
            for client in ("overnightworks-speech-client", "overnightworks-video-client")
        ),
        pytest.param(f"version: 2\nupdates:\n{GITHUB_ACTIONS_ENTRY}" + dependabot().split("updates:\n")[1], None, id="a github-actions entry beside it"),
    ],
)
def test_a_uv_entry_that_follows_the_standard_is_clean(build_repo, text, lock_text):
    """SOURCE-11, SOURCE-17, SOURCE-19: the compliant entry, an auto strategy, an allow list of the fleet and the allowed ignores are clean."""
    assert rule_findings(tag_lock_repo(build_repo, text, lock_text), Rule.FLEET_SOURCE) == []


def test_a_lock_with_a_tag_and_no_dependabot_file_is_one_finding_with_the_whole_file(build_repo):
    """SOURCE-12: no tracked `.github/dependabot.yml` is a finding at the file with no line, its fix the file."""
    (finding,) = entry_findings(tag_lock_repo(build_repo, None))
    assert (finding.line, finding.event, "no tracked" in finding.fact) == (None, FindingEvent.MISSING, True)
    _, lines = fix_label_and_lines(finding)
    assert lines[:3] == ("version: 2", "updates:", "  - package-ecosystem: uv")
    assert re.search(r"cooldown:\n\s+default-days: 3\n\s+exclude:\n", "\n".join(lines) + "\n")


@pytest.mark.parametrize(
    ("text", "covers"),
    [
        pytest.param(f"version: 2\nupdates:\n{GITHUB_ACTIONS_ENTRY}", "/", id="no uv entry"),
        pytest.param(dependabot(directory="directory: /service\n"), "/", id="an entry of another directory"),
    ],
)
def test_a_lock_no_uv_entry_covers_is_one_finding_with_the_entry_to_add(build_repo, text, covers):
    """SOURCE-11, SOURCE-12: a lock with a fleet tag needs an entry that covers its directory; the finding has no line and its fix is the entry."""
    (finding,) = entry_findings(tag_lock_repo(build_repo, text))
    assert (finding.line, finding.event) == (None, FindingEvent.MISSING)
    assert f"covers the uv.lock of {covers}" in finding.fact
    label, lines = fix_label_and_lines(finding)
    assert "Depending on a fleet package" in label
    assert f"  directory: {covers}" in lines
    assert re.search(r"cooldown:\n\s+default-days: 3\n\s+exclude:\n", "\n".join(lines) + "\n")


def test_a_nested_lock_a_directory_does_not_cover_is_a_finding_while_the_root_lock_is_covered(build_repo):
    """SOURCE-11: `directory: /` covers the root lock only; the nested lock is named by its directory."""
    repo = build_repo({"uv.lock": lock("overnightworks-logline", TAG), "service/uv.lock": lock("overnightworks-logline", TAG), DEPENDABOT: dependabot()})
    (finding,) = entry_findings(repo)
    assert finding.fact.endswith("covers the uv.lock of /service")


@pytest.mark.parametrize(
    ("lock_path", "patterns", "covered"),
    [
        pytest.param("uv.lock", ("/",), True, id="the root names the root lock"),
        pytest.param("uv.lock", ("/**",), True, id="every folder covers the root lock"),
        pytest.param("service/uv.lock", ("/service",), True, id="a named folder covers its lock"),
        pytest.param("service/uv.lock", ("/*",), True, id="one folder name covers a lock one folder down"),
        pytest.param("service/uv.lock", ("/**",), True, id="every folder covers a lock one folder down"),
        pytest.param("a/b/uv.lock", ("/**",), True, id="every folder covers a lock two folders down"),
        pytest.param("a/b/uv.lock", ("/*/*",), True, id="two folder names cover a lock two folders down"),
        pytest.param("a/b/uv.lock", ("/*",), False, id="one folder name leaves a lock two folders down uncovered"),
        pytest.param("a/b/uv.lock", ("/a/c",), False, id="another folder leaves the lock uncovered"),
        pytest.param("service/uv.lock", ("/", "/service"), True, id="a later item of the list covers its lock"),
        pytest.param("uv.lock", ("/", "/service"), True, id="an earlier item of the list covers the root lock"),
        pytest.param("uv.lock", ("/service", "/"), True, id="a later item of the list covers the root lock"),
        pytest.param("a/b/uv.lock", ("/", "/service"), False, id="a list none of whose items names the folder leaves the lock uncovered"),
    ],
)
def test_a_lock_is_covered_by_the_directories_that_name_its_folder(build_repo, lock_path, patterns, covered):
    """SOURCE-11: `directories` names a folder, a folder name with `*` or any folders with `**`; any item of the list may cover."""
    items = "".join(f'  - "{pattern}"\n' for pattern in patterns)
    text = dependabot(directory=f"directories:\n{items}")
    repo = build_repo({lock_path: lock("overnightworks-logline", TAG), DEPENDABOT: text})
    assert (entry_findings(repo) == []) is covered


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({"uv.lock": lock("overnightworks-logline", f'git = "{REPOSITORY}?rev={COMMIT}#{COMMIT}"')}, id="a lock with only commit pins and no dependabot file"),
        pytest.param(
            {
                "uv.lock": lock("overnightworks-logline", f'git = "{REPOSITORY}?rev={COMMIT}#{COMMIT}"'),
                DEPENDABOT: dependabot(schedule="schedule:\n  interval: daily\n", ignore='ignore:\n  - dependency-name: "overnightworks-*"\n'),
            },
            id="a prefix ignore beside a lock with only commit pins",
        ),
        pytest.param({"uv.lock": lock("overnightworks-logline", INDEX)}, id="an index source, judged by its own finding"),
    ],
)
def test_a_lock_without_a_fleet_tag_needs_no_uv_entry(build_repo, files):
    """SOURCE-13: an entry whose locks hold no fleet tag source is outside the rule."""
    assert entry_findings(build_repo(files)) == []


ALIASED_IGNORE = 'x-ignore: &ignored\n  - dependency-name: "overnightworks-*"\n'
ANCHORED_ITEM = 'x-item: &item\n  dependency-name: "overnightworks-*"\n'


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        pytest.param("updates: [\n", DEPENDABOT, id="a dependabot file that is no YAML"),
        pytest.param(ALIASED_IGNORE + dependabot(ignore="ignore: *ignored\n"), DEPENDABOT, id="an ignore list behind an alias"),
        pytest.param(ANCHORED_ITEM + dependabot(ignore="ignore:\n  - <<: *item\n"), DEPENDABOT, id="an ignore item whose merge key could hide its dependency-name"),
        pytest.param(ANCHORED_ITEM + dependabot(allow="allow:\n  - <<: *item\n"), DEPENDABOT, id="an allow item whose merge key could hide its dependency-name"),
        pytest.param(dependabot(directory="directory: src\n"), "the directory src is a form quality cannot read", id="a directory without its leading slash"),
        *(
            pytest.param(
                dependabot(directory=f'directories:\n  - "/a{character}b"\n'),
                f"the directory /a{character}b is a form quality cannot read",
                id=f"a directory holding {character}",
            )
            for character in "?[]{}"
        ),
    ],
)
def test_a_dependabot_file_quality_cannot_read_refuses_the_rule(build_repo, text, reason):
    """SOURCE-20, SOURCE-21: a file that is no YAML or hides what the rule reads behind an alias or a merge key, and a directory form quality does not read, are exit 2, never clean."""
    assert reason in refusals(tag_lock_repo(build_repo, text))[Rule.FLEET_SOURCE]
