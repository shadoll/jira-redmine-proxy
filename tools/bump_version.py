"""Set the release version in pyproject.toml and in the Helm chart.

Usage:
    python tools/bump_version.py current            # print the current version
    python tools/bump_version.py next               # print the next patch version
    python tools/bump_version.py set 1.2.3          # write this version
    python tools/bump_version.py bump patch|minor|major  # write the next version, print it

The chart "version" and "appVersion" are always equal to the application version.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = Path("pyproject.toml")
CHART = Path("charts/jira-redmine-proxy/Chart.yaml")
SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
PYPROJECT_LINE = re.compile(r'^(version\s*=\s*")([^"]+)(")', re.M)
CHART_VERSION = re.compile(r"^(version:\s*)(\S+)", re.M)
CHART_APP_VERSION = re.compile(r'^(appVersion:\s*)("?)([^"\s]+)("?)', re.M)


def current(root: Path = ROOT) -> str:
    match = PYPROJECT_LINE.search((root / PYPROJECT).read_text(encoding="utf-8"))
    if not match:
        raise SystemExit("No version line in pyproject.toml.")
    return match.group(2)


def bumped(value: str, part: str) -> str:
    match = SEMVER.match(value)
    if not match:
        raise SystemExit(f"Version '{value}' is not X.Y.Z.")
    major, minor, patch = (int(x) for x in match.groups())
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    if part == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise SystemExit(f"Unknown part '{part}'. Use patch, minor or major.")


def write(value: str, root: Path = ROOT) -> None:
    if not SEMVER.match(value):
        raise SystemExit(f"Version '{value}' is not X.Y.Z.")
    targets = [
        (root / PYPROJECT, [(PYPROJECT_LINE, rf"\g<1>{value}\g<3>")]),
        (root / CHART, [(CHART_VERSION, rf"\g<1>{value}"),
                                           (CHART_APP_VERSION, rf'\g<1>"{value}"')]),
    ]
    for path, rules in targets:
        text = path.read_text(encoding="utf-8")
        for pattern, repl in rules:
            text, count = pattern.subn(repl, text, count=1)
            if count != 1:
                raise SystemExit(f"No match for {pattern.pattern} in {path}.")
        path.write_text(text, encoding="utf-8")


def main(argv: list[str]) -> None:
    if argv[:1] == ["current"]:
        print(current())
    elif argv[:1] == ["next"]:
        print(bumped(current(), "patch"))
    elif len(argv) == 2 and argv[0] == "set":
        write(argv[1])
        print(argv[1])
    elif len(argv) == 2 and argv[0] == "bump":
        value = bumped(current(), argv[1])
        write(value)
        print(value)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
