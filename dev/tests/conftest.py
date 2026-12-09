"""Shared pytest setup for dev/tests.

Every test here runs on every PR by default. A test that only matters when
certain files change can narrow itself with

    @pytest.mark.only_when_changed("src/**", "dev/hil/*.py")

In CI (VECTOR_TESTS_BASE_REF set by unit-tests.yml) it is skipped when the PR
changes nothing matching those globs. Locally, with no base ref, it always runs.
"""

from __future__ import annotations

import fnmatch
import os
import subprocess
from functools import lru_cache

import pytest

BASE_REF_ENV = "VECTOR_TESTS_BASE_REF"


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "only_when_changed(*globs): skip in CI when the PR changes no file matching the globs",
    )


@lru_cache(maxsize=1)
def _changed_files() -> tuple[str, ...] | None:
    base = os.environ.get(BASE_REF_ENV)
    if not base:
        return None
    out = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return tuple(line for line in out.splitlines() if line)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    changed = _changed_files()
    if changed is None:
        return
    for item in items:
        marker = item.get_closest_marker("only_when_changed")
        if marker is None:
            continue
        globs = marker.args
        if not any(fnmatch.fnmatch(path, glob) for path in changed for glob in globs):
            item.add_marker(pytest.mark.skip(reason=f"PR changes nothing matching {', '.join(globs)}"))
