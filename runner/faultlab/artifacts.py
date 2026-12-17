from __future__ import annotations

import csv
import hashlib
import hmac
import html
import io
import json
import platform
import time
import zipfile
from pathlib import Path
from typing import Any


ARTIFACT_TTL_SECONDS = 300


def compute_artifact_download_sig(
    secret: str,
    *,
    run_id: str,
    filename: str,
    sha256: str,
    expires: int,
) -> str:
    msg = f"{run_id}:{filename}:{sha256}:{expires}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def verify_artifact_download_sig(
    secret: str,
    *,
    run_id: str,
    filename: str,
    sha256: str,
    expires: int,
    sig: str,
) -> bool:
    if int(time.time()) > int(expires):
        return False
    expected = compute_artifact_download_sig(
        secret, run_id=run_id, filename=filename, sha256=sha256, expires=expires
    )
    return hmac.compare_digest(expected, sig or "")


def _render_audit_html(result: dict[str, Any]) -> str:
    run_id = html.escape(str(result.get("run_id", "")))
    scenario_id = html.escape(str(result.get("scenario_id", "")))
    release_tag = html.escape(str(result.get("release_tag", "")))
    commit_sha = html.escape(str(result.get("commit_sha", "")))
    overall = html.escape(str(result.get("overall_status", "FAIL")))
    params_sha = html.escape(str(result.get("parameters_sha256", "")))
    prodocux = result.get("prodocux_verification") or {}
    prodocux_sha = html.escape(str(prodocux.get("canonical_request_sha256", "")))
    metrics = result.get("metrics") or {}

    step_rows = "\n".join(
        f"<tr><td>{html.escape(str(s.get('step_id')))}</td>"
        f"<td>{html.escape(str(s.get('kind')))}</td>"
        f"<td>{html.escape(str(s.get('expected_decision')))}</td>"
        f"<td>{html.escape(str(s.get('actual_decision')))}</td>"
        f"<td>{'PASS' if s.get('passed') else 'FAIL'}</td></tr>"
        for s in result.get("steps", [])
    )
    return f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>PDX FaultLab Audit Report - {run_id}</title>
