import datetime
import functools
import json
import os
import re
import tomllib

import pytest

from quality import cli, config, config_allowances
from quality.config import (
    AdvisoryAllowance,
    Allowance,
    ConfigDocument,
    Declaration,
    ForeignPrefix,
    GeneratedFile,
    ImplementedDocument,
    LegacyMode,
    SpecCitationDeclarations,
    load_document,
    load_gate_settings,
    load_staged_secret_allowances,
    read_document,
    read_gate_settings,
)
from quality.config_allowances import ConfigSide, DeadTable, LayoutAllowance, SonarAllowance
from quality.config_entries import CONFIG_PATH, ConfigError
from quality.report import printable
from quality.rules import Rule
from tests.support.advisories import allowance_config
from tests.support.check import CLEAN_VERDICT, refusal_row, refusals
from tests.support.config_refusals import (
    ARRAY_TABLES,
    DATE_NEED,
    FILE_PATH_NEED,
    HASH,
    ITEM_NEED,
    KNOWN_KEYS,
    SONAR_ALLOW,
    Refusal,
    all_refusals,
    secret_entry,
    secrets_text,
)
from tests.support.door import CHECK_WORD, STAGED_WORDS, check_door, door_in
from tests.support.generated_files import TYPES_FILE, generated_config
from tests.support.specs import declaring, foreign_entry, implemented_entry

load_head_settings = functools.partial(load_gate_settings, side=ConfigSide.HEAD)
TABLE_READERS = {
    "secrets": ConfigDocument.secrets, "advisories": ConfigDocument.advisories, "root": ConfigDocument.root, "layout": ConfigDocument.layout,
    "python": ConfigDocument.python, "compose": ConfigDocument.compose, "workflow": ConfigDocument.workflow,
    "marker": ConfigDocument.marker, "sonar": ConfigDocument.sonar, "dead": ConfigDocument.dead, "program": ConfigDocument.program, "size": ConfigDocument.generated, "spec_citations": ConfigDocument.spec_citations, "languages": ConfigDocument.render_pass_job,
}


def read_tables(source: str | None | ConfigDocument) -> dict[str, object]:
    """What every table holds, read one table at a time."""
    document = source if isinstance(source, ConfigDocument) else load_document(source)
    return {table: read(document) for table, read in TABLE_READERS.items()}


def test_reads_the_mandatory_job_names():
    """VERDICT-2, VERDICT-3: the mandatory job names come from [gate] mandatory_jobs."""
    settings = load_head_settings('[gate]\nmandatory_jobs = ["checks", "checks (3.12)"]')
    assert settings.mandatory_jobs == ("checks", "checks (3.12)")


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "[gate]\n",
        "[gate]\nmandatory_jobs = []",
        '[gate]\nmandatory_job = ["checks"]',
        '[gate]\nmandatory_jobs = ["checks"]\nextra = 1',
        '[other]\nx = 1\n[gate]\nmandatory_jobs = ["checks"]',
        "[gate]\nmandatory_jobs = [1]",
        '[gate]\nmandatory_jobs = ""',
        "not toml [",
        "gate = 1",
        "gate = []",
    ],
)
def test_refuses_a_config_that_does_not_name_mandatory_jobs(text):
    """VERDICT-3, VERDICT-4: a config without a non-empty mandatory_jobs list is refused."""
    with pytest.raises(ConfigError, match="mandatory_jobs"):
        load_head_settings(text)


def test_a_repository_without_the_file_is_refused(tmp_path):
    """VERDICT-4: a repository without quality/config.toml is refused."""
    with pytest.raises(ConfigError, match="missing"):
        read_gate_settings(tmp_path)


def test_a_config_file_that_cannot_be_decoded_is_refused(tmp_path):
    """SECRET-5: an undecodable config file is a ConfigError, not a traceback."""
    (tmp_path / "quality").mkdir()
    (tmp_path / "quality" / "config.toml").write_bytes(b"\xff\xfe")
    with pytest.raises(ConfigError, match="^cannot read quality/config.toml: 'utf-8' codec"):
        read_gate_settings(tmp_path)


@pytest.mark.integration
@pytest.mark.parametrize(
    "content",
    [f"a = {'[' * 2000}{']' * 2000}\n", f"a = {'9' * 5000}\n"],
    ids=["nested too deep", "oversized integer"],
)
def test_a_config_the_toml_reader_gives_up_on_cannot_be_judged_by_any_rule_that_reads_it(build_repo, capsys, content):
    """SECRET-5: a config the TOML reader gives up on is cannot-judge, not a traceback."""
    repo = build_repo({CONFIG_PATH: content})
    assert check_door(repo) == 2
    capsys.readouterr()
    assert {Rule.PYTHON_FLOOR, Rule.ROOT_LAYOUT} <= {rule for rule, reason in refusals(repo).items() if "is not valid TOML" in reason}


@pytest.mark.skipif(os.geteuid() == 0, reason="root enters a mode-0 folder, so no permission is refused")
def test_a_config_directory_that_cannot_be_entered_is_refused(tmp_path):
    """SECRET-5: permission denied while looking for the config is a ConfigError, not a traceback."""
    config_dir = tmp_path / "quality"
    config_dir.mkdir()
    config_dir.chmod(0)
    try:
        with pytest.raises(ConfigError, match=re.escape("cannot read quality/config.toml: [Errno 13] Permission denied")):
            read_gate_settings(tmp_path)
    finally:
        config_dir.chmod(0o700)


def test_a_config_symlink_leaving_the_repository_is_refused(tmp_path):
    """SECRET-6: a config file that resolves outside the repository is a ConfigError, never read."""
    repo = tmp_path / "repo"
    (repo / "quality").mkdir(parents=True)
    outside = tmp_path / "outside.toml"
    outside.write_text('[gate]\nmandatory_jobs = ["checks"]\nlegacy = "fail"\n')
    (repo / "quality" / "config.toml").symlink_to(outside)
    with pytest.raises(ConfigError, match="outside the repository"):
        read_gate_settings(repo)


