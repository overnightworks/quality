"""The help texts of the quality commands and the area list that CHECK_HELP is built from."""

import textwrap

from quality import baseline_file, checkout, fleet, fleet_ci_time, gate_calls, sonar
from quality.rules import Area

QUALITY_HELP = """\
usage: quality COMMAND [-v]

Commands:
  check [AREA ...] [--staged] [--fix] [--dry-run]
      Check this repository against the fleet's rules, with the quality
      release its gate pins.
  loosenings
      List the gate loosenings this branch would show in its pull request.
  secrets --files0-from -
      Scan the files named on standard input for secrets; rows name a file by
      its position.
  merge OWNER/REPO#N --head SHA [--dry-run]
      Merge a pull request whose gate is red only for legacy findings or
      loosenings, at the head its reviewers judged.
  restore-gate OWNER/REPO
      Switch a repository's quality_gate on again after a merge that was killed
      or could not switch it back.
  report
      Measure every fleet repository: size, debt, the gate release it pins.
  twins find [WORDS ...] [--like FILE[:NAME]] [--kind KIND] [--json] [--offline]
      Search the fleet for functions and shapes matching words or a reference.
  twins diff [BASE] [--kind KIND] [--json] [--offline]
      Compare changed functions and shapes against the fleet and flag twins.
  twins scan [--kind KIND] [--json] [--offline]
      Cluster cross-repo twin functions and shapes across the fleet.

Run by the gate, not by people:
  verdict
      Decide whether this pull request may merge.
  sonar properties
      Refuse a properties file, token or coverage report the scan must not
      start with.
  sonar scanner
      Install the pinned scanner once its signature checks against the key
      file quality ships.
  sonar findings
      Wait for this run's analysis, then count its open findings.

Options:
  --version   the installed version and the release this repository's gate pins
  -h, --help  show this help

Every command takes -v: the raw scanner output, never a secret.
Exit codes: 0 yes, 1 no, 2 could not answer, 130 interrupted.
"""

AREA_COLUMN = max(map(len, Area))
AREA_HELP_WIDTH = 76


def _area_entry(area: Area) -> str:
    return textwrap.fill(area.help_line, AREA_HELP_WIDTH, initial_indent=f"  {area:<{AREA_COLUMN}}  ", subsequent_indent=" " * (AREA_COLUMN + 4))


AREA_ENTRIES = "\n".join(map(_area_entry, Area))

CHECK_HELP = f"""\
usage: quality check [AREA ...] [--staged] [--fix] [--dry-run] [-v]

Check this repository against the fleet's rules, with the quality release
its gate pins.

Areas (default: all):
{AREA_ENTRIES}

Options:
  --staged      secrets in exactly what the next commit records; the commit
                hook runs: quality check secrets --staged
  --fix         lower the debt ceiling ({baseline_file.BASELINE_PATH}) where code
                shrank, or record it the first time; never raises it
  --dry-run     with --fix: show what would change, write nothing
  -v            show the raw scanner output, never a secret
  -h, --help    show this help

Exit codes: 0 clean, 1 findings, 2 could not check, 130 interrupted.
"""

LOOSENINGS_HELP = """\
usage: quality loosenings [-v]

List the gate loosenings the pull request of the checked-out commit would
show, before one exists: HEAD against its merge base with origin/main as last
fetched, by the release this branch pins. The pull request's verdict compares
with main as it then stands, by the release pinned there, and also judges the
jobs.

Options:
  -v          show the raw scanner output; the command runs no scanner
  -h, --help  show this help

Exit codes: 0 no loosening, or every one declared (the verdict stays red for
those), 1 an undeclared loosening or an unmatched declaration, 2 could not
compare, 130 interrupted.
"""

SECRETS_HELP = """\
usage: quality secrets --files0-from - [-v]

Scan the files named on standard input, each name ended by a NUL byte as
`find -print0` writes them, for secrets with the pinned gitleaks. A row names
a file by its position in that list, counted from 1, and never shows its name
or a value. It is not `quality check secrets`, which judges a repository's
committed history.

Options:
  --files0-from -  read the names from standard input, the only source
  -v               show the raw scanner output, never a secret
  -h, --help       show this help

Exit codes: 0 clean, 1 secrets found, 2 could not check, 130 interrupted.
"""

MERGE_HELP = """\
usage: quality merge OWNER/REPO#N --head SHA [--dry-run] [-v]

Merge a pull request whose gate is red only for legacy findings or loosenings,
at the head its reviewers judged; without that head, or at another one, the
door refuses.

Options:
  --head SHA  the head's full commit sha, 40 hexadecimal digits in lower case
  --dry-run   show the rows, then stop: nothing changes, exit 0 where the door
              would merge
  -v          show the raw scanner output; the door runs no scanner
  -h, --help  show this help

Exit codes: 0 merged, 1 refused, 2 could not check or do, 130 interrupted.
"""

RESTORE_HELP = """\
usage: quality restore-gate OWNER/REPO [-v]

Switch a repository's quality_gate on again after a merge that was killed or
could not switch it back. It sends the door's switch-on request under the gh
login, whatever the property holds, and prints the gate's row.

Options:
  -v          show the raw scanner output; the command runs no scanner
  -h, --help  show this help

Exit codes: 0 switched on, 2 could not switch it on, 130 interrupted.
"""

REPORT_HELP = f"""\
usage: quality report [--ci-time-json] [-v]

Measure every fleet repository {fleet.FLEET_PATH} selects: size, debt, the gate
release it pins, whether {checkout.DEFAULT_BRANCH} requires {gate_calls.VERDICT_CHECK}, the CI time of the
last {fleet_ci_time.WINDOW_DAYS} days. A row per repository goes to stderr, the six markdown tables to
stdout and to the step summary.

Options:
  --ci-time-json  also write the weekly CI time to {fleet_ci_time.DOCUMENT_PATH}
  -v              show the raw scanner output; the report runs no scanner
  -h, --help      show this help

Exit codes: 0 every repository measured, 1 a repository ungated, 2 could not
            answer, 130 interrupted.
"""


