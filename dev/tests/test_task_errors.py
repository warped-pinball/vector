"""What the log says when a scheduled task fails.

It used to say "Error running scheduled task: <function x at 0x2002ed70> -1"
every 15 seconds. These run the board's module under CPython.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def errors(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO_ROOT / "src" / "common"))
    monkeypatch.delitem(sys.modules, "task_errors", raising=False)
    import task_errors

    task_errors.lines = []
    yield task_errors
    sys.modules.pop("task_errors", None)


def ping_random_peer():
    raise OSError(-1)


def _run(errors, func, times=1):
    for _ in range(times):
        try:
            func()
            errors.task_ok(func, errors.lines.append)
        except Exception as e:
            errors.task_failed(func, e, errors.lines.append)


def test_a_failure_names_the_task_and_says_what_the_error_means(errors):
    _run(errors, ping_random_peer)
    assert errors.lines[0] == "TASK: ping_random_peer failed: OSError -1 (wifi radio would not take the packet)"
    assert "0x" not in errors.lines[0]


def test_a_failure_is_followed_by_where_it_was_raised(errors):
    _run(errors, ping_random_peer)
    trace = errors.lines[1:]
    assert trace and all(line.startswith('TASK:   File "') for line in trace)
    assert "in ping_random_peer" in trace[-1]
    assert len(trace) <= 8


def test_the_same_failure_repeating_is_counted_not_repeated(errors):
    _run(errors, ping_random_peer, times=100)
    first = [line for line in errors.lines if " failed: " in line]
    reminders = [line for line in errors.lines if "still failing" in line]
    assert len(first) == 1
    assert reminders == [
        "TASK: ping_random_peer still failing, 10 times in a row: OSError -1 (wifi radio would not take the packet)",
        "TASK: ping_random_peer still failing, 100 times in a row: OSError -1 (wifi radio would not take the packet)",
    ]


def test_a_different_error_from_the_same_task_is_written_in_full(errors):
    state = {"code": -1}

    def task():
        raise OSError(state["code"])

    _run(errors, task, times=3)
    state["code"] = 12
    _run(errors, task)
    assert [line for line in errors.lines if " failed: " in line] == [
        "TASK: task failed: OSError -1 (wifi radio would not take the packet)",
        "TASK: task failed: OSError 12 (network stack out of memory)",
    ]


def test_the_log_says_when_a_task_works_again(errors):
    state = {"fail": True}

    def task():
        if state["fail"]:
            raise ValueError("bad score")

    _run(errors, task, times=3)
    state["fail"] = False
    _run(errors, task, times=2)
    assert errors.lines[-1] == "TASK: task is working again after 3 failures in a row"
    assert errors.lines[0] == "TASK: task failed: ValueError: bad score"


def test_an_error_with_no_message_still_says_what_kind_it_is(errors):
    assert errors.describe(KeyError()) == "KeyError"
    assert errors.describe(OSError(9999)) == "OSError 9999"
    assert errors.describe(MemoryError()) == "MemoryError (out of memory)"


def test_a_task_with_no_name_falls_back_to_its_text(errors):
    class Callable:
        def __call__(self):
            raise RuntimeError("x")

        def __str__(self):
            return "a callable"

    _run(errors, Callable())
    assert errors.lines[0] == "TASK: a callable failed: RuntimeError: x"


def test_trace_lines_keep_the_file_name_and_drop_the_build_folder(errors):
    assert errors._short('File "build/wpc/discovery.py", line 1, in ip_to_bytes') == 'File "discovery.py", line 1, in ip_to_bytes'
    assert errors._short('File "<stdin>", line 5, in bad_task') == 'File "<stdin>", line 5, in bad_task'
    assert errors._short("File with no quotes") == "File with no quotes"
    _run(errors, ping_random_peer)
    assert 'File "test_task_errors.py"' in errors.lines[-1]
