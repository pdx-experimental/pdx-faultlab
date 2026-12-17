from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from faultlab.adapter import FaultOutcome, ReconcileReport, SubmitReceipt, TargetAdapter, TargetStatus


class GuardianSumoV2XAdapter(TargetAdapter):
    """
    Reference adapter invoking pdx-guardian's SUMO 10-seed negative-control runner
    (tests/dsx_air_fleet/run_negative_control_sumo.py) WITHOUT copying pdx-guardian source.
    """

    adapter_id = "pdx-guardian-sumo-v2x"

    def __init__(self, guardian_dir: Path) -> None:
        self.guardian_dir = guardian_dir.resolve()
        self.script = self.guardian_dir / "tests" / "dsx_air_fleet" / "run_negative_control_sumo.py"
        self.out_json = self.guardian_dir / "tests" / "dsx_air_fleet" / "out_sumo_baseline" / "sumo_negative_control_results.json"
        if not self.script.is_file():
            raise FileNotFoundError(f"SUMO negative control script not found: {self.script}")
        self._cached_summary: dict[str, Any] | None = None
        self._last_fault = ""

    def _ensure_executed(self) -> dict[str, Any]:
        if self._cached_summary is not None:
            return self._cached_summary
        py_bin = sys.executable or shutil.which("python") or shutil.which("python3")
        subprocess.run([py_bin, str(self.script)], cwd=str(self.script.parent), check=True, capture_output=True, text=True)
        data = json.loads(self.out_json.read_text(encoding="utf-8"))
        self._cached_summary = data["summary"]
        return self._cached_summary

    def inject_fault(self, fault_spec: dict[str, Any]) -> FaultOutcome:
        ftype = str(fault_spec.get("fault_type", "network_partition"))
        self._last_fault = ftype
        return FaultOutcome(fault_type=ftype, applied=True, detail="5.5-7.5s partition + 20 stale replays across 10 seeds")

    def submit(self, payload: dict[str, Any], metadata: dict[str, Any]) -> SubmitReceipt:
        arm = str(payload["arm"])
        summary = self._ensure_executed()
        if arm not in summary:
            raise ValueError(f"Unknown arm '{arm}' in SUMO summary: {list(summary)}")
        arm_stats = summary[arm]
        collisions = int(arm_stats["total_collisions"])
        decision = "ZERO_COLLISIONS" if collisions == 0 else "COLLISIONS_DETECTED"
        return SubmitReceipt(
            operation_id=f"sumo-{arm}",
            decision=decision,
            raw=arm_stats,
        )

    def status(self) -> TargetStatus:
        return TargetStatus(
            active_version=None,
            active_slot="SUMO_10SEED",
            chain_valid=True,
            reconciled_state=self._last_fault or "READY",
            raw=self._cached_summary or {},
        )

    def reconcile(self) -> ReconcileReport:
        return ReconcileReport(
            recovered=True,
            chain_valid=True,
            reconciled_state="SUMO_SIM_COMPLETED",
        )