def test_a_config_symlink_loop_is_refused(tmp_path):
    """SECRET-7: a self-referencing config symlink is a ConfigError (exit 2), not a RuntimeError traceback."""
    (tmp_path / "quality").mkdir()
    (tmp_path / "quality" / "config.toml").symlink_to("config.toml")
    with pytest.raises(ConfigError, match="^cannot read quality/config.toml: \\[Errno 40\\]"):
        read_gate_settings(tmp_path)


ENTRY = secret_entry()


def test_reads_every_allowed_value_with_its_reason():
    """SECRET-16: [secrets] allow maps each rule, file and value hash to its reason, beside the gate keys."""
    text = f'[gate]\nmandatory_jobs = ["checks"]\n[secrets]\nallow = [{ENTRY}]'
    assert read_tables(text)["secrets"] == {Allowance("aws-access-token", "tests/fixture.py", HASH): "fixture value"}
    assert load_head_settings(text).mandatory_jobs == ("checks",)


@pytest.mark.parametrize("text", [None, '[gate]\nmandatory_jobs = ["checks"]'])
def test_a_config_without_allowances_allows_nothing(text):
    """SECRET-4: an absent config, or one without an allow list, allows nothing."""
    assert read_tables(text)["secrets"] == {}


@pytest.mark.parametrize(
    "text",
    [
        f"[secrets]\nallow = [\"{HASH}\"]",
        '[secrets]\nallow = [{ fingerprint = "a:b:c:1", reason = "a reason" }]',
        f"[secrets]\nallow = [{secret_entry(reason='')}]",
        f"[secrets]\nallow = [{secret_entry(reason='  ')}]",
        f"[secrets]\nallow = [{secret_entry(reason='two\nlines')}]",
        f"[secrets]\nallow = [{secret_entry(rule='')}]",
        f"[secrets]\nallow = [{secret_entry(file='')}]",
        f"[secrets]\nallow = [{secret_entry(secret_sha256='a' * 63)}]",
        f"[secrets]\nallow = [{secret_entry(secret_sha256='A' * 64)}]",
        f"[secrets]\nallow = [{secret_entry(secret_sha256='g' * 64)}]",
        f"[secrets]\nallow = [{ENTRY[:-2]}, extra = 1 }}]",
        f"[secrets]\nallow = [{{ rule = \"r\", file = \"f\", secret_sha256 = \"{HASH}\" }}]",
        f"[secrets]\nallow = [{ENTRY}, {secret_entry(reason='again')}]",
        '[secrets]\nallow = "x"',
        "[secrets]\nignore = []",
        "secrets = 1",
        "not toml [",
    ],
    ids=[
        "bare-string", "fingerprint-form", "empty-reason", "blank-reason", "two-line-reason", "empty-rule",
        "empty-file", "short-hash", "uppercase-hash", "non-hex-hash", "extra-key", "no-reason", "duplicate",
        "allow-not-a-list", "unknown-key", "secrets-not-a-table", "not-toml",
    ],
)
def test_refuses_an_allowance_that_is_not_a_rule_file_hash_and_reason(text):
    """SECRET-21, SECRET-22, SECRET-23, SECRET-24: an allow entry without a reason, with a hash that is not 64 lowercase
    hex, a duplicate of another entry or in the fingerprint form is refused; so is any other entry that is not rule,
    file, hash and reason."""
    with pytest.raises(ConfigError, match="quality/config.toml"):
        read_tables(text)


def test_a_fingerprint_entry_is_refused_naming_secret_sha256():
    """SECRET-24: the message of a fingerprint entry names secret_sha256."""
    with pytest.raises(ConfigError, match="secret_sha256"):
        read_tables('[secrets]\nallow = [{ fingerprint = "a:b:c:1", reason = "a reason" }]')


@pytest.mark.parametrize(
    "extra",
    ['[gate]\nlegacy = "fail"', "[gate]\nwhatever = 1", "[future]\nkey = 1", 'extra = "top-level"'],
    ids=["gate-key", "other-gate-key", "unknown-table", "top-level-key"],
)
def test_the_staged_allow_list_ignores_everything_outside_secrets(extra):
    """VERDICT-58: a newer gate schema cannot stop the staged scan of an older quality."""
    assert load_staged_secret_allowances(f"{extra}\n[secrets]\nallow = [{ENTRY}]") == read_tables(f"[secrets]\nallow = [{ENTRY}]")["secrets"]


def test_a_repository_without_the_file_allows_nothing(tmp_path):
    """SECRET-4: a missing quality/config.toml allows nothing."""
    assert read_tables(read_document(tmp_path))["secrets"] == {}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('[gate]\nmandatory_jobs = ["checks"]', LegacyMode.REPORT),
        ('[gate]\nmandatory_jobs = ["checks"]\nlegacy = "report"', LegacyMode.REPORT),
        ('[gate]\nmandatory_jobs = ["checks"]\nlegacy = "fail"', LegacyMode.FAIL),
    ],
    ids=["key absent", "report", "fail"],
)
def test_legacy_findings_only_fail_when_the_repository_switched_them_on(text, expected):
    """SONAR-40: [gate] legacy is "report" unless the config says "fail"."""
    assert load_head_settings(text).legacy is expected


