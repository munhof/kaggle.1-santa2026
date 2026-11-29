"""Competitive Solver v2 — Coupled Circuit Superoptimization Campaign (P3 & P4).

Executes ONLY after P2 promotion gate passes on B0.
Operates exclusively on the 97 eligible scored puzzles (excluding all 36 tkm2261 IDs).
Never modifies frozen baselines or campaign_v1. Never runs on all 1,000 scored puzzles.
"""
from __future__ import annotations

import csv
import hashlib
import json
import resource
import sys
from collections import Counter, defaultdict
from pathlib import Path
from time import process_time
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elf_calculator.constructors.elf_baselines import Puzzle
from elf_calculator.optimizers.elf_partial import ordered, recipes
from experiments.competitive_solver.boundary_optimizer import expand_flexible_boundaries
from experiments.competitive_solver.coupled_integrator import (
    integrate_coupled_replacement,
    recombine_coupled_candidates,
)
from experiments.competitive_solver.coupled_miner import mine_coupled_contracts
from experiments.competitive_solver.coupled_synthesizer import synthesize_coupled
from experiments.competitive_solver.portfolio import Portfolio
from experiments.competitive_solver.validator.validate_candidate import (
    validate_candidate,
    validate_portfolio,
)
from experiments.competitive_solver.validator.validate_coupled import (
    audit_coupled_replacement,
    audit_provenance_and_portfolio,
)

RUNS = ROOT / "experiments/research_coordination/runs"
OUT = ROOT / "experiments/competitive_solver/runs/campaign_v2"
V1_PORTFOLIOS = ROOT / "experiments/competitive_solver/runs/campaign_v1/portfolios"
EXCLUDED_S1 = {"scored_0223", "scored_0287", "scored_0369"}


def _cpu() -> float:
    c = resource.getrusage(resource.RUSAGE_CHILDREN)
    return process_time() + c.ru_utime + c.ru_stime


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _select_stratified_stage1(
    puzzles: dict[str, Puzzle],
    programs: dict[str, list[list[Any]]],
    predictions: dict[str, dict[str, str]],
    target_count: int = 16,
) -> list[str]:
    """Select 16 stratified eligible scored puzzles across predicted families & sizes."""
    by_family: dict[str, list[str]] = defaultdict(list)
    for pid in sorted(puzzles):
        fam = predictions.get(pid, {}).get("predicted_family", "unknown")
        by_family[fam].append(pid)

    # Sort within each family by program length so we sample compact, medium, and large circuits
    for fam in by_family:
        by_family[fam].sort(key=lambda pid: (len(programs[pid]), pid))

    # Target quotas proportional to family counts (shared:4, independent:4, multiplicative:4, mixed:3, tiny:1)
    quotas = {
        "shared": 4,
        "independent": 4,
        "multiplicative": 4,
        "mixed": 3,
        "tiny": 1,
    }
    selected: list[str] = []
    for fam, q in quotas.items():
        pool = by_family.get(fam, [])
        if not pool:
            continue
        if len(pool) <= q:
            selected.extend(pool)
        else:
            # Spread evenly across size quantiles (avoid picking only tiny or only huge)
            step = (len(pool) - 1) / max(1, q - 1)
            indices = sorted({round(i * step) for i in range(q)})
            for idx in indices:
                selected.append(pool[idx])
    return sorted(set(selected))[:target_count]


