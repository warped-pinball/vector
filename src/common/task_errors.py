# Turns an exception from a scheduled task into log lines a person can read.
#
# The log used to say "Error running scheduled task: <function x at 0x2002ed70> -1":
# no task name, no kind of error, and for many errors no message at all. It
# also said it again on every run, which pushed the start of a problem out of
# the log within minutes.
#
# Now the first failure of a task is written in full, with the kind of error,
# what it means and where it was raised. The same failure repeating is counted
# and only mentioned again at 10, 100 and 1000 times, and the log says when the
# task works again.
import sys

# what the error numbers boards actually report mean
_ERRNO_MEANING = {
    -1: "wifi radio would not take the packet",
    1: "operation not permitted",
    2: "file not found",
    12: "network stack out of memory",
    23: "too many open files",
    28: "storage is full",
    98: "address already in use",
    103: "connection aborted",
    104: "connection reset by the other side",
    105: "no network buffer space",
    107: "not connected",
    110: "timed out",
    111: "connection refused",
    113: "no route to host",
    118: "wifi is not connected",
}

_MAX_TRACE_LINES = 8
_REMIND_AT = (10, 100, 1000)

# task name -> [what failed last time, how many times in a row]
_failing = {}


def task_name(func):
    return getattr(func, "__name__", None) or str(func)


def describe(e):
    """'OSError -1 (wifi radio would not take the packet)' or 'KeyError: GameInfo'."""
    kind = type(e).__name__
    if isinstance(e, MemoryError):
        return f"{kind} (out of memory) {e}".rstrip()
    if isinstance(e, OSError) and e.args and isinstance(e.args[0], int):
        meaning = _ERRNO_MEANING.get(e.args[0])
        text = f"{kind} {e.args[0]}"
        return f"{text} ({meaning})" if meaning else text
    text = str(e)
    return f"{kind}: {text}" if text else kind


def trace_lines(e):
    """Where the error was raised, innermost call last, as short lines."""
    try:
        import io

        buf = io.StringIO()
        if hasattr(sys, "print_exception"):
            sys.print_exception(e, buf)
        else:  # CPython, for the tests
            import traceback

            traceback.print_exception(type(e), e, e.__traceback__, file=buf)
        lines = [line.strip() for line in buf.getvalue().split("\n")]
    except Exception:
        return []
    # keep the 'File "x.py", line 12, in name' lines; the last line repeats the error
    frames = [_short(line) for line in lines if line.startswith("File ")]
    return frames[-_MAX_TRACE_LINES:]


def _short(frame):
    """'File "build/wpc/discovery.py", line 1, in x' -> 'File "discovery.py", line 1, in x'. The log is small."""
    try:
        start = frame.index('"') + 1
        end = frame.index('"', start)
        return frame[:start] + frame[start:end].replace("\\", "/").split("/")[-1] + frame[end:]
    except ValueError:
        return frame


def task_failed(func, e, log):
    """Write what a failed scheduled task needs written. log takes one line."""
    name = task_name(func)
    what = describe(e)
    state = _failing.get(name)
    if state and state[0] == what:
        state[1] += 1
        if state[1] in _REMIND_AT:
            log(f"TASK: {name} still failing, {state[1]} times in a row: {what}")
        return
    _failing[name] = [what, 1]
    log(f"TASK: {name} failed: {what}")
    for line in trace_lines(e):
        log(f"TASK:   {line}")


def task_ok(func, log):
    """Call after a task ran without raising."""
    if not _failing:
        return
    state = _failing.pop(task_name(func), None)
    if state:
        times = "1 failure" if state[1] == 1 else f"{state[1]} failures in a row"
        log(f"TASK: {task_name(func)} is working again after {times}")
