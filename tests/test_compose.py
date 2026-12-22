import os
import re
import subprocess
from pathlib import Path

import pytest

from quality.report import FindingEvent
from quality.rules import Rule
from tests.support.check import (
    assert_row_prints_finding,
    compose,
    finding_rows,
    is_clean,
    refusal_row,
    refused,
    rows_of,
    rule_findings,
)
from tests.support.check import check_output as run
from tests.support.git_repositories import make_repo
from tests.support.github_remote import with_github_remote
from tests.support.merge import ONE_JOB


@pytest.mark.integration
@pytest.mark.parametrize(
    ("body", "code", "open_ports"),
    [
        ('services:\n  web:\n    image: x\n    ports: !override\n      - "127.0.0.1:80:80"\n    profiles: !reset []\n', 0, 0),
        ('services:\n  web: !override\n    image: x\n    ports:\n      - "0.0.0.0:80:80"\n', 1, 1),
    ],
    ids=["a list under a tag", "a mapping under a tag"],
)
def test_compose_specific_tags_are_judged_not_refused(build_repo, capsys, body, code, open_ports):
    """COMPOSE-8: valid Compose YAML tags are read, and their ports still checked."""
    repo = build_repo({"compose.yaml": body})
    exit_code, output = run(capsys, repo)
    assert (exit_code, len(rule_findings(repo, Rule.COMPOSE_PORT)), is_clean(output)) == (code, open_ports, code == 0)


@pytest.mark.integration
@pytest.mark.parametrize("tagged", ["!reset null", "!reset []"], ids=["null", "empty-list"])
def test_reset_clears_ports_and_is_clean(build_repo, capsys, tagged):
    """COMPOSE-8: `ports: !reset null` is valid Compose that clears the ports, so it is clean."""
    code, _ = run(capsys, build_repo({"compose.yaml": f"services:\n  web:\n    image: x\n    ports: {tagged}\n"}))
    assert code == 0


@pytest.mark.integration
@pytest.mark.parametrize(
    "body",
    ["volumes:\n  data: {}\n", "services: []\n", "services:\n  web:\n  worker: ~\n"],
    ids=["no services", "services that is no mapping", "a service that is no mapping"],
)
def test_a_compose_file_without_a_service_mapping_has_nothing_to_judge(build_repo, capsys, body):
    """COMPOSE-1: only the ports and network mode of a service are judged."""
    code, output = run(capsys, build_repo({"compose.yaml": body}))
    assert (code, is_clean(output)) == (0, True)


@pytest.mark.integration
def test_unknown_yaml_tag_cannot_be_judged(build_repo, capsys):
    """COMPOSE-9: a tag Compose does not define is not read as a plain value."""
    code, output = run(capsys, build_repo({"compose.yaml": "services:\n  web:\n    image: !foo x\n"}))
    assert code == 2
    assert refused(output, "files")


@pytest.mark.integration
@pytest.mark.parametrize(
    ("files", "refused_path"),
    [
        (compose('- "8080:80"'), "compose.yaml"),
        (compose('- "80"'), "compose.yaml"),
        (compose("- 80"), "compose.yaml"),
        (compose('- "0.0.0.0:8080:80"'), "compose.yaml"),
        ({"compose.yaml": 'services:\n  a:\n    ports: !override\n      - "0.0.0.0:8080:80"\n'}, "compose.yaml"),
        (compose("- target: 80", "  published: 8080"), "compose.yaml"),
        (compose("- target: 80", "  host_ip: 0.0.0.0"), "compose.yaml"),
        ({"compose.yaml": "services:\n  a:\n    ports: 8080\n"}, "compose.yaml"),
        (
            {"deploy/docker-compose.prod.yml": "services:\n  a:\n    ports: ['80:80']\n"},
            "deploy/docker-compose.prod.yml",
        ),
        (compose('- "127.0.0.1:8080:80"'), None),
        (compose("- target: 80", "  host_ip: 127.0.0.1"), None),
        (compose('- "[::1]:8080:80"'), None),
        (compose("- target: 80", "  host_ip: '::1'"), None),
        (compose('- "[::]:8080:80"'), "compose.yaml"),
        (compose('- "127.0.0.1:${WEB_PORT:-8080}:8080"'), None),
        ({"README.md": "no compose here\n"}, None),
    ],
)
def test_compose_ports_must_bind_loopback(build_repo, capsys, files, refused_path):
    """COMPOSE-1, COMPOSE-12: a compose port beyond loopback is a finding at its file, printed once; edge's real file is judged in test_compose_container_host."""
    repo = build_repo(files)
    code, output = run(capsys, repo)
    findings = rule_findings(repo, Rule.COMPOSE_PORT)
    assert code == (0 if refused_path is None else 1)
    assert [finding.path for finding in findings] == ([] if refused_path is None else [refused_path])
    for finding in findings:
        (row,) = finding_rows(output, finding.location)
        assert_row_prints_finding(row, finding)


