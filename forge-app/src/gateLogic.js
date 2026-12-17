export function evaluateReleaseGate(latestRun, expectedRelease = null) {
  if (!latestRun || typeof latestRun !== 'object') {
    return {
      result: false,
      errorMessage: 'PDX FaultLab Gate: No verified test run found (fail-closed).',
    };
  }

  const prodocuxOk =
    latestRun.prodocux_verification &&
    latestRun.prodocux_verification.status === 'pass' &&
    Boolean(latestRun.prodocux_verification.canonical_request_sha256);

  if (latestRun.overall_status !== 'PASS' || !prodocuxOk) {
    return {
      result: false,
      errorMessage: `PDX FaultLab Gate blocked release: status=${latestRun.overall_status || 'MISSING'}, prodocux=${latestRun.prodocux_verification?.status || 'missing'}.`,
    };
  }

  if (!latestRun.release_tag || !latestRun.commit_sha) {
    return {
      result: false,
      errorMessage: 'PDX FaultLab Gate blocked release: missing release_tag or commit_sha binding.',
    };
  }

  if (expectedRelease && (expectedRelease.release_tag || expectedRelease.commit_sha || expectedRelease.parameters_sha256)) {
    if (
      expectedRelease.release_tag &&
      latestRun.release_tag !== expectedRelease.release_tag
    ) {
      return {
        result: false,
        errorMessage: `PDX FaultLab Gate blocked stale run: expected release_tag=${expectedRelease.release_tag}, got ${latestRun.release_tag}.`,
      };
    }
    if (
      expectedRelease.commit_sha &&
      latestRun.commit_sha !== expectedRelease.commit_sha
    ) {
      return {
        result: false,
        errorMessage: `PDX FaultLab Gate blocked stale run: expected commit_sha=${expectedRelease.commit_sha}, got ${latestRun.commit_sha}.`,
      };
    }
    if (
      expectedRelease.parameters_sha256 &&
      latestRun.parameters_sha256 !== expectedRelease.parameters_sha256
    ) {
      return {
        result: false,
        errorMessage: `PDX FaultLab Gate blocked stale run: expected parameters_sha256=${expectedRelease.parameters_sha256}, got ${latestRun.parameters_sha256 || 'missing'}.`,
      };
    }
  }

  return { result: true };
}

export function buildRovoSummary(latestRun) {
  if (!latestRun) {
    return 'No FaultLab run has been executed for this Jira issue yet.';
  }
  const failed = (latestRun.steps || []).filter((s) => !s.passed);
  const sha = latestRun.prodocux_verification?.canonical_request_sha256 || 'N/A';
  if (latestRun.overall_status === 'PASS' && failed.length === 0) {
    return (
      `PASS: Scenario ${latestRun.scenario_id} passed all ${(latestRun.steps || []).length} checks ` +
      `for ${latestRun.release_tag} (${latestRun.commit_sha}). ProDocuX SHA-256: ${sha}.`
    );
  }
  const failLines = failed
    .map((s) => `- ${s.step_id}: expected ${s.expected_decision}, got ${s.actual_decision}`)
    .join('\n');
  const adapter = latestRun.scenario_id === 'v2x-partition-replay'
    ? 'guardian-sumo-v2x'
    : latestRun.scenario_id === 'sumo-highway-v2x'
      ? 'faultlab-sumo-highway'
      : latestRun.scenario_id === 'macro-traffic-flow'
        ? 'faultlab-macro-traffic'
        : latestRun.scenario_id === 'rt-contention-probe'
          ? 'linux-rt-probe'
          : 'guardian-portable-ota';
  return (
    `FAIL (Release Gate Blocked): Scenario ${latestRun.scenario_id} failed ${failed.length} step(s) ` +
    `on ${latestRun.release_tag} (${latestRun.commit_sha}):\n${failLines}\n` +
    `Reproduce locally: python -m faultlab.cli run --scenario ${latestRun.scenario_id} ` +
    `--adapter ${adapter} --release-tag ${latestRun.release_tag} --commit-sha ${latestRun.commit_sha}`
  );
}
