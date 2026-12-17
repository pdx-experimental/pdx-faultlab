import { invoke } from '@forge/bridge';

const canvas = document.getElementById('stage');
const ctx = canvas.getContext('2d');
const statusEl = document.getElementById('status');
const slider = document.getElementById('timeline');
const timeLabel = document.getElementById('timeLabel');
const btnGuard = document.getElementById('btnGuard');
const btnBase = document.getElementById('btnBase');
const btnPlay = document.getElementById('btnPlay');
const btnReload = document.getElementById('btnReload');
const speedSel = document.getElementById('speedSel');

let replayData = null;
let activeArm = 'with_pdx_guardian';
let frameIdx = 0;
let playing = false;
let timer = null;

function computeBounds(clip) {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  const frames = clip.frames || [];
  for (const f of frames) {
    for (const v of f.vehicles || []) {
      minX = Math.min(minX, v.x);
      minY = Math.min(minY, v.y);
      maxX = Math.max(maxX, v.x);
      maxY = Math.max(maxY, v.y);
    }
  }
  if (!Number.isFinite(minX)) {
    return { minX: 0, minY: -20, maxX: 500, maxY: 20 };
  }
  const padX = Math.max(40, (maxX - minX) * 0.15);
  const padY = Math.max(30, (maxY - minY) * 0.25);
  return { minX: minX - padX, minY: minY - padY, maxX: maxX + padX, maxY: maxY + padY };
}

function drawFrame() {
  ctx.fillStyle = '#0f172a';
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  if (!replayData || !replayData.clips || !replayData.clips[activeArm]) {
    ctx.fillStyle = '#94a3b8';
    ctx.font = '14px system-ui, sans-serif';
    ctx.fillText('No replay clip available for this arm yet. Run sumo-highway-v2x first.', 20, 40);
    return;
  }
  const clip = replayData.clips[activeArm];
  const frames = clip.frames || [];
  if (frames.length === 0) return;
  frameIdx = Math.max(0, Math.min(frameIdx, frames.length - 1));
  slider.max = String(frames.length - 1);
  slider.value = String(frameIdx);

  const bounds = computeBounds(clip);
  const spanX = Math.max(1, bounds.maxX - bounds.minX);
  const spanY = Math.max(1, bounds.maxY - bounds.minY);
  const scale = Math.min((canvas.width - 40) / spanX, (canvas.height - 40) / spanY);
  const offX = (canvas.width - spanX * scale) / 2;
  const offY = (canvas.height - spanY * scale) / 2;
  const toScreen = (x, y) => [offX + (x - bounds.minX) * scale, canvas.height - (offY + (y - bounds.minY) * scale)];

  // Draw road polylines
  ctx.strokeStyle = '#334155';
  ctx.lineWidth = 4;
  for (const poly of clip.roads || []) {
    if (poly.length < 2) continue;
    ctx.beginPath();
    const [sx, sy] = toScreen(poly[0][0], poly[0][1]);
    ctx.moveTo(sx, sy);
    for (let i = 1; i < poly.length; i++) {
      const [px, py] = toScreen(poly[i][0], poly[i][1]);
      ctx.lineTo(px, py);
    }
    ctx.stroke();
  }

  const frame = frames[frameIdx];
  timeLabel.textContent = `t = ${frame.t.toFixed(1)}s | Collisions in clip: ${clip.total_collisions}`;
  for (const v of frame.vehicles || []) {
    const [vx, vy] = toScreen(v.x, v.y);
    const len = v.type === 'truck' ? 18 : 11;
    const wid = v.type === 'truck' ? 8 : 6;
    ctx.save();
    ctx.translate(vx, vy);
    ctx.rotate(((v.angle - 90) * Math.PI) / 180);
    ctx.fillStyle = v.collided ? '#ef4444' : v.type === 'truck' ? '#f59e0b' : activeArm === 'with_pdx_guardian' ? '#22c55e' : '#38bdf8';
    ctx.fillRect(-len / 2, -wid / 2, len, wid);
    if (v.collided) {
      ctx.strokeStyle = '#fca5a5';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(0, 0, 14, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.restore();
  }
}

function stopPlayback() {
  playing = false;
  btnPlay.textContent = 'Play';
  if (timer) {
    clearInterval(timer);
    timer = null;
  }
}

function startPlayback() {
  if (!replayData?.clips?.[activeArm]?.frames?.length) return;
  playing = true;
  btnPlay.textContent = 'Pause';
  const mult = Number(speedSel.value || '1');
  if (timer) clearInterval(timer);
  timer = setInterval(() => {
    const frames = replayData.clips[activeArm].frames;
    frameIdx = (frameIdx + 1) % frames.length;
    drawFrame();
  }, Math.max(60, Math.round(250 / mult)));
}

async function loadReplay() {
  stopPlayback();
  statusEl.textContent = 'Loading replay clip...';
  try {
    replayData = await invoke('getReplayClip', {});
    if (!replayData || !replayData.clips) {
      statusEl.textContent = 'No replay clip for this issue yet. Run sumo-highway-v2x first.';
      drawFrame();
      return;
    }
    const available = Object.keys(replayData.clips);
    if (!available.includes(activeArm) && available.length > 0) {
      activeArm = available[0];
    }
    const p = replayData.parameters || {};
    statusEl.textContent = `Map: ${replayData.map_id} | Flow: ${p.flow_veh_per_hr} veh/hr | Speed: ${p.speed_mean_kmh} km/h | Friction: ${p.friction_mu}`;
    btnGuard.disabled = !replayData.clips.with_pdx_guardian;
    btnBase.disabled = !replayData.clips.baseline_no_guard;
    frameIdx = 0;
    drawFrame();
  } catch (e) {
    statusEl.textContent = `Error: ${e.message || e}`;
  }
}

btnGuard.addEventListener('click', () => { activeArm = 'with_pdx_guardian'; frameIdx = 0; drawFrame(); });
btnBase.addEventListener('click', () => { activeArm = 'baseline_no_guard'; frameIdx = 0; drawFrame(); });
btnPlay.addEventListener('click', () => { if (playing) stopPlayback(); else startPlayback(); });
btnReload.addEventListener('click', loadReplay);
slider.addEventListener('input', () => { stopPlayback(); frameIdx = Number(slider.value); drawFrame(); });
speedSel.addEventListener('change', () => { if (playing) startPlayback(); });

loadReplay();
