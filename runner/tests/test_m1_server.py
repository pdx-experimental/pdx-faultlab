from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runner"))

from faultlab.server import compute_hmac_signature, create_server

GUARDIAN_DIR = os.environ.get("PDX_GUARDIAN_DIR", "")
SECRET = "test-secret-key-at-least-16-chars"


def _req(url: str, method: str = "GET", body: bytes | None = None, ts: str | None = None, sig: str | None = None):
    headers = {}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if ts is not None:
        headers["X-FaultLab-Timestamp"] = ts
    if sig is not None:
        headers["X-FaultLab-Signature"] = sig
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def test_m1_hmac_allowlist_and_async_run() -> None:
    httpd, _ = create_server(
        host="127.0.0.1",
        port=0,
        repo_root=REPO_ROOT,
        guardian_dir=GUARDIAN_DIR,
        hmac_secret=SECRET,
    )
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"

    try:
        st, health = _req(f"{base}/health")
        assert st == 200 and health["ok"] is True

        # 1. Missing/bad HMAC -> 401
        raw = json.dumps({"scenario_id": "ota-crash-matrix", "release_tag": "v1", "commit_sha": "abc"}).encode()
        st, _ = _req(f"{base}/api/v1/runs", "POST", raw, str(int(time.time())), "sha256=bad")
        assert st == 401

        # 2. Stale timestamp -> 401
        stale_ts = str(int(time.time()) - 600)
        st, _ = _req(f"{base}/api/v1/runs", "POST", raw, stale_ts, compute_hmac_signature(SECRET, stale_ts, raw))
        assert st == 401

        # 3. Disallowed scenario -> 400
        bad_raw = json.dumps({"scenario_id": "../evil", "release_tag": "v1", "commit_sha": "abc"}).encode()
        now_ts = str(int(time.time()))
        st, _ = _req(f"{base}/api/v1/runs", "POST", bad_raw, now_ts, compute_hmac_signature(SECRET, now_ts, bad_raw))
        assert st == 400

        # 4. Valid async run (self-contained linux-rt-probe) -> 202 -> COMPLETED + PASS
        good_raw = json.dumps({
            "scenario_id": "rt-contention-probe",
            "adapter": "linux-rt-probe",
            "release_tag": "v0.1.0-m1",
            "commit_sha": "515896a",
        }).encode()
        now_ts = str(int(time.time()))
        st, accepted = _req(f"{base}/api/v1/runs", "POST", good_raw, now_ts, compute_hmac_signature(SECRET, now_ts, good_raw))
        assert st == 202 and accepted["status"] == "RUNNING"
        run_id = accepted["run_id"]

        for _ in range(30):
            now_ts = str(int(time.time()))
            st, polled = _req(
                f"{base}/api/v1/runs/{run_id}",
                "GET",
                None,
                now_ts,
                compute_hmac_signature(SECRET, now_ts, b""),
            )
            assert st == 200
            if polled["status"] == "COMPLETED":
                assert polled["result"]["overall_status"] == "PASS"
                assert polled["result"]["prodocux_verification"]["status"] == "pass"
                break
            time.sleep(0.2)
        else:
            raise AssertionError("Async run did not complete in time")
    finally:
        httpd.shutdown()
        httpd.server_close()
