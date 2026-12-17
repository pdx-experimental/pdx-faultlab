from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runner"))

from faultlab.cli import build_adapter
from faultlab.engine import load_scenario, run_scenario

GUARDIAN_DIR = os.environ.get("PDX_GUARDIAN_DIR", "")


def test_allowlist_rejects_unknown_scenario() -> None:
    with pytest.raises(ValueError, match="not in allowlist"):
        load_scenario(REPO_ROOT / "scenarios", "../etc/passwd")


def test_rt_contention_probe_self_contained() -> None:
    adapter = build_adapter("linux-rt-probe", REPO_ROOT, "")
    res = run_scenario(
        scenarios_root=REPO_ROOT / "scenarios",
        scenario_id="rt-contention-probe",
        adapter=adapter,
        release_tag="v0.1.0-ci",
        commit_sha="ci00001",
    )
    assert res["overall_status"] == "PASS"
    assert res["prodocux_verification"]["status"] == "pass"


@pytest.mark.skipif(not GUARDIAN_DIR, reason="Set PDX_GUARDIAN_DIR to run pdx-guardian reference SUT tests")
def test_empty_release_binding_fails_closed() -> None:
    adapter = build_adapter("guardian-portable-ota", REPO_ROOT, GUARDIAN_DIR)
    with pytest.raises(ValueError, match="release_tag and commit_sha"):
        run_scenario(
            scenarios_root=REPO_ROOT / "scenarios",
            scenario_id="ota-crash-matrix",
            adapter=adapter,
            release_tag="",
            commit_sha="3ff7bb0",
        )


@pytest.mark.skipif(not GUARDIAN_DIR, reason="Set PDX_GUARDIAN_DIR to run pdx-guardian reference SUT tests")
def test_ota_crash_matrix_e2e_passes() -> None:
    adapter = build_adapter("guardian-portable-ota", REPO_ROOT, GUARDIAN_DIR)
    res = run_scenario(
        scenarios_root=REPO_ROOT / "scenarios",
        scenario_id="ota-crash-matrix",
        adapter=adapter,
        release_tag="v0.1.0-m0",
        commit_sha="3ff7bb0",
    )
    assert res["overall_status"] == "PASS"
    assert len(res["steps"]) == 6
    assert all(s["passed"] for s in res["steps"])
    assert res["prodocux_verification"]["status"] == "pass"
