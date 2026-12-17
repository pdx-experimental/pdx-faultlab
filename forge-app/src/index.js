import crypto from 'crypto';
import ResolverPkg from '@forge/resolver';
import api, { fetch, route } from '@forge/api';
import { buildRovoSummary, evaluateReleaseGate } from './gateLogic.js';

const Resolver = ResolverPkg.default || ResolverPkg;
const resolver = new Resolver();
const PROPERTY_KEY = 'faultlab.latest_run';
const EXPECTED_KEY = 'faultlab.expected_release';
const CATEGORY_KEY = 'faultlab.task_category';

function signRequest(secret, timestamp, rawBody) {
  const hmac = crypto.createHmac('sha256', secret);
  hmac.update(`${timestamp}.${rawBody}`);
  return `sha256=${hmac.digest('hex')}`;
}

function getRunnerConfig() {
  const runnerUrl = process.env.FAULTLAB_RUNNER_URL || '';
  const hmacSecret = process.env.FAULTLAB_HMAC_SECRET || '';
  if (!runnerUrl || !hmacSecret) {
    throw new Error('FAULTLAB_RUNNER_URL and FAULTLAB_HMAC_SECRET must be configured (fail-closed).');
  }
  return { runnerUrl: runnerUrl.replace(/\/+$/, ''), hmacSecret };
}

async function getIssueProperty(issueKey, propKey) {
  const resp = await api.asApp().requestJira(
    route`/rest/api/3/issue/${issueKey}/properties/${propKey}`
  );
  if (resp.status === 404 || !resp.ok) {
    return null;
  }
  const prop = await resp.json();
  return prop.value || null;
}

resolver.define('setExpectedRelease', async ({ payload, context }) => {
  const issueKey = context.extension.issue.key;
  const expected = {
    release_tag: String(payload.release_tag || '').trim(),
    commit_sha: String(payload.commit_sha || '').trim(),
  };
  await api.asApp().requestJira(route`/rest/api/3/issue/${issueKey}/properties/${EXPECTED_KEY}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(expected),
  });
  return expected;
});

resolver.define('triggerFaultLabRun', async ({ payload, context }) => {
  const issueKey = context.extension.issue.key;
  const { runnerUrl, hmacSecret } = getRunnerConfig();

  const reqBody = JSON.stringify({
    scenario_id: payload.scenario_id,
    task_category: payload.task_category || 'single_vehicle_ecu',
    platform: payload.platform || 'linux-x86_64',
    adapter: payload.adapter,
    release_tag: payload.release_tag,
    commit_sha: payload.commit_sha,
    inject_regression: Boolean(payload.inject_regression),
    issue_key: issueKey,
    ablation_mode: payload.ablation_mode || 'full_matrix',
    parameters: payload.parameters || {},
  });

  const ts = String(Math.floor(Date.now() / 1000));
  const sig = signRequest(hmacSecret, ts, reqBody);

  const resp = await fetch(`${runnerUrl}/api/v1/runs`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-FaultLab-Timestamp': ts,
      'X-FaultLab-Signature': sig,
    },
    body: reqBody,
  });

  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.error || `Runner rejected request (${resp.status})`);
  }

  const record = {
    run_id: data.run_id,
    status: data.status,
    scenario_id: payload.scenario_id,
    task_category: payload.task_category || 'single_vehicle_ecu',
    platform: payload.platform || 'linux-x86_64',
    release_tag: payload.release_tag,
    commit_sha: payload.commit_sha,
    parameters_sha256: data.parameters_sha256 || '',
    overall_status: 'PENDING',
  };

  await api.asApp().requestJira(route`/rest/api/3/issue/${issueKey}/properties/${PROPERTY_KEY}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(record),
  });

  return record;
});