@pytest.mark.parametrize("value", ['"warn"', '"FAIL"', '""', "true", "1"])
def test_any_other_legacy_value_is_a_config_error(value):
    """SONAR-42: any value but "report" or "fail" is refused, naming the fix."""
    with pytest.raises(ConfigError, match='legacy.*"report" or "fail"'):
        load_head_settings(f'[gate]\nmandatory_jobs = ["checks"]\nlegacy = {value}')


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('[gate]\nmandatory_jobs = ["checks"]', True),
        ('[gate]\nmandatory_jobs = ["checks"]\nsonar = true', True),
        ('[gate]\nmandatory_jobs = ["checks"]\nsonar = false', False),
    ],
    ids=["absent", "true", "false"],
)
def test_the_sonar_key_turns_sonar_off_and_defaults_to_on(text, expected):
    """VERDICT-15, VERDICT-16: [gate] sonar is true unless the config says false."""
    assert load_head_settings(text).sonar is expected


def test_one_read_of_the_config_gives_the_mandatory_jobs_and_the_legacy_mode(tmp_path):
    """SONAR-39: the gate settings of a repository come from its quality/config.toml in one read."""
    (tmp_path / "quality").mkdir()
    (tmp_path / "quality" / "config.toml").write_text('[gate]\nmandatory_jobs = ["checks"]\nlegacy = "fail"\n')
    settings = read_gate_settings(tmp_path)
    assert (settings.mandatory_jobs, settings.legacy) == (("checks",), LegacyMode.FAIL)


QWEN_ALLOWANCE = AdvisoryAllowance(
    "GHSA-462x-pgg6-55fp", "speech/providers/qwen/uv.lock", datetime.date(2027, 1, 31), datetime.date(2026, 10, 21),
    "overnightworks/agent-presentator#371", "gradio caps pillow<13; no image input",
)


def test_an_advisory_allowance_is_read_by_every_loader_that_reads_the_whole_config(tmp_path):
    """ALLOW-1, ALLOW-3: each [[advisories.allow]] entry is one allowance with its id, lock, until, date, item and reason,
    read alike by the gate and by the check."""
    text = f'[gate]\nmandatory_jobs = ["checks"]\n{allowance_config()}'
    (tmp_path / "quality").mkdir()
    (tmp_path / CONFIG_PATH).write_text(text)
    assert load_head_settings(text).advisory_allowances == (QWEN_ALLOWANCE,)
    assert read_tables(read_document(tmp_path))["advisories"] == read_tables(text)["advisories"] == (QWEN_ALLOWANCE,)
    assert read_tables(text)["secrets"] == {}


@pytest.mark.parametrize("text", [None, '[gate]\nmandatory_jobs = ["checks"]'], ids=["no config", "no allowance"])
def test_a_config_without_advisory_allowances_allows_no_advisory(text):
    """ALLOW-1: no config or no [[advisories.allow]] entry allows nothing."""
    assert read_tables(text)["advisories"] == ()


SONGMAKER_DECLARATION = (
    '[gate]\nmandatory_jobs = ["checks"]\n\n[[gate.loosened]]\n'
    "what = 'mandatory job \"Acceptance evidence (integration)\" removed'\n"
    'item = "overnightworks/songmaker#1345"\ndate = 2026-10-20\n'
    'reason = "the operator ruled the requirement shelf machinery out"\n'
)


def test_a_declared_loosening_is_read_with_its_ruling(tmp_path):
    """VERDICT-52: each [[gate.loosened]] entry is one declaration with its what, item, date and reason."""
    (tmp_path / "quality").mkdir()
    (tmp_path / CONFIG_PATH).write_text(SONGMAKER_DECLARATION)
    assert read_gate_settings(tmp_path).loosened == (
        Declaration(
            'mandatory job "Acceptance evidence (integration)" removed',
            "overnightworks/songmaker#1345",
            datetime.date(2026, 10, 20),
            "the operator ruled the requirement shelf machinery out",
        ),
    )


def test_a_config_without_declarations_declares_nothing():
    """VERDICT-52: a config with no [[gate.loosened]] entry declares no loosening."""
    assert load_head_settings('[gate]\nmandatory_jobs = ["checks"]').loosened == ()


CHECK = [CHECK_WORD]
STAGED = list(STAGED_WORDS)
TEXT_DATE_DECLARATION = SONGMAKER_DECLARATION.replace("2026-10-20", '"20.10.2026"')


@pytest.mark.integration
@pytest.mark.parametrize(
    ("command", "config", "code", "line"),
    [
        (CHECK, SONGMAKER_DECLARATION, 0, CLEAN_VERDICT),
        (STAGED, SONGMAKER_DECLARATION, 0, "✓ clean · 1 area"),
        (CHECK, TEXT_DATE_DECLARATION, 0, CLEAN_VERDICT),
        (STAGED, TEXT_DATE_DECLARATION, 0, "✓ clean · 1 area"),
        (STAGED, allowance_config(), 0, "✓ clean · 1 area"),
        (STAGED, "[advisories]\nextra = 1\n" + allowance_config(until="2027-01-31"), 0, "✓ clean · 1 area"),
    ],
    ids=[
        "check", "staged", "check, text date", "staged, text date",
        "staged, an allowance", "staged, a malformed allowance",
    ],
)
def test_the_check_and_the_commit_hook_leave_a_malformed_loosening_to_the_verdict(
    build_repo, capsys, command, config, code, line
):
    """VERDICT-57, VERDICT-58, CHECK-10: a malformed [[gate.loosened]] entry is the verdict's to refuse; neither the check nor the commit hook reads it."""
    repo = build_repo({CONFIG_PATH: config})
    assert door_in(repo, *command) == code
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert "unknown key" not in output
    assert line in output, output


MALFORMED_SECRET = f"[secrets]\nallow = [{secret_entry(reason='')}]\n"


