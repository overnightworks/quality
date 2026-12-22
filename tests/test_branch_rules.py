"""Whether a branch requires the verdict, read from the effective rules GitHub lists for it."""

import pytest

from quality.branch_rules import Requirement, read_requirements
from quality.deadline import RunDeadline
from quality.gate_calls import VERDICT_CHECK
from tests.support.fleet import Answer, Listing, rules_answer, status_checks_rule, ticks

pytestmark = pytest.mark.integration

BRANCH = "main"
NAMES = ("o/alpha", "o/beta")
NEVER = RunDeadline(float("inf"), lambda: 0.0)


def read_one(answer: Answer) -> Requirement:
    return read_requirements(("o/alpha",), "", Listing({}, rules={"o/alpha": answer}), BRANCH, NEVER)["o/alpha"]


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        pytest.param(
            rules_answer({"type": "deletion"}, {"type": "pull_request", "parameters": {}}, status_checks_rule("quality / check", VERDICT_CHECK)),
            Requirement.REQUIRED,
            id="a status checks rule among others names the verdict",
        ),
        pytest.param(rules_answer(status_checks_rule("quality / check")), Requirement.NOT_REQUIRED, id="a status checks rule that names another check"),
        pytest.param(rules_answer(), Requirement.NOT_REQUIRED, id="no rule"),
        pytest.param(
            rules_answer({"type": "pull_request", "parameters": {"required_status_checks": [{"context": VERDICT_CHECK}]}}),
            Requirement.NOT_REQUIRED,
            id="the verdict inside a rule of another type",
        ),
    ],
)
def test_a_branch_requires_the_verdict_only_through_a_status_checks_rule_that_names_it(answer, expected):
    """FLEET-146."""
    assert read_one(answer) is expected


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(b"not json", id="not JSON"),
        pytest.param(b"{}", id="an object"),
        pytest.param(b'[{"parameters": {}}]', id="a rule without a type"),
        pytest.param(b'[{"type": "deletion", "parameters": []}]', id="parameters that are no mapping"),
        pytest.param(b'[{"type": "required_status_checks", "parameters": {"required_status_checks": "x"}}]', id="checks that are no list"),
        pytest.param(b'[{"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": 1}]}}]', id="a check without a string context"),
    ],
)
def test_an_answer_that_is_no_list_of_rules_is_unread(body):
    """FLEET-148."""
    assert read_one(Answer(body)) is Requirement.UNREAD


def test_a_request_that_fails_is_unread():
    """FLEET-148."""
    assert read_one(Answer(failure=OSError("403"))) is Requirement.UNREAD


def test_no_request_starts_once_the_deadline_is_spent():
    """FLEET-145."""
    listing = Listing({})
    spent_after_the_first = RunDeadline(10, ticks(0, 11))
    assert read_requirements(NAMES, "", listing, BRANCH, spent_after_the_first) == {
        "o/alpha": Requirement.REQUIRED,
        "o/beta": Requirement.UNREAD,
    }
    assert [url for url, _ in listing.ordered] == ["https://api.github.com/repos/o/alpha/rules/branches/main?per_page=100"]


@pytest.mark.parametrize(
    ("token", "authorization"), [("", {}), ("secret", {"Authorization": "Bearer secret"})], ids=["anonymous", "with a token"]
)
def test_each_repository_gets_one_request_for_the_branch_and_the_token_goes_only_when_there_is_one(token, authorization):
    """FLEET-145, FLEET-50."""
    listing = Listing({})
    read_requirements(NAMES, token, listing, BRANCH, NEVER)
    assert [(url, headers.get("Authorization")) for url, headers in listing.ordered] == [
        (f"https://api.github.com/repos/{name}/rules/branches/main?per_page=100", authorization.get("Authorization")) for name in NAMES
    ]