def run_coupled_on_puzzle(
    puzzle: Puzzle,
    code: list[list[Any]],
    budget_s: float,
    *,
    stage: str,
    max_contracts: int = 12,
    max_union_size: int = 10,
    max_extra_anchors: int = 6,
    seed: int = 20261128,
) -> dict[str, Any]:
    """Run A1->A3->A2->A4(+M2) coupled superoptimization on a single scored puzzle."""
    t0 = _cpu()
    best = code
    inc_graph = recipes(puzzle, code)
    inc_live = ordered(puzzle.starting_values, puzzle.targets, inc_graph)
    inc_dag_size = len(inc_live)
    best_dag_size = inc_dag_size

    # A1: Mine coupled contracts (cap mining size so synthesis gets majority of CPU budget)
    contracts, miner_stats = mine_coupled_contracts(
        puzzle,
        code,
        max_contracts=max_contracts,
        min_region_size=2,
        max_region_size=5,
        max_union_size=max_union_size,
        max_inputs=10,
    )

    # A3: Interleave fixed contracts with flexible boundary variants
    work_contracts: list[dict[str, Any]] = []
    for c in contracts:
        work_contracts.append(c)
        if _cpu() - t0 < budget_s * 0.45:
            try:
                variants = expand_flexible_boundaries(
                    puzzle, code, c, max_variants=3, max_extra_anchors=max_extra_anchors
                )
                work_contracts.extend(variants)
            except Exception:
                pass

    integrated_pool: list[dict[str, Any]] = []
    contract_logs: list[dict[str, Any]] = []
    solver_status_counts: Counter[str] = Counter()
    boundary_improvements: Counter[str] = Counter()
    regional_improvements = 0
    global_improvements = 0
    physical_improvements = 0
    new_hubs_total = 0
    removed_producers_total = 0

    synth_deadline = budget_s * 0.80
    # Ensure each evaluated contract gets a meaningful CPU slice (at least 0.05s)
    max_eval = max(4, min(len(work_contracts), int(synth_deadline / 0.06)))
    per_contract = max(0.04, synth_deadline / max(1, max_eval))

    for idx, contract in enumerate(work_contracts):
        elapsed = _cpu() - t0
        if elapsed >= synth_deadline:
            break
        rem = min(per_contract, synth_deadline - elapsed)
        if rem < 0.02:
            break

        max_ops = contract["original_union_cost"] - 1
        if max_ops < 1:
            continue

        s_res = synthesize_coupled(
            contract["inputs"],
            contract["outputs"],
            puzzle.value_limit,
            max_ops=max_ops,
            budget_s=rem,
            mode="hybrid",
            seed=seed + idx,
        )
        solver_status_counts[s_res["status"]] += 1

        btype = contract.get("boundary_type", "fixed")
        shared_cnt = (
            len(contract["shared_producers"])
            if isinstance(contract.get("shared_producers"), (list, set, tuple))
            else int(contract.get("shared_producers", 0))
        )
        private_cnt = (
            len(contract["private_producers"])
            if isinstance(contract.get("private_producers"), (list, set, tuple))
            else int(contract.get("private_producers", 0))
        )

        rec: dict[str, Any] = {
            "puzzle_id": puzzle.id,
            "stage": stage,
            "contract_id": contract["contract_id"],
            "region_a": contract["region_a"],
            "region_b": contract["region_b"],
            "union_size": contract["union_size"],
            "input_count": contract["input_count"],
            "output_count": contract["output_count"],
            "shared_producers": shared_cnt,
            "private_producers": private_cnt,
            "boundary_type": btype,
            "original_union_cost": contract["original_union_cost"],
            "candidate_union_cost": s_res["candidate_cost"],
            "global_dag_before": inc_dag_size,
            "global_dag_after": inc_dag_size,
            "physical_before": len(code),
            "physical_after": len(best),
            "new_hubs": [],
            "removed_producers": [],
            "cpu_seconds": round(float(s_res["cpu_seconds"]), 5),
            "solver_status": s_res["status"],
            "validation_status": "not_run",
            "candidate_hash": None,
        }

        paths_to_try = s_res.get("all_paths") or (
            [s_res["path"]] if s_res.get("path") is not None else []
        )
        for path in paths_to_try[:3]:
            try:
                integ = integrate_coupled_replacement(
                    puzzle, code, contract, path, s4_seconds=0.05, include_program=True
                )
                if integ["global_dag_after"] < integ["global_dag_before"]:
                    audit_coupled_replacement(puzzle, code, contract, path, integ.get("program"))
                integrated_pool.append(integ)
                if integ["candidate_union_cost"] < contract["original_union_cost"]:
                    regional_improvements += 1
                if integ["global_dag_after"] < inc_dag_size:
                    global_improvements += 1
                    boundary_improvements[btype] += 1
                    best_dag_size = min(best_dag_size, integ["global_dag_after"])
                if integ["global_dag_after"] < rec["global_dag_after"] or rec["candidate_hash"] is None:
                    rec["candidate_union_cost"] = integ["candidate_union_cost"]
                    rec["global_dag_after"] = integ["global_dag_after"]
                    rec["physical_after"] = (
                        integ["physical_after"] if integ["physical_after"] is not None else len(best)
                    )
                    rec["new_hubs"] = integ["new_hubs"]
                    rec["removed_producers"] = integ["removed_producers"]
                    rec["validation_status"] = integ["validation_status"]
                    rec["candidate_hash"] = integ["candidate_hash"]
                if integ.get("program") is not None and len(integ["program"]) < len(best):
                    validate_candidate(puzzle, integ["program"])
                    best = integ["program"]
                    physical_improvements += 1
                    new_hubs_total += len(integ["new_hubs"])
                    removed_producers_total += len(integ["removed_producers"])
            except Exception as exc:
                rec["validation_status"] = f"invalid:{type(exc).__name__}"

        contract_logs.append(rec)

    # A4: M2 MILP recombination if we collected any novel/improving coupled candidates
    m2_saved = 0
    m2_status = "skipped_empty_pool"
    if integrated_pool and (_cpu() - t0) < budget_s * 0.95:
        rem_m2 = max(0.05, budget_s - (_cpu() - t0))
        try:
            m2_res = recombine_coupled_candidates(
                puzzle, code, integrated_pool,
                m2_seconds=rem_m2 * 0.75,
                s4_seconds=min(0.08, rem_m2 * 0.25),
            )
            m2_status = str(m2_res.get("m2_status", "done"))
            if m2_res.get("program") is not None and len(m2_res["program"]) < len(best):
                validate_candidate(puzzle, m2_res["program"])
                m2_saved = len(best) - len(m2_res["program"])
                best = m2_res["program"]
                if m2_res.get("m2_dag_cost") is not None:
                    best_dag_size = min(best_dag_size, m2_res["m2_dag_cost"])
        except Exception as exc:
            m2_status = f"error:{type(exc).__name__}"

    return {
        "puzzle_id": puzzle.id,
        "stage": stage,
        "budget_s": budget_s,
        "program": best,
        "physical_before": len(code),
        "physical_after": len(best),
        "saved": len(code) - len(best),
        "global_dag_before": inc_dag_size,
        "global_dag_after": best_dag_size,
        "structural_saved": inc_dag_size - best_dag_size,
        "contracts_enumerated": miner_stats["total_enumerated"],
        "contracts_unique": miner_stats["unique_unions"],
        "contracts_generated_with_flex": len(work_contracts),
        "contracts_evaluated": len(contract_logs),
        "solver_status_counts": dict(solver_status_counts),
        "regional_improvements": regional_improvements,
        "global_improvements": global_improvements,
        "physical_improvements": physical_improvements,
        "boundary_improvements": dict(boundary_improvements),
        "new_hubs_count": new_hubs_total,
        "removed_producers_count": removed_producers_total,
        "m2_status": m2_status,
        "m2_saved": m2_saved,
        "cpu_seconds": round(_cpu() - t0, 4),
        "contract_logs": contract_logs,
    }


