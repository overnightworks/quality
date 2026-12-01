"""The door's `gh` boundary: every `gh` command the door sends, gh's login for the door's git, and the reads of a repository's files at a commit."""

import json
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from urllib.parse import quote

from quality import checkout, process
from quality.checkout import Unread
from quality.report import CannotJudge

NOT_FOUND = "HTTP 404"
GIT_CREDENTIAL_HELPER = "!gh auth git-credential"
# A character that could change the path or the query of the next request, beside every control character.
REQUEST_CHARACTERS = frozenset("/\\%?#")

# GitHub ends a REST request it has worked on for 10 seconds (docs.github.com, "Troubleshooting the REST API"), so a call
# twice that long has hung; GitHub may change that window.
GH_TIMEOUT_SECONDS = 20

GhRunner = Callable[[Sequence[str], str | None], str]


class GhFailed(Exception):
    def __init__(self, message: str, *, not_found: bool = False) -> None:
        super().__init__(message)
        self.not_found = not_found


def run_gh(arguments: Sequence[str], stdin: str | None = None) -> str:
    """What `gh` prints, within `GH_TIMEOUT_SECONDS`; it leads a process group of its own and reads only `stdin`, a
    body or nothing, so a signal to the door's group never reaches it."""
    try:
        done = process.run_bounded_in_own_group(["gh", *arguments], GH_TIMEOUT_SECONDS, input_text=stdin or "")
    except process.ProcessError as error:
        raise GhFailed(str(error)) from error
    if done.returncode != 0:
        raise GhFailed(f"gh {' '.join(arguments[:3])} failed: {done.stderr.strip()}", not_found=NOT_FOUND in done.stderr)
    return done.stdout


def configuration_directory(environment: Mapping[str, str]) -> str:
    """Where gh looks for its login: `GH_CONFIG_DIR`, else `$XDG_CONFIG_HOME/gh`, else `~/.config/gh`."""
    if environment.get("GH_CONFIG_DIR"):
        return environment["GH_CONFIG_DIR"]
    if environment.get("XDG_CONFIG_HOME"):
        return str(Path(environment["XDG_CONFIG_HOME"]) / "gh")
    return str(Path(environment.get("HOME", "~")).expanduser() / ".config" / "gh")


def git_access(environment: Mapping[str, str]) -> process.ThroughHelper:
    """git whose only credentials come from gh's helper, told where the login of `environment` is kept."""
    return process.ThroughHelper(GIT_CREDENTIAL_HELPER, {"GH_CONFIG_DIR": configuration_directory(environment)})


def file_at(gh: GhRunner, repository: str, path: str, sha: str) -> str | None:
    try:
        return gh(["api", "-H", "Accept: application/vnd.github.raw", f"repos/{repository}/contents/{path}?ref={sha}"], None)
    except GhFailed as error:
        if error.not_found:
            return None
        raise


def workflow_texts_at(gh: GhRunner, repository: str, sha: str) -> dict[str, str | Unread]:
    """The text of each workflow file the repository's workflow directory lists at `sha`, read at that commit; a
    listing whose names could reshape a request, or that holds a workflow quality cannot follow, refuses whole."""
    listing = f"the workflow listing of {repository} at {sha[:7]}"
    try:
        entries = _listing_at(gh, repository, sha, listing)
        texts: dict[str, str | Unread] = {}
        for name, kind in entries:
            if kind not in {"file", "symlink"}:
                continue
            if _shapes_a_request(name):
                raise CannotJudge(f"{listing} is not a list of files")
            path = checkout.WORKFLOW_DIRECTORY / name
            if not checkout.is_workflow(path):
                continue
            if kind == "symlink":
                raise CannotJudge(f"{listing} holds the symlink {name}")
            text = file_at(gh, repository, f"{checkout.WORKFLOW_DIRECTORY}/{quote(name, safe='')}", sha)
            texts[str(path)] = Unread.ABSENT if text is None else text
    except GhFailed as error:
        raise CannotJudge(f"cannot read the workflows of {repository} at {sha[:7]}: {error}") from error
    return texts


def _shapes_a_request(name: str) -> bool:
    """Whether a listed name, read raw, is no single path segment or could change the request's path or query."""
    return name in {"", ".", ".."} or any(character in REQUEST_CHARACTERS or unicodedata.category(character) in {"Cc", "Cs"} for character in name)


def _listing_at(gh: GhRunner, repository: str, sha: str, listing: str) -> list[tuple[str, str]]:
    """Each entry's name and type, as JSON names them; no workflow directory is an empty listing."""
    try:
        answer = gh(["api", f"repos/{repository}/contents/{checkout.WORKFLOW_DIRECTORY}?ref={sha}"], None)
    except GhFailed as error:
        if error.not_found:
            return []
        raise
    try:
        entries = json.loads(answer)
    except ValueError:
        entries = None
    if not isinstance(entries, list) or not all(
        isinstance(entry, dict) and isinstance(entry.get("name"), str) and isinstance(entry.get("type"), str) for entry in entries
    ):
        raise CannotJudge(f"{listing} is not a list of files")
    return [(entry["name"], entry["type"]) for entry in entries]
