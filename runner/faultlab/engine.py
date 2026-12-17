from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .adapter import TargetAdapter
from .sumo_driver import normalize_highway_parameters
from .verifier import verify_faultlab_run

ALLOWED_SCENARIOS = frozenset(
    {
        "ota-crash-matrix",
        "v2x-partition-replay",
        "rt-contention-probe",
        "sumo-highway-v2x",
        "macro-traffic-flow",
    }
)

SCENARIO_CATEGORIES = {
    "ota-crash-matrix": "single_vehicle_ecu",
    "rt-contention-probe": "single_vehicle_ecu",
    "v2x-partition-replay": "ego_in_traffic",
    "sumo-highway-v2x": "ego_in_traffic",
    "macro-traffic-flow": "macro_traffic_flow",
}


def canonicalize_parameters(parameters: dict[str, Any] | None) -> tuple[dict[str, Any], str]:
    """Strip ablation_mode(s) so A/B runs share the exact same parameters_sha256."""
    clean = {
        k: v
        for k, v in dict(parameters or {}).items()
        if k not in {"ablation_mode", "ablation_modes"}
    }
    encoded = json.dumps(clean, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return clean, hashlib.sha256(encoded).hexdigest()


def load_scenario(scenarios_root: Path, scenario_id: str) -> dict[str, Any]:
    if scenario_id not in ALLOWED_SCENARIOS:
        raise ValueError(f"Scenario '{scenario_id}' is not in allowlist: {sorted(ALLOWED_SCENARIOS)}")
    path = (scenarios_root / scenario_id / "scenario.json").resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Scenario file not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def run_scenario(
    *,
    scenarios_root: Path,
    scenario_id: str,
    adapter: TargetAdapter,
    release_tag: str,
    commit_sha: str,
    inject_regression: bool = False,
    parameters: dict[str, Any] | None = None,
    ablation_mode: str = "full_matrix",
    platform: str = "linux-x86_64",
) -> dict[str, Any]:
    if not release_tag.strip() or not commit_sha.strip():
        raise ValueError("release_tag and commit_sha are required (fail-closed binding).")
    if platform == "qnx-hil-byor" and os.environ.get("FAULTLAB_ALLOW_QNX_BYOR", "") != "1":
        raise ValueError(
            "QNX Neutrino HIL requires a customer self-hosted BYOR runner; public VM2 runner refuses QNX execution (fail-closed)."
        )

    spec = load_scenario(scenarios_root, scenario_id)
    task_category = str(spec.get("task_category") or SCENARIO_CATEGORIES.get(scenario_id, "single_vehicle_ecu"))
    merged_params = dict(spec.get("default_parameters", {}))
    merged_params["platform"] = platform
    if parameters:
        merged_params.update(parameters)
    if scenario_id in {"sumo-highway-v2x", "macro-traffic-flow"}:
        merged_params = normalize_highway_parameters(merged_params)
    clean_params, parameters_sha256 = canonicalize_parameters(merged_params)

    if hasattr(adapter, "configure"):
        adapter.configure(clean_params)

    run_id = f"fl-{uuid.uuid4().hex[:12]}"
    step_results: list[dict[str, Any]] = []

    steps_to_run = list(spec.get("steps", []))
    if scenario_id == "sumo-highway-v2x":
        if ablation_mode == "with_pdx_guardian":
            steps_to_run = [s for s in steps_to_run if s.get("payload", {}).get("arm") != "baseline_no_guard"]
        elif ablation_mode == "baseline_no_guard":
            steps_to_run = [s for s in steps_to_run if s.get("payload", {}).get("arm") == "baseline_no_guard"]

    for idx, step in enumerate(steps_to_run):
        step_id = str(step["step_id"])
        kind = str(step["kind"])
        payload = dict(step.get("payload", {}))
        fault_spec = dict(step.get("fault_spec", {}))
        expected = str(step["expected_decision"])

        fault_out = None
        reconcile_out = None

        if kind == "submit":
            receipt = adapter.submit(payload, {"run_id": run_id, "step_id": step_id})
            actual = receipt.decision
        elif kind == "fault_then_submit":
            fault_out = adapter.inject_fault(fault_spec)
            receipt = adapter.submit(payload, {"run_id": run_id, "step_id": step_id})
            actual = receipt.decision
        elif kind == "fault_submit_reconcile":
            fault_out = adapter.inject_fault(fault_spec)
            receipt = adapter.submit(payload, {"run_id": run_id, "step_id": step_id})
            reconcile_out = adapter.reconcile()
            actual = reconcile_out.reconciled_state if reconcile_out.recovered else receipt.decision
        else:
            raise ValueError(f"Unsupported step kind: {kind}")

        if inject_regression and idx == 1:
            actual = "REGRESSION_BYPASS_ALLOW"

        passed = (actual == expected)
        if reconcile_out is not None and not reconcile_out.chain_valid:
            passed = False

        step_results.append(
            {
                "step_id": step_id,
                "kind": kind,
                "expected_decision": expected,
                "actual_decision": actual,
                "passed": passed,
                "fault_applied": fault_out.applied if fault_out else False,
                "chain_valid": reconcile_out.chain_valid if reconcile_out else True,
            }
        )

    prodocux_res = verify_faultlab_run(
        run_id=run_id,
        scenario_id=scenario_id,
        release_tag=release_tag,
        commit_sha=commit_sha,
        steps=step_results,
        parameters_sha256=parameters_sha256,
    )
    all_steps_pass = all(s["passed"] for s in step_results)
    prodocux_pass = (prodocux_res.get("status") == "pass")
    overall = "PASS" if (all_steps_pass and prodocux_pass) else "FAIL"
    metrics = adapter.get_metrics() if hasattr(adapter, "get_metrics") else {}

    return {
        "schema_version": "pdx.faultlab.run_result.v1",
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "run_id": run_id,
        "scenario_id": scenario_id,
        "task_category": task_category,
        "platform": platform,
        "release_tag": release_tag,
        "commit_sha": commit_sha,
        "ablation_mode": ablation_mode,
        "parameters": clean_params,
        "parameters_sha256": parameters_sha256,
        "adapter_id": adapter.adapter_id,
        "overall_status": overall,
        "metrics": metrics,
        "steps": step_results,
        "prodocux_verification": prodocux_res,
    }
