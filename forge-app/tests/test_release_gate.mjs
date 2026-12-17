import assert from 'node:assert/strict';
import test from 'node:test';
import { buildRovoSummary, evaluateReleaseGate } from '../src/gateLogic.js';

const VALID_RUN = {
  run_id: 'fl-123456',
  scenario_id: 'ota-crash-matrix',
  release_tag: 'v1.0.0',
  commit_sha: 'abc1234',
  overall_status: 'PASS',
  prodocux_verification: {
    status: 'pass',
    canonical_request_sha256: 'deadbeefcafebabe',
  },
  steps: [
    { step_id: 'T01_VALID_ALLOW', expected_decision: 'ALLOW', actual_decision: 'ALLOW', passed: true },
  ],
};

test('blocks release when no run exists (fail-closed)', () => {
  const out = evaluateReleaseGate(null, null);
  assert.equal(out.result, false);
});

test('blocks release when regression fails', () => {
  const failed = {
    ...VALID_RUN,
    overall_status: 'FAIL',
    prodocux_verification: { status: 'fail', canonical_request_sha256: 'deadbeef' },
    steps: [
      {
        step_id: 'T02_TAMPER_HASH',
        expected_decision: 'DENY_HASH',
        actual_decision: 'REGRESSION_BYPASS_ALLOW',
        passed: false,
      },
    ],
  };
  const out = evaluateReleaseGate(failed, { release_tag: 'v1.0.0', commit_sha: 'abc1234' });
  assert.equal(out.result, false);
  const summary = buildRovoSummary(failed);
  assert.match(summary, /FAIL \(Release Gate Blocked\)/);
  assert.match(summary, /REGRESSION_BYPASS_ALLOW/);
});

test('blocks stale PASS run when commit_sha does not match expected_release', () => {
  const out = evaluateReleaseGate(VALID_RUN, { release_tag: 'v1.0.0', commit_sha: 'new9999' });
  assert.equal(out.result, false);
  assert.match(out.errorMessage, /stale run/);
});

test('blocks stale PASS run when parameters_sha256 does not match expected_release', () => {
  const out = evaluateReleaseGate(
    { ...VALID_RUN, parameters_sha256: 'aaaa1111' },
    { release_tag: 'v1.0.0', commit_sha: 'abc1234', parameters_sha256: 'bbbb2222' }
  );
  assert.equal(out.result, false);
  assert.match(out.errorMessage, /parameters_sha256/);
});

test('allows release when PASS run matches expected_release and prodocux passes', () => {
  const out = evaluateReleaseGate(VALID_RUN, { release_tag: 'v1.0.0', commit_sha: 'abc1234' });
  assert.equal(out.result, true);
  assert.match(buildRovoSummary(VALID_RUN), /^PASS: Scenario ota-crash-matrix/);
});
