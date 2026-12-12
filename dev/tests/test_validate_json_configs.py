"""Every JSON file in the repo parses, and every game config has what the firmware needs.

This runs the real validator over the real configs, so it is the check itself,
not a test of the checker against made-up files. The second test keeps it
honest: the same validator has to fail a real config with a field taken out,
and a LinkTo alias whose target is gone.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

import dev.ci.validate_json_configs as validator

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_repo_json_configs_are_valid(capsys) -> None:
    assert validator.tracked_json_files(), "git ls-files found no JSON files"
    exit_code = validator.main()
    assert exit_code == 0, capsys.readouterr().out


def test_validator_fails_broken_configs(tmp_path, monkeypatch, capsys) -> None:
    standard = Path("src/wpc/config/AddamsFam_L2.json")
    alias = Path("src/sys11/config/GameShow_LU4.json")
    for path in (standard, alias):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO_ROOT / path, tmp_path / path)

    config = json.loads((tmp_path / standard).read_text(encoding="utf-8"))
    del config["HighScores"]["Type"]
    (tmp_path / standard).write_text(json.dumps(config), encoding="utf-8")
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")

    monkeypatch.setattr(validator, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(validator, "tracked_json_files", lambda: [standard, alias, Path("broken.json")])

    assert validator.main() == 1
    out = capsys.readouterr().out
    assert "HighScores.Type" in out
    assert "LinkTo target" in out
    assert "broken.json: invalid JSON" in out


@pytest.mark.parametrize("abbrev", ["TNG", "BK2K", "8B", "HS2", "A-B"])
def test_abbrev_accepts_what_the_firmware_keeps(abbrev):
    assert validator.validate_abbrev({"GameInfo": {"Abbrev": abbrev}}) == []


@pytest.mark.parametrize("abbrev", ["tng", "G'N'R", "-TNG", "", "X" * 30, "T N G"])
def test_abbrev_rejects_what_the_firmware_would_change(abbrev):
    assert validator.validate_abbrev({"GameInfo": {"Abbrev": abbrev}})


def test_abbrev_is_optional():
    assert validator.validate_abbrev({"GameInfo": {"GameName": "Generic"}}) == []
