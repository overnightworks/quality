"""The `pin-lag` rule: how far the repository's gate pin lags behind quality's releases.

The clock starts at the oldest release the pin lacks, and the pin is red once that release's tagged commit is more than
`BOUND_DAYS` days old. The releases and their commits' times come from quality's remote on each run, never from the running
code. `lag_of` is the one owner of the lag, which the report shows as the days of the same release."""

import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from quality import checkout, gate_calls, output, process
from quality.deadline import RunDeadline
from quality.report import CannotJudge, Finding, FindingEvent, RuleResult
from quality.rules import Rule

BOUND_DAYS = 3
RETRY_DELAYS_SECONDS = (3, 9, 27)  # after each failed read; the waits spend the run's time and add none
DAY = timedelta(days=1)


@dataclass(frozen=True)
class Lag:
    """How far a pin lags: its oldest lacked release, that release's commit time, the whole days since, and whether the bound is passed."""

    release: str
    committed: datetime
    days: int
    over_the_bound: bool


def oldest_release_lacked(release: str, tags: Iterable[str]) -> str | None:
    """The oldest of `tags` that is newer than the pinned `release`."""
    return min((tag for tag in tags if checkout.release_order(tag) > checkout.release_order(release)), key=checkout.release_order, default=None)


def lag_of(release: str, committed: Mapping[str, datetime], now: datetime) -> Lag | None:
    """The lag of a pin at `release` against the releases whose commit times are `committed`; None when it lacks none."""
    oldest = oldest_release_lacked(release, committed)
    if oldest is None:
        return None
    age = max(now - committed[oldest], timedelta())
    return Lag(oldest, committed[oldest], age // DAY, age > BOUND_DAYS * DAY)


type Lags = dict[str, Lag | None]


def lags_of(committed: Mapping[str, datetime], now: datetime) -> Lags:
    """The lag of a pin at each of the releases in `committed`."""
    return {release: lag_of(release, committed, now) for release in committed}


def _finding(pin: gate_calls.GatePin, lag: Lag, newest: str) -> Finding:
    committed = f"{lag.committed.astimezone(UTC):%Y-%m-%d %H:%M} UTC"
    fact = output.SEPARATOR.join((f"pins {pin.release}", f"lacks {lag.release} of {committed}"))
    return Finding(
        Rule.PIN_LAG, min(pin.workflows), None, fact, f"raise the gate pin to {newest} {gate_calls.PIN_FORM}",
        event=FindingEvent.BEHIND,
    )


def check_pin_lag(
    root: Path, deadline: RunDeadline, now: datetime, sleep: Callable[[float], None] = time.sleep
) -> RuleResult:
    """The pin of the repository at `root`, judged against quality's releases read anonymously; a read that fails is
    tried again after each of `RETRY_DELAYS_SECONDS` while the run's time allows, and a read that still fails cannot judge.
    A repository without a gate pin, or with quality's own gate, is not judged and reads nothing."""
    pin = gate_calls.gate_pin(root)
    if not isinstance(pin, gate_calls.GatePin):
        return RuleResult([], 0, False)
    access = process.Anonymous()

    def read() -> tuple[str, Lag | None]:
        tags = checkout.read_release_tags(access)
        if not tags:
            raise process.ProcessError("no release tag")
        oldest = oldest_release_lacked(pin.release, tags)
        committed = checkout.read_release_dates(access, [] if oldest is None else [oldest])
        return max(tags, key=checkout.release_order), lag_of(pin.release, committed, now)

    try:
        newest, lag = deadline.retried(
            read, lambda failure: isinstance(failure, process.ProcessError), iter(RETRY_DELAYS_SECONDS), sleep
        )
    except process.ProcessError as error:
        raise CannotJudge(f"the releases of {checkout.GATE_REPOSITORY} cannot be read: {error}") from error
    over = lag is not None and lag.over_the_bound
    return RuleResult([_finding(pin, lag, newest)] if over else [], len(pin.workflows), False)
