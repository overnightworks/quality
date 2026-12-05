from quality import checkout


def calling(*uses: str, on: str = "") -> str:
    """A workflow whose jobs each call what one `uses:` value names, the value written as it stands."""
    return on + "jobs:\n" + "".join(f"  j{number}:\n    uses: {value}\n" for number, value in enumerate(uses))


GATE_CALL = f"  gate:\n    uses: {checkout.GATE_REPOSITORY}/.github/workflows/gate.yml@{'a' * 40}\n"
DEPENDABOT_ENTRY = (
    "version: 2\nupdates:\n"
    "  - package-ecosystem: github-actions\n    directory: /\n"
    '    schedule:\n      interval: cron\n      cronjob: "0 5 * * *"\n'
    f'    groups:\n      quality:\n        patterns:\n          - "{checkout.GATE_REPOSITORY}*"\n'
)
DEPENDABOT_OF_A_CALLER = {checkout.DEPENDABOT_CONFIG: DEPENDABOT_ENTRY}
