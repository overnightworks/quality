"""The branch rules GitHub applies to a branch: the endpoint's path, the shape of a rule and the words for the rules,
shared by the door and the report, and whether a branch requires the verdict, which the report reads for each repository."""

import json
from collections.abc import Mapping
from enum import Enum
from urllib.parse import quote

from quality import fleet_ci_time
from quality.deadline import RunDeadline
from quality.gate_calls import VERDICT_CHECK
from quality.report import CannotJudge

API_ROOT = "https://api.github.com/"
RULES_PATH = "repos/{name}/rules/branches/{branch}?per_page=100"
REQUIRED_STATUS_CHECKS = "required_status_checks"


class Requirement(Enum):
    """Whether a branch requires the verdict; `UNREAD` where its rules could not be read or are not a list of rules."""

    REQUIRED = "required"
    NOT_REQUIRED = "not required"
    UNREAD = "unread"


def rules_path(name: str, branch: str) -> str:
    return RULES_PATH.format(name=name, branch=quote(branch, safe="/"))


def rules_words(branch: str) -> str:
    return f"the branch rules of {branch}"


def is_rule(rule: object) -> bool:
    """A rule is a mapping with a string `type` and, where it has them, mapping `parameters`."""
    return isinstance(rule, Mapping) and isinstance(rule.get("type"), str) and ("parameters" not in rule or isinstance(rule["parameters"], Mapping))


def read_requirements(
    names: tuple[str, ...], token: str, fetch: fleet_ci_time.RunsFetch, branch: str, deadline: RunDeadline
) -> dict[str, Requirement]:
    """Whether each repository's `branch` requires the verdict, from its active rules: one request each, in order, none once
    the deadline is spent. Only the first page of 100 rules is read."""
    headers = fleet_ci_time.api_headers(token)
    return {name: _read(name, headers, fetch, branch, deadline) for name in names}


def _read(name: str, headers: Mapping[str, str], fetch: fleet_ci_time.RunsFetch, branch: str, deadline: RunDeadline) -> Requirement:
    if deadline.left() <= 0:
        return Requirement.UNREAD
    try:
        body, _ = fetch(API_ROOT + rules_path(name, branch), headers, lambda error: CannotJudge(f"cannot read {rules_words(branch)}"))
    except CannotJudge:
        return Requirement.UNREAD
    return _requirement(body)


def _requirement(body: bytes) -> Requirement:
    try:
        rules = json.loads(body)
    except (ValueError, RecursionError):
        return Requirement.UNREAD
    if not isinstance(rules, list) or not all(is_rule(rule) for rule in rules):
        return Requirement.UNREAD
    named: list[str] = []
    for rule in rules:
        if rule["type"] != REQUIRED_STATUS_CHECKS:
            continue
        contexts = _contexts(rule)
        if contexts is None:
            return Requirement.UNREAD
        named.extend(contexts)
    return Requirement.REQUIRED if VERDICT_CHECK in named else Requirement.NOT_REQUIRED


def _contexts(rule: Mapping[str, object]) -> list[str] | None:
    """The checks a `required_status_checks` rule names, None where its parameters hold no list of checks with a context."""
    parameters = rule.get("parameters")
    checks = parameters.get(REQUIRED_STATUS_CHECKS) if isinstance(parameters, Mapping) else None
    if not isinstance(checks, list) or not all(isinstance(check, Mapping) and isinstance(check.get("context"), str) for check in checks):
        return None
    return [check["context"] for check in checks]
