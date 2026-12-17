from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runner"))

from faultlab.cli import build_adapter
from faultlab.engine import run_scenario

GUARDIAN_DIR = os.environ.get("PDX_GUARDIAN_DIR", "")


def test_rt_contention_probe_e2e_passes() -> None:
    adapter = build_adapter("linux-rt-probe", REPO_ROOT, "")
    res = run_scenario(
        scenarios_root=REPO_ROOT / "scenarios",
        scenario_id="rt-contention-probe",
        adapter=adapter,
        release_tag="v0.1.0-m05",
        commit_sha="5a7ee8d",
    )
    assert res["overall_status"] == "PASS"
    assert len(res["steps"]) == 2
    assert res["prodocux_verification"]["status"] == "pass"


@pytest.mark.skipif(not GUARDIAN_DIR, reason="Set PDX_GUARDIAN_DIR to run SUMO reference SUT test")
def test_v2x_partition_replay_e2e_passes() -> None:
    adapter = build_adapter("guardian-sumo-v2x", REPO_ROOT, GUARDIAN_DIR)
    res = run_scenario(
        scenarios_root=REPO_ROOT / "scenarios",
        scenario_id="v2x-partition-replay",
        adapter=adapter,
        release_tag="v0.1.0-m05",
        commit_sha="5a7ee8d",
    )
    assert res["overall_status"] == "PASS"
    assert [s["actual_decision"] for s in res["steps"]] == [
        "ZERO_COLLISIONS",
        "ZERO_COLLISIONS",
        "COLLISIONS_DETECTED",
    ]
    assert res["prodocux_verification"]["status"] == "pass"
