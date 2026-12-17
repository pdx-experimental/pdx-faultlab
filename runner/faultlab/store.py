from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class RunStore:
    """Thread-safe SQLite store for FaultLab runs, steps, and artifact metadata."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    issue_key TEXT NOT NULL DEFAULT '',
                    scenario_id TEXT NOT NULL,
                    task_category TEXT NOT NULL DEFAULT 'single_vehicle_ecu',
                    adapter TEXT NOT NULL,
                    platform TEXT NOT NULL DEFAULT 'linux-x86_64',
                    release_tag TEXT NOT NULL,
                    commit_sha TEXT NOT NULL,
                    ablation_mode TEXT NOT NULL DEFAULT 'full_matrix',
                    parameters_json TEXT NOT NULL DEFAULT '{}',
                    parameters_sha256 TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    overall_status TEXT NOT NULL DEFAULT 'PENDING',
                    result_json TEXT,
                    error TEXT,
                    prodocux_sha256 TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    finished_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_runs_issue_created ON runs(issue_key, created_at DESC);

                CREATE TABLE IF NOT EXISTS run_steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    step_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    expected_decision TEXT NOT NULL,
                    actual_decision TEXT NOT NULL,
                    passed INTEGER NOT NULL,
                    detail_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS run_artifacts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    media_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    storage_path TEXT NOT NULL,
                    UNIQUE(run_id, filename)
                );
                """
            )
            cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(runs)").fetchall()}
            if "task_category" not in cols:
                self._conn.execute(
                    "ALTER TABLE runs ADD COLUMN task_category TEXT NOT NULL DEFAULT 'single_vehicle_ecu'"
                )
            self._conn.commit()

    def insert_running(
        self,
        *,
        run_id: str,
        issue_key: str,
        scenario_id: str,
        task_category: str = "single_vehicle_ecu",
        adapter: str,
        platform: str,
        release_tag: str,
        commit_sha: str,
        ablation_mode: str,
        parameters: dict[str, Any],
        parameters_sha256: str,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO runs (
                    run_id, issue_key, scenario_id, task_category, adapter, platform,
                    release_tag, commit_sha, ablation_mode, parameters_json, parameters_sha256,
                    status, overall_status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'RUNNING', 'PENDING', ?)
                """,
                (
                    run_id,
                    issue_key,
                    scenario_id,
                    task_category,
                    adapter,
                    platform,
                    release_tag,
                    commit_sha,
                    ablation_mode,
                    json.dumps(parameters, sort_keys=True),
                    parameters_sha256,
                    _utc_now(),
                ),
            )
            self._conn.commit()

    def mark_completed(self, run_id: str, result: dict[str, Any]) -> None:
        prodocux_sha = str((result.get("prodocux_verification") or {}).get("canonical_request_sha256", ""))
        overall = str(result.get("overall_status", "FAIL"))
        params = result.get("parameters") or {}
        params_sha = str(result.get("parameters_sha256", ""))
        with self._lock:
            self._conn.execute(
                """
                UPDATE runs
                SET status = 'COMPLETED',
                    overall_status = ?,
                    parameters_json = ?,
                    parameters_sha256 = ?,
                    result_json = ?,
                    prodocux_sha256 = ?,
                    finished_at = ?
                WHERE run_id = ?
                """,
                (
                    overall,
                    json.dumps(params, sort_keys=True),
                    params_sha,
                    json.dumps(result),
                    prodocux_sha,
                    _utc_now(),
                    run_id,
                ),
            )
            self._conn.execute("DELETE FROM run_steps WHERE run_id = ?", (run_id,))
            for step in result.get("steps", []):
                self._conn.execute(
                    """
                    INSERT INTO run_steps (run_id, step_id, kind, expected_decision, actual_decision, passed, detail_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        str(step.get("step_id", "")),
                        str(step.get("kind", "")),
                        str(step.get("expected_decision", "")),
                        str(step.get("actual_decision", "")),
                        1 if step.get("passed") else 0,
                        json.dumps(step),
                    ),
                )
            self._conn.commit()

    def mark_failed(self, run_id: str, error: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE runs
                SET status = 'FAILED', overall_status = 'FAIL', error = ?, finished_at = ?
                WHERE run_id = ?
                """,
                (error, _utc_now(), run_id),
            )
            self._conn.commit()

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        return {
            "run_id": row["run_id"],
            "issue_key": row["issue_key"],
            "status": row["status"],
            "scenario_id": row["scenario_id"],
            "task_category": row["task_category"] if "task_category" in row.keys() else "single_vehicle_ecu",
            "adapter": row["adapter"],
            "platform": row["platform"],
            "release_tag": row["release_tag"],
            "commit_sha": row["commit_sha"],
            "ablation_mode": row["ablation_mode"],
            "parameters": json.loads(row["parameters_json"] or "{}"),
            "parameters_sha256": row["parameters_sha256"],
            "overall_status": row["overall_status"],
            "prodocux_sha256": row["prodocux_sha256"],
            "created_at": row["created_at"],
            "finished_at": row["finished_at"],
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
            "error": row["error"],
        }

    def list_runs(
        self,
        *,
        issue_key: str | None = None,
        scenario_id: str | None = None,
        task_category: str | None = None,
        status: str | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if issue_key:
            clauses.append("issue_key = ?")
            args.append(issue_key)
        if scenario_id:
            clauses.append("scenario_id = ?")
            args.append(scenario_id)
        if task_category:
            clauses.append("task_category = ?")
            args.append(task_category)
        if status:
            clauses.append("status = ?")
            args.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        safe_limit = max(1, min(int(limit), 100))
        sql = (
            "SELECT run_id, issue_key, scenario_id, task_category, adapter, platform, release_tag, commit_sha, "
            "ablation_mode, parameters_json, parameters_sha256, status, overall_status, "
            "prodocux_sha256, created_at, finished_at, error "
            f"FROM runs {where} ORDER BY created_at DESC LIMIT ?"
        )
        args.append(safe_limit)
        with self._lock:
            rows = self._conn.execute(sql, tuple(args)).fetchall()
        return [
            {
                "run_id": r["run_id"],
                "issue_key": r["issue_key"],
                "scenario_id": r["scenario_id"],
                "task_category": r["task_category"] if "task_category" in r.keys() else "single_vehicle_ecu",
                "adapter": r["adapter"],
                "platform": r["platform"],
                "release_tag": r["release_tag"],
                "commit_sha": r["commit_sha"],
                "ablation_mode": r["ablation_mode"],
                "parameters": json.loads(r["parameters_json"] or "{}"),
                "parameters_sha256": r["parameters_sha256"],
                "status": r["status"],
                "overall_status": r["overall_status"],
                "prodocux_sha256": r["prodocux_sha256"],
                "created_at": r["created_at"],
                "finished_at": r["finished_at"],
                "error": r["error"],
            }
            for r in rows
        ]

    def register_artifact(
        self,
        *,
        run_id: str,
        filename: str,
        media_type: str,
        size_bytes: int,
        sha256: str,
        storage_path: str,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO run_artifacts (run_id, filename, media_type, size_bytes, sha256, storage_path)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, filename) DO UPDATE SET
                    media_type = excluded.media_type,
                    size_bytes = excluded.size_bytes,
                    sha256 = excluded.sha256,
                    storage_path = excluded.storage_path
                """,
                (run_id, filename, media_type, size_bytes, sha256, storage_path),
            )
            self._conn.commit()

    def get_artifact(self, run_id: str, filename: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT run_id, filename, media_type, size_bytes, sha256, storage_path "
                "FROM run_artifacts WHERE run_id = ? AND filename = ?",
                (run_id, filename),
            ).fetchone()
        return dict(row) if row is not None else None

    def compare_runs(self, baseline_id: str, candidate_id: str) -> dict[str, Any]:
        base = self.get_run(baseline_id)
        cand = self.get_run(candidate_id)
        if base is None or cand is None:
            raise KeyError("Baseline or candidate run not found")
        if base["parameters_sha256"] != cand["parameters_sha256"]:
            raise ValueError(
                f"Cannot compare runs with different parameters_sha256: "
                f"{base['parameters_sha256']} != {cand['parameters_sha256']}"
            )
        bm = ((base.get("result") or {}).get("metrics")) or {}
        cm = ((cand.get("result") or {}).get("metrics")) or {}
        return {
            "baseline_run_id": baseline_id,
            "candidate_run_id": candidate_id,
            "parameters_sha256": base["parameters_sha256"],
            "baseline_status": base["overall_status"],
            "candidate_status": cand["overall_status"],
            "deltas": {
                "collisions_delta": int(cm.get("total_collisions", 0)) - int(bm.get("total_collisions", 0)),
                "ttc_lt_1_5s_delta": int(cm.get("ttc_lt_1_5s_count", 0)) - int(bm.get("ttc_lt_1_5s_count", 0)),
                "p99_control_latency_delta_ms": round(
                    float(cm.get("p99_control_latency_ms", 0.0)) - float(bm.get("p99_control_latency_ms", 0.0)), 2
                ),
                "throughput_delta_veh_per_hr": int(cm.get("throughput_veh_per_hr", 0))
                - int(bm.get("throughput_veh_per_hr", 0)),
            },
        }