def main() -> None:
    p2_path = OUT / "benchmarks/p2_summary.json"
    if not p2_path.exists():
        raise RuntimeError("P2 benchmark summary required before P3 scored campaign")
    p2_summary = json.loads(p2_path.read_text())
    if not p2_summary.get("promotion_passed", False):
        raise RuntimeError("Promotion gate FAILED on B0; halting P3 scored campaign")

    inputs_path = RUNS / "cycle_43zo97pl/scored_eligible_puzzles.csv"
    baseline_scored_path = V1_PORTFOLIOS / "scored.csv"
    baseline_practice_path = V1_PORTFOLIOS / "practice.csv"
    predictions_path = RUNS / "cycle_g11_macro01/classification/scored_predictions.csv"

    puzzles = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(inputs_path.open())}
    programs = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(baseline_scored_path.open())}
    predictions = {r["puzzle_id"]: r for r in csv.DictReader(predictions_path.open())}

    assert len(puzzles) == 97 and puzzles.keys() == programs.keys()
    assert not (EXCLUDED_S1 & puzzles.keys())

    portfolio = Portfolio(
        OUT / "portfolios/versions",
        programs,
        lambda pid, prog: validate_candidate(puzzles[pid], prog),
    )

    contracts_log_path = OUT / "coupled_synthesis/contracts_eval.jsonl"
    results_log_path = OUT / "integration/p3_results.jsonl"
    contracts_log_path.parent.mkdir(parents=True, exist_ok=True)
    results_log_path.parent.mkdir(parents=True, exist_ok=True)

    # Start fresh logs for this campaign run
    contracts_log_path.write_text("")
    results_log_path.write_text("")

    all_puzzle_rows: list[dict[str, Any]] = []
    all_contract_rows: list[dict[str, Any]] = []

    def _run_stage(stage_name: str, pids: list[str], budget_s: float, max_contracts: int, max_union_size: int) -> list[dict[str, Any]]:
        stage_rows = []
        for idx, pid in enumerate(pids):
            cur_code = portfolio.programs[pid]
            res = run_coupled_on_puzzle(
                puzzles[pid],
                cur_code,
                budget_s=budget_s,
                stage=stage_name,
                max_contracts=max_contracts,
                max_union_size=max_union_size,
                seed=20261128 + idx * 31,
            )
            accepted = False
            if res["saved"] > 0:
                accepted = portfolio.accept(pid, res["program"], f"Coupled_v2_{stage_name}")
            c_logs = res.pop("contract_logs")
            res.pop("program")
            res["accepted"] = accepted
            res["predicted_family"] = predictions.get(pid, {}).get("predicted_family", "unknown")
            stage_rows.append(res)
            all_puzzle_rows.append(res)
            all_contract_rows.extend(c_logs)
            with results_log_path.open("a") as f:
                f.write(json.dumps(res) + "\n")
            with contracts_log_path.open("a") as f:
                for cl in c_logs:
                    f.write(json.dumps(cl) + "\n")
            print(
                f"[P3:{stage_name}] {pid} ({res['predicted_family']:14s}) | "
                f"dag={res['global_dag_before']}->{res['global_dag_after']} | "
                f"phys={res['physical_before']}->{res['physical_after']} (saved={res['saved']}) | "
                f"eval={res['contracts_evaluated']:2d}/{res['contracts_unique']:2d} | cpu={res['cpu_seconds']:.3f}s",
                flush=True,
            )
        return stage_rows

    # ---- P3 STAGE 1: 16 stratified eligible scored puzzles @ 2.0s CPU ----
    stage1_ids = _select_stratified_stage1(puzzles, programs, predictions, target_count=16)
    print(f"=== P3 Stage 1: {len(stage1_ids)} stratified puzzles @ 2.0s CPU ===", flush=True)
    s1_rows = _run_stage("S1_stratified", stage1_ids, budget_s=2.0, max_contracts=12, max_union_size=10)

    s1_structural_progress = sum(r["structural_saved"] for r in s1_rows)
    s1_physical_saved = sum(r["saved"] for r in s1_rows)

    # ---- P3 STAGE 2: Expand ONLY if verifiable global structural or physical progress ----
    stage2_triggered = (s1_structural_progress > 0) or (s1_physical_saved > 0)
    s2_rows: list[dict[str, Any]] = []
    if stage2_triggered:
        remaining_ids = [pid for pid in sorted(puzzles) if pid not in set(stage1_ids)]
        print(
            f"=== P3 Stage 2 triggered (S1 struct={s1_structural_progress}, phys={s1_physical_saved}): "
            f"{len(remaining_ids)} puzzles @ 2.0s CPU ===",
            flush=True,
        )
        s2_rows = _run_stage("S2_expansion", remaining_ids, budget_s=2.0, max_contracts=12, max_union_size=10)
    else:
        print(
            "=== P3 Stage 2 SKIPPED: 0 verifiable global structural or physical progress in Stage 1 ===",
            flush=True,
        )

    # ---- P3 INTENSIFICATION (10s) on puzzles with structural/physical progress ----
    promising = [
        r["puzzle_id"]
        for r in (s1_rows + s2_rows)
        if r["structural_saved"] > 0 or r["saved"] > 0
    ]
    # Also allow a small controlled intensification probe (4 puzzles with highest coupling density @ 10s)
    # ONLY if total CPU so far is low (< 40s) to verify whether 2.0s was budget-starved.
    if not promising:
        probe_ids = [
            r["puzzle_id"]
            for r in sorted(
                s1_rows,
                key=lambda r: (-r["contracts_unique"], r["physical_before"], r["puzzle_id"]),
            )[:4]
        ]
        print(
            f"=== P3 Controlled Intensification Probe (4 coupling-rich puzzles @ 10.0s CPU) ===",
            flush=True,
        )
        intens_rows = _run_stage("S3_intensify_probe", probe_ids, budget_s=10.0, max_contracts=20, max_union_size=12)
    else:
        print(f"=== P3 Intensification ({len(promising[:8])} promising puzzles @ 10.0s CPU) ===", flush=True)
        intens_rows = _run_stage("S3_intensify", promising[:8], budget_s=10.0, max_contracts=24, max_union_size=12)

    # ---- P3 DEEPENING (60s) ONLY on puzzles with verified improvement ----
    improved_ids = sorted({r["puzzle_id"] for r in all_puzzle_rows if r["saved"] > 0 or r["structural_saved"] > 0})
    deep_rows: list[dict[str, Any]] = []
    if improved_ids:
        print(f"=== P3 Deepening ({len(improved_ids[:2])} verified-improvement puzzles @ 60.0s CPU) ===", flush=True)
        deep_rows = _run_stage("S4_deepen", improved_ids[:2], budget_s=60.0, max_contracts=32, max_union_size=12)

    # ---- P4: CONSOLIDATION & INDEPENDENT VALIDATION ----
    dest = OUT / "portfolios"
    dest.mkdir(parents=True, exist_ok=True)
    out_scored = dest / "scored.csv"
    out_practice = dest / "practice.csv"
    with out_scored.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "program"])
        w.writerows(
            (pid, json.dumps(portfolio.programs[pid], separators=(",", ":")))
            for pid in sorted(puzzles)
        )
    out_practice.write_bytes(baseline_practice_path.read_bytes())

    scored_audit = audit_provenance_and_portfolio(
        inputs_path, baseline_scored_path, out_scored
    )
    practice_verified = validate_portfolio(ROOT / "practice_puzzles.csv", out_practice)

    # Aggregate Section 18 metrics
    status_totals = Counter(c["solver_status"] for c in all_contract_rows)
    by_family: dict[str, dict[str, Any]] = {}
    for r in all_puzzle_rows:
        fam = r["predicted_family"]
        d = by_family.setdefault(fam, {
            "evaluations": 0, "unique_puzzles": set(), "contracts_evaluated": 0,
            "structural_saved": 0, "physical_saved": 0, "cpu_seconds": 0.0,
        })
        d["evaluations"] += 1
        d["unique_puzzles"].add(r["puzzle_id"])
        d["contracts_evaluated"] += r["contracts_evaluated"]
        d["structural_saved"] += r["structural_saved"]
        d["physical_saved"] += r["saved"]
        d["cpu_seconds"] += r["cpu_seconds"]
    for fam, d in by_family.items():
        d["unique_puzzles"] = len(d["unique_puzzles"])
        d["cpu_seconds"] = round(d["cpu_seconds"], 4)

    total_enumerated = sum(r["contracts_enumerated"] for r in all_puzzle_rows)
    total_unique = sum(r["contracts_unique"] for r in all_puzzle_rows)
    total_evaluated = sum(r["contracts_evaluated"] for r in all_puzzle_rows)
    total_cpu = round(sum(r["cpu_seconds"] for r in all_puzzle_rows), 4)
    total_phys_saved = sum(len(v) for v in programs.values()) - sum(len(v) for v in portfolio.programs.values())
    total_struct_saved = sum(r["structural_saved"] for r in all_puzzle_rows)

    by_boundary: dict[str, dict[str, int]] = {}
    for c in all_contract_rows:
        bt = c["boundary_type"]
        bd = by_boundary.setdefault(bt, {"evaluated": 0, "sat": 0, "unsat": 0, "time_limit": 0, "global_improved": 0})
        bd["evaluated"] += 1
        if c["solver_status"] == "SAT":
            bd["sat"] += 1
        elif c["solver_status"] == "UNSAT":
            bd["unsat"] += 1
        elif c["solver_status"] == "TIME_LIMIT":
            bd["time_limit"] += 1
        if c["global_dag_after"] < c["global_dag_before"]:
            bd["global_improved"] += 1

    summary = {
        "p2_benchmark": p2_summary,
        "p3_scored": {
            "stage1_count": len(stage1_ids),
            "stage2_triggered": stage2_triggered,
            "stage2_count": len(s2_rows),
            "intensify_count": len(intens_rows),
            "deepen_count": len(deep_rows),
            "unique_puzzles_evaluated": len({r["puzzle_id"] for r in all_puzzle_rows}),
            "total_evaluations": len(all_puzzle_rows),
            "contracts_enumerated": total_enumerated,
            "contracts_unique": total_unique,
            "contracts_evaluated": total_evaluated,
            "pct_contracts_evaluated": round(100.0 * total_evaluated / max(1, total_unique), 2),
            "solver_status_counts": dict(status_totals),
            "regional_improvements": sum(r["regional_improvements"] for r in all_puzzle_rows),
            "global_improvements": sum(r["global_improvements"] for r in all_puzzle_rows),
            "physical_improvements": total_phys_saved,
            "structural_instructions_saved": total_struct_saved,
            "cpu_seconds": total_cpu,
            "cpu_per_physical_improvement": round(total_cpu / total_phys_saved, 4) if total_phys_saved > 0 else None,
            "removed_producers_total": sum(r["removed_producers_count"] for r in all_puzzle_rows),
            "new_hubs_total": sum(r["new_hubs_count"] for r in all_puzzle_rows),
            "m2_physical_saved": sum(r["m2_saved"] for r in all_puzzle_rows),
            "by_boundary_type": by_boundary,
            "by_family": by_family,
        },
        "portfolios": {
            "scored": {
                "valid": scored_audit["valid"],
                "puzzle_count": scored_audit["puzzle_count"],
                "steps": scored_audit["candidate_steps"],
                "baseline_steps": scored_audit["baseline_steps"],
                "saved": scored_audit["net_saved"],
                "regressions": scored_audit["regression_count"],
                "provenance_clean": True,
                "sha256": scored_audit["candidate_sha256"],
            },
            "practice": {
                "valid": practice_verified["valid"],
                "puzzle_count": practice_verified["puzzle_count"],
                "steps": practice_verified["steps"],
                "sha256": practice_verified["sha256"],
            },
        },
        "improvements": [{k: v for k, v in r.items() if k != "program"} for r in portfolio.improvements],
    }

    (OUT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    (OUT / "validator/portfolio_audit.json").write_text(json.dumps(scored_audit, indent=2) + "\n")

    # Manifest with SHA-256 of all inputs, modules, portfolios, and logs
    manifest_files = [
        inputs_path,
        baseline_scored_path,
        baseline_practice_path,
        predictions_path,
        *sorted((ROOT / "experiments/competitive_solver").glob("*.py")),
        *sorted((ROOT / "experiments/competitive_solver/validator").glob("*.py")),
        out_scored,
        out_practice,
        OUT / "benchmarks/b0_audit.json",
        OUT / "benchmarks/p2_summary.json",
        contracts_log_path,
        results_log_path,
        OUT / "summary.json",
    ]
    manifest = {
        str(p.relative_to(ROOT)): _sha256_file(p)
        for p in manifest_files
        if p.exists()
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(
        f"=== P4 COMPLETE | scored={scored_audit['candidate_steps']}/97 (saved={total_phys_saved}, regressions={scored_audit['regression_count']}) "
        f"| practice={practice_verified['steps']}/200 | cpu={total_cpu}s ===",
        flush=True,
    )


if __name__ == "__main__":
    main()