ADVISORY = f"{CONFIG_PATH} [[advisories.allow]]"
ADVISORY_ONE_LINE = f"{ADVISORY} entry 1 needs a non-empty one-line id, lock and reason"
ADVISORY_DATES = f"{ADVISORY} entry 1 needs until and date as TOML dates without a time"
ADVISORY_KEYS = f"{ADVISORY} entry 1 needs exactly an id, a lock, an until, a date, an item and a reason"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("entry", "named"),
    [
        (allowance_config(reason=None), ADVISORY_KEYS),
        (allowance_config() + "extra = 1\n", ADVISORY_KEYS),
        (allowance_config(identifier=""), ADVISORY_ONE_LINE),
        (allowance_config(identifier="  "), ADVISORY_ONE_LINE),
        (allowance_config(identifier="GHSA-a\nb"), ADVISORY_ONE_LINE),
        (allowance_config(lock=""), ADVISORY_ONE_LINE),
        (allowance_config(lock="uv.lock\rx"), ADVISORY_ONE_LINE),
        (allowance_config(reason=""), ADVISORY_ONE_LINE),
        (allowance_config(reason="two\nlines"), ADVISORY_ONE_LINE),
        (allowance_config(item="siehe Chat"), f"{ADVISORY} entry 1 needs {ITEM_NEED}"),
        (allowance_config(until="2027-01-31"), ADVISORY_DATES),
        (allowance_config(until=datetime.datetime(2027, 1, 31)), ADVISORY_DATES),
        (allowance_config(date="2026-10-21"), ADVISORY_DATES),
        (allowance_config(date=datetime.datetime(2026, 10, 21, 10, 0)), ADVISORY_DATES),
        (
            allowance_config() + allowance_config(reason="again"),
            f'{ADVISORY} allows id = "GHSA-462x-pgg6-55fp" in lock = "speech/providers/qwen/uv.lock" twice; one entry per advisory and lock file',
        ),
        ("[advisories]\nignore = []\n", f"{CONFIG_PATH} has unknown key ignore - {KNOWN_KEYS}"),
        ('[advisories]\nallow = "x"\n', f"{CONFIG_PATH} needs [[advisories.allow]] as an array of tables"),
        ("advisories = 1\n", f"{CONFIG_PATH} has [advisories] as a value, not a table"),
    ],
    ids=[
        "missing key", "extra key", "empty id", "blank id", "multi-line id", "empty lock", "multi-line lock",
        "empty reason", "multi-line reason", "item siehe Chat", "text until", "datetime until", "text date",
        "datetime date", "two entries for one id and lock", "unknown key in advisories", "allow not a list",
        "advisories not a table",
    ],
)
def test_a_malformed_advisory_allowance_cannot_be_judged_by_the_verdict_and_the_advisory_rule(
    capsys, run_env, entry, named
):
    """ALLOW-12, ALLOW-13, ALLOW-14, ALLOW-15, ALLOW-16, ALLOW-17, ALLOW-18: a malformed [advisories] entry is exit 2 in the verdict and the advisory rule alone."""
    repo, _ = run_env
    (repo / CONFIG_PATH).write_text(entry + '[gate]\nmandatory_jobs = ["checks"]\n')
    assert cli.main(["verdict"], fetcher_for=lambda token: lambda url: ("{}", None)) == 2
    verdict = capsys.readouterr().err.splitlines()
    assert (verdict[0].startswith("error: "), named in verdict[0]) == (True, True), verdict
    assert check_door(repo) == 2
    capsys.readouterr()
    assert {rule for rule, reason in refusals(repo).items() if named in reason} == {Rule.ADVISORY}


@pytest.mark.parametrize("entry", [allowance_config(reason=None), allowance_config(until="2027-01-31")])
def test_a_malformed_advisory_allowance_shows_the_example(entry):
    """REFUSAL-24: the refusal of an [[advisories.allow]] entry carries the example of how to write one."""
    with pytest.raises(ConfigError) as refused:
        read_tables(entry)
    assert refused.value.example == config.ADVISORY_ALLOWANCE_EXAMPLE


@pytest.mark.integration
def test_the_verdict_refuses_a_malformed_secret_allowance_as_check_does(capsys, run_env):
    """ALLOW-18: one validator reads the whole config, so the verdict refuses a malformed [secrets] entry too."""
    repo, _ = run_env
    (repo / CONFIG_PATH).write_text('[gate]\nmandatory_jobs = ["checks"]\n' + MALFORMED_SECRET)
    assert cli.main(["verdict"], fetcher_for=lambda token: lambda url: ("{}", None)) == 2
    assert "[secrets] allow entry" in capsys.readouterr().err


LAYOUT_RULE_IDS = "agents-md, file-suffix, script-header, script-name, test-import, test-layout"


@pytest.mark.parametrize(
    ("entries", "message"),
    [
        (
            '[[layout.allow]]\npath = "NOTES"\nrule = "size"\nreason = "r"\nends = "#2"\n',
            f"{CONFIG_PATH} [[layout.allow]] entry 1 needs rule as one of {LAYOUT_RULE_IDS}",
        ),
        (
            '[[layout.allow]]\npath = "NOTES"\nrule = "file-suffix"\nreason = "r"\nends = "#2"\n' * 2,
            f'{CONFIG_PATH} [[layout.allow]] declares path = "NOTES" for rule = "file-suffix" twice; one declaration per rule and path',
        ),
        (
            '[[layout.allow]]\npath = "NOTES"\nrule = [1]\nreason = "r"\nends = "#2"\n',
            f"{CONFIG_PATH} [[layout.allow]] entry 1 needs rule as one of {LAYOUT_RULE_IDS}",
        ),
        (
            '[[layout.allow]]\npath = "NOTES"\nrule = "naming"\nreason = "r"\nends = "#2"\n',
            f"{CONFIG_PATH} [[layout.allow]] entry 1 needs rule as one of {LAYOUT_RULE_IDS}",
        ),
    ],
    ids=["an unknown rule", "a duplicate declaration", "an unhashable rule", "the naming rule"],
)
def test_a_layout_allowance_refusal_names_the_rules_in_plain_words(entries, message):
    """REFUSAL-23, NAMING-17: the refusal of a [[layout.allow]] entry prints rule ids as plain words, never an enum's or a list's repr."""
    with pytest.raises(ConfigError) as refused:
        read_tables(entries)
    assert refused.value.fact == message


