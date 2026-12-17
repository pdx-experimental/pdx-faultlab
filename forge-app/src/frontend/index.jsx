import React, { useEffect, useState } from 'react';
import ForgeReconciler, {
  Badge,
  Box,
  Button,
  Checkbox,
  Heading,
  Inline,
  Label,
  Link,
  Select,
  Stack,
  Text,
  Textfield,
} from '@forge/react';
import { invoke } from '@forge/bridge';

const TASK_CATEGORIES = [
  {
    label: '1. Single-Vehicle / ECU Reliability',
    value: 'single_vehicle_ecu',
    prereq: 'Prerequisite: Target firmware release_tag + commit_sha (no road map or traffic).',
  },
  {
    label: '2. Ego Vehicle in Traffic (A/B Guard)',
    value: 'ego_in_traffic',
    prereq: 'Prerequisite: Controlled Ego/Guard + background traffic + A/B baseline comparison.',
  },
  {
    label: '3. Macroscopic Traffic Flow & RSU',
    value: 'macro_traffic_flow',
    prereq: 'Prerequisite: Road network + hourly traffic demand (no single-vehicle guard toggle).',
  },
];

const SCENARIOS_BY_CATEGORY = {
  single_vehicle_ecu: [
    { label: 'ota-crash-matrix (Portable C)', value: 'ota-crash-matrix' },
    { label: 'rt-contention-probe (Linux Host)', value: 'rt-contention-probe' },
  ],
  ego_in_traffic: [
    { label: 'sumo-highway-v2x (Parameterized SUMO)', value: 'sumo-highway-v2x' },
    { label: 'v2x-partition-replay (SUMO 10-seed)', value: 'v2x-partition-replay' },
  ],
  macro_traffic_flow: [
    { label: 'macro-traffic-flow (Throughput & CBR)', value: 'macro-traffic-flow' },
  ],
};

const ADAPTER_BY_SCENARIO = {
  'ota-crash-matrix': 'guardian-portable-ota',
  'rt-contention-probe': 'linux-rt-probe',
  'v2x-partition-replay': 'guardian-sumo-v2x',
  'sumo-highway-v2x': 'faultlab-sumo-highway',
  'macro-traffic-flow': 'faultlab-macro-traffic',
};

const SCENARIO_HELP = {
  'ota-crash-matrix':
    'Tests 6 ECU OTA safety guards: valid install, tampered SHA-256, bad signature, rollback attack, moving-vehicle block, and mid-flash crash recovery (reconcile).',
  'rt-contention-probe':
    'Stresses Linux host scheduling under CPU contention to verify real-time control loops stay within latency deadlines.',
  'sumo-highway-v2x':
    'Runs parameterized SUMO traffic on NYC FDR Drive or synthetic highway with lead-brake + V2X partition faults, comparing With Guard vs. Baseline.',
  'v2x-partition-replay':
    'Runs 10-seed SUMO V2X partition & stale-replay negative control baseline.',
  'macro-traffic-flow':
    'Simulates macroscopic multi-vehicle flow (200-15,000 veh/hr) to measure corridor throughput, TTC risk, and RSU Channel Busy Ratio (CBR).',
};

const MAP_OPTIONS = [
  { label: 'NYC Midtown / FDR Drive (OSM)', value: 'nyc-fdr-drive' },
  { label: 'Synthetic 2-Lane Highway', value: 'synthetic-highway-2lane' },
];

const ABLATION_OPTIONS = [
  { label: 'A/B Separate Runs (With Guardian vs. Baseline)', value: 'full_matrix' },
  { label: 'With PDX Guardian Only (Intervention)', value: 'with_pdx_guardian' },
  { label: 'Baseline Only (No Intervention)', value: 'baseline_no_guard' },
];

const PLATFORM_OPTIONS = [
  { label: 'Linux Native (VM2 Runner)', value: 'linux-x86_64' },
  { label: 'QNX Neutrino HIL (Requires Self-Hosted BYOR)', value: 'qnx-hil-byor' },
];

