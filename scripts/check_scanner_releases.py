"""Opens an issue on quality's board for each scanner release newer than its pin in quality's mise manifest:
`report.yml` runs it weekly and on dispatch, because no dependency updater reads that file.

    <quality's environment>/bin/python scripts/check_scanner_releases.py

It asks `mise latest` for each tool with the seven days' age Dependabot waits, and opens one issue per tool and release
through `gh`, in the repository `GITHUB_REPOSITORY` names. It opens none while the workflow's bot has an open notice for
the tool, or ever had one for that release: a closed notice is a decision. Exit 0 once every tool is judged; exit 1 when
mise answers no release for a tool, naming it, after the others are judged; exit 2 for an unexpected command-line
argument.
"""

import argparse
import json
import os
import re
import sys

from packaging.version import Version

from quality import process, scanners
from quality.gh import run_gh

MINIMUM_RELEASE_AGE = "7d"
MISE_TIMEOUT_SECONDS = 60
RELEASE = re.compile(r"\d+\.\d+\.\d+", re.ASCII)
NOTICE_TITLE = "{tool} {release} is out; quality pins {pin}"
NOTICE = re.compile(r"(?P<tool>\S+) (?P<release>\S+) is out; quality pins \S+")
# The list endpoint, not search, whose index lags. GitHub filters by creator: the repository is public, so an issue by
# anyone else counts for nothing.
NOTICES_PATH = "repos/{repository}/issues?state=all&creator=github-actions%5Bbot%5D&per_page=100"
BODY = """## Problem

`src/quality/mise/mise.toml` pins {tool} {pin}, and {release} has been out for at least seven days. No dependency \
updater reads that file, and a scanner that ages misses findings in every calling repository.

Closing this issue is a decision: the next notice for {tool} comes with a newer release.

## Caller

`docs/VISION.md`: quality judges each repository against the fleet's shared rules for "secrets, dependency risks and \
automation" and "asks for little upkeep"; a scanner that ages without a sign breaks the first, and looking by hand \
breaks the second. #1535 is an example of such an update.

```aco
version = 1
now = "{release} is out; quality pins {pin}."
next = "Update the pin and its lock as a normal lane."
done_when = "src/quality/mise/mise.toml and src/quality/mise/mise.lock pin {tool} {release} or newer."
scope = ["src/quality/mise/mise.toml", "src/quality/mise/mise.lock"]
size = "S"

[caller]
kind = "ruling"
```
"""


class NoRelease(Exception):
    """mise gave no release to compare, which is never the pin being current."""


def latest_release(key: str) -> str:
    """The newest release of mise's tool `key` that is old enough; offline or past GitHub's rate limit mise prints
    nothing and exits 0."""
    asked = process.run(
        [scanners.MISE, "latest", key],
        env=os.environ | {"MISE_MINIMUM_RELEASE_AGE": MINIMUM_RELEASE_AGE},
        timeout=MISE_TIMEOUT_SECONDS,
    )
    if asked.returncode != 0:
        raise NoRelease(f"mise latest exited {asked.returncode}{process.stderr_tail(asked.stderr)}")
    answer = asked.stdout.strip()
    if not RELEASE.fullmatch(answer):
        raise NoRelease(f"mise latest answered {answer!r}, not a release{process.stderr_tail(asked.stderr)}")
    return answer


def notices_of(repository: str) -> list[tuple[str, str, bool]]:
    """Each notice the workflow's bot ever opened, as tool, release and whether it is open."""
    listed = run_gh(["api", "--paginate", "--slurp", NOTICES_PATH.format(repository=repository)])
    return [
        (notice["tool"], notice["release"], issue["state"] == "open")
        for page in json.loads(listed)
        for issue in page
        if (notice := NOTICE.fullmatch(issue["title"]))
    ]


def open_notice(repository: str, tool: str, release: str, pin: str) -> str:
    """Opens the notice and returns its title."""
    title = NOTICE_TITLE.format(tool=tool, release=release, pin=pin)
    issue = {"title": title, "body": BODY.format(tool=tool, release=release, pin=pin)}
    run_gh(["api", "-X", "POST", f"repos/{repository}/issues", "--input", "-"], json.dumps(issue))
    return title


def main(arguments: list[str]) -> int:
    argparse.ArgumentParser(description="Open an issue for each newer scanner release.").parse_args(arguments)
    repository = os.environ["GITHUB_REPOSITORY"]
    notices = notices_of(repository)
    code = 0
    for pinned in scanners.pinned_tools():
        tool = pinned.name
        try:
            release = latest_release(pinned.key)
        except (NoRelease, process.ProcessError) as error:
            print(f"FAIL {tool}: {error}")
            code = 1
            continue
        if Version(release) <= Version(pinned.version):
            print(f"ok   {tool}: {pinned.version} is current")
        elif any(name == tool and (is_open or noticed == release) for name, noticed, is_open in notices):
            print(f"ok   {tool}: {release} is out and already noticed")
        else:
            print(f"ok   {tool}: opened {open_notice(repository, tool, release, pinned.version)!r}")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
