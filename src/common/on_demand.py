"""Loads the parts that dev/split_modules.py split off a module, when they are needed.

Two parts stay loaded at most, and one that nobody has used for a while is dropped,
so their RAM is free again when nobody has a page open.
"""

import time
from gc import collect
from sys import modules

from micropython import const

_MOST_LOADED = const(2)
_IDLE_MS = const(15000)

# (module name, build number, how many parts, how every route starts, "\nrest of route part\n...")
_split = []
_loaded = []  # [part name, part, when it was last used], the one used last at the end


def add_module(name, build, count, prefix, routes):
    """Called by the always-loaded half of a split module."""
    _split.append((name, build, count, prefix, routes))


def part(name, build):
    """The loaded part, from flash if need be."""
    for entry in _loaded:
        if entry[0] == name:
            _loaded.remove(entry)
            break
    else:
        while len(_loaded) >= _MOST_LOADED:
            _loaded.pop(0)
        collect()
        try:
            found = __import__(name)
        finally:
            modules.pop(name, None)  # _loaded alone decides how long it stays
        # an update puts new parts on the flash while the old firmware still runs
        if found.BUILD != build:
            raise ImportError(name + " is from another version")
        entry = [name, found, 0]
    entry[2] = time.ticks_ms()
    _loaded.append(entry)
    return entry[1]


def find_route(path):
    """The handler for a route that lives in a part, or None when there is no such route."""
    for name, build, _, prefix, routes in _split:
        if not path.startswith(prefix):
            continue
        rest = "\n" + path[len(prefix) :] + " "
        at = routes.find(rest)
        if at < 0:
            continue
        at += len(rest)
        try:
            return part(name + "_" + routes[at : routes.find("\n", at)], build).route(path)
        except Exception as e:
            print(f"Could not load the code for {path}: {type(e).__name__} {e}")
            return _unavailable
    return None


def _unavailable(request):
    return "Not available right now", 503, "text/plain"


def drop_idle():
    """Scheduled: give back the RAM of parts nobody has used for a while."""
    now = time.ticks_ms()
    for entry in list(_loaded):
        if time.ticks_diff(now, entry[2]) >= _IDLE_MS:
            _loaded.remove(entry)


def unload():
    """Give back the RAM of every part now."""
    _loaded.clear()
    collect()


def preload():
    """Load and drop every part once, at boot.

    The names a part uses stay in RAM for good. This puts them there before the
    server starts, not in the middle of the free memory later on. It also shows
    a missing or damaged file right away.
    """
    for name, build, count, _, _ in _split:
        for number in range(1, count + 1):
            try:
                part(name + "_" + str(number), build)
            except Exception as e:
                from logger import logger_instance as Log

                Log.log(f"OND: cannot load {name}_{number}: {e}")
            unload()
