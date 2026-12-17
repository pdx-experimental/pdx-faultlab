# PDX FaultLab — Deployment & Reproduction Guide

## 1. Local Quickstart (No External Dependencies)

### Python Runner & Scenario Verification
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

### Run with `pdx-guardian` Reference SUT (Optional)
Clone `pdx-guardian` alongside `pdx-faultlab` and set `PDX_GUARDIAN_DIR`:
```bash
export PDX_GUARDIAN_DIR=/path/to/pdx-guardian
PYTHONPATH=runner python -m faultlab.cli run \
  --scenario ota-crash-matrix \
  --adapter guardian-portable-ota \
  --guardian-dir "$PDX_GUARDIAN_DIR" \
  --release-tag v0.1.0-rc1 \
  --commit-sha 3ff7bb0
```

### Forge Release Gate & Rovo Unit Tests
```bash
node --test forge-app/tests/test_release_gate.mjs
```

---

## 2. Deploying the Signed Runner Server (Linux Host / Cloud VM)

> **Licensing Boundary**: Public/cloud/hosted runners execute only Portable C, Linux Embedded, or SUMO targets. Never host QNX Non-Commercial QSTI images on a shared/commercial runner.

1. Set a strong HMAC secret (at least 16 characters):
   ```bash
   export FAULTLAB_HMAC_SECRET="replace-with-strong-random-secret"
   export PDX_GUARDIAN_DIR="/opt/pdx-guardian"
   ```
2. Start the Runner behind an HTTPS reverse proxy (Caddy / Nginx / Cloudflare Tunnel):
   ```bash
   PYTHONPATH=runner python -m faultlab.server \
     --host 127.0.0.1 \
     --port 8090 \
     --guardian-dir "$PDX_GUARDIAN_DIR"
   ```

---

## 3. Registering & Installing the Atlassian Forge App (`forge-app/`)

1. Update `forge-app/manifest.yml`:
   - Replace `permissions.external.fetch.backend[0].address` with your HTTPS runner domain.
   - Run `forge register` inside `forge-app/` to bind your Atlassian App ID.
2. Set Forge environment variables:
   ```bash
   forge variables set FAULTLAB_RUNNER_URL https://your-runner-domain.example
   forge variables set --encrypt FAULTLAB_HMAC_SECRET "replace-with-strong-random-secret"
   ```
3. Deploy & install to your Jira Cloud site:
   ```bash
   npm install
   forge deploy
   forge install --product jira
   ```
4. **End-to-End Demo Flow**:
   - Open a Jira Release issue, trigger `ota-crash-matrix` with `inject_regression` enabled -> `overall_status = FAIL` -> Jira workflow transition is blocked (`validateReleaseGate`).
   - Re-run without regression -> `overall_status = PASS` + `prodocux` SHA-256 -> Release Gate passes.