def test_no_config_table_declares_a_naming_deviation():
    """NAMING-17: the deviations are quality's own file, so a `[[naming.allow]]` table is an unknown key."""
    with pytest.raises(ConfigError) as refused:
        read_tables('[[naming.allow]]\nname = "x"\n')
    assert refused.value.fact.startswith(f"{CONFIG_PATH} has unknown key naming")


def test_a_layout_declaration_for_agents_md_is_read_as_written():
    """AGENTS-20: `agents-md` is a layout rule, so its entry is accepted by the one reader of `[[layout.allow]]`."""
    entry = '[[layout.allow]]\npath = "docs/AGENTS.md"\nrule = "agents-md"\nreason = "r"\nends = "#2"\n'
    assert read_tables(entry)["layout"] == (LayoutAllowance("docs/AGENTS.md", Rule.AGENTS_MD, "r", "#2"),)


BAD_LAYOUT_ENTRY = '[[layout.allow]]\npath = "dir/"\nrule = "agents-md"\nreason = "r"\nends = "#2"\n'


@pytest.mark.integration
@pytest.mark.parametrize("tracked", [{}, {"AGENTS.md": "# guidance\n"}], ids=["no AGENTS.md", "an AGENTS.md"])
@pytest.mark.parametrize("malformed", ["layout = 1\n", BAD_LAYOUT_ENTRY], ids=["layout not a table", "a bad entry"])
def test_a_malformed_layout_config_refuses_the_agents_md_row(build_repo, tracked, malformed):
    """AGENTS-20: the row cannot judge, with or without a tracked AGENTS.md, as for each other layout rule."""
    repo = build_repo({**tracked, CONFIG_PATH: malformed + GATE_WITH_CHECKS})
    assert {Rule.AGENTS_MD, Rule.FILE_SUFFIX} <= refusals(repo).keys()


GATE_WITH_CHECKS = '[gate]\nmandatory_jobs = ["checks"]\n'
TYPES_DECLARATION = GeneratedFile(
    TYPES_FILE, "checks", "#174", datetime.date(2026, 10, 30), "written by scripts/generate_types.py, proven by its --check"
)


def test_a_generated_file_is_read_by_every_loader_that_reads_the_whole_config(tmp_path):
    """GENERATED-5: a declaration with the exact path of one file and a job the gate lists is read as written, with its
    item, date and reason, by the gate and by the check."""
    text = GATE_WITH_CHECKS + generated_config()
    (tmp_path / "quality").mkdir()
    (tmp_path / CONFIG_PATH).write_text(text)
    assert load_head_settings(text).generated_files == (TYPES_DECLARATION,)
    assert read_tables(read_document(tmp_path))["size"] == read_tables(text)["size"] == (TYPES_DECLARATION,)


@pytest.mark.parametrize("text", [None, GATE_WITH_CHECKS], ids=["no config", "no declaration"])
def test_a_config_without_generated_files_declares_none(text):
    """A config without the file, or without a `[[size.generated]]` entry, declares no file: nothing is left out of the
    size rule."""
    assert read_tables(text)["size"] == ()


GENERATED = f"{CONFIG_PATH} [[size.generated]]"
GENERATED_KEYS = f"{GENERATED} entry 1 needs exactly a path, a job, an item, a date and a reason"
GENERATED_PATH = f"{GENERATED} entry 1 needs {FILE_PATH_NEED}"
MALFORMED_GENERATED = [
    (generated_config(path=None), GENERATED_KEYS),
    (generated_config() + "extra = 1\n", GENERATED_KEYS),
    (generated_config(path="frontend/src/lib/api/"), GENERATED_PATH),
    (generated_config(path="frontend/**/types.ts"), GENERATED_PATH),
    (generated_config(path="../types.ts"), GENERATED_PATH),
    (generated_config(path="/types.ts"), GENERATED_PATH),
    (generated_config(job="Backend (Python 3.12)"), f"{GENERATED} entry 1 needs job as one of [gate] mandatory_jobs, the job whose generator check proves the file"),
    (generated_config(item="siehe Chat"), f"{GENERATED} entry 1 needs {ITEM_NEED}"),
    (generated_config(date="2026-10-30"), f"{GENERATED} entry 1 needs {DATE_NEED}"),
    (generated_config(date=datetime.datetime(2026, 10, 30, 9, 0)), f"{GENERATED} entry 1 needs {DATE_NEED}"),
    (generated_config(reason="two\nlines"), f"{GENERATED} entry 1 needs a non-empty one-line reason"),
    (generated_config(reason=""), f"{GENERATED} entry 1 needs a non-empty one-line reason"),
    (generated_config() + generated_config(reason="again"), f'{GENERATED} declares path = "{TYPES_FILE}" twice; one entry per file'),
    ('[size]\nignore = []\n', f"{CONFIG_PATH} has unknown key ignore - {KNOWN_KEYS}"),
    ('[size]\ngenerated = "x"\n', f"{CONFIG_PATH} needs [[size.generated]] as an array of tables"),
    ("size = 1\n", f"{CONFIG_PATH} has [size] as a value, not a table"),
]
MALFORMED_GENERATED_IDS = [
    "missing key", "extra key", "folder", "pattern", "dot-dot", "absolute path", "job no mandatory job", "item siehe Chat",
    "text date", "datetime", "two-line reason", "empty reason", "two entries for one path", "unknown key in size",
    "generated not a list", "size not a table",
]