VERDICT_HELP = """\
usage: quality verdict [-v]

Run by the gate, not by people: decide whether this pull request may merge,
from the jobs of the running workflow and the loosenings of this checkout
against the pull request's base.

Options:
  -v          show the raw scanner output; the verdict runs no scanner
  -h, --help  show this help

Exit codes: 0 green, 1 red, 2 could not judge, 130 interrupted.
"""

SONAR_HELP = """\
usage: quality sonar COMMAND [-v]

Run by the gate, not by people: the three steps of gate.yml's sonar job.

Commands:
  properties
      Refuse a properties file, token or coverage report the scan must not
      start with, then hand the scan its arguments.
  scanner
      Install the pinned scanner where the scan finds it, once its signature
      checks against the key file quality ships.
  findings
      Wait for this run's analysis, then judge its open findings and its
      quality gate.

Options:
  -h, --help  show this help

Exit codes: 0 clean, 1 findings, 2 could not judge, 130 interrupted.
"""

SONAR_PROPERTIES_HELP = """\
usage: quality sonar properties [-v]

Run by the gate before the scan: refuse a sonar-project.properties, token,
coverage report or tracked .scannerwork/ the scan must not start with, then
hand the scan its arguments in the step output. With [gate] sonar = false in
quality/config.toml it refuses a properties file or a passed token instead.
On a run that is neither a pull request nor on the default branch it hands
over sonar=off after those refusals: SonarCloud serves no other run.

Options:
  -v          show the raw scanner output; the step runs no scanner
  -h, --help  show this help

Exit codes: 0 clean, off or unserved, 2 could not judge, 130 interrupted.
"""

SONAR_SCANNER_HELP = """\
usage: quality sonar scanner [-v]

Run by the gate before the scan: download the pinned scanner and its
signature, check the signature against the key file quality ships, and
install the scanner into the runner tool cache, where the scan action finds
it. No key server is asked. The step names the version and the key's
fingerprint in SCANNER_VERSION and SCANNER_SIGNER_FINGERPRINT.

Options:
  -v          show the raw scanner output; the step runs no scanner
  -h, --help  show this help

Exit codes: 0 installed or already there, 2 could not install,
130 interrupted.
"""

SONAR_FINDINGS_HELP = f"""\
usage: quality sonar findings [-v]

Run by the gate after the scan: wait for this run's own analysis
({sonar.TASK_FILE}), then judge its open findings, the default
branch's legacy count and, on a pull request, SonarCloud's quality gate. It
needs quality/config.toml with [gate] mandatory_jobs. On a run that is
neither a pull request nor on the default branch it asks SonarCloud for
nothing and prints the unserved note.

Options:
  -v          show the raw scanner output; the step runs no scanner
  -h, --help  show this help

Exit codes: 0 clean or unserved, 1 findings, 2 could not judge,
130 interrupted.
"""

TWINS_HELP = """\
usage: quality twins COMMAND [OPTIONS] [-v]

Search, compare and cluster cross-repo twin functions and data shapes across
local sibling clones of the fleet.

Commands:
  find [WORDS ...] [--like FILE[:NAME]] [--kind KIND] [--json] [--offline]
      Search the fleet for functions and shapes matching words or a reference.
  diff [BASE] [--kind KIND] [--json] [--offline]
      Compare changed functions and shapes against the fleet and flag twins.
  scan [--kind KIND] [--json] [--offline]
      Cluster cross-repo twin functions and shapes across the fleet.

Options:
  -h, --help  show this help

Exit codes: 0 answered, 2 could not answer, 130 interrupted.
"""

TWINS_FIND_HELP = """\
usage: quality twins find [WORDS ...] [--like FILE[:NAME]]
       [--kind KIND] [--json] [--offline] [-v]

Search the fleet's production and test-support functions and data shapes by
words (with prefix matching) or by similarity to a reference file or symbol.

Options:
  --like FILE[:NAME]  find functions or shapes similar to FILE or FILE's NAME
  --kind KIND         what to search: all (default), functions, shapes
  --json              write one JSON object on stdout
  --offline           search local sibling clones without querying GitHub
  -v                  show the raw scanner output; twins runs no scanner
  -h, --help          show this help

Exit codes: 0 answered, 2 could not answer, 130 interrupted.
"""

TWINS_DIFF_HELP = """\
usage: quality twins diff [BASE] [--kind KIND] [--json] [--offline] [-v]

Compare functions and data shapes added or edited since BASE (default:
origin/<default branch>) against the fleet, and report edited items that have
sibling twins in other repositories.

Options:
  --kind KIND  what to compare: all (default), functions, shapes
  --json       write one JSON object on stdout
  --offline    search local sibling clones without querying GitHub
  -v           show the raw scanner output; twins runs no scanner
  -h, --help   show this help

Exit codes: 0 answered, 2 could not answer, 130 interrupted.
"""

TWINS_SCAN_HELP = """\
usage: quality twins scan [--kind KIND] [--json] [--offline] [-v]

Cluster cross-repo twin functions and data shapes across the fleet, keeping
production and test-support pools separate. Online mode refuses behind or
missing local clones so the full fleet is covered.

Options:
  --kind KIND  what to cluster: all (default), functions, shapes
  --json       write one JSON object on stdout
  --offline    scan local sibling clones without querying GitHub
  -v           show the raw scanner output; twins runs no scanner
  -h, --help   show this help

Exit codes: 0 answered, 2 could not answer, 130 interrupted.
"""
