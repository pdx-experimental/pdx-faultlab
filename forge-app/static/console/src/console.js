import { invoke } from '@forge/bridge';

const CATEGORIES = [
  { key: 'single_vehicle_ecu', title: '1. Single-Vehicle / ECU Reliability' },
  { key: 'ego_in_traffic', title: '2. Ego Vehicle in Traffic (A/B Guard)' },
  { key: 'macro_traffic_flow', title: '3. Macroscopic Traffic Flow & RSU' },
];

const cardsEl = document.getElementById('cards');
const runsBody = document.getElementById('runsBody');
const baseInput = document.getElementById('baseRun');
const candInput = document.getElementById('candRun');
const diffOut = document.getElementById('diffOut');
const errEl = document.getElementById('errMsg');
const btnCompare = document.getElementById('btnCompare');
const btnRefresh = document.getElementById('btnRefresh');
const btnCreate = document.getElementById('btnCreate');
const taskCatEl = document.getElementById('taskCat');
const taskTitleEl = document.getElementById('taskTitle');
const taskRelEl = document.getElementById('taskRel');
const taskShaEl = document.getElementById('taskSha');
const createOutEl = document.getElementById('createOut');

const SCENARIO_TO_CAT = {
  'ota-crash-matrix': 'single_vehicle_ecu',
  'rt-contention-probe': 'single_vehicle_ecu',
  'v2x-partition-replay': 'ego_in_traffic',
  'sumo-highway-v2x': 'ego_in_traffic',
  'macro-traffic-flow': 'macro_traffic_flow',
};

function resolveCat(r) {
  return SCENARIO_TO_CAT[r.scenario_id] || r.task_category || 'single_vehicle_ecu';
}

function render(runs) {
  cardsEl.innerHTML = CATEGORIES.map((cat) => {
    const catRuns = runs.filter((r) => resolveCat(r) === cat.key);
    const passCnt = catRuns.filter((r) => r.overall_status === 'PASS').length;
    const failCnt = catRuns.filter((r) => r.overall_status === 'FAIL').length;
    return `
      <div class="card">
        <div class="card-title">${cat.title}</div>
        <div class="card-stats">
          <span class="pill total">${catRuns.length} runs</span>
          <span class="pill pass">PASS ${passCnt}</span>
          <span class="pill fail">FAIL ${failCnt}</span>
        </div>
      </div>`;
  }).join('');

  if (!runs.length) {
    runsBody.innerHTML = '<tr><td colspan="8">No recorded runs yet.</td></tr>';
    return;
  }

  runsBody.innerHTML = runs
    .map((r) => {
      const badgeCls = r.overall_status === 'PASS' ? 'pass' : 'fail';
      const pSha = (r.parameters_sha256 || '').slice(0, 8) || '-';
      const cat = resolveCat(r);
      return `
        <tr>
          <td><span class="pill ${badgeCls}">${r.overall_status}</span></td>
          <td><code>${cat}</code></td>
          <td><code>${r.run_id}</code></td>
          <td>${r.issue_key || '-'}</td>
          <td>${r.scenario_id}</td>
          <td>${r.release_tag} (${r.commit_sha})</td>
          <td><code>${pSha}</code></td>
          <td>
            <button class="mini" data-base="${r.run_id}">Set Base</button>
            <button class="mini" data-cand="${r.run_id}">Set Cand</button>
          </td>
        </tr>`;
    })
    .join('');

  runsBody.querySelectorAll('button[data-base]').forEach((btn) => {
    btn.onclick = () => { baseInput.value = btn.getAttribute('data-base'); };
  });
  runsBody.querySelectorAll('button[data-cand]').forEach((btn) => {
    btn.onclick = () => { candInput.value = btn.getAttribute('data-cand'); };
  });
}

async function refresh() {
  errEl.textContent = '';
  runsBody.innerHTML = '<tr><td colspan="8">Loading runs...</td></tr>';
  try {
    const runs = await invoke('getProjectRuns', {});
    render(runs || []);
  } catch (e) {
    errEl.textContent = `Error loading runs: ${e.message || e}`;
    runsBody.innerHTML = '';
  }
}

btnCompare.onclick = async () => {
  errEl.textContent = '';
  diffOut.textContent = '';
  try {
    const res = await invoke('compareRuns', {
      baseline: baseInput.value.trim(),
      candidate: candInput.value.trim(),
    });
    const d = res.deltas || {};
    diffOut.textContent =
      `Diff (${res.baseline_run_id} -> ${res.candidate_run_id}) | params:${(res.parameters_sha256 || '').slice(0, 12)} | ` +
      `Status: ${res.baseline_status} -> ${res.candidate_status} | ` +
      `Collisions Delta: ${d.collisions_delta} | TTC<1.5s Delta: ${d.ttc_lt_1_5s_delta} | ` +
      `P99 Latency Delta: ${d.p99_control_latency_delta_ms}ms | Throughput Delta: ${d.throughput_delta_veh_per_hr} veh/hr`;
  } catch (e) {
    errEl.textContent = `Compare Error: ${e.message || e}`;
  }
};

btnRefresh.onclick = refresh;

btnCreate.onclick = async () => {
  errEl.textContent = '';
  createOutEl.textContent = '';
  const summary = taskTitleEl.value.trim();
  if (!summary) {
    errEl.textContent = 'Please enter a Task Title before creating a task.';
    return;
  }
  btnCreate.disabled = true;
  try {
    const res = await invoke('createVerificationTask', {
      summary,
      task_category: taskCatEl.value,
      release_tag: taskRelEl.value.trim(),
      commit_sha: taskShaEl.value.trim(),
    });
    createOutEl.innerHTML = `Created <strong>${res.key}</strong> (${res.task_category}) — Open it from the Board/List to configure parameters and run simulations.`;
    taskTitleEl.value = '';
  } catch (e) {
    errEl.textContent = `Create Task Error: ${e.message || e}`;
  } finally {
    btnCreate.disabled = false;
  }
};

refresh();