@pytest.mark.parametrize(("entry", "named"), MALFORMED_GENERATED, ids=MALFORMED_GENERATED_IDS)
def test_a_malformed_generated_file_is_refused_with_the_entry_and_the_example(entry, named):
    """GENERATED-6: each malformed declaration is refused by both loaders, naming the entry and carrying the example."""
    text = entry + GATE_WITH_CHECKS
    for load in (read_tables, load_head_settings):
        with pytest.raises(ConfigError) as refused:
            load(text)
        assert (refused.value.fact, refused.value.example) == (named, config.GENERATED_FILE_EXAMPLE)


def test_a_generated_file_naming_a_job_needs_the_config_to_list_mandatory_jobs():
    """GENERATED-6: a config without `[gate] mandatory_jobs` lists no job, so a declaration is refused."""
    text = generated_config()
    with pytest.raises(ConfigError, match="job as one of") as refused:
        read_tables(text)
    assert "[[size.generated]] entry" in str(refused.value)


@pytest.mark.parametrize(
    ("jobs", "job"),
    [("[1]", "1"), ('[""]', '""'), ('"checks"', '"c"')],
    ids=["number", "empty name", "not a list"],
)
def test_a_generated_file_needs_mandatory_jobs_that_are_non_empty_names(jobs, job):
    """GENERATED-6: a job is compared only with valid job names, so an unusable `mandatory_jobs` refuses a declaration
    in every loader."""
    text = f"[gate]\nmandatory_jobs = {jobs}\n" + generated_config(job=None) + f"job = {job}\n"
    for load in (read_tables, load_head_settings):
        with pytest.raises(ConfigError, match="job as one of") as refused:
            load(text)
        assert "[[size.generated]] entry" in str(refused.value)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("command", "refusal"),
    [([CHECK_WORD], f"{refusal_row('debt')}"), (["check", "debt", "--fix"], f"{refusal_row('debt')}")],
    ids=["check", "check debt --fix"],
)
def test_a_malformed_generated_file_stops_the_size_rule_and_the_fix(build_repo, capsys, command, refusal):
    """GENERATED-7: a malformed declaration makes `check` and `check debt --fix` refuse on the `debt` row, exit 2, and
    write nothing."""
    repo = build_repo({CONFIG_PATH: GATE_WITH_CHECKS + generated_config(job="other")})
    assert door_in(repo, *command) == 2
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert refusal in output
    assert "[[size.generated]]" in output
    assert not (repo / "quality" / "baseline.toml").exists()


@pytest.mark.integration
def test_the_verdict_refuses_a_malformed_generated_file_naming_the_side(capsys, run_env):
    """GENERATED-8, VERDICT-40: the verdict refuses a malformed declaration at the head, exit 2, naming its table and
    sending the author to push the fix."""
    repo, _ = run_env
    (repo / CONFIG_PATH).write_text(GATE_WITH_CHECKS + generated_config(job="other"))
    assert cli.main(["verdict"], fetcher_for=lambda token: lambda url: ("{}", None)) == 2
    err = capsys.readouterr().err
    assert "push the fix; the gate judges the new commit" in err
    assert "[[size.generated]]" in err


def test_spec_citation_declarations_are_read_as_written_by_every_loader_that_reads_the_whole_config(tmp_path):
    """CITE-14, CITE-15: a foreign prefix with its owner and an implemented document with its item, date and reason are
    read back, in file order, by the check, and the implemented documents by the gate."""
    text = GATE_WITH_CHECKS + declaring(foreign_entry("LANG"), foreign_entry("REQ-AUTH"), implemented_entry("docs/calling.md"))[CONFIG_PATH]
    (tmp_path / "quality").mkdir()
    (tmp_path / CONFIG_PATH).write_text(text)
    documents = (ImplementedDocument("docs/calling.md", "#974", datetime.date(2026, 11, 23), "its implementers' tests cite its rules"),)
    prefixes = (ForeignPrefix("LANG", "overnightworks/design"), ForeignPrefix("REQ-AUTH", "overnightworks/design"))
    declared = read_document(tmp_path).spec_citations()
    assert (declared.foreign_prefixes, declared.implemented_documents) == (prefixes, documents)
    assert load_head_settings(text).implemented_documents == documents


@pytest.mark.parametrize("text", [None, GATE_WITH_CHECKS], ids=["no config", "no declaration"])
def test_a_config_without_spec_citation_declarations_declares_none(text):
    """CITE-14, CITE-15."""
    declared = load_document(text).spec_citations()
    assert (declared.foreign_prefixes, declared.implemented_documents) == ((), ())


def test_the_commit_hook_ignores_a_malformed_spec_citation_table():
    """CITE-16, VERDICT-58: `check secrets --staged` reads only [secrets]."""
    assert load_staged_secret_allowances(implemented_entry("docs/") + "[spec_citations]\nextra = 1\n") == {}


def test_the_commit_hook_ignores_a_malformed_size_table():
    """VERDICT-58: the commit hook ignores a malformed [size] table."""
    assert load_staged_secret_allowances(generated_config(job="other") + "[size]\nextra = 1\n") == {}


def read_one_table(table: str | None):
    """The reader of `table` over a config text: the table's own method, or the parse alone where the document is refused."""
    return lambda text: load_document(text) if table is None else TABLE_READERS[table](load_document(text))


def refused_by(refusal: Refusal, loader: str, tmp_path) -> ConfigError:
    """The error `loader` raises for `refusal`; a directory where the file should be is read from disk."""
    if refusal.directory:
        (tmp_path / "quality" / "config.toml").mkdir(parents=True)
        read = {"tables": read_document, "gate": read_gate_settings}[loader]
        argument = tmp_path
    else:
        read = {"tables": read_one_table(refusal.table), "gate": load_head_settings, "staged": load_staged_secret_allowances}[loader]
        argument = refusal.text
    with pytest.raises(ConfigError) as refused:
        read(argument)
    return refused.value


