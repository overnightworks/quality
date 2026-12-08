
def long_file(lines: int) -> str:
    return "use(1)\n" * lines


def long_function(lines: int) -> str:
    """A function of `lines` lines whose last line names the function, so it is no dead code."""
    return "def long_one():\n" + "    use(1)\n" * (lines - 2) + "    long_one\n"


def branchy_function(ccn: int) -> str:
    """A function of cyclomatic complexity `ccn` whose last line names the function, so it is no dead code."""
    branches = "".join(f"    if x == {value}:\n        return {value}\n" for value in range(ccn - 1))
    return f"def branchy(x):\n{branches}    return branchy\n"


def typescript_file(lines: int) -> str:
    """Lines no Python parser accepts, so a measurement that tried to parse them would call the file unparsable."""
    return "export const answer: number = 42;\n" * lines


def typescript_function(lines: int) -> str:
    return "export function big(): number {\n" + "  const x = 1;\n" * (lines - 3) + "  return 1;\n}\n"


def minified_bundle(characters: int = 46_106) -> str:
    return "var a=function(){return 1};" * (characters // 27) + "\n"


def typescript_branchy_function(ccn: int) -> str:
    branches = "".join(f"  if (x === {value}) return {value};\n" for value in range(ccn - 1))
    return f"export function branchy(x: number): number {{\n{branches}  return -1;\n}}\n"


def method(lines: int) -> str:
    """A class `Holder` with a method of `lines` lines whose last line names the class, so it is no dead code; the method
    shares its name with `long_function`'s, which names it."""
    body = [*long_function(lines).splitlines()[:-1], "    Holder"]
    return "class Holder:\n" + "".join(f"    {line}\n" for line in body)
