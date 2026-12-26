"""The steps that give RAM back on the board, which a Pico W needs to have room for a TLS handshake."""

import ast
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _from_source(path, *names):
    """Run only the named top-level functions and constants of a module that does not import under CPython."""
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    tree.body = [node for node in tree.body if getattr(node, "name", None) in names or (isinstance(node, ast.Assign) and node.targets[0].id in names)]
    space = {"gc_collect": lambda: None}
    exec(compile(tree, path, "exec"), space)
    return space


def test_idle_modules_are_dropped_and_the_rest_stay(monkeypatch):
    monkeypatch.setattr(sys, "modules", {name: None for name in ("update", "mrequests", "mrequests.mrequests", "rsa.key", "Adjustments", "GameDefsLoad", "webhook", "backend", "updater")})
    _from_source("src/common/backend.py", "unload_idle_code")["unload_idle_code"]()
    assert list(sys.modules) == ["webhook", "backend", "updater"]


@pytest.mark.parametrize("returns", [True, False])
def test_the_startup_module_is_dropped_before_the_server_starts(monkeypatch, returns):
    started = []
    mmain = types.ModuleType("mmain")
    mmain.ap_mode = True
    if returns:
        mmain.server_can_start = True
    monkeypatch.setitem(sys.modules, "mmain", mmain)
    backend = types.ModuleType("backend")
    backend.go = lambda ap_mode: started.append((ap_mode, "mmain" in sys.modules))
    monkeypatch.setitem(sys.modules, "backend", backend)
    faults = types.ModuleType("faults")
    faults.SFTW01, faults.raise_fault = "SFTW01", lambda fault: None
    monkeypatch.setitem(sys.modules, "faults", faults)

    main_py = _from_source("dev/build.py", "MAIN_PY")["MAIN_PY"]
    exec(compile(main_py, "main.py", "exec"), {})
    assert started == ([(True, False)] if returns else [])
