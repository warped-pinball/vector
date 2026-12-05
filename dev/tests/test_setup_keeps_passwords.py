"""Setup in AP mode: a blank password field keeps the saved password."""

from __future__ import annotations

import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "src" / "common" / "backend.py"


def _passwords_to_save():
    tree = ast.parse(BACKEND.read_text())
    (func,) = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_passwords_to_save"]
    namespace = {}
    exec(compile(ast.Module(body=[func], type_ignores=[]), str(BACKEND), "exec"), namespace)
    return namespace["_passwords_to_save"]


SAVED = {"ssid": "Arcade", "password": "wifi-secret", "Gpassword": "admin-secret"}


def test_blank_keeps_both_saved_passwords():
    f = _passwords_to_save()
    assert f({"ssid": "Arcade", "wifi_password": "", "vector_password": ""}, SAVED) == ("wifi-secret", "admin-secret")


def test_typed_passwords_replace_the_saved_ones():
    f = _passwords_to_save()
    assert f({"ssid": "Arcade", "wifi_password": "new-wifi", "vector_password": "new-admin"}, SAVED) == ("new-wifi", "new-admin")


def test_blank_wifi_password_on_a_new_network_means_open():
    f = _passwords_to_save()
    assert f({"ssid": "Other", "wifi_password": "", "vector_password": ""}, SAVED) == ("", "admin-secret")


def test_nothing_saved_stays_blank():
    f = _passwords_to_save()
    empty = {"ssid": "", "password": "", "Gpassword": ""}
    assert f({"ssid": "Arcade", "wifi_password": "", "vector_password": ""}, empty) == ("", "")
