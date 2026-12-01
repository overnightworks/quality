"""The repository's `quality_gate` property: the request that switches it, the switch-on with its row, and `quality restore-gate`."""

import json
from enum import StrEnum

from quality import process
from quality.gh import GhFailed, GhRunner
from quality.output import Channels, DoorStream, Glyph, Row, write_pair
from quality.report import Command

GATE_PROPERTY = "quality_gate"
RESTORE_COMMAND = "quality restore-gate"
EXIT_RESTORED = 0
EXIT_NOT_RESTORED = 2


class GateEvent(StrEnum):
    """What a row of the gate says."""

    OFF = "off"
    OFF_FAILED = "off failed"
    ON = "on"
    NOT_RESTORED = "not restored"


def gate_request(repository: str, enabled: bool) -> tuple[list[str], str]:
    """The request that switches the gate: gh's arguments and the body on its stdin."""
    body = {"properties": [{"property_name": GATE_PROPERTY, "value": str(enabled).lower()}]}
    return ["api", "-X", "PATCH", f"repos/{repository}/properties/values", "--input", "-"], json.dumps(body, separators=(",", ":"))


def restore_command(repository: str) -> Command:
    """The command that switches the gate on, alone on its line."""
    return Command(f"{RESTORE_COMMAND} {repository}", own_line=True)


def gate_may_still_be_off(repository: str) -> str:
    """The fact printed where switching the gate on again failed; `restore_command` is its first step."""
    return f"{GATE_PROPERTY} MAY STILL BE OFF on {repository}"


def show_held(out: DoorStream, hold: process.SignalHold, rows: tuple[Row, ...]) -> None:
    """`rows` on `out`; a Ctrl-C held since the last rows ends the line the terminal's `^C` left first."""
    if hold.interrupted_since_asked():
        out.end_interrupted_line()
    out.show(rows)


def restore_gate(gh: GhRunner, repository: str, out: DoorStream, hold: process.SignalHold, fact: str = "") -> str | None:
    """Its row the moment GitHub answers, before any further request; the reason the gate could not be switched on,
    None when it is on."""
    try:
        gh(*gate_request(repository, True))
    except GhFailed as error:
        reason = str(error)
    else:
        show_held(out, hold, (Row(Glyph.CLEAN, GATE_PROPERTY, GateEvent.ON, fact),))
        return None
    show_held(out, hold, (Row(Glyph.COULD_NOT_CHECK, GATE_PROPERTY, GateEvent.NOT_RESTORED, reason, descriptive=True),))
    return reason


def run_restore(repository: str, gh: GhRunner, channels: Channels) -> int:
    """`quality restore-gate`: the switch-on of `repository` under the `gh` login, whatever the property holds, with its
    signals held; its row, and where it failed the pair that names the command again."""
    with process.held_signals() as hold:
        reason = restore_gate(gh, repository, DoorStream(channels.out), hold, repository)
    if reason is None:
        return EXIT_RESTORED
    write_pair(gate_may_still_be_off(repository), (restore_command(repository),), channels.err)
    return EXIT_NOT_RESTORED