@pytest.mark.integration
def test_quoted_tagged_port_is_read_as_the_string_it_wraps(build_repo, capsys):
    """COMPOSE-7, COMPOSE-8: `!override "22:22"` is the string 22:22, not a sexagesimal number."""
    repo = build_repo(compose('- !override "22:22"'))
    code, _ = run(capsys, repo)
    (finding,) = rule_findings(repo, Rule.COMPOSE_PORT)
    assert (code, finding.event, "22:22" in finding.fact) == (1, FindingEvent.PUBLISHED_PORT, True)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("files", "described"),
    [
        (compose("- 22:22"), "22:22"),
        (compose("- 2222:22"), "2222:22"),
        (compose("- !override 22:22"), "22:22"),
        (compose("- 22"), "22"),
        (compose("- 22:22.5"), "22:22.5"),
        (compose('- "8080:80"'), "8080:80"),
        (
            {
                "compose.yaml": 'x-open: &open\n  ports: ["8080:80"]\nx-local: &local\n  ports: ["127.0.0.1:8080:80"]\n'
                "services:\n  web:\n    <<: [*open, *local]\n    image: x\n"
            },
            "8080:80",
        ),
    ],
    ids=["pair read as text", "plain pair", "pair under override", "bare port", "base-60 float", "quoted pair", "first mapping of a merge list wins"],
)
def test_a_port_is_described_as_compose_reads_it(build_repo, capsys, files, described):
    """COMPOSE-7: `22:22` is text, not the base-60 number 1342, and the first mapping of a `<<` list wins."""
    repo = build_repo(files)
    code, output = run(capsys, repo)
    (finding,) = rule_findings(repo, Rule.COMPOSE_PORT)
    (row,) = finding_rows(output, finding.location)
    assert (code, finding.event, described in row.fact) == (1, FindingEvent.PUBLISHED_PORT, True)


@pytest.mark.integration
def test_a_loopback_port_with_an_ip_is_clean(build_repo, capsys):
    """COMPOSE-1: `127.0.0.1:22:22` stays clean."""
    assert run(capsys, build_repo(compose("- 127.0.0.1:22:22")))[0] == 0


OPEN_PORT = compose('- "0.0.0.0:1:1"')["compose.yaml"]


@pytest.mark.integration
@pytest.mark.parametrize(
    "name",
    [
        "keycloak/bootstrap.compose.yaml",
        "docs/oidc/suite-compose.yaml",
        "probe/compose.probe.yaml",
        "docker-compose.ci.yml",
        "compose.override.yml",
        "compose_x.yml",
        "Compose.YAML",
    ],
)
def test_a_compose_name_is_judged(build_repo, capsys, name):
    """COMPOSE-2: the word `compose` between `.`, `-` or `_` makes a file a compose file."""
    repo = build_repo({name: OPEN_PORT})
    code, output = run(capsys, repo)
    assert (code, [finding.path for finding in rule_findings(repo, Rule.COMPOSE_PORT)]) == (1, [name])
    (finding,) = rule_findings(repo, Rule.COMPOSE_PORT)
    assert len(rows_of(output, finding)) == 1


@pytest.mark.integration
@pytest.mark.parametrize(
    "name",
    ["composer.yml", "composed.yaml", "decompose.yml", "compose2.yaml", "compose.yaml.example", "compose.json",
     "edge_stack.yml"],
)
def test_a_name_without_the_compose_word_is_not_judged(build_repo, capsys, name):
    """COMPOSE-2: a near miss is not a compose file."""
    assert run(capsys, build_repo({f"docs/{name}": OPEN_PORT}))[0] == 0


