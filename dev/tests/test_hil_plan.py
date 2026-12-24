"""What a HIL run covers, decided from the files a change touched."""

import json
import sys
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "dev" / "hil"))

import plan  # noqa: E402


def test_a_change_that_reaches_no_firmware_needs_no_bench():
    result = plan.make_plan(["docs/index.md", "dev/tests/test_build_update.py", ".github/workflows/unit-tests.yml", "src/whitestar/main.py"], "lite")

    assert result["run"] is False
    assert result["targets"] == {}


def test_one_systems_code_runs_only_that_board_on_its_representative_configs():
    result = plan.make_plan(["src/wpc/Time.py"], "lite")

    assert list(result["targets"]) == ["wpc"]
    assert result["targets"]["wpc"] == plan.representative_configs("wpc")


def test_a_config_only_change_boots_just_the_configs_it_touched():
    result = plan.make_plan(["src/wpc/config/AddamsFam_H2.json", "src/sys11/config/Comet.json"], "lite")

    assert result["targets"] == {"sys11": ["Comet"], "wpc": ["AddamsFam_H2"]}


def test_changed_configs_are_added_to_the_representative_ones_when_code_changed_too():
    result = plan.make_plan(["src/wpc/config/AddamsFam_H2.json", "src/wpc/main.py"], "lite")

    assert "AddamsFam_H2" in result["targets"]["wpc"]
    assert set(plan.representative_configs("wpc")) <= set(result["targets"]["wpc"])


@pytest.mark.parametrize("path", ["src/common/backend.py", "dev/hil/bench.py", "dev/build.py", ".github/workflows/hil.yml"])
def test_shared_code_and_the_harness_reach_every_bench_board(path):
    result = plan.make_plan([path], "lite")

    assert set(result["targets"]) == set(plan.REQUIRED_TARGETS)


def test_a_deleted_config_still_gets_its_board_booted():
    result = plan.make_plan(["src/wpc/config/NoLongerHere_1.json"], "lite")

    assert result["targets"]["wpc"] == plan.representative_configs("wpc")


def test_full_depth_boots_every_config_of_what_changed():
    assert plan.make_plan(["src/wpc/Time.py"], "full")["targets"] == {"wpc": None}
    assert plan.make_plan(None, "full")["targets"] == {target: None for target in plan.REQUIRED_TARGETS}
    assert plan.make_plan(["docs/index.md"], "full")["run"] is False


@pytest.mark.parametrize("target", plan.REQUIRED_TARGETS)
def test_representative_configs_cover_every_shape_with_far_fewer_boots(target):
    configs = plan.target_configs(target)
    chosen = plan.representative_configs(target)

    every_feature = set().union(*(plan.config_shape(data) for data in configs.values()))
    covered = set().union(*(plan.config_shape(configs[name]) for name in chosen))
    assert covered == every_feature
    assert len(chosen) <= max(1, len(configs) / 3)  # EM has just the one
    assert chosen == plan.representative_configs(target)


def test_config_shape_sees_structure_not_content():
    one = {"GameInfo": {"GameName": "A", "System": "11"}, "Switches": {"Type": 1, "Names": ["x"]}}
    same = {"GameInfo": {"GameName": "B", "System": "9"}, "Switches": {"Type": 1, "Names": ["y", "z"]}}
    other_type = {"GameInfo": {"GameName": "A", "System": "11"}, "Switches": {"Type": 10, "Names": ["x"]}}
    empty_list = {"GameInfo": {"GameName": "A", "System": "11"}, "Switches": {"Type": 1, "Names": []}}
    extra_section = dict(one, Adjustments={"Type": 1})

    assert plan.config_shape(one) == plan.config_shape(same)
    assert plan.config_shape(one) != plan.config_shape(other_type)
    assert plan.config_shape(one) != plan.config_shape(empty_list)
    assert plan.config_shape(one) < plan.config_shape(extra_section)


def test_load_plan_reads_what_the_workflow_handed_over(monkeypatch):
    monkeypatch.delenv("HIL_PLAN", raising=False)
    assert plan.load_plan() is None

    monkeypatch.setenv("HIL_PLAN", json.dumps({"run": True, "depth": "lite", "reason": "", "targets": {"wpc": ["Taxi_L4"]}}))
    assert plan.load_plan()["targets"] == {"wpc": ["Taxi_L4"]}

    monkeypatch.setenv("HIL_PLAN", json.dumps({"run": False, "depth": "lite", "reason": "", "targets": {}}))
    assert plan.load_plan() is None


def test_a_bare_version_bump_is_not_a_change_to_plan_around(monkeypatch):
    diffs = {
        "src/common/SharedState.py": '--- a/x\n+++ b/x\n@@ -1 +1 @@\n-VectorVersion = "2.0.8"\n+VectorVersion = "2.0.9"\n',
        "src/wpc/systemConfig.py": '@@ -3 +3,2 @@\n-SystemVersion = "2.0.6"\n+SystemVersion = "2.0.7"\n+updatesURL = "http://elsewhere"\n',
    }

    def fake_run(command, **_kwargs):
        if "--name-only" in command:
            return types.SimpleNamespace(returncode=0, stdout="src/common/SharedState.py\nsrc/wpc/systemConfig.py\nsrc/wpc/config/AddamsFam_H2.json\n", stderr="")
        return types.SimpleNamespace(returncode=0, stdout=diffs[command[-1]], stderr="")

    monkeypatch.setattr(plan.subprocess, "run", fake_run)

    assert plan.changed_since("origin/main") == ["src/wpc/systemConfig.py", "src/wpc/config/AddamsFam_H2.json"]