REFUSALS = all_refusals()


@pytest.mark.parametrize(
    ("refusal", "loader"),
    [(refusal, loader) for refusal in REFUSALS for loader in refusal.loaders],
    ids=[f"{refusal.id} ({loader})" for refusal in REFUSALS for loader in refusal.loaders],
)
def test_a_config_refusal_carries_its_whole_fact_and_its_example_apart(refusal, loader, tmp_path):
    """REFUSAL-20, REFUSAL-21, REFUSAL-24, PRWORKFLOW-3, CITE-16, CITE-33, CITE-34, MARKERALLOW-1, MARKERALLOW-2, MARKERALLOW-3, MARKERALLOW-4, MARKERALLOW-5, SONAR-132, SONAR-133, SONAR-142, DEAD-22, DEAD-24, DEAD-30, OWNER-1, OWNER-2, OWNER-3, OWNER-4: every refusal names its table, entry position and
    unmet need as the fact, without a Python repr, and carries the example the table owns as TOML lines, or none."""
    error = refused_by(refusal, loader, tmp_path)
    assert (error.fact, error.example) == (refusal.fact, refusal.example)


def test_the_refusals_use_every_example_and_every_refusal_without_one():
    """the rows hold every example constant and the refusals the trace gives none."""
    assert {refusal.example for refusal in REFUSALS} == {
        None, config.EXAMPLE, config.LEGACY_EXAMPLE, config.SONAR_EXAMPLE, config.SONAR_OFF_EXAMPLE, config.ALLOWANCE_EXAMPLE,
        config.LOOSENED_EXAMPLE, config_allowances.PROGRAM_OWNER_EXAMPLE,
        config.ADVISORY_ALLOWANCE_EXAMPLE, config_allowances.ROOT_ALLOWANCE_EXAMPLE, config_allowances.LAYOUT_ALLOWANCE_EXAMPLE,
        config_allowances.PYTHON_ALLOWANCE_EXAMPLE, config_allowances.COMPOSE_ALLOWANCE_EXAMPLE, config_allowances.WORKFLOW_ALLOWANCE_EXAMPLE,
        config_allowances.MARKER_ALLOWANCE_EXAMPLE, config_allowances.SONAR_ALLOWANCE_EXAMPLE, config_allowances.DEAD_ALLOWANCE_EXAMPLE, config_allowances.DEAD_LIBRARY_EXAMPLE,
        config.GENERATED_FILE_EXAMPLE, config.FOREIGN_PREFIX_EXAMPLE, config.IMPLEMENTED_DOCUMENT_EXAMPLE,
    }


def test_the_one_line_form_of_a_refusal_is_its_fact_then_like_and_the_example_lines():
    """The one-line form of a refusal, for the doors that print a single line, is its fact, then `like:` and the
    example lines."""
    assert str(ConfigError("no", ("[t]", "a = 1"))) == "no, like:\n[t]\na = 1"
    assert str(ConfigError("no")) == "no"


EXAMPLES = {
    "gate": config.EXAMPLE, "legacy": config.LEGACY_EXAMPLE, "sonar": config.SONAR_EXAMPLE, "sonar off": config.SONAR_OFF_EXAMPLE, "secrets": config.ALLOWANCE_EXAMPLE,
    **{table.name: table.example for table in ARRAY_TABLES},
}


@pytest.mark.parametrize("lines", EXAMPLES.values(), ids=EXAMPLES.keys())
def test_an_example_as_printed_with_its_indent_is_toml(lines):
    """REFUSAL-18: the lines a person copies, four spaces deep as `next:` prints them, parse as TOML."""
    assert isinstance(lines, tuple)
    tomllib.loads("\n".join(f"    {line}" for line in lines))


@pytest.mark.parametrize("table", ARRAY_TABLES, ids=[table.name for table in ARRAY_TABLES])
def test_an_example_entry_is_accepted_beside_a_gate_that_lists_its_job(table):
    """REFUSAL-18: each array table's example parses as TOML and is a config the reader accepts."""
    lines = table.example
    document = tomllib.loads("\n".join(lines))
    job = document.get("size", {}).get("generated", [{}])[0].get("job", "checks")
    text = f"[gate]\nmandatory_jobs = [{json.dumps(job)}]\n" + "\n".join(lines)
    assert load_head_settings(text).mandatory_jobs == (job,)
    entries_read = len(load_head_settings(text).loosened) + sum(
        len(part) for read in read_tables(text).values() if read is not None
        for part in (read if isinstance(read, SpecCitationDeclarations | DeadTable) else (read,))
    )
    assert entries_read == 1


def test_the_gate_example_is_accepted():
    """REFUSAL-18, VERDICT-4: the example of a missing or malformed [gate] is a valid gate."""
    text = "\n".join(config.EXAMPLE)
    assert load_head_settings(text).mandatory_jobs == tuple(tomllib.loads(text)["gate"]["mandatory_jobs"])


def test_the_secrets_example_holds_a_placeholder_hash_a_person_fills():
    """REFUSAL-18: [secrets]'s example parses as TOML; its hash is a placeholder, so the reader refuses it."""
    text = "\n".join(config.ALLOWANCE_EXAMPLE)
    assert tomllib.loads(text)["secrets"]["allow"][0]["rule"]
    with pytest.raises(ConfigError, match="secret_sha256 as 64 lowercase hex digits"):
        read_tables(text)


