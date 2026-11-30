def calling(*uses: str, on: str = "") -> str:
    """A workflow whose jobs each call what one `uses:` value names, the value written as it stands."""
    return on + "jobs:\n" + "".join(f"  j{number}:\n    uses: {value}\n" for number, value in enumerate(uses))
