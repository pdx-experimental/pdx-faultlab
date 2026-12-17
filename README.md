# PDX FaultLab

**Fail-Closed Fault Injection, Deterministic Regression Verification, and Jira Release Gate for Embedded & Automotive Systems**

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)

PDX FaultLab brings safety-critical fault-injection testing directly into **Atlassian Jira** via **Atlassian Forge** and **Rovo**. Every verification run is cryptographically bound to a target `release_tag`, `commit_sha`, and canonical `parameters_sha256` using **ProDocuX** (`pdx-artifact-engine==0.3.0a13`, `prodocux==0.3.0rc13`) so stale or unverified results cannot bypass a release gate.

---

## Key Capabilities

- **Product → Task → Simulation Conditions Hierarchy**
  - **PDX FaultLab Console (`jira:projectPage`)**: Project-level pass/fail overview across three verification categories, one-click category-bound Jira task creation, and **Cross-Version Regression Diff** (enforces identical `parameters_sha256` for apples-to-apples comparison).
  - **Task Verification Panel (`jira:issuePanel`)**: Context-aware test runner inside each Jira issue with scenario allowlisting, parameterized environmental controls, and downloadable `evidence_bundle.zip`.
- **Fail-Closed Jira Release Gate (`jira:workflowValidator`)**
  - Blocks Jira workflow transitions (e.g., to *Ready for Release* / *Done*) unless the issue holds a `PASS` run with a valid ProDocuX SHA-256 digest matching the bound `release_tag`, `commit_sha`, and `parameters_sha256`.
- **FaultLab Triage Agent (`rovo:agent` + `action`)**
  - Summarizes fault-injection failures directly inside Jira and generates exact local CLI reproduction commands (`summarize-faultlab-run`).
- **2D Interactive Replay (`jira:issuePanel`)**
  - Visualizes Baseline (No Guard) vs. Intervention (`pdx-guardian`) vehicle trajectories on real-world OpenStreetMap road networks (including NYC Midtown / FDR Drive).

---

## Verification Categories & Scenario Packs

| Category | Scenario Pack | Description |
|---|---|---|
| **1. Single-Vehicle / ECU Reliability** | `ota-crash-matrix` | 6-step ECU OTA safety & power-loss recovery matrix (valid install, tampered SHA-256, bad signature, rollback, moving-vehicle block, mid-flash `process_kill` reconcile). |
| **1. Single-Vehicle / ECU Reliability** | `rt-contention-probe` | Linux real-time scheduling latency probe under configurable CPU contention and deadline budgets. |
| **2. Ego Vehicle in Traffic (A/B Guard)** | `sumo-highway-v2x` | Parameterized SUMO simulation on `nyc-fdr-drive` (OSM) or synthetic highway with lead-brake + V2X partition faults, comparing Intervention vs. Baseline. |
| **2. Ego Vehicle in Traffic (A/B Guard)** | `v2x-partition-replay` | 10-seed SUMO V2X partition and stale-replay negative control baseline. |
| **3. Macroscopic Traffic Flow & RSU** | `macro-traffic-flow` | High-density corridor throughput, TTC risk, and RSU Channel Busy Ratio (CBR) saturation analysis. |

---

## Repository Layout

- `forge-app/` — Atlassian Forge Jira app (`manifest.yml`, UI Kit Issue Panel, Custom UI Console & 2D Replay, Workflow Validator, Rovo Agent, and Node tests).
- `runner/` — FaultLab orchestration engine, Target Adapter interface, SQLite run store, evidence bundle generator, HMAC-SHA256 HTTP server, and pytest suite.
- `scenarios/` — Allowlisted scenario definitions (`scenario.json`) and OSM road network map packs (`scenarios/maps/`).
- `examples/pdx-guardian-sut/` — Reference Target Adapter integration for the `pdx-guardian` Portable C + SUMO baseline.
- `docs/` — Formal adapter contract ([ADAPTER_CONTRACT.md](docs/ADAPTER_CONTRACT.md)) and deployment guide ([DEPLOYMENT.md](docs/DEPLOYMENT.md)).

---

## Quickstart & Local Verification

### 1. Python Runner & Scenario Tests
```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .\.venv\Scripts\Activate.ps1
pip install -r runner/requirements.txt pytest
pytest -v runner/tests
```

Run the self-contained Linux/Host RT contention probe via CLI:
```bash
PYTHONPATH=runner python -m faultlab.cli run \
  --scenario rt-contention-probe \
  --adapter linux-rt-probe \
  --release-tag v0.1.0-rc1 \
  --commit-sha localtest
```

### 2. Forge Release Gate, Rovo & CSP Tests
```bash
node --test forge-app/tests/test_release_gate.mjs forge-app/tests/test_custom_ui_csp.mjs
```

---

## Security & Licensing Boundaries

- **Signed Remote Execution**: All Forge-to-Runner requests are signed with HMAC-SHA256 (`X-FaultLab-Timestamp` + `X-FaultLab-Signature`), restricted to an explicit scenario allowlist, and bounded by concurrency limits.
- **No Personal Data Stored**: The runner stores only non-personal technical verification metadata (`run_id`, `issue_key`, `scenario_id`, `release_tag`, `commit_sha`, parameters, and digests).
- **RTOS / QNX Licensing Boundary**: Hosted and public runners execute only Portable C, Linux, and SUMO targets. Proprietary RTOS HIL targets (such as QNX Neutrino) require customer-managed, on-premises Bring-Your-Own-Runner (BYOR) deployments under the user's own software licenses.

---

## License

Licensed under the [Apache License 2.0](LICENSE).
