from __future__ import annotations

import math
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from .adapter import FaultOutcome, ReconcileReport, SubmitReceipt, TargetAdapter, TargetStatus


class LinuxRTContentionAdapter(TargetAdapter):
    """
    Host/Linux-OS 10 ms wakeup probe under idle vs CPU+fsync contention.
    Explicitly measures host/Linux scheduling only (does not claim QNX SCHED_FIFO behavior).
    """

    adapter_id = "linux-rt-contention-probe"

    def __init__(self) -> None:
        self._stop_worker = threading.Event()
        self._worker_threads: list[threading.Thread] = []
        self._measurements: dict[str, dict[str, float]] = {}
        self._cpu_workers = 1
        self._deadline_ms = 50.0
        self._iterations = 100

    def configure(self, parameters: dict[str, Any]) -> None:
        self._cpu_workers = max(1, min(8, int(parameters.get("cpu_workers", 1))))
        self._deadline_ms = max(0.5, min(500.0, float(parameters.get("deadline_ms", 50.0))))
        self._iterations = max(20, min(1000, int(parameters.get("iterations", 100))))

    def get_metrics(self) -> dict[str, Any]:
        contended = self._measurements.get("contended") or self._measurements.get("idle") or {}
        return {
            "p50_latency_ms": round(float(contended.get("p50_us", 0.0)) / 1000.0, 3),
            "p99_control_latency_ms": round(float(contended.get("p99_us", 0.0)) / 1000.0, 3),
            "max_latency_ms": round(float(contended.get("max_us", 0.0)) / 1000.0, 3),
            "deadline_ms": self._deadline_ms,
            "cpu_workers": self._cpu_workers,
        }

    def _contention_worker(self) -> None:
        with tempfile.TemporaryDirectory(prefix="faultlab_io_") as td:
            p = Path(td) / "scratch.bin"
            data = b"A" * 4096
            while not self._stop_worker.is_set():
                # CPU spin + fsync pressure
                _ = sum(i * i for i in range(2000))
                with p.open("wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())

    def inject_fault(self, fault_spec: dict[str, Any]) -> FaultOutcome:
        ftype = str(fault_spec.get("fault_type", "cpu_io_contention"))
        alive = [t for t in self._worker_threads if t.is_alive()]
        if not alive:
            self._stop_worker.clear()
            self._worker_threads = []
            for _ in range(self._cpu_workers):
                t = threading.Thread(target=self._contention_worker, daemon=True)
                t.start()
                self._worker_threads.append(t)
        return FaultOutcome(
            fault_type=ftype,
            applied=True,
            detail=f"started {self._cpu_workers} cpu+fsync worker(s)",
        )

    def submit(self, payload: dict[str, Any], metadata: dict[str, Any]) -> SubmitReceipt:
        arm = str(payload.get("arm", "idle"))
        cycles = int(self._iterations if self._iterations != 100 else payload.get("cycles", 100))
        period_s = float(payload.get("period_ms", 10)) / 1000.0

        jitters_us: list[float] = []
        next_t = time.perf_counter() + period_s
        for _ in range(cycles):
            now = time.perf_counter()
            if next_t > now:
                time.sleep(next_t - now)
            woke = time.perf_counter()
            jitters_us.append(abs(woke - next_t) * 1_000_000.0)
            next_t += period_s

        jitters_us.sort()
        p50 = round(jitters_us[int(0.50 * (len(jitters_us) - 1))], 2)
        p99 = round(jitters_us[min(len(jitters_us) - 1, int(math.ceil(0.99 * len(jitters_us))) - 1)], 2)
        mx = round(max(jitters_us), 2)
        p99_ms = p99 / 1000.0
        stats = {"cycles": float(cycles), "p50_us": p50, "p99_us": p99, "max_us": mx}
        self._measurements[arm] = stats

        decision = "DEADLINE_MISSED" if (arm == "contended" and p99_ms > self._deadline_ms) else "PROBE_COMPLETED"
        return SubmitReceipt(
            operation_id=f"rt-probe-{arm}",
            decision=decision,
            raw=stats,
        )

    def status(self) -> TargetStatus:
        return TargetStatus(
            active_version=None,
            active_slot="LINUX_HOST_OS",
            chain_valid=True,
            reconciled_state="IDLE" if self._stop_worker.is_set() else "CONTENDED",
            raw=self._measurements,
        )

    def reconcile(self) -> ReconcileReport:
        self._stop_worker.set()
        for t in self._worker_threads:
            t.join(timeout=2.0)
        self._worker_threads = []
        return ReconcileReport(
            recovered=True,
            chain_valid=True,
            reconciled_state="PROBE_COMPLETED",
            raw=self._measurements,
        )