resolver.define('pollFaultLabRun', async ({ payload, context }) => {
  const issueKey = context.extension.issue.key;
  const { runnerUrl, hmacSecret } = getRunnerConfig();
  const runId = payload.run_id;

  const ts = String(Math.floor(Date.now() / 1000));
  const sig = signRequest(hmacSecret, ts, '');

  const resp = await fetch(`${runnerUrl}/api/v1/runs/${encodeURIComponent(runId)}`, {
    method: 'GET',
    headers: {
      'X-FaultLab-Timestamp': ts,
      'X-FaultLab-Signature': sig,
    },
  });

  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.error || `Failed to poll run (${resp.status})`);
  }

  if (data.status === 'COMPLETED' && data.result) {
    const stored = {
      run_id: data.run_id,
      status: data.status,
      scenario_id: data.result.scenario_id,
      task_category: data.result.task_category || 'single_vehicle_ecu',
      release_tag: data.result.release_tag,
      commit_sha: data.result.commit_sha,
      parameters_sha256: data.result.parameters_sha256 || '',
      parameters: data.result.parameters || {},
      metrics: data.result.metrics || {},
      overall_status: data.result.overall_status,
      prodocux_verification: data.result.prodocux_verification,
      steps: data.result.steps,
    };
    await api.asApp().requestJira(route`/rest/api/3/issue/${issueKey}/properties/${PROPERTY_KEY}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(stored),
    });
    return stored;
  }

  if (data.status === 'FAILED') {
    const failed = {
      run_id: data.run_id,
      status: data.status,
      scenario_id: data.scenario_id,
      release_tag: data.release_tag,
      commit_sha: data.commit_sha,
      overall_status: 'FAILED',
      error: data.error || 'Runner execution failed',
    };
    await api.asApp().requestJira(route`/rest/api/3/issue/${issueKey}/properties/${PROPERTY_KEY}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(failed),
    });
    return failed;
  }

  return data;
});

resolver.define('getLatestRun', async ({ context }) => {
  const issueKey = context.extension.issue.key;
  return getIssueProperty(issueKey, PROPERTY_KEY);
});

resolver.define('getTaskCategory', async ({ context }) => {
  const issueKey = context.extension.issue.key;
  const saved = await getIssueProperty(issueKey, CATEGORY_KEY);
  if (saved && saved.task_category) {
    return saved.task_category;
  }
  const latest = await getIssueProperty(issueKey, PROPERTY_KEY);
  return latest?.task_category || 'single_vehicle_ecu';
});

