#!/usr/bin/env python3
"""Decide what one HIL run has to cover, from what the change touched.

    python dev/hil/plan.py --depth lite --base origin/main

Standard library only: this runs on a GitHub-hosted runner before anyone is
asked to approve a bench run, and on the bench itself.

The bench is one set of boards and a full run boots every game config on every
board, which is about half an hour. Most pull requests cannot change what most
of that would show, so a run has a depth:

  lite  what a pull request gets. Only the boards whose firmware the change
        can reach, and on each of those a short list of configs:
          * every config the change touched, and
          * when code changed, not only configs, one config for each distinct
            shape among that board's configs (see config_shape), so every
            path through the config loader still boots on real hardware.
        A change that reaches no firmware and no harness needs no bench at
        all, and the plan says so.
  full  every config on every board. Runs on main after a merge, and by hand
        on any branch (Actions > HIL > Run workflow), so main is known good
        before a release is cut from it.

What lite gives up is booting every config against changed code. What stands
in for that: every config's content is still checked off the board on every
pull request (dev/ci/validate_json_configs.py), configs of one shape take the
same path through the firmware, and the full run follows on main.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# The systems the bench is for. A run fails when one of these is missing
# rather than passing on the boards that are there (see bench.py).
REQUIRED_TARGETS = ("sys11", "wpc", "data_east", "classic")

# A change under any of these can alter every board's result: the harness
# itself, and what builds and flashes the firmware.
EVERYTHING_PATHS = (
    "dev/hil/",
    "dev/build.py",
    "dev/flash.py",
    "dev/usb_coms_demo.py",
    "dev/ci/targets.json",
    ".github/workflows/hil.yml",
    "src/common/",
)


def config_shape(data):
    """The structural features of one game config, as a set of strings.

    Two configs with the same shape send the firmware down the same code: the
    same sections, the same keys in each, the same type switches, the same
    lists empty or not. Names, addresses and scores differ, and those are
    what the off-board validator checks in every config.
    """
    features = set()
    if not isinstance(data, dict):
        return features
    for section, value in data.items():
        features.add(section)
        if not isinstance(value, dict):
            continue
        for key, item in value.items():
            path = f"{section}/{key}"
            features.add(path)
            if isinstance(item, bool) or (isinstance(item, int) and ("Type" in key or abs(item) < 4)):
                features.add(f"{path}={item}")
            elif isinstance(item, list):
                features.add(f"{path}:{'filled' if item else 'empty'}")
            elif isinstance(item, dict):
                features.update(f"{path}/{inner}" for inner in item)
    return features


def target_configs(target):
    """{config name: parsed JSON} for one target, {} when it has none."""
    configs = {}
    for path in sorted((REPO_ROOT / "src" / target / "config").glob("*.json")):
        try:
            configs[path.stem] = json.loads(path.read_text())
        except ValueError:
            # Unparseable is the validator's failure to report. Here it only
            # has to still be booted, so it keeps a shape of its own.
            configs[path.stem] = {f"unparseable {path.stem}": {}}
    return configs


def representative_configs(target):
    """The fewest configs that between them show every feature any has.

    Greedy set cover, in name order so the answer is the same every time.
    """
    shapes = {name: config_shape(data) for name, data in target_configs(target).items()}
    wanted = set().union(*shapes.values()) if shapes else set()
    chosen = []
    covered = set()
    while covered != wanted:
        best = max(sorted(shapes), key=lambda name: len(shapes[name] - covered))
        chosen.append(best)
        covered |= shapes[best]
    return chosen


def make_plan(changed_files, depth, targets=REQUIRED_TARGETS):
    """What to run. `changed_files` None means "no diff to go on": run it all.

    Returns {"run", "depth", "reason", "targets": {target: [configs] or None}}
    where None stands for every config of that target.
    """
    if depth == "full" and changed_files is None:
        return {"run": True, "depth": depth, "reason": "full run asked for", "targets": {t: None for t in targets}}

    changed_files = list(changed_files or [])
    everything = changed_files is None or any(f.startswith(EVERYTHING_PATHS) for f in changed_files)
    plan = {}
    for target in targets:
        prefix = f"src/{target}/"
        touched = [f for f in changed_files if f.startswith(prefix)]
        changed_configs = sorted(Path(f).stem for f in touched if f.startswith(prefix + "config/") and f.endswith(".json") and (REPO_ROOT / f).exists())
        code_changed = everything or any(not (f.startswith(prefix + "config/") and f.endswith(".json")) for f in touched)
        if not touched and not everything:
            continue
        if depth == "full":
            plan[target] = None
        elif code_changed:
            names = representative_configs(target)
            plan[target] = names + [c for c in changed_configs if c not in names]
        elif changed_configs:
            plan[target] = changed_configs
        else:
            # Only deleted configs: the bundle changed, so boot the shapes.
            plan[target] = representative_configs(target)

    if not plan:
        return {"run": False, "depth": depth, "reason": "nothing in this change reaches the firmware on a bench board or the HIL harness", "targets": {}}
    if everything:
        reason = "shared firmware, the build or the harness changed, so every bench board is checked"
    else:
        reason = "only " + ", ".join(plan) + " firmware changed"
    return {"run": True, "depth": depth, "reason": reason, "targets": plan}


# The version guard bumps these on every pull request that touches src/, so
# a change to nothing but the version line is not a change to plan around:
# src/common/SharedState.py would otherwise send every pull request to every
# board.
VERSION_FILES = ("src/common/SharedState.py",)
VERSION_LINE = re.compile(r"^[+-]\s*(VectorVersion|SystemVersion)\s*=")


def is_version_file(path):
    return path in VERSION_FILES or (path.startswith("src/") and path.endswith("/systemConfig.py"))


def only_version_bumped(base, path):
    """Whether `path` differs from `base` in nothing but its version line."""
    result = subprocess.run(["git", "diff", "-U0", f"{base}...HEAD", "--", path], cwd=REPO_ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        return False
    lines = [line for line in result.stdout.splitlines() if line[:1] in "+-" and not line.startswith(("+++", "---"))]
    return bool(lines) and all(VERSION_LINE.match(line) for line in lines)


def changed_since(base):
    """Files changed between the merge base with `base` and HEAD, or None.

    Files whose only change is a version bump are left out.
    """
    result = subprocess.run(["git", "diff", "--name-only", f"{base}...HEAD"], cwd=REPO_ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"::warning::could not diff against {base} ({result.stderr.strip()}); planning as if everything changed", file=sys.stderr)
        return None
    files = [line for line in result.stdout.splitlines() if line]
    return [f for f in files if not (is_version_file(f) and only_version_bumped(base, f))]


def load_plan():
    """The plan the workflow handed this stage in HIL_PLAN, or None."""
    raw = os.environ.get("HIL_PLAN", "").strip()
    if not raw:
        return None
    plan = json.loads(raw)
    return plan if plan.get("targets") else None


def describe(plan):
    lines = [f"### HIL plan: {plan['depth']}", "", plan["reason"] + ".", ""]
    if not plan["run"]:
        lines.append("No bench run is needed.")
        return lines
    lines += ["| board | configs to boot |", "|---|---|"]
    for target, configs in plan["targets"].items():
        lines.append(f"| {target} | {'all of them' if configs is None else str(len(configs)) + ': ' + ', '.join(configs)} |")
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--depth", choices=("lite", "full"), default="lite")
    parser.add_argument("--base", help="git ref to diff against; without it the run covers everything")
    args = parser.parse_args()

    changed = changed_since(args.base) if args.base else None
    if changed is None and args.depth == "lite":
        # No diff to go on: treat it as a harness change, which is every
        # board at lite depth.
        changed = ["dev/hil/"]
    plan = make_plan(changed, args.depth)

    text = "\n".join(describe(plan))
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as handle:
            handle.write(text + "\n")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as handle:
            handle.write(f"run={'true' if plan['run'] else 'false'}\n")
            handle.write(f"plan={json.dumps(plan, separators=(',', ':'))}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