UNREADABLE_YAML = [
    ("services: [\n", "line 2, column 1: "),
    ("a: b\n c: d\n", "line 2, column 3: mapping values are not allowed here"),
    ("services: *nowhere\n", "found undefined alias"),
    ("a: 1\n---\nb: 2\n", "but found another document"),
    ("a: \x07\n", "position 3: special characters are not allowed"),
    ("services:\n  web:\n    image: !foo x\n", "could not determine a constructor for the tag '!foo'"),
    ("a: !!int xyz\n", "a value does not fit its tag"),
    ("a: !!float xyz\n", "a value does not fit its tag"),
    ("a: !!timestamp 2001-13-45\n", "a value does not fit its tag"),
    ("a: !!bool xyz\n", "a value does not fit its tag"),
    ("a: !!int\n", "a value does not fit its tag"),
    ("a: 2001-99-99\n", "a value does not fit its tag"),
    ("[" * 3000 + "]" * 3000, "nested too deeply"),
]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("text", "reason"),
    UNREADABLE_YAML,
    ids=["open bracket", "bad indent", "alias", "two documents", "control character",
         "unknown tag", "bad int", "bad float",
         "bad timestamp tag", "bad bool", "empty int", "bad implicit timestamp",
         "deep nesting"],
)
def test_a_yaml_error_is_one_short_line(build_repo, capsys, text, reason):
    """COMPOSE-9, COMPOSE-10: exit 2, one line, no caret, source line, stream name or traceback."""
    repo = build_repo({"compose.yaml": text})
    code, output = run(capsys, repo)
    line = next(line for line in output.splitlines() if "cannot read compose.yaml" in line)
    assert (code, reason in line, len(line) < 200) == (2, True, True), output
    assert not any(leaked in output for leaked in ("<unicode string>", "^", "Traceback", "in \"", "services: ["))
    assert str(repo) not in output


ALIAS_BOMB = "a0: &a0 [x, x, x]\n" + "".join(f"a{n}: &a{n} [*a{n - 1}, *a{n - 1}, *a{n - 1}]\n" for n in range(1, 6))


@pytest.mark.integration
@pytest.mark.parametrize(
    "service",
    ["    ports: [*a5]\n", "    ports:\n      - target: 80\n        published: *a5\n"],
    ids=["short syntax", "long syntax"],
)
def test_a_port_that_is_a_container_is_one_short_finding(build_repo, capsys, service):
    """COMPOSE-11: an aliased container is never printed."""
    repo = build_repo({"compose.yaml": f"x-bomb:\n  {ALIAS_BOMB.replace(chr(10), chr(10) + '  ')}\nservices:\n  web:\n{service}"})
    code, output = run(capsys, repo)
    (finding,) = rule_findings(repo, Rule.COMPOSE_PORT)
    (row,) = finding_rows(output, finding.location)
    assert (code, finding.event, row.event) == (1, FindingEvent.UNREADABLE_PORT, FindingEvent.UNREADABLE_PORT)
    assert max(len(line) for line in output.splitlines()) < 400


@pytest.mark.integration
def test_an_untracked_compose_file_is_not_judged_until_it_is_added(build_repo, capsys):
    """COMPOSE-3: only what git tracks counts, and a staged file is tracked."""
    repo = build_repo({"README.md": "x\n"})
    (repo / "compose.yaml").write_text(OPEN_PORT)
    untracked = run(capsys, repo)[0]
    subprocess.run(["git", "-C", str(repo), "add", "compose.yaml"], check=True)
    assert (untracked, run(capsys, repo)[0]) == (0, 1)


@pytest.mark.integration
def test_webauth_suite_compose_is_clean(build_repo, capsys):
    """COMPOSE-1: a short-syntax `127.0.0.1::8080` port (empty host port) binds loopback."""
    files = {"docs/oidc/suite-compose.yaml": compose('- "127.0.0.1::8080"')["compose.yaml"]}
    assert run(capsys, build_repo(files))[0] == 0


@pytest.mark.integration
def test_a_tracked_compose_symlink_leaving_the_repository_is_exit_2(build_repo, elsewhere, capsys):
    """A tracked compose file that resolves outside the repository is exit 2, never read, and the refusal names no absolute path."""
    repo = build_repo({})
    outside = elsewhere / "compose.yml"
    outside.write_text("services:\n  web:\n    image: x\n    ports:\n      - '8080:80'\n")
    (repo / "compose.yaml").symlink_to(outside)
    subprocess.run(["git", "-C", str(repo), "add", "compose.yaml"], check=True)
    code, output = run(capsys, repo)
    assert code == 2
    assert "outside the repository" in output
    assert (str(repo) in output, str(outside.parent) in output) == (False, False)


def link_to_nowhere_inside(repo: Path, elsewhere: Path) -> None:
    (repo / "compose.yaml").symlink_to("missing.yaml")


def link_to_nowhere_outside(repo: Path, elsewhere: Path) -> None:
    (repo / "compose.yaml").symlink_to(elsewhere / "missing.yaml")


def link_to_itself(repo: Path, elsewhere: Path) -> None:
    (repo / "compose.yaml").symlink_to("compose.yaml")