const App = () => {
  const [taskCategory, setTaskCategoryState] = useState('single_vehicle_ecu');
  const [scenario, setScenario] = useState('ota-crash-matrix');
  const [platform, setPlatform] = useState('linux-x86_64');
  const [vehSpeedKmh, setVehSpeedKmh] = useState('0');
  const [crashIters, setCrashIters] = useState('1');
  const [cpuWorkers, setCpuWorkers] = useState('2');
  const [deadlineMs, setDeadlineMs] = useState('25');
  const [rtTicks, setRtTicks] = useState('150');
  const [releaseTag, setReleaseTag] = useState('v0.1.0-rc1');
  const [commitSha, setCommitSha] = useState('3ff7bb0');
  const [mapId, setMapId] = useState('nyc-fdr-drive');
  const [ablationMode, setAblationMode] = useState('full_matrix');
  const [flowVehPerHr, setFlowVehPerHr] = useState('2400');
  const [speedMeanKmh, setSpeedMeanKmh] = useState('110');
  const [truckRatio, setTruckRatio] = useState('0.15');
  const [frictionMu, setFrictionMu] = useState('0.85');
  const [durationS, setDurationS] = useState('180');
  const [seeds, setSeeds] = useState('3');
  const [injectRegression, setInjectRegression] = useState(false);
  const [latest, setLatest] = useState(null);
  const [history, setHistory] = useState([]);
  const [downloadInfo, setDownloadInfo] = useState(null);
  const [busy, setBusy] = useState(false);
  const [errMsg, setErrMsg] = useState('');

  const loadHistory = () => {
    invoke('getRunHistory').then((rows) => setHistory(rows || [])).catch(() => {});
  };

  useEffect(() => {
    invoke('getTaskCategory')
      .then((cat) => {
        const validCat = SCENARIOS_BY_CATEGORY[cat] ? cat : 'single_vehicle_ecu';
        setTaskCategoryState(validCat);
        setScenario(SCENARIOS_BY_CATEGORY[validCat][0].value);
      })
      .catch(() => {});
    invoke('getLatestRun')
      .then((rec) => {
        setLatest(rec);
        if (rec && rec.run_id && rec.status !== 'COMPLETED' && rec.status !== 'FAILED') {
          invoke('pollFaultLabRun', { run_id: rec.run_id }).then(setLatest).catch(() => {});
        }
      })
      .catch(() => {});
    loadHistory();
  }, []);

  const handleCategoryChange = async (opt) => {
    const nextCat = opt.value;
    setTaskCategoryState(nextCat);
    setScenario(SCENARIOS_BY_CATEGORY[nextCat][0].value);
    setInjectRegression(false);
    setDownloadInfo(null);
    try {
      await invoke('setTaskCategory', { task_category: nextCat });
    } catch (_) {}
  };

  const handleRefresh = async () => {
    if (!latest?.run_id) return;
    setBusy(true);
    setErrMsg('');
    try {
      const polled = await invoke('pollFaultLabRun', { run_id: latest.run_id });
      setLatest(polled);
      loadHistory();
    } catch (e) {
      setErrMsg(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };

  const handleRun = async () => {
    setBusy(true);
    setErrMsg('');
    setDownloadInfo(null);
    try {
      const isTrafficParam = scenario === 'sumo-highway-v2x' || scenario === 'macro-traffic-flow';
      let parameters = {};
      if (isTrafficParam) {
        parameters = {
          map_id: mapId,
          flow_veh_per_hr: Number(flowVehPerHr) || 2400,
          speed_mean_kmh: Number(speedMeanKmh) || 110,
          truck_ratio: Number(truckRatio) || 0.15,
          friction_mu: Number(frictionMu) || 0.85,
          duration_s: Number(durationS) || 180,
          seeds: Number(seeds) || 3,
        };
      } else if (scenario === 'ota-crash-matrix') {
        parameters = {
          vehicle_speed_kmh: Number(vehSpeedKmh) || 0,
          crash_iterations: Number(crashIters) || 1,
        };
      } else if (scenario === 'rt-contention-probe') {
        parameters = {
          cpu_workers: Number(cpuWorkers) || 2,
          deadline_ms: Number(deadlineMs) || 25,
          iterations: Number(rtTicks) || 150,
        };
      }
      const started = await invoke('triggerFaultLabRun', {
        scenario_id: scenario,
        task_category: taskCategory,
        platform: taskCategory === 'single_vehicle_ecu' ? platform : 'linux-x86_64',
        adapter: ADAPTER_BY_SCENARIO[scenario],
        release_tag: releaseTag,
        commit_sha: commitSha,
        inject_regression: taskCategory === 'macro_traffic_flow' ? false : injectRegression,
        ablation_mode: scenario === 'sumo-highway-v2x' ? ablationMode : 'full_matrix',
        parameters,
      });
      setLatest(started);
      for (let i = 0; i < 120; i++) {
        await new Promise((r) => setTimeout(r, 2000));
        const polled = await invoke('pollFaultLabRun', { run_id: started.run_id });
        setLatest(polled);
        if (polled.status === 'COMPLETED' || polled.status === 'FAILED') break;
      }
      loadHistory();
    } catch (e) {
      setErrMsg(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };

  const handlePrepareDownload = async () => {
    if (!latest?.run_id) return;
    setErrMsg('');
    try {
      const info = await invoke('getArtifactDownloadUrl', { run_id: latest.run_id });
      setDownloadInfo(info);
    } catch (e) {
      setErrMsg(String(e.message || e));
    }
  };

  const catMeta = TASK_CATEGORIES.find((c) => c.value === taskCategory) || TASK_CATEGORIES[0];
  const scenarioOptions = SCENARIOS_BY_CATEGORY[taskCategory] || SCENARIOS_BY_CATEGORY.single_vehicle_ecu;
  const showTrafficParams = scenario === 'sumo-highway-v2x' || scenario === 'macro-traffic-flow';

  return (
    <Stack space="space.200">
      <Heading as="h3">PDX FaultLab — Task Verification</Heading>
      <Stack space="space.050">
        <Label labelFor="taskCat">Task Category (Bound to this Jira Issue)</Label>
        <Select
          inputId="taskCat"
          options={TASK_CATEGORIES}
          value={catMeta}
          onChange={handleCategoryChange}
        />
        <Text>{catMeta.prereq}</Text>
      </Stack>

      <Inline space="space.200" alignBlock="end">
        <Box>
          <Label labelFor="scenario">Scenario Pack</Label>
          <Select
            inputId="scenario"
            options={scenarioOptions}
            value={scenarioOptions.find((o) => o.value === scenario) || scenarioOptions[0]}
            onChange={(opt) => setScenario(opt.value)}
          />
        </Box>
        <Box>
          <Label labelFor="rel">Release Tag</Label>
          <Textfield id="rel" value={releaseTag} onChange={(e) => setReleaseTag(e.target.value)} />
        </Box>
        <Box>
          <Label labelFor="sha">Commit SHA</Label>
          <Textfield id="sha" value={commitSha} onChange={(e) => setCommitSha(e.target.value)} />
        </Box>
        <Button appearance="primary" isDisabled={busy} onClick={handleRun}>
          {busy ? 'Running...' : 'Run FaultLab'}
        </Button>
      </Inline>
      <Text>What this tests: {SCENARIO_HELP[scenario] || ''}</Text>
      <Text>Version Binding: Evidence is cryptographically bound to Release Tag + Commit SHA for Jira Release Gate.</Text>

      {taskCategory === 'single_vehicle_ecu' ? (
        <Stack space="space.100">
          <Inline space="space.150" alignBlock="end">
            <Box>
              <Label labelFor="platSel">Target OS / Platform</Label>
              <Select
                inputId="platSel"
                options={PLATFORM_OPTIONS}
                value={PLATFORM_OPTIONS.find((o) => o.value === platform)}
                onChange={(opt) => setPlatform(opt.value)}
              />
            </Box>
            {scenario === 'ota-crash-matrix' ? (
              <Inline space="space.150" alignBlock="end">
                <Box>
                  <Label labelFor="vehSpd">Vehicle Speed (0=parked..120)</Label>
                  <Textfield id="vehSpd" value={vehSpeedKmh} onChange={(e) => setVehSpeedKmh(e.target.value)} />
                </Box>
                <Box>
                  <Label labelFor="crashIt">Crash Iterations (1-10)</Label>
                  <Textfield id="crashIt" value={crashIters} onChange={(e) => setCrashIters(e.target.value)} />
                </Box>
              </Inline>
            ) : null}
            {scenario === 'rt-contention-probe' ? (
              <Inline space="space.150" alignBlock="end">
                <Box>
                  <Label labelFor="cpuW">CPU Stress Threads (1-8)</Label>
                  <Textfield id="cpuW" value={cpuWorkers} onChange={(e) => setCpuWorkers(e.target.value)} />
                </Box>
                <Box>
                  <Label labelFor="dlMs">Deadline Budget (1-200 ms)</Label>
                  <Textfield id="dlMs" value={deadlineMs} onChange={(e) => setDeadlineMs(e.target.value)} />
                </Box>
                <Box>
                  <Label labelFor="rtTk">Control Ticks (50-1000)</Label>
                  <Textfield id="rtTk" value={rtTicks} onChange={(e) => setRtTicks(e.target.value)} />
                </Box>
              </Inline>
            ) : null}
          </Inline>
        </Stack>
      ) : null}

      {showTrafficParams ? (
        <Stack space="space.100">
          <Inline space="space.150" alignBlock="end">
            <Box>
              <Label labelFor="mapId">Road Map</Label>
              <Select
                inputId="mapId"
                options={MAP_OPTIONS}
                value={MAP_OPTIONS.find((o) => o.value === mapId)}
                onChange={(opt) => setMapId(opt.value)}
              />
            </Box>
            {scenario === 'sumo-highway-v2x' ? (
              <Box>
                <Label labelFor="ablationMode">Simulation Mode</Label>
                <Select
                  inputId="ablationMode"
                  options={ABLATION_OPTIONS}
                  value={ABLATION_OPTIONS.find((o) => o.value === ablationMode)}
                  onChange={(opt) => setAblationMode(opt.value)}
                />
              </Box>
            ) : null}
          </Inline>
          <Inline space="space.150" alignBlock="end">
            <Box>
              <Label labelFor="flow">Flow (200-15k/hr)</Label>
              <Textfield id="flow" value={flowVehPerHr} onChange={(e) => setFlowVehPerHr(e.target.value)} />
            </Box>
            <Box>
              <Label labelFor="speed">Speed (30-160 km/h)</Label>
              <Textfield id="speed" value={speedMeanKmh} onChange={(e) => setSpeedMeanKmh(e.target.value)} />
            </Box>
            <Box>
              <Label labelFor="truck">Truck (0-0.6)</Label>
              <Textfield id="truck" value={truckRatio} onChange={(e) => setTruckRatio(e.target.value)} />
            </Box>
            {taskCategory === 'ego_in_traffic' ? (
              <Box>
                <Label labelFor="mu">Friction (0.2 ice..0.85 dry)</Label>
                <Textfield id="mu" value={frictionMu} onChange={(e) => setFrictionMu(e.target.value)} />
              </Box>
            ) : null}
            <Box>
              <Label labelFor="dur">Duration (60-3600s)</Label>
              <Textfield id="dur" value={durationS} onChange={(e) => setDurationS(e.target.value)} />
            </Box>
            <Box>
              <Label labelFor="seeds">Seeds (1-20)</Label>
              <Textfield id="seeds" value={seeds} onChange={(e) => setSeeds(e.target.value)} />
            </Box>
          </Inline>
        </Stack>
      ) : null}

      {taskCategory !== 'macro_traffic_flow' ? (
        <Checkbox
          label="Inject Regression (Demo Bug -> Blocks Release Gate)"
          isChecked={injectRegression}
          onChange={(e) => setInjectRegression(Boolean(e?.target?.checked))}
        />
      ) : null}

      {errMsg ? <Text>Error: {errMsg}</Text> : null}

      {latest ? (
        <Stack space="space.100">
          <Inline space="space.100" alignBlock="center">
            <Badge appearance={latest.overall_status === 'PASS' ? 'added' : 'removed'}>
              {latest.overall_status || latest.status}
            </Badge>
            <Text>
              Run: {latest.run_id} | {latest.scenario_id} | OS: {latest.platform || 'linux-x86_64'} | {latest.release_tag} ({latest.commit_sha})
            </Text>
            {latest.status !== 'COMPLETED' && latest.status !== 'FAILED' ? (
              <Button appearance="subtle" isDisabled={busy} onClick={handleRefresh}>
                Refresh Status
              </Button>
            ) : null}
          </Inline>
          {latest.error ? <Text>Runner Error: {latest.error}</Text> : null}
          {latest.prodocux_verification ? (
            <Text>ProDocuX SHA-256: {latest.prodocux_verification.canonical_request_sha256}</Text>
          ) : null}
          {latest.metrics && Object.keys(latest.metrics).length > 0 ? (
            <Text>
              KPIs: Collisions={latest.metrics.total_collisions ?? 0} (Baseline={latest.metrics.baseline_collisions ?? 0}) | TTC&lt;1.5s={latest.metrics.ttc_lt_1_5s_count ?? 0} | CBR={latest.metrics.channel_busy_ratio ?? 'N/A'} | P99={latest.metrics.p99_control_latency_ms ?? 'N/A'}ms
            </Text>
          ) : null}
          {latest.status === 'COMPLETED' ? (
            <Inline space="space.100" alignBlock="center">
              <Button appearance="subtle" onClick={handlePrepareDownload}>
                Prepare Evidence &amp; Replay
              </Button>
              {downloadInfo ? (
                <Inline space="space.100">
                  <Link href={downloadInfo.url} openNewTab>
                    Download {downloadInfo.filename}
                  </Link>
                  {downloadInfo.replayUrl ? (
                    <Link href={downloadInfo.replayUrl} openNewTab>
                      Open 2D Replay
                    </Link>
                  ) : null}
                </Inline>
              ) : null}
            </Inline>
          ) : null}
          {(latest.steps || []).map((s) => (
            <Text key={s.step_id}>
              {s.passed ? '[PASS]' : '[FAIL]'} {s.step_id}: {s.actual_decision} (expected {s.expected_decision})
            </Text>
          ))}
        </Stack>
      ) : (
        <Text>No FaultLab run recorded for this issue yet.</Text>
      )}

      {history.length > 0 ? (
        <Stack space="space.050">
          <Text>Recent Issue Runs ({history.length}):</Text>
          {history.map((h) => (
            <Text key={h.run_id}>
              {h.overall_status} | [{h.task_category || 'single_vehicle_ecu'}] | {h.run_id} | {h.scenario_id} | {h.release_tag} | params:{(h.parameters_sha256 || '').slice(0, 8)}
            </Text>
          ))}
        </Stack>
      ) : null}
    </Stack>
  );
};

ForgeReconciler.render(<App />);
