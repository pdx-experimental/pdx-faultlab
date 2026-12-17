# PDX FaultLab — Target Adapter & Evidence Bundle Contract

**Version**: `v1.0` (M0 Baseline)  
**Pinned Host Libraries**: `pdx-artifact-engine==0.3.0a13`, `prodocux==0.3.0rc13`

---

## 1. Unified `TargetAdapter` Interface

Every System Under Test (SUT) integrates with FaultLab by implementing the 4 core methods below (`runner/faultlab/adapter.py`):

| Method | Signature | Responsibility |
|---|---|---|
| `submit` | `submit(payload: dict[str, Any], metadata: dict[str, Any]) -> SubmitReceipt` | Dispatches a test operation/payload (e.g., OTA bundle or manifest) and returns a deterministic decision (`ALLOW`, `DENY_*`) + optional `operation_id` and `payload_sha256`. |
| `status` | `status() -> TargetStatus` | Queries the target's current state (`active_version`, `active_slot`, `chain_valid`, `reconciled_state`, `uncertain_locked`). |
| `inject_fault` | `inject_fault(fault_spec: dict[str, Any]) -> FaultOutcome` | Injects a controlled fault (`process_kill`, `pdu_power_cut` [reserved], `network_partition`, `tamper_payload`, `bad_signature`, `speed_nonzero`, `rollback`) and reports whether the fault was armed/applied. |
| `reconcile` | `reconcile() -> ReconcileReport` | Recovers or restarts the target after interruption and verifies post-recovery state consistency (`chain_valid`, `reconciled_op_id`, `reconciled_state`). |

---

## 2. Release-Bound Evidence Bundle Contract

Every FaultLab run MUST bind its output to a specific release/commit target so an older `PASS` bundle cannot satisfy a newer Jira Release Gate:

```json
{
  "schema_version": "pdx.faultlab.run_result.v1",
  "run_id": "fl-...",
  "scenario_id": "ota-crash-matrix",
  "release_tag": "v1.2.0-rc1",
  "commit_sha": "abc1234...",
  "adapter_id": "pdx-guardian-portable-ota",
  "overall_status": "PASS | FAIL",
  "steps": [
    {
      "step_id": "T01_VALID_ALLOW",
      "expected_decision": "ALLOW",
      "actual_decision": "ALLOW",
      "passed": true
    }
  ],
  "prodocux_verification": {
    "status": "pass",
    "rule_set_id": "pdx-faultlab-ota-crash-matrix",
    "canonical_request_sha256": "..."
  }
}
```

---

## 3. Security & Execution Boundaries

1. **Scenario Allowlist**: The runner only loads scenarios from `scenarios/<allowlisted_id>/scenario.json`. Arbitrary paths and shell command strings from remote callers are rejected fail-closed.
2. **No QNX Non-Commercial Hosting**: Public/cloud/hosted runners execute only Portable C, Linux Embedded, or SUMO targets. QNX targets require BYOL on-premises deployment.
3. **Fail-Closed Gate**: Any missing binding (`release_tag` / `commit_sha`), timeout, adapter crash, or `prodocux` verification failure yields `overall_status = "FAIL"`.