def test_the_array_of_tables_form_and_the_inline_form_of_the_same_entries_read_equal_allowances():
    """SECRET-17, LENGTH-15: quality prints the block form; a file that holds the inline list reads the same."""
    fields = [("aws-access-token", "a.py", "first"), ("generic-api-key", "b.py", "second")]
    inline = secrets_text(*(secret_entry(rule=rule, file=file, reason=reason) for rule, file, reason in fields))
    blocks = "".join(
        f'{config.SECRETS_ALLOWANCE_HEADING}\nrule = "{rule}"\nfile = "{file}"\nsecret_sha256 = "{HASH}"\nreason = "{reason}"\n'
        for rule, file, reason in fields
    )
    assert read_tables(blocks)["secrets"] == read_tables(inline)["secrets"]


def toml_escaped(value: str) -> str:
    """`value` written with a \\U escape for every character, so any character reaches the config as itself."""
    return "".join(f"\\U{ord(character):08x}" for character in value)


AWKWARD_CHARACTERS = ["\"", "\\", "\t", "\x1b", "\x7f", "\x85", "\u202e", "\u2028", "\U000e0001", "\U0001f600"]
AWKWARD_IDS = ["quote", "backslash", "tab", "ESC", "DEL", "U+0085", "U+202E", "U+2028", "U+E0001", "U+1F600"]
QUOTED = r'"(?:[^"\\]|\\.)*"'


@pytest.mark.parametrize("character", AWKWARD_CHARACTERS, ids=AWKWARD_IDS)
def test_a_repeated_value_is_quoted_so_that_its_printed_form_reads_back_as_the_value(character):
    """REFUSAL-20: the fact passed through the one escaping holds the value as a TOML string."""
    value = f"a{character}b"
    entries = f'[[root.allow]]\nentry = "{toml_escaped(value)}"\nreason = "r"\nends = "#2"\n' * 2
    with pytest.raises(ConfigError) as refused:
        read_tables(entries)
    printed = printable(refused.value.fact)
    quoted = re.search(rf"entry = ({QUOTED}) twice", printed)
    assert quoted, printed
    assert tomllib.loads(f"value = {quoted.group(1)}")["value"] == value
    assert not set(printed) & {"\n", "\r", "\u2028", "\u2029"}


@pytest.mark.parametrize("character", AWKWARD_CHARACTERS, ids=AWKWARD_IDS)
def test_an_unknown_key_that_is_no_bare_key_is_quoted_so_that_it_reads_back_as_the_key(character):
    """REFUSAL-21: an unknown key that is no bare key stands as a TOML string, read back as the scenario's key."""
    key = f"a{character}b"
    text = f'[root]\n"{toml_escaped(key)}" = 1\n'
    with pytest.raises(ConfigError) as refused:
        read_tables(text)
    printed = printable(refused.value.fact)
    quoted = re.search(rf"unknown key ({QUOTED}) - ", printed)
    assert quoted, printed
    assert tomllib.loads(f"{quoted.group(1)} = 1") == {key: 1}


def test_a_bare_unknown_key_stands_unquoted_and_any_other_stands_as_a_toml_string():
    """REFUSAL-21: a non-empty key of A-Z, a-z, 0-9, `_` and `-` is bare."""
    with pytest.raises(ConfigError) as refused:
        read_tables('[root]\nAb_9-z = 1\n"" = 2\n')
    assert refused.value.fact.startswith(f'{CONFIG_PATH} has unknown keys "", Ab_9-z - ')


def test_the_languages_table_names_the_render_pass_job_beside_the_mandatory_jobs():
    """RENDER-3: the one validated document hands the check the declared job and the gate's mandatory jobs."""
    document = load_document(f'{GATE_WITH_CHECKS}\n[languages]\nrender_pass = "render"\n')
    assert (document.render_pass_job(), document.mandatory_jobs()) == ("render", ("checks",))


@pytest.mark.parametrize("text", [None, GATE_WITH_CHECKS], ids=["no config", "no table"])
def test_a_config_without_the_languages_table_declares_no_render_pass(text):
    """RENDER-3."""
    assert load_document(text).render_pass_job() is None


@pytest.mark.parametrize(
    "languages",
    ['render_pass = ""', 'render_pass = "  "', "render_pass = 1", "render_pass = true", 'render_pass = ["render"]', 'other = "render"'],
    ids=["empty", "blank", "number", "boolean", "list", "unknown key"],
)
def test_the_languages_table_refuses_another_key_and_a_value_that_is_no_job_name(languages):
    """RENDER-3: exit 2 the way other config errors are."""
    with pytest.raises(ConfigError, match=r"quality/config.toml .*render_pass"):
        read_tables(f"{GATE_WITH_CHECKS}\n[languages]\n{languages}\n")


def test_a_languages_entry_that_is_no_table_is_refused():
    """RENDER-3."""
    with pytest.raises(ConfigError, match=r"\[languages\] as a value, not a table"):
        read_tables('languages = "x"\n')


UNTIL = datetime.date(2999, 12, 31)


@pytest.mark.parametrize("side", [ConfigSide.HEAD, ConfigSide.BASE], ids=["head", "base"])
def test_a_full_sonar_allowance_is_read_back_on_either_side(side):
    """SONAR-131, SONAR-132: an entry with exactly its six keys is read whole, on the base side too."""
    text = GATE_WITH_CHECKS + SONAR_ALLOW.entry()
    expected = SonarAllowance(1, "src/a.py", "python:S4790", UNTIL, "#1", datetime.date(2026, 11, 11), "ruled")
    assert load_gate_settings(text, side=side).sonar_allowances == (expected,)


def test_two_sonar_allowances_of_one_rule_in_two_paths_are_both_read():
    """SONAR-131: one entry stands per path and rule, so a rule may stand in two files."""
    text = GATE_WITH_CHECKS + SONAR_ALLOW.entry(path="src/a.py") + SONAR_ALLOW.entry(path="src/b.py")
    assert [(entry.path, entry.rule) for entry in load_head_settings(text).sonar_allowances] == [
        ("src/a.py", "python:S4790"), ("src/b.py", "python:S4790"),
    ]