@pytest.mark.integration
@pytest.mark.parametrize(
    "link",
    [link_to_nowhere_inside, link_to_nowhere_outside, link_to_itself],
    ids=["inside", "outside", "loop"],
)
def test_a_tracked_compose_linked_to_nowhere_is_gone_not_unjudgeable(build_repo, elsewhere, capsys, link):
    """COMPOSE-5: a tracked compose file that leads to nothing is skipped like a missing .py, never a traceback, and nothing prints the checkout."""
    repo = build_repo({"compose.yaml": "services: [\n"})
    (repo / "compose.yaml").unlink()
    link(repo, elsewhere)
    code, output = run(capsys, repo)
    assert (code, is_clean(output), str(repo) in output) == (0, True, False), output


@pytest.mark.integration
@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-0 file, so no permission is refused")
def test_a_tracked_compose_the_filesystem_refuses_to_read_is_exit_2(build_repo, capsys):
    """COMPOSE-6: a compose file without read permission is never gone."""
    repo = build_repo(compose('- "127.0.0.1:8080:80"'))
    (repo / "compose.yaml").chmod(0)
    code, output = run(capsys, repo)
    assert (code, "cannot read compose.yaml" in output, str(repo) in output) == (2, True, False), output


@pytest.mark.integration
def test_compose_files_are_read_and_parsed_one_at_a_time(tmp_path, capsys):
    """The first file's YAML error is reported although a later file cannot be decoded."""
    repo = with_github_remote(make_repo(tmp_path, {"docs/compose-a.yaml": "a: [\n", "docs/compose-b.yaml": "x"}))
    (repo / "docs/compose-b.yaml").write_bytes(b"\xff")
    code, output = run(capsys, repo)
    assert (code, f"{refusal_row('files')}cannot read docs/compose-a.yaml" in output, "compose-b.yaml" in output) == (2, True, False), output


def host_network_file(mode: str) -> dict[str, str]:
    return {"compose.yaml": f"services:\n  web:\n    image: x\n    network_mode: {mode}\n"}


STALE_DECLARATION = '[[compose.allow]]\nfile = "compose.yaml"\nservice = "web"\nreason = "r"\n'
KINDS = [
    (compose('- "8080:80"'), "", FindingEvent.PUBLISHED_PORT),
    (compose("- target: [1]"), "", FindingEvent.UNREADABLE_PORT),
    ({"compose.yaml": "services:\n  web:\n    ports: 8080\n"}, "", FindingEvent.UNREADABLE_PORT),
    (host_network_file("host"), "", FindingEvent.HOST_NETWORK),
    (host_network_file("${NET}"), "", FindingEvent.HOST_NETWORK),
    (host_network_file("none"), STALE_DECLARATION, FindingEvent.UNUSED),
]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("files", "declaration", "event"),
    KINDS,
    ids=["port beyond loopback", "unreadable port", "ports no list", "host network", "interpolated network", "stale declaration"],
)
def test_each_kind_of_finding_has_its_event_a_short_fact_and_a_fix_the_door_prints(build_repo, capsys, files, declaration, event):
    """COMPOSE-4, ROW-20: one event per kind, a fact naming the service, neither fact nor fix ending in a period, the row equal to the finding."""
    config = {"quality/config.toml": ONE_JOB + declaration} if declaration else {}
    repo = build_repo({**files, **config})
    _, output = run(capsys, repo)
    (finding,) = rule_findings(repo, Rule.COMPOSE_PORT)
    (row,) = finding_rows(output, finding.location)
    assert finding.event is event
    assert "web" in finding.fact
    assert not finding.fact.endswith(".")
    assert not finding.fix.endswith(".")
    assert_row_prints_finding(row, finding)


LOOPBACK_EXAMPLE = re.compile(r'"([^"]+)"')


@pytest.mark.integration
def test_the_loopback_fix_example_bound_to_the_services_own_ports_clears_the_finding(build_repo, capsys):
    """COMPOSE-1, ROW-20: the printed example, its address kept and bound to the scenario's own ports, is what the rule accepts."""
    repo = build_repo(compose('- "8080:80"'))
    output = run(capsys, repo)[1]
    (finding,) = rule_findings(repo, Rule.COMPOSE_PORT)
    (row,) = rows_of(output, finding)
    address = ":".join(LOOPBACK_EXAMPLE.search(row.fix).group(1).split(":")[:-2])
    (repo / "compose.yaml").write_text(compose(f'- "{address}:8080:80"')["compose.yaml"])
    assert rule_findings(repo, Rule.COMPOSE_PORT) == []
