from textwrap import indent

from quality import checkout


def calling(*uses: str, on: str = "") -> str:
    """A workflow whose jobs each call what one `uses:` value names, the value written as it stands."""
    return on + "jobs:\n" + "".join(f"  j{number}:\n    uses: {value}\n" for number, value in enumerate(uses))


COMMIT = "a" * 40
PINNED_GATE = f"{checkout.GATE_REPOSITORY}/.github/workflows/gate.yml@{COMMIT}"
GATE_CALL = f"  gate:\n    uses: {PINNED_GATE}\n"
EVERY_DAY = 'schedule:\n  interval: cron\n  cronjob: "0 5 * * *"\n'
GROUPED = f'groups:\n  quality:\n    patterns:\n      - "{checkout.GATE_REPOSITORY}*"\n'
EXCLUDING_QUALITY = f'cooldown:\n  default-days: 7\n  exclude:\n    - "{checkout.GATE_REPOSITORY}*"\n'
HEAD = "- package-ecosystem: github-actions\n  directory: /\n"


def entry(*sections: str) -> str:
    """A `.github/dependabot.yml` whose `github-actions` entry holds the sections, each a block of its own keys."""
    return "version: 2\nupdates:\n" + indent(HEAD, "  ") + indent("".join(sections), "    ")


DEPENDABOT_ENTRY = entry(EVERY_DAY, GROUPED, EXCLUDING_QUALITY)
DEPENDABOT_OF_A_CALLER = {checkout.DEPENDABOT_CONFIG: DEPENDABOT_ENTRY}
