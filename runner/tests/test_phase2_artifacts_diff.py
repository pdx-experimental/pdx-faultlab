from __future__ import annotations

import time
import zipfile
from pathlib import Path

import pytest

from faultlab.artifacts import build_evidence_bundle, compute_artifact_download_sig
from faultlab.engine import run_scenario
from faultlab.server import FaultLabService
from faultlab.sumo_driver import SumoHighwayV2XAdapter


def test_evidence_bundle_and_presigned_security(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    svc = FaultLabService(
        repo_root=repo_root,
        guardian_dir="",
        hmac_secret="test-secret-0123456789abcdef",
        db_path=tmp_path / "faultlab.db",
    )
    res = {
        "run_id": "fl-art001",
        "scenario_id": "sumo-highway-v2x",
        "adapter_id": "faultlab-sumo-highway",
        "release_tag": "v0.2.0-rc1",
        "commit_sha": "abc1234",
        "overall_status": "FAIL",
        "parameters": {"flow_veh_per_hr": 10000},
        "parameters_sha256": "a" * 64,
        "metrics": {"total_collisions": 1, "channel_busy_ratio": 0.36},
        "steps": [
            {
                "step_id": "HIGHWAY_V2X_FAIL_CLOSED",
                "kind": "fault_then_submit",
                "expected_decision": "ZERO_COLLISIONS",
                "actual_decision": "COLLISIONS_DETECTED",
                "passed": False,
            }
        ],
        "prodocux_verification": {"status": "pass", "canonical_request_sha256": "b" * 64},
    }
    svc._store.insert_running(
        run_id="fl-art001",
        issue_key="KAN-1",
        scenario_id="sumo-highway-v2x",
        adapter="faultlab-sumo-highway",
        platform="linux-x86_64",
        release_tag="v0.2.0-rc1",
        commit_sha="abc1234",
        ablation_mode="full_matrix",
        parameters={"flow_veh_per_hr": 10000},
        parameters_sha256="a" * 64,
    )
    meta = build_evidence_bundle(
        artifacts_root=svc.artifacts_root,
        result=res,
        trace_files={"seed_42_with_pdx_guardian.csv": "step,time_s\n28,14.0\n"},
    )
    svc._store.register_artifact(**meta)

    with zipfile.ZipFile(meta["storage_path"], "r") as zf:
        names = set(zf.namelist())
        assert {
            "run_manifest.json",
            "prodocux_receipt.json",
            "summary_metrics.csv",
            "audit_report.html",
            "failed_seed_traces/seed_42_with_pdx_guardian.csv",
        }.issubset(names)

    presigned = svc.presign_artifact("fl-art001", "evidence_bundle.zip")
    assert presigned is not None
    code_ok, art_ok = svc.get_artifact_for_download(
        "fl-art001", "evidence_bundle.zip", str(presigned["expires"]), presigned["sig"]
    )
    assert code_ok == 200 and art_ok is not None

    # Expired signature -> 403
    expired_ts = int(time.time()) - 10
    expired_sig = compute_artifact_download_sig(
        svc.hmac_secret,
        run_id="fl-art001",
        filename="evidence_bundle.zip",
        sha256=meta["sha256"],
        expires=expired_ts,
    )
    code_exp, _ = svc.get_artifact_for_download("fl-art001", "evidence_bundle.zip", str(expired_ts), expired_sig)
    assert code_exp == 403

    # Tampered signature -> 403
    code_bad, _ = svc.get_artifact_for_download("fl-art001", "evidence_bundle.zip", str(presigned["expires"]), "bad")
    assert code_bad == 403

    # Path traversal lookup -> 404 (table lookup only)
    code_trav, _ = svc.get_artifact_for_download("fl-art001", "../faultlab.db", str(presigned["expires"]), presigned["sig"])
    assert code_trav == 404


def test_10k_veh_kpis_and_regression_diff(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    svc = FaultLabService(
        repo_root=repo_root,
        guardian_dir="",
        hmac_secret="test-secret-0123456789abcdef",
        db_path=tmp_path / "faultlab.db",
    )
    adapter = SumoHighwayV2XAdapter()
    r1 = run_scenario(
        scenarios_root=repo_root / "scenarios",
        scenario_id="sumo-highway-v2x",
        adapter=adapter,
        release_tag="v0.2.0-rc1",
        commit_sha="aaa1111",
        parameters={"flow_veh_per_hr": 10000, "speed_mean_kmh": 110, "friction_mu": 0.85, "seeds": 2},
    )
    assert r1["metrics"]["throughput_veh_per_hr"] == 10000
    assert r1["metrics"]["channel_busy_ratio"] > 0

    for rid, res in [("fl-base", r1), ("fl-cand", {**r1, "run_id": "fl-cand"})]:
        res_copy = dict(res)
        res_copy["run_id"] = rid
        svc._store.insert_running(
            run_id=rid,
            issue_key="KAN-1",
            scenario_id="sumo-highway-v2x",
            adapter="faultlab-sumo-highway",
            platform="linux-x86_64",
            release_tag=res_copy["release_tag"],
            commit_sha=res_copy["commit_sha"],
            ablation_mode="full_matrix",
            parameters=res_copy["parameters"],
            parameters_sha256=res_copy["parameters_sha256"],
        )
        svc._store.mark_completed(rid, res_copy)

    diff = svc.compare_runs("fl-base", "fl-cand")
    assert diff["deltas"]["collisions_delta"] == 0

    # Different parameters_sha256 must fail-closed
    svc._store.insert_running(
        run_id="fl-other",
        issue_key="KAN-1",
        scenario_id="sumo-highway-v2x",
        adapter="faultlab-sumo-highway",
        platform="linux-x86_64",
        release_tag="v0.2.0-rc2",
        commit_sha="bbb2222",
        ablation_mode="full_matrix",
        parameters={"flow_veh_per_hr": 5000},
        parameters_sha256="f" * 64,
    )
    svc._store.mark_completed("fl-other", {**r1, "run_id": "fl-other", "parameters_sha256": "f" * 64})
    with pytest.raises(ValueError):
        svc.compare_runs("fl-base", "fl-other")
