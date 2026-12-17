from __future__ import annotations

from pathlib import Path

from faultlab.engine import canonicalize_parameters, run_scenario
from faultlab.store import RunStore
from faultlab.sumo_driver import SumoHighwayV2XAdapter


def test_parameters_sha256_excludes_ablation_mode() -> None:
    p1 = {"flow_veh_per_hr": 5000, "speed_mean_kmh": 120.0, "ablation_mode": "baseline_no_guard"}
    p2 = {"flow_veh_per_hr": 5000, "speed_mean_kmh": 120.0, "ablation_mode": "with_pdx_guardian", "ablation_modes": ["a", "b"]}
    clean1, sha1 = canonicalize_parameters(p1)
    clean2, sha2 = canonicalize_parameters(p2)
    assert clean1 == clean2
    assert sha1 == sha2
    assert "ablation_mode" not in clean1


def test_sumo_highway_v2x_parameterized_run() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    adapter = SumoHighwayV2XAdapter()
    res = run_scenario(
        scenarios_root=repo_root / "scenarios",
        scenario_id="sumo-highway-v2x",
        adapter=adapter,
        release_tag="v0.2.0-rc1",
        commit_sha="phase1test",
        parameters={"flow_veh_per_hr": 6000, "speed_mean_kmh": 125.0, "friction_mu": 0.45, "seeds": 2},
        ablation_mode="with_pdx_guardian",
    )
    assert res["overall_status"] == "PASS"
    assert res["parameters"]["flow_veh_per_hr"] == 6000
    assert res["parameters"]["friction_mu"] == 0.45
    assert len(res["parameters_sha256"]) == 64
    assert res["prodocux_verification"]["status"] == "pass"


def test_sqlite_run_store_persists_across_reopen(tmp_path: Path) -> None:
    db_file = tmp_path / "faultlab.db"
    store1 = RunStore(db_file)
    store1.insert_running(
        run_id="fl-sqlite01",
        issue_key="KAN-1",
        scenario_id="sumo-highway-v2x",
        adapter="faultlab-sumo-highway",
        platform="linux-x86_64",
        release_tag="v0.2.0-rc1",
        commit_sha="abc1234",
        ablation_mode="with_pdx_guardian",
        parameters={"flow_veh_per_hr": 4000},
        parameters_sha256="deadbeef" * 8,
    )
    store1.mark_completed(
        "fl-sqlite01",
        {
            "overall_status": "PASS",
            "parameters": {"flow_veh_per_hr": 4000},
            "parameters_sha256": "deadbeef" * 8,
            "steps": [],
            "prodocux_verification": {"status": "pass", "canonical_request_sha256": "cafebabe" * 8},
        },
    )

    store2 = RunStore(db_file)
    rec = store2.get_run("fl-sqlite01")
    assert rec is not None
    assert rec["status"] == "COMPLETED"
    assert rec["overall_status"] == "PASS"
    history = store2.list_runs(issue_key="KAN-1")
    assert len(history) == 1
    assert history[0]["run_id"] == "fl-sqlite01"
