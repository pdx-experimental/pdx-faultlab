from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runner"))

from faultlab.server import compute_hmac_signature, create_server

GUARDIAN_DIR = os.environ.get("PDX_GUARDIAN_DIR", "")
SECRET = "test-secret-key-at-least-16-chars"


def _post_and_wait(base: str, payload: dict) -> dict:
    raw = json.dumps(payload).encode("utf-8")
    ts = str(int(time.time()))
    req = urllib.request.Request(
        f"{base}/api/v1/runs",
        data=raw,
        headers={
            "Content-Type": "application/json",
            "X-FaultLab-Timestamp": ts,
            "X-FaultLab-Signature": compute_hmac_signature(SECRET, ts, raw),
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5.0) as resp:
        assert resp.status == 202
        run_id = json.loads(resp.read().decode("utf-8"))["run_id"]

    for _ in range(30):
        ts = str(int(time.time()))
        poll_req = urllib.request.Request(
            f"{base}/api/v1/runs/{run_id}",
            headers={
                "X-FaultLab-Timestamp": ts,
                "X-FaultLab-Signature": compute_hmac_signature(SECRET, ts, b""),
            },
            method="GET",
        )
        with urllib.request.urlopen(poll_req, timeout=5.0) as resp:
            polled = json.loads(resp.read().decode("utf-8"))
            if polled["status"] == "COMPLETED":
                return polled["result"]
        time.sleep(0.15)
    raise AssertionError("Timed out polling run")


def test_m2_regression_blocks_then_fix_passes() -> None:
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
        # 1. Inject regression -> overall_status FAIL, prodocux fail
        bad = _post_and_wait(
            base,
            {
                "scenario_id": "rt-contention-probe",
                "adapter": "linux-rt-probe",
                "release_tag": "v0.2.0-rc1",
                "commit_sha": "bad1111",
                "inject_regression": True,
            },
        )
        assert bad["overall_status"] == "FAIL"
        assert bad["prodocux_verification"]["status"] == "fail"
        assert bad["steps"][1]["actual_decision"] == "REGRESSION_BYPASS_ALLOW"

        # 2. Fix regression -> overall_status PASS, prodocux pass
        good = _post_and_wait(
            base,
            {
                "scenario_id": "rt-contention-probe",
                "adapter": "linux-rt-probe",
                "release_tag": "v0.2.0-rc1",
                "commit_sha": "fix2222",
                "inject_regression": False,
            },
        )
        assert good["overall_status"] == "PASS"
        assert good["prodocux_verification"]["status"] == "pass"
    finally:
        httpd.shutdown()
        httpd.server_close()
