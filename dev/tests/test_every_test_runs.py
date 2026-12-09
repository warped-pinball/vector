"""Every test written for this repo has to run on every PR.

Tests nobody runs drift out of date with the code they cover and stop meaning
anything; six of them had when the unit test workflow first went in. This
pins the two ways that can happen again: a test file living somewhere the
workflow does not look, and the workflow quietly leaving tests out.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "dev" / "tests"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "unit-tests.yml"

# Directories that hold no pytest tests of ours.
IGNORED_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "build", "dist"}

# pytest options that leave collected tests out of a run.
EXCLUDING_OPTIONS = ("--deselect", "--ignore", "--ignore-glob", "-k", "-m", "--lf", "--last-failed")
PYTEST_TEST = re.compile(r"^\s*(async\s+)?def test_|^class Test", re.MULTILINE)


def _pytest_files() -> list[Path]:
    found = []
    for path in REPO_ROOT.rglob("*.py"):
        if IGNORED_DIRS.intersection(path.relative_to(REPO_ROOT).parts):
            continue
        # Firmware under src/ runs on the board, not under pytest.
        if path.relative_to(REPO_ROOT).parts[0] == "src":
            continue
        if path.name == "conftest.py" or PYTEST_TEST.search(path.read_text(encoding="utf-8", errors="ignore")):
            found.append(path)
    return found


def test_every_test_file_is_under_dev_tests() -> None:
    outside = [str(p.relative_to(REPO_ROOT)) for p in _pytest_files() if TESTS_DIR not in p.parents]
    assert not outside, f"test files the unit test workflow never runs (move them into dev/tests): {outside}"


def test_workflow_runs_all_of_dev_tests_on_every_pr() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")

    on_block = re.search(r"^on:\n((?:[ \t]+.*\n|\n)*)", text, re.MULTILINE)
    assert on_block, "unit-tests.yml has no 'on:' block"
    assert "pull_request" in on_block.group(1)
    assert "paths" not in on_block.group(1), "a paths filter lets PRs skip the tests"

    # Everything after "pytest", continuation lines included.
    command = re.search(r"pytest\s+(dev/tests(?:\s|$)(?:[^\n]*\\\n)*[^\n]*)", text)
    assert command, "unit-tests.yml does not run pytest on dev/tests"
    args = command.group(1).replace("\\\n", " ").split()
    for option in EXCLUDING_OPTIONS:
        used = [a for a in args if a == option or a.startswith(option + "=") or (len(option) == 2 and a.startswith(option))]
        assert not used, f"unit-tests.yml leaves tests out with {used}"


def test_no_test_is_switched_off_for_good() -> None:
    """A test may opt out under a condition (skipif, only_when_changed), never always."""
    marker = re.compile(r"pytest\.mark\.(skip|xfail)\b|pytest\.(skip|xfail)\(")
    offenders = [
        f"{p.relative_to(REPO_ROOT)}:{n}"
        for p in TESTS_DIR.glob("*.py")
        if p.name not in {Path(__file__).name, "conftest.py"}
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if marker.search(line)
    ]
    assert not offenders, f"unconditionally skipped tests never run; fix, narrow or delete them: {offenders}"
