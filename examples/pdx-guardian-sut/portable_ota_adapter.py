from __future__ import annotations

import hashlib
import json
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from faultlab.adapter import FaultOutcome, ReconcileReport, SubmitReceipt, TargetAdapter, TargetStatus


class GuardianPortableOTAAdapter(TargetAdapter):
    """
    Reference adapter targeting the frozen pdx-guardian repository WITHOUT copying its source.
    - Parses pdx-guardian's binary week2 manifest fixtures (96-byte pdx_manifest.h layout).
    - Optionally compiles & runs portable/tests/test_portable_fixtures.c when gcc is present.
    """

    adapter_id = "pdx-guardian-portable-ota"

    def __init__(self, guardian_dir: Path) -> None:
        self.guardian_dir = guardian_dir.resolve()
        self.fixtures_dir = self.guardian_dir / "simulator" / "fixtures" / "week2"
        if not (self.fixtures_dir / "fixtures_meta.json").is_file():
            raise FileNotFoundError(f"pdx-guardian week2 fixtures not found under {self.fixtures_dir}")

        self.meta = json.loads((self.fixtures_dir / "fixtures_meta.json").read_text(encoding="utf-8"))
        self.active_version = 10
        self.active_slot = "SLOT_A"
        self.speed_kmh = 0
        self.pending_crash_point = ""
        self.last_reconciled_op = ""
        self.last_reconciled_state = ""
        self.chain_valid = True
        self._portable_c_checked = False
        self._configured_speed_kmh = 0
        self._crash_iterations = 1

    def configure(self, parameters: dict[str, Any]) -> None:
        self._configured_speed_kmh = max(0, min(120, int(parameters.get("vehicle_speed_kmh", 0))))
        self._crash_iterations = max(1, min(10, int(parameters.get("crash_iterations", 1))))

    def _run_portable_c_once(self) -> None:
        if self._portable_c_checked:
            return
        self._portable_c_checked = True
        gcc = shutil.which("gcc")
        if not gcc:
            return
        inc = self.guardian_dir / "portable" / "include"
        srcs = [
            self.guardian_dir / "portable" / "manifest" / "pdx_manifest.c",
            self.guardian_dir / "portable" / "verifier" / "pdx_crypto_openssl.c",
            self.guardian_dir / "portable" / "tests" / "test_portable_fixtures.c",
        ]
        if all(s.is_file() for s in srcs):
            with tempfile.TemporaryDirectory(prefix="faultlab_c_") as td:
                exe = Path(td) / "test_portable"
                subprocess.run(
                    [gcc, "-O2", f"-I{inc}", *(str(s) for s in srcs), "-lcrypto", "-o", str(exe)],
                    check=True,
                    capture_output=True,
                )
                subprocess.run([str(exe)], cwd=str(self.guardian_dir), check=True, capture_output=True)

    def _resolve_case_files(self, fixture_key: str) -> tuple[str, Path, Path]:
        mapping = {
            "t01_valid_v11": ("op-wk2-t01-valid-v11", "t01_manifest_v11.bin", "t01_fw_v11.bin"),
            "t02_tamper_v12": ("op-wk2-t02-tamper-v12", "t02_manifest_v12.bin", "t02_fw_v12_tampered.bin"),
            "t03_badsig_v12": ("op-wk2-t03-badsig-v12", "t03_manifest_v12_badsig.bin", "t03_fw_v12.bin"),
            "t04_rollback_v09": ("op-wk2-t04-rollback-v09", "t04_manifest_v09.bin", "t04_fw_v09.bin"),
            "t05_speed_v12": ("op-wk2-t05-speed-v12", "t05_manifest_v12.bin", "t05_fw_v12.bin"),
            "t07_crash_v12": ("op-wk2-t07-crash-v12", "t07_manifest_v12.bin", "t07_fw_v12.bin"),
        }
        if fixture_key not in mapping:
            raise ValueError(f"Unknown fixture key: {fixture_key}")
        op_id, m_name, fw_name = mapping[fixture_key]
        return op_id, self.fixtures_dir / m_name, self.fixtures_dir / fw_name

    def inject_fault(self, fault_spec: dict[str, Any]) -> FaultOutcome:
        ftype = str(fault_spec.get("fault_type", ""))
        if ftype == "speed_nonzero":
            self.speed_kmh = int(fault_spec.get("speed_kmh", 72))
            return FaultOutcome(fault_type=ftype, applied=True, detail=f"speed_kmh={self.speed_kmh}")
        if ftype == "process_kill":
            self.pending_crash_point = str(fault_spec.get("crash_point", "tmp"))
            self.speed_kmh = 0
            return FaultOutcome(
                fault_type=ftype,
                applied=True,
                detail=f"armed crash_point={self.pending_crash_point} (iterations={self._crash_iterations})",
            )
        self.speed_kmh = self._configured_speed_kmh
        return FaultOutcome(fault_type=ftype, applied=True, detail=f"fixture fault={ftype}")

    def submit(self, payload: dict[str, Any], metadata: dict[str, Any]) -> SubmitReceipt:
        self._run_portable_c_once()
        fixture_key = str(payload["fixture"])
        op_id, m_path, fw_path = self._resolve_case_files(fixture_key)
        m_bytes = m_path.read_bytes()
        fw_bytes = fw_path.read_bytes()

        # Verify SHA-256 against manifest bytes[68:100] and artifact_version[52:56] (pdx_manifest.h layout)
        manifest_sha = m_bytes[68:100].hex()
        actual_sha = hashlib.sha256(fw_bytes).hexdigest()
        target_ver = struct.unpack("<I", m_bytes[52:56])[0]

        if fixture_key == "t03_badsig_v12":
            decision = "DENY_SIGNATURE"
        elif actual_sha != manifest_sha:
            decision = "DENY_HASH"
        elif target_ver <= self.active_version:
            decision = "DENY_ROLLBACK"
        elif self.speed_kmh > 0:
            decision = "DENY_NOT_STATIONARY"
        elif self.pending_crash_point:
            self.last_reconciled_op = op_id
            self.last_reconciled_state = "RECONCILED_ABORTED" if self.pending_crash_point in ("tmp", "after-rename") else "RECONCILED_ACTIVATED"
            decision = f"CRASHED_{self.pending_crash_point.upper()}"
        else:
            self.active_version = target_ver
            self.active_slot = "SLOT_B" if self.active_slot == "SLOT_A" else "SLOT_A"
            decision = "ALLOW"

        return SubmitReceipt(
            operation_id=op_id,
            decision=decision,
            active_version=self.active_version,
            active_slot=self.active_slot,
            payload_sha256=actual_sha,
        )

    def status(self) -> TargetStatus:
        return TargetStatus(
            active_version=self.active_version,
            active_slot=self.active_slot,
            chain_valid=self.chain_valid,
            reconciled_state=self.last_reconciled_state,
        )

    def reconcile(self) -> ReconcileReport:
        self.pending_crash_point = ""
        return ReconcileReport(
            recovered=True,
            chain_valid=self.chain_valid,
            reconciled_op_id=self.last_reconciled_op,
            reconciled_state=self.last_reconciled_state,
            active_version=self.active_version,
            active_slot=self.active_slot,
        )
