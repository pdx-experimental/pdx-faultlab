import React, { useEffect, useState } from 'react';
import ForgeReconciler, {
  Box,
  Button,
  Heading,
  Inline,
  Label,
  Stack,
  Text,
  Textfield,
} from '@forge/react';
import { invoke } from '@forge/bridge';

const CATEGORY_LABELS = [
  { key: 'single_vehicle_ecu', title: '1. Single-Vehicle / ECU Reliability' },
  { key: 'ego_in_traffic', title: '2. Ego Vehicle in Traffic (A/B Guard)' },
  { key: 'macro_traffic_flow', title: '3. Macroscopic Traffic Flow & RSU' },
];

const ConsoleApp = () => {
  const [runs, setRuns] = useState([]);
  const [baselineId, setBaselineId] = useState('');
  const [candidateId, setCandidateId] = useState('');
  const [diffResult, setDiffResult] = useState(null);
  const [errMsg, setErrMsg] = useState('');

  const refresh = () => {
    invoke('getProjectRuns').then((r) => setRuns(r || [])).catch(() => {});
  };

  useEffect(() => {
    refresh();
  }, []);

  const handleCompare = async () => {
    setErrMsg('');
    setDiffResult(null);
    try {
      const res = await invoke('compareRuns', {
        baseline: baselineId,
        candidate: candidateId,
      });
      setDiffResult(res);
    } catch (e) {
      setErrMsg(String(e.message || e));
    }
  };

  return (
    <Stack space="space.200">
      <Heading as="h2">PDX FaultLab — Product Release Readiness</Heading>
      <Stack space="space.050">
        {CATEGORY_LABELS.map((cat) => {
          const catRuns = runs.filter((r) => (r.task_category || 'single_vehicle_ecu') === cat.key);
          const passCnt = catRuns.filter((r) => r.overall_status === 'PASS').length;
          const failCnt = catRuns.filter((r) => r.overall_status === 'FAIL').length;
          return (
            <Text key={cat.key}>
              {cat.title}: {catRuns.length} run(s) | PASS={passCnt} | FAIL={failCnt}
            </Text>
          );
        })}
      </Stack>

      <Heading as="h3">Regression Diff (Same Parameters SHA-256)</Heading>
      <Inline space="space.150" alignBlock="end">
        <Box>
          <Label labelFor="baseRun">Baseline Run ID</Label>
          <Textfield id="baseRun" value={baselineId} onChange={(e) => setBaselineId(e.target.value)} />
        </Box>
        <Box>
          <Label labelFor="candRun">Candidate Run ID</Label>
          <Textfield id="candRun" value={candidateId} onChange={(e) => setCandidateId(e.target.value)} />
        </Box>
        <Button appearance="primary" onClick={handleCompare}>
          Compare Runs
        </Button>
        <Button appearance="subtle" onClick={refresh}>
          Refresh List
        </Button>
      </Inline>

      {errMsg ? <Text>Error: {errMsg}</Text> : null}

      {diffResult ? (
        <Stack space="space.050">
          <Text>
            Diff ({diffResult.baseline_run_id} -&gt; {diffResult.candidate_run_id}) | params:{(diffResult.parameters_sha256 || '').slice(0, 12)}
          </Text>
          <Text>
            Status: {diffResult.baseline_status} -&gt; {diffResult.candidate_status} | Collisions Delta: {diffResult.deltas?.collisions_delta} | TTC&lt;1.5s Delta: {diffResult.deltas?.ttc_lt_1_5s_delta} | P99 Latency Delta: {diffResult.deltas?.p99_control_latency_delta_ms}ms | Throughput Delta: {diffResult.deltas?.throughput_delta_veh_per_hr} veh/hr
          </Text>
        </Stack>
      ) : null}

      <Heading as="h3">All Recorded Runs ({runs.length})</Heading>
      {runs.map((r) => (
        <Text key={r.run_id}>
          {r.overall_status} | [{r.task_category || 'single_vehicle_ecu'}] | {r.run_id} | {r.issue_key || '-'} | {r.scenario_id} | {r.release_tag} ({r.commit_sha}) | params:{(r.parameters_sha256 || '').slice(0, 8)}
        </Text>
      ))}
    </Stack>
  );
};

ForgeReconciler.render(<ConsoleApp />);