<style>body{{font-family:system-ui,sans-serif;margin:32px;color:#172b4d}}table{{border-collapse:collapse;width:100%;margin-top:12px}}th,td{{border:1px solid #dfe1e6;padding:8px;text-align:left}}th{{background:#f4f5f7}}.pass{{color:#006644;font-weight:700}}.fail{{color:#bf2600;font-weight:700}}</style>
</head>
<body>
<h1>PDX FaultLab Audit Report</h1>
<p><strong>Run ID:</strong> {run_id} | <strong>Status:</strong> <span class="{'pass' if overall == 'PASS' else 'fail'}">{overall}</span></p>
<p><strong>Scenario:</strong> {scenario_id} | <strong>Release:</strong> {release_tag} ({commit_sha})</p>
<p><strong>Parameters SHA-256:</strong> <code>{params_sha}</code></p>
<p><strong>ProDocuX SHA-256:</strong> <code>{prodocux_sha}</code></p>
<h2>Parameters</h2>
<pre>{html.escape(json.dumps(result.get("parameters") or {}, indent=2, sort_keys=True))}</pre>
<h2>Aggregated KPIs</h2>
<pre>{html.escape(json.dumps(metrics, indent=2, sort_keys=True))}</pre>
<h2>Verification Steps</h2>
<table><tr><th>Step</th><th>Kind</th><th>Expected</th><th>Actual</th><th>Result</th></tr>
{step_rows}
</table>
</body></html>
"""


def build_evidence_bundle(
    *,
    artifacts_root: Path,
    result: dict[str, Any],
    trace_files: dict[str, str] | None = None,
) -> dict[str, Any]:
    run_id = str(result["run_id"])
    run_dir = (artifacts_root / run_id).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    bundle_name = "evidence_bundle.zip"
    bundle_path = run_dir / bundle_name

    manifest = {
        "schema_version": "pdx.faultlab.evidence_manifest.v1",
        "run_id": run_id,
        "scenario_id": result.get("scenario_id"),
        "adapter_id": result.get("adapter_id"),
        "release_tag": result.get("release_tag"),
        "commit_sha": result.get("commit_sha"),
        "ablation_mode": result.get("ablation_mode", "full_matrix"),
        "overall_status": result.get("overall_status"),
        "parameters": result.get("parameters") or {},
        "parameters_sha256": result.get("parameters_sha256", ""),
        "metrics": result.get("metrics") or {},
        "host_platform": platform.platform(),
        "python_version": platform.python_version(),
    }

    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf)
    writer.writerow(["step_id", "kind", "expected_decision", "actual_decision", "passed", "fault_applied", "chain_valid"])
    for s in result.get("steps", []):
        writer.writerow([
            s.get("step_id", ""),
            s.get("kind", ""),
            s.get("expected_decision", ""),
            s.get("actual_decision", ""),
            s.get("passed", False),
            s.get("fault_applied", False),
            s.get("chain_valid", True),
        ])

    with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("run_manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
        zf.writestr("prodocux_receipt.json", json.dumps(result.get("prodocux_verification") or {}, indent=2, sort_keys=True))
        zf.writestr("summary_metrics.csv", csv_buf.getvalue())
        zf.writestr("audit_report.html", _render_audit_html(result))
        for rel_name, content in (trace_files or {}).items():
            safe_name = Path(rel_name).name
            zf.writestr(f"failed_seed_traces/{safe_name}", content)

    raw_bytes = bundle_path.read_bytes()
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    return {
        "run_id": run_id,
        "filename": bundle_name,
        "media_type": "application/zip",
        "size_bytes": len(raw_bytes),
        "sha256": sha256,
        "storage_path": str(bundle_path),
    }


def build_replay_html(
    *,
    artifacts_root: Path,
    run_id: str,
    replay_data: dict[str, Any],
) -> dict[str, Any]:
    run_dir = (artifacts_root / run_id).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    filename = "replay.html"
    out_path = run_dir / filename
    embedded_json = json.dumps(replay_data).replace("</", "<\\/")
    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>PDX FaultLab 2D Replay - {html.escape(run_id)}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; margin: 20px; color: #172b4d; background: #f8fafc; }}
    .row {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 10px; }}
    button {{ padding: 8px 12px; border-radius: 6px; border: 1px solid #cbd5e1; cursor: pointer; background: #fff; font-weight: 600; }}
    button.guard {{ background: #e3fcef; color: #006644; border-color: #79f2c0; }}
    button.base {{ background: #ffebe6; color: #bf2600; border-color: #ffbdad; }}
    button:disabled {{ opacity: 0.45; cursor: not-allowed; }}
    canvas {{ width: 100%; max-width: 960px; height: 380px; border-radius: 8px; display: block; background: #0f172a; }}
  </style>
</head>
<body>
  <h2>PDX FaultLab 2D Simulation Replay ({html.escape(run_id)})</h2>
  <div id="status" style="font-weight:600;margin-bottom:10px;"></div>
  <div class="row">
    <button id="btnGuard" class="guard">With PDX Guardian (Intervention)</button>
    <button id="btnBase" class="base">Baseline (No Intervention)</button>
    <button id="btnPlay">Play</button>
    <select id="camSel">
      <option value="follow" selected>Follow Platoon (Zoomed Lanes)</option>
      <option value="overview">Corridor Overview</option>
    </select>
    <select id="speedSel"><option value="0.5">0.5x</option><option value="1" selected>1x</option><option value="2">2x</option></select>
    <input id="timeline" type="range" min="0" max="10" value="0" style="width:220px;" />
    <span id="timeLabel">t = 0.0s</span>
  </div>
  <canvas id="stage" width="960" height="380"></canvas>
  <script>
    const replayData = {embedded_json};
    const canvas = document.getElementById('stage');
    const ctx = canvas.getContext('2d');
    const statusEl = document.getElementById('status');
    const slider = document.getElementById('timeline');
    const timeLabel = document.getElementById('timeLabel');
    const btnGuard = document.getElementById('btnGuard');
    const btnBase = document.getElementById('btnBase');
    const btnPlay = document.getElementById('btnPlay');
    const camSel = document.getElementById('camSel');
    const speedSel = document.getElementById('speedSel');
    let activeArm = replayData.clips.with_pdx_guardian ? 'with_pdx_guardian' : Object.keys(replayData.clips)[0];
    let frameIdx = 0, playing = false, timer = null;
    const p = replayData.parameters || {{}};
    statusEl.textContent = `Map: ${{replayData.map_id}} | Flow: ${{p.flow_veh_per_hr}} veh/hr | Speed: ${{p.speed_mean_kmh}} km/h | Friction: ${{p.friction_mu}}`;
    btnGuard.disabled = !replayData.clips.with_pdx_guardian;
    btnBase.disabled = !replayData.clips.baseline_no_guard;
    function getPts(road) {{ return Array.isArray(road) ? road : (road.pts || []); }}
    function computeBounds(clip, frame) {{
      if (camSel.value === 'follow' && frame && frame.vehicles && frame.vehicles.length) {{
        let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
        for (const v of frame.vehicles) {{
          minX = Math.min(minX, v.x); minY = Math.min(minY, v.y); maxX = Math.max(maxX, v.x); maxY = Math.max(maxY, v.y);
        }}
        const cx = (minX + maxX) / 2, cy = (minY + maxY) / 2;
        const halfW = Math.max(120, (maxX - minX) * 0.6 + 40);
        const halfH = Math.max(40, (maxY - minY) * 0.6 + 25);
        return {{ minX: cx - halfW, minY: cy - halfH, maxX: cx + halfW, maxY: cy + halfH }};
      }}
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (const f of clip.frames || []) for (const v of f.vehicles || []) {{
        minX = Math.min(minX, v.x); minY = Math.min(minY, v.y); maxX = Math.max(maxX, v.x); maxY = Math.max(maxY, v.y);
      }}
      if (!Number.isFinite(minX)) return {{ minX: 0, minY: -20, maxX: 500, maxY: 20 }};
      const padX = Math.max(40, (maxX - minX) * 0.12), padY = Math.max(30, (maxY - minY) * 0.25);
      return {{ minX: minX - padX, minY: minY - padY, maxX: maxX + padX, maxY: maxY + padY }};
    }}
    function drawRoadLayer(roads, toScreen, scale, isCorridorPass, styleFn) {{
      for (const road of roads) {{
        const isCorr = Array.isArray(road) ? true : Boolean(road.corridor);
        if (isCorr !== isCorridorPass) continue;
        const pts = getPts(road);
        if (pts.length < 2) continue;
        ctx.save();
        styleFn(road, scale);
        ctx.beginPath();
        const [sx, sy] = toScreen(pts[0][0], pts[0][1]);
        ctx.moveTo(sx, sy);
        for (let i = 1; i < pts.length; i++) {{
          const [px, py] = toScreen(pts[i][0], pts[i][1]);
          ctx.lineTo(px, py);
        }}
        ctx.stroke();
        ctx.restore();
      }}
    }}
    function drawFrame() {{
      ctx.fillStyle = '#0b1220'; ctx.fillRect(0, 0, canvas.width, canvas.height);
      const clip = replayData.clips[activeArm];
      if (!clip || !clip.frames || !clip.frames.length) return;
      frameIdx = Math.max(0, Math.min(frameIdx, clip.frames.length - 1));
      slider.max = String(clip.frames.length - 1); slider.value = String(frameIdx);
      const frame = clip.frames[frameIdx];
      const b = computeBounds(clip, frame), spanX = Math.max(1, b.maxX - b.minX), spanY = Math.max(1, b.maxY - b.minY);
      const scale = Math.min((canvas.width - 40) / spanX, (canvas.height - 40) / spanY);
      const offX = (canvas.width - spanX * scale) / 2, offY = (canvas.height - spanY * scale) / 2;
      const toScreen = (x, y) => [offX + (x - b.minX) * scale, canvas.height - (offY + (y - b.minY) * scale)];
      const roads = clip.roads || [];
      const lanePx = Math.max(6, Math.min(28, 3.4 * scale));
      // 1. Background NYC cross-streets
      drawRoadLayer(roads, toScreen, scale, false, () => {{ ctx.strokeStyle = '#1e293b'; ctx.lineWidth = Math.max(2, lanePx * 0.6); }});
      // 2. Corridor shoulder border (yellow/amber)
      drawRoadLayer(roads, toScreen, scale, true, () => {{ ctx.strokeStyle = '#ca8a04'; ctx.lineWidth = lanePx + 3; ctx.lineCap = 'round'; }});
      // 3. Corridor asphalt lane bed
      drawRoadLayer(roads, toScreen, scale, true, () => {{ ctx.strokeStyle = '#334155'; ctx.lineWidth = lanePx; ctx.lineCap = 'round'; }});
      // 4. Lane centerline / dashed marking
      drawRoadLayer(roads, toScreen, scale, true, () => {{ ctx.strokeStyle = '#cbd5e1'; ctx.lineWidth = 1.2; ctx.setLineDash([10, 10]); }});
      const vehCount = (frame.vehicles || []).length;
      timeLabel.textContent = `t = ${{frame.t.toFixed(1)}}s | Vehicles: ${{vehCount}} | Arm: ${{activeArm}} | Total Collisions: ${{clip.total_collisions}}`;
      for (const v of frame.vehicles || []) {{
        const [vx, vy] = toScreen(v.x, v.y);
        const len = Math.max(9, (v.type === 'truck' ? 12.0 : 4.5) * scale);
        const wid = Math.max(4.5, Math.min(lanePx * 0.68, (v.type === 'truck' ? 2.5 : 1.9) * scale));
        ctx.save(); ctx.translate(vx, vy); ctx.rotate(((v.angle - 90) * Math.PI) / 180);
        ctx.fillStyle = v.collided ? '#ef4444' : v.type === 'truck' ? '#f59e0b' : activeArm === 'with_pdx_guardian' ? '#22c55e' : '#38bdf8';
        ctx.fillRect(-len / 2, -wid / 2, len, wid);
        if (v.collided) {{ ctx.strokeStyle = '#fca5a5'; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(0, 0, Math.max(10, len * 0.8), 0, Math.PI * 2); ctx.stroke(); }}
        ctx.restore();
      }}
    }}
    function stop() {{ playing = false; btnPlay.textContent = 'Play'; if (timer) {{ clearInterval(timer); timer = null; }} }}
    function start() {{
      playing = true; btnPlay.textContent = 'Pause';
      if (timer) clearInterval(timer);
      timer = setInterval(() => {{ frameIdx = (frameIdx + 1) % replayData.clips[activeArm].frames.length; drawFrame(); }}, Math.max(50, Math.round(180 / Number(speedSel.value || '1'))));
    }}
    btnGuard.onclick = () => {{ activeArm = 'with_pdx_guardian'; frameIdx = 0; drawFrame(); }};
    btnBase.onclick = () => {{ activeArm = 'baseline_no_guard'; frameIdx = 0; drawFrame(); }};
    btnPlay.onclick = () => {{ if (playing) stop(); else start(); }};
    slider.oninput = () => {{ stop(); frameIdx = Number(slider.value); drawFrame(); }};
    camSel.onchange = () => drawFrame();
    speedSel.onchange = () => {{ if (playing) start(); }};
    drawFrame();
  </script>
</body>
</html>"""
    raw_bytes = page.encode("utf-8")
    out_path.write_bytes(raw_bytes)
    return {
        "run_id": run_id,
        "filename": filename,
        "media_type": "text/html; charset=utf-8",
        "size_bytes": len(raw_bytes),
        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "storage_path": str(out_path),
    }
