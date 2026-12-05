import importlib.util
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("bump_version", ROOT / "tools" / "bump_version.py")
bump = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bump)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    shutil.copy(ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
    chart = tmp_path / "charts" / "jira-redmine-proxy"
    chart.mkdir(parents=True)
    shutil.copy(ROOT / "charts" / "jira-redmine-proxy" / "Chart.yaml", chart / "Chart.yaml")
    return tmp_path


@pytest.mark.parametrize("part,expected", [("patch", "1.2.4"), ("minor", "1.3.0"), ("major", "2.0.0")])
def test_bumped(part, expected):
    assert bump.bumped("1.2.3", part) == expected


@pytest.mark.parametrize("bad", ["1.2", "v1.2.3", "1.2.3-rc1", "01.2.3"])
def test_bad_version_is_refused(bad):
    with pytest.raises(SystemExit):
        bump.bumped(bad, "patch")


def test_unknown_part_is_refused():
    with pytest.raises(SystemExit):
        bump.bumped("1.2.3", "build")


def test_repo_versions_are_in_line():
    chart = (ROOT / "charts" / "jira-redmine-proxy" / "Chart.yaml").read_text()
    value = bump.current()
    assert f"\nversion: {value}\n" in chart
    assert f'\nappVersion: "{value}"\n' in chart


def test_write_updates_all_files(tree):
    bump.write("3.4.5", tree)
    assert bump.current(tree) == "3.4.5"
    chart = (tree / "charts" / "jira-redmine-proxy" / "Chart.yaml").read_text()
    assert "\nversion: 3.4.5\n" in chart
    assert '\nappVersion: "3.4.5"\n' in chart
    pyproject = (tree / "pyproject.toml").read_text()
    assert pyproject.count('version = "3.4.5"') == 1
    assert 'requires-python = ">=3.12"' in pyproject  # other lines are not changed


def test_write_refuses_bad_version(tree):
    with pytest.raises(SystemExit):
        bump.write("1.2", tree)
    assert bump.current(tree) == bump.current()
