from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

from .engine import ALLOWED_SCENARIOS, run_scenario
from .linux_rt_adapter import LinuxRTContentionAdapter
from .sumo_driver import SumoHighwayV2XAdapter


def _load_example_adapter(repo_root: Path, rel_path: str, class_name: str, guardian_dir: Path):
    adapter_path = repo_root / rel_path
    spec = importlib.util.spec_from_file_location(adapter_path.stem, adapter_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load adapter from {adapter_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    cls = getattr(mod, class_name)
    return cls(guardian_dir=guardian_dir)


def build_adapter(adapter_name: str, repo_root: Path, guardian_dir: str):
    if adapter_name == "linux-rt-probe":
        return LinuxRTContentionAdapter()
    if adapter_name in {"faultlab-sumo-highway", "faultlab-macro-traffic"}:
        return SumoHighwayV2XAdapter()
    if not guardian_dir:
        raise ValueError(f"--guardian-dir is required for adapter '{adapter_name}'")
    gdir = Path(guardian_dir).resolve()
    if adapter_name == "guardian-portable-ota":
        return _load_example_adapter(
            repo_root, "examples/pdx-guardian-sut/portable_ota_adapter.py", "GuardianPortableOTAAdapter", gdir
        )
    if adapter_name == "guardian-sumo-v2x":
        return _load_example_adapter(
            repo_root, "examples/pdx-guardian-sut/sumo_v2x_adapter.py", "GuardianSumoV2XAdapter", gdir
        )
    raise ValueError(f"Unknown adapter: {adapter_name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="faultlab")
    sub = parser.add_subparsers(dest="cmd", required=True)

    run_p = sub.add_parser("run", help="Execute an allowlisted FaultLab scenario")
    run_p.add_argument("--scenario", required=True, choices=sorted(ALLOWED_SCENARIOS))
    run_p.add_argument(
        "--adapter",
        default="guardian-portable-ota",
        choices=[
            "guardian-portable-ota",
            "guardian-sumo-v2x",
            "linux-rt-probe",
            "faultlab-sumo-highway",
            "faultlab-macro-traffic",
        ],
    )
    run_p.add_argument("--guardian-dir", default="", help="Path to pdx-guardian checkout (reference SUT)")
    run_p.add_argument("--release-tag", required=True)
    run_p.add_argument("--commit-sha", required=True)
    run_p.add_argument("--params-json", default="", help="Optional JSON object of scenario parameters")
    run_p.add_argument("--out", default="", help="Optional JSON output path")

    args = parser.parse_args(argv)
    repo_root = Path(__file__).resolve().parents[2]
    scenarios_root = repo_root / "scenarios"
    params = json.loads(args.params_json) if args.params_json else None

    adapter = build_adapter(args.adapter, repo_root, args.guardian_dir)
    result = run_scenario(
        scenarios_root=scenarios_root,
        scenario_id=args.scenario,
        adapter=adapter,
        release_tag=args.release_tag,
        commit_sha=args.commit_sha,
        parameters=params,
    )
    rendered = json.dumps(result, indent=2)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    print(rendered)
    return 0 if result["overall_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