resolver.define('setTaskCategory', async ({ payload, context }) => {
  const issueKey = context.extension.issue.key;
  const taskCategory = String(payload?.task_category || 'single_vehicle_ecu');
  await api.asApp().requestJira(route`/rest/api/3/issue/${issueKey}/properties/${CATEGORY_KEY}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ task_category: taskCategory }),
  });
  return taskCategory;
});

resolver.define('getRunHistory', async ({ context }) => {
  const issueKey = context.extension.issue.key;
  const { runnerUrl, hmacSecret } = getRunnerConfig();
  const ts = String(Math.floor(Date.now() / 1000));
  const sig = signRequest(hmacSecret, ts, '');
  const resp = await fetch(
    `${runnerUrl}/api/v1/runs?issue_key=${encodeURIComponent(issueKey)}&limit=10`,
    {
      method: 'GET',
      headers: {
        'X-FaultLab-Timestamp': ts,
        'X-FaultLab-Signature': sig,
      },
    }
  );
  if (!resp.ok) {
    return [];
  }
  const data = await resp.json();
  return data.runs || [];
});

resolver.define('getArtifactDownloadUrl', async ({ payload }) => {
  const { runnerUrl, hmacSecret } = getRunnerConfig();
  const runId = String(payload.run_id || '').trim();
  const filename = String(payload.filename || 'evidence_bundle.zip').trim();
  const ts = String(Math.floor(Date.now() / 1000));
  const sig = signRequest(hmacSecret, ts, '');
  const resp = await fetch(
    `${runnerUrl}/api/v1/runs/${encodeURIComponent(runId)}/artifacts/${encodeURIComponent(filename)}/presign`,
    {
      method: 'POST',
      headers: {
        'X-FaultLab-Timestamp': ts,
        'X-FaultLab-Signature': sig,
      },
    }
  );
  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.error || `Failed to presign artifact (${resp.status})`);
  }
  let replayUrl = null;
  const replayResp = await fetch(
    `${runnerUrl}/api/v1/runs/${encodeURIComponent(runId)}/artifacts/replay.html/presign`,
    {
      method: 'POST',
      headers: {
        'X-FaultLab-Timestamp': ts,
        'X-FaultLab-Signature': sig,
      },
    }
  );
  if (replayResp.ok) {
    const replayData = await replayResp.json();
    replayUrl = `${runnerUrl}${replayData.path}`;
  }
  return {
    url: `${runnerUrl}${data.path}`,
    replayUrl,
    sha256: data.sha256,
    expires: data.expires,
    filename: data.filename,
  };
});

resolver.define('getProjectRuns', async () => {
  const { runnerUrl, hmacSecret } = getRunnerConfig();
  const ts = String(Math.floor(Date.now() / 1000));
  const sig = signRequest(hmacSecret, ts, '');
  const resp = await fetch(`${runnerUrl}/api/v1/runs?limit=30`, {
    method: 'GET',
    headers: {
      'X-FaultLab-Timestamp': ts,
      'X-FaultLab-Signature': sig,
    },
  });
  if (!resp.ok) {
    return [];
  }
  const data = await resp.json();
  return data.runs || [];
});

resolver.define('compareRuns', async ({ payload }) => {
  const { runnerUrl, hmacSecret } = getRunnerConfig();
  const baseline = encodeURIComponent(String(payload.baseline || '').trim());
  const candidate = encodeURIComponent(String(payload.candidate || '').trim());
  const ts = String(Math.floor(Date.now() / 1000));
  const sig = signRequest(hmacSecret, ts, '');
  const resp = await fetch(
    `${runnerUrl}/api/v1/runs/compare?baseline=${baseline}&candidate=${candidate}`,
    {
      method: 'GET',
      headers: {
        'X-FaultLab-Timestamp': ts,
        'X-FaultLab-Signature': sig,
      },
    }
  );
  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.error || `Compare failed (${resp.status})`);
  }
  return data;
});

resolver.define('getReplayClip', async ({ payload, context }) => {
  const issueKey = context.extension.issue.key;
  let runId = String(payload?.run_id || '').trim();
  if (!runId) {
    const latest = await getIssueProperty(issueKey, PROPERTY_KEY);
    runId = latest?.run_id || '';
  }
  if (!runId) {
    return null;
  }
  const { runnerUrl, hmacSecret } = getRunnerConfig();
  const ts = String(Math.floor(Date.now() / 1000));
  const sig = signRequest(hmacSecret, ts, '');
  const resp = await fetch(`${runnerUrl}/api/v1/runs/${encodeURIComponent(runId)}/replay`, {
    method: 'GET',
    headers: {
      'X-FaultLab-Timestamp': ts,
      'X-FaultLab-Signature': sig,
    },
  });
  if (!resp.ok) {
    return null;
  }
  return resp.json();
});

resolver.define('createVerificationTask', async ({ payload, context }) => {
  const projectKey = context.extension?.project?.key;
  if (!projectKey) {
    throw new Error('Project key not found in context');
  }
  const summary = String(payload?.summary || '').trim();
  const taskCategory = String(payload?.task_category || 'ego_in_traffic').trim();
  const releaseTag = String(payload?.release_tag || 'v0.1.0-rc1').trim();
  const commitSha = String(payload?.commit_sha || '3ff7bb0').trim();
  if (!summary) {
    throw new Error('Task summary is required');
  }

  const projResp = await api.asApp().requestJira(route`/rest/api/3/project/${projectKey}`);
  if (!projResp.ok) {
    throw new Error(`Failed to load project ${projectKey} (${projResp.status})`);
  }
  const proj = await projResp.json();
  const issueType = (proj.issueTypes || []).find((t) => !t.subtask) || (proj.issueTypes || [])[0];
  if (!issueType) {
    throw new Error(`No standard issue type found in project ${projectKey}`);
  }

  const createResp = await api.asApp().requestJira(route`/rest/api/3/issue`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      fields: {
        project: { key: projectKey },
        summary,
        issuetype: { id: issueType.id },
        description: {
          type: 'doc',
          version: 1,
          content: [
            {
              type: 'paragraph',
              content: [
                {
                  type: 'text',
                  text: `PDX FaultLab Verification Task | Category: ${taskCategory} | Target: ${releaseTag} (${commitSha})`,
                },
              ],
            },
          ],
        },
      },
    }),
  });
  const created = await createResp.json();
  if (!createResp.ok) {
    throw new Error(JSON.stringify(created.errors || created.errorMessages || createResp.status));
  }

  const issueKey = created.key;
  await api.asApp().requestJira(route`/rest/api/3/issue/${issueKey}/properties/${CATEGORY_KEY}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ task_category: taskCategory }),
  });
  await api.asApp().requestJira(route`/rest/api/3/issue/${issueKey}/properties/${EXPECTED_KEY}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ release_tag: releaseTag, commit_sha: commitSha }),
  });

  return {
    key: issueKey,
    summary,
    task_category: taskCategory,
    release_tag: releaseTag,
    commit_sha: commitSha,
  };
});

export const handler = resolver.getDefinitions();

export async function validateReleaseGate({ issue }) {
  try {
    const latestRun = await getIssueProperty(issue.key, PROPERTY_KEY);
    const expectedRelease = await getIssueProperty(issue.key, EXPECTED_KEY);
    return evaluateReleaseGate(latestRun, expectedRelease);
  } catch (err) {
    return { result: false, errorMessage: `PDX FaultLab Gate error (fail-closed): ${err.message}` };
  }
}

export async function summarizeFaultLabRun({ issueKey }) {
  const latestRun = await getIssueProperty(issueKey, PROPERTY_KEY);
  return { summary: buildRovoSummary(latestRun) };
}
