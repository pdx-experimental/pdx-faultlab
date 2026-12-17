from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .artifacts import (
    ARTIFACT_TTL_SECONDS,
    build_evidence_bundle,
    build_replay_html,
    compute_artifact_download_sig,
    verify_artifact_download_sig,
)
from .cli import build_adapter
from .engine import ALLOWED_SCENARIOS, SCENARIO_CATEGORIES, canonicalize_parameters, run_scenario
from .store import RunStore

ALLOWED_ADAPTERS = frozenset(
    {
        "guardian-portable-ota",
        "guardian-sumo-v2x",
        "linux-rt-probe",
        "faultlab-sumo-highway",
        "faultlab-macro-traffic",
    }
)
MAX_CONCURRENT_RUNS = 2
REPLAY_WINDOW_S = 300


def compute_hmac_signature(secret: str, timestamp: str, raw_body: bytes) -> str:
    msg = f"{timestamp}.".encode("utf-8") + raw_body
    return "sha256=" + hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


class FaultLabService:
    def __init__(
        self,
        *,
        repo_root: Path,
        guardian_dir: str,
        hmac_secret: str,
        max_concurrent: int = MAX_CONCURRENT_RUNS,
        db_path: Path | str | None = None,
    ) -> None:
        if not hmac_secret or len(hmac_secret) < 16:
            raise ValueError("FAULTLAB_HMAC_SECRET must be at least 16 characters (fail-closed).")
        self.repo_root = repo_root.resolve()
        self.scenarios_root = self.repo_root / "scenarios"
        self.guardian_dir = guardian_dir
        self.hmac_secret = hmac_secret
        self.max_concurrent = max_concurrent
        self._lock = threading.Lock()
        resolved_db = db_path if db_path is not None else (self.repo_root / "data" / "faultlab.db")
        self._store = RunStore(resolved_db)
        self.artifacts_root = (
            Path(resolved_db).parent / "artifacts"
            if str(resolved_db) != ":memory:"
            else (self.repo_root / "data" / "artifacts")
        )
        self._active_count = 0
        self._executor = ThreadPoolExecutor(max_workers=max_concurrent)

    def verify_request(self, timestamp: str, sig_header: str, raw_body: bytes) -> bool:
        try:
            ts_int = int(timestamp)
        except (TypeError, ValueError):
            return False
        if abs(int(time.time()) - ts_int) > REPLAY_WINDOW_S:
            return False
        expected = compute_hmac_signature(self.hmac_secret, timestamp, raw_body)
        return hmac.compare_digest(expected, sig_header or "")

    def enqueue_run(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        scenario_id = str(payload.get("scenario_id", ""))
        adapter_name = str(payload.get("adapter", "guardian-portable-ota"))
        release_tag = str(payload.get("release_tag", "")).strip()
        commit_sha = str(payload.get("commit_sha", "")).strip()
        inject_regression = bool(payload.get("inject_regression", False))
        issue_key = str(payload.get("issue_key", "")).strip()
        platform = str(payload.get("platform", "linux-x86_64")).strip() or "linux-x86_64"
        ablation_mode = str(payload.get("ablation_mode", "full_matrix")).strip() or "full_matrix"
        task_category = str(
            payload.get("task_category") or SCENARIO_CATEGORIES.get(scenario_id, "single_vehicle_ecu")
        ).strip()
        raw_params = payload.get("parameters")
        parameters = dict(raw_params) if isinstance(raw_params, dict) else {}
        clean_params, parameters_sha256 = canonicalize_parameters(parameters)

        if scenario_id not in ALLOWED_SCENARIOS:
            return HTTPStatus.BAD_REQUEST, {"error": f"Scenario '{scenario_id}' not in allowlist"}
        if adapter_name not in ALLOWED_ADAPTERS:
            return HTTPStatus.BAD_REQUEST, {"error": f"Adapter '{adapter_name}' not in allowlist"}
        if platform == "qnx-hil-byor" and os.environ.get("FAULTLAB_ALLOW_QNX_BYOR", "") != "1":
            return HTTPStatus.BAD_REQUEST, {
                "error": "QNX Neutrino HIL requires a self-hosted BYOR runner; public VM2 runner refuses QNX execution (fail-closed)."
            }
        if not release_tag or not commit_sha:
            return HTTPStatus.BAD_REQUEST, {"error": "release_tag and commit_sha are required"}

        with self._lock:
            if self._active_count >= self.max_concurrent:
                return HTTPStatus.TOO_MANY_REQUESTS, {"error": "Concurrency limit reached"}
            self._active_count += 1
            run_id = f"fl-{uuid.uuid4().hex[:12]}"

        self._store.insert_running(
            run_id=run_id,
            issue_key=issue_key,
            scenario_id=scenario_id,
            task_category=task_category,
            adapter=adapter_name,
            platform=platform,
            release_tag=release_tag,
            commit_sha=commit_sha,
            ablation_mode=ablation_mode,
            parameters=clean_params,
            parameters_sha256=parameters_sha256,
        )

        self._executor.submit(
            self._execute_run,
            run_id,
            scenario_id,
            adapter_name,
            release_tag,
            commit_sha,
            inject_regression,
            clean_params,
            ablation_mode,
            platform,
        )
        return HTTPStatus.ACCEPTED, {
            "run_id": run_id,
            "status": "RUNNING",
            "parameters_sha256": parameters_sha256,
        }

    def _execute_run(
        self,
        run_id: str,
        scenario_id: str,
        adapter_name: str,
        release_tag: str,
        commit_sha: str,
        inject_regression: bool = False,
        parameters: dict[str, Any] | None = None,
        ablation_mode: str = "full_matrix",
        platform: str = "linux-x86_64",
    ) -> None:
        try:
            adapter = build_adapter(adapter_name, self.repo_root, self.guardian_dir)
            result = run_scenario(
                scenarios_root=self.scenarios_root,
                scenario_id=scenario_id,
                adapter=adapter,
                release_tag=release_tag,
                commit_sha=commit_sha,
                inject_regression=inject_regression,
                parameters=parameters,
                ablation_mode=ablation_mode,
                platform=platform,
            )
            result["run_id"] = run_id
            trace_files = adapter.get_trace_files() if hasattr(adapter, "get_trace_files") else {}
            if hasattr(adapter, "get_replay_data"):
                replay_data = adapter.get_replay_data()
                if replay_data.get("clips"):
                    replay_dir = (self.artifacts_root / run_id).resolve()
                    replay_dir.mkdir(parents=True, exist_ok=True)
                    replay_path = replay_dir / "replay_clip.json"
                    replay_bytes = json.dumps(replay_data).encode("utf-8")
                    replay_path.write_bytes(replay_bytes)
                    self._store.register_artifact(
                        run_id=run_id,
                        filename="replay_clip.json",
                        media_type="application/json",
                        size_bytes=len(replay_bytes),
                        sha256=hashlib.sha256(replay_bytes).hexdigest(),
                        storage_path=str(replay_path),
                    )
                    replay_html_meta = build_replay_html(
                        artifacts_root=self.artifacts_root,
                        run_id=run_id,
                        replay_data=replay_data,
                    )
                    self._store.register_artifact(**replay_html_meta)
            bundle_meta = build_evidence_bundle(
                artifacts_root=self.artifacts_root,
                result=result,
                trace_files=trace_files,
            )
            self._store.register_artifact(**bundle_meta)
            self._store.mark_completed(run_id, result)
        except Exception as exc:
            self._store.mark_failed(run_id, str(exc))
        finally:
            with self._lock:
                self._active_count = max(0, self._active_count - 1)

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        return self._store.get_run(run_id)

    def list_runs(
        self,
        *,
        issue_key: str | None = None,
        scenario_id: str | None = None,
        task_category: str | None = None,
        status: str | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        return self._store.list_runs(
            issue_key=issue_key,
            scenario_id=scenario_id,
            task_category=task_category,
            status=status,
            limit=limit,
        )

    def presign_artifact(self, run_id: str, filename: str) -> dict[str, Any] | None:
        art = self._store.get_artifact(run_id, filename)
        if art is None:
            return None
        expires = int(time.time()) + ARTIFACT_TTL_SECONDS
        sig = compute_artifact_download_sig(
            self.hmac_secret,
            run_id=run_id,
            filename=filename,
            sha256=art["sha256"],
            expires=expires,
        )
        return {
            "run_id": run_id,
            "filename": filename,
            "sha256": art["sha256"],
            "expires": expires,
            "sig": sig,
            "path": f"/api/v1/runs/{run_id}/artifacts/{filename}?expires={expires}&sig={sig}",
        }

    def get_artifact_for_download(self, run_id: str, filename: str, expires: str, sig: str) -> tuple[int, dict[str, Any] | None]:
        art = self._store.get_artifact(run_id, filename)
        if art is None:
            return HTTPStatus.NOT_FOUND, None
        try:
            expires_int = int(expires)
        except (TypeError, ValueError):
            return HTTPStatus.FORBIDDEN, None
        if not verify_artifact_download_sig(
            self.hmac_secret,
            run_id=run_id,
            filename=filename,
            sha256=art["sha256"],
            expires=expires_int,
            sig=sig,
        ):
            return HTTPStatus.FORBIDDEN, None
        return HTTPStatus.OK, art

    def compare_runs(self, baseline_id: str, candidate_id: str) -> dict[str, Any]:
        return self._store.compare_runs(baseline_id, candidate_id)

    def health(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "scenarios": sorted(ALLOWED_SCENARIOS),
                "adapters": sorted(ALLOWED_ADAPTERS),
                "active_runs": self._active_count,
                "max_concurrent": self.max_concurrent,
            }


def make_handler(service: FaultLabService):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def _send_json(self, status: int, obj: dict[str, Any]) -> None:
            body = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/health":
                self._send_json(HTTPStatus.OK, service.health())
                return
            if parsed.path == "/api/v1/runs":
                ts = self.headers.get("X-FaultLab-Timestamp", "")
                sig = self.headers.get("X-FaultLab-Signature", "")
                if not service.verify_request(ts, sig, b""):
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or expired HMAC signature"})
                    return
                qs = parse_qs(parsed.query)
                issue_key = qs.get("issue_key", [""])[0] or None
                scenario_id = qs.get("scenario_id", [""])[0] or None
                task_category = qs.get("task_category", [""])[0] or None
                status_filter = qs.get("status", [""])[0] or None
                limit = int(qs.get("limit", ["20"])[0] or "20")
                runs = service.list_runs(
                    issue_key=issue_key,
                    scenario_id=scenario_id,
                    task_category=task_category,
                    status=status_filter,
                    limit=limit,
                )
                self._send_json(HTTPStatus.OK, {"runs": runs})
                return
            if parsed.path == "/api/v1/runs/compare":
                ts = self.headers.get("X-FaultLab-Timestamp", "")
                sig = self.headers.get("X-FaultLab-Signature", "")
                if not service.verify_request(ts, sig, b""):
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or expired HMAC signature"})
                    return
                qs = parse_qs(parsed.query)
                base_id = qs.get("baseline", [""])[0]
                cand_id = qs.get("candidate", [""])[0]
                try:
                    diff = service.compare_runs(base_id, cand_id)
                except KeyError as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                    return
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, diff)
                return
            if parsed.path.startswith("/api/v1/runs/"):
                rest = parsed.path[len("/api/v1/runs/") :].strip("/")
                parts = rest.split("/")
                if len(parts) == 2 and parts[1] == "replay":
                    run_id = parts[0]
                    ts = self.headers.get("X-FaultLab-Timestamp", "")
                    sig = self.headers.get("X-FaultLab-Signature", "")
                    if not service.verify_request(ts, sig, b""):
                        self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or expired HMAC signature"})
                        return
                    art = service._store.get_artifact(run_id, "replay_clip.json")
                    if art is None:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Replay clip not found for this run"})
                        return
                    self._send_json(HTTPStatus.OK, json.loads(Path(art["storage_path"]).read_text(encoding="utf-8")))
                    return
                if len(parts) == 3 and parts[1] == "artifacts":
                    run_id, _, filename = parts
                    qs = parse_qs(parsed.query)
                    expires = qs.get("expires", [""])[0]
                    sig = qs.get("sig", [""])[0]
                    code, art = service.get_artifact_for_download(run_id, filename, expires, sig)
                    if code != HTTPStatus.OK or art is None:
                        self._send_json(code, {"error": "Artifact unavailable or signature expired"})
                        return
                    data_bytes = Path(art["storage_path"]).read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", art["media_type"])
                    if not str(art["media_type"]).startswith("text/html"):
                        self.send_header("Content-Disposition", f'attachment; filename="{art["filename"]}"')
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Length", str(len(data_bytes)))
                    self.end_headers()
                    self.wfile.write(data_bytes)
                    return
                run_id = rest
                ts = self.headers.get("X-FaultLab-Timestamp", "")
                sig = self.headers.get("X-FaultLab-Signature", "")
                if not service.verify_request(ts, sig, b""):
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or expired HMAC signature"})
                    return
                rec = service.get_run(run_id)
                if rec is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Run not found"})
                    return
                self._send_json(HTTPStatus.OK, rec)
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path.startswith("/api/v1/runs/") and parsed.path.endswith("/presign"):
                parts = parsed.path[len("/api/v1/runs/") :].strip("/").split("/")
                if len(parts) == 4 and parts[1] == "artifacts" and parts[3] == "presign":
                    run_id, filename = parts[0], parts[2]
                    ts = self.headers.get("X-FaultLab-Timestamp", "")
                    sig = self.headers.get("X-FaultLab-Signature", "")
                    if not service.verify_request(ts, sig, b""):
                        self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or expired HMAC signature"})
                        return
                    presigned = service.presign_artifact(run_id, filename)
                    if presigned is None:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Artifact not found"})
                        return
                    self._send_json(HTTPStatus.OK, presigned)
                    return
            if parsed.path != "/api/v1/runs":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 65536:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid body size"})
                return
            raw_body = self.rfile.read(length)
            ts = self.headers.get("X-FaultLab-Timestamp", "")
            sig = self.headers.get("X-FaultLab-Signature", "")
            if not service.verify_request(ts, sig, raw_body):
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or expired HMAC signature"})
                return
            try:
                payload = json.loads(raw_body.decode("utf-8"))
            except json.JSONDecodeError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Malformed JSON"})
                return
            status, resp = service.enqueue_run(payload)
            self._send_json(status, resp)

    return Handler


def create_server(
    *,
    host: str,
    port: int,
    repo_root: Path,
    guardian_dir: str,
    hmac_secret: str,
) -> tuple[ThreadingHTTPServer, FaultLabService]:
    svc = FaultLabService(repo_root=repo_root, guardian_dir=guardian_dir, hmac_secret=hmac_secret)
    httpd = ThreadingHTTPServer((host, port), make_handler(svc))
    return httpd, svc


def main() -> int:
    parser = argparse.ArgumentParser(prog="faultlab-server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--guardian-dir", default="")
    args = parser.parse_args()

    secret = os.environ.get("FAULTLAB_HMAC_SECRET", "")
    repo_root = Path(__file__).resolve().parents[2]
    httpd, _ = create_server(
        host=args.host,
        port=args.port,
        repo_root=repo_root,
        guardian_dir=args.guardian_dir,
        hmac_secret=secret,
    )
    print(f"[FaultLab Server] Listening on http://{args.host}:{args.port} (HMAC enabled)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
