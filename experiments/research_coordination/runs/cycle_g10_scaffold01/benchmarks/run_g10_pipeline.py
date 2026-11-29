"""G10 Pipeline Runner: P0 (Controls), P1 (Scored Mining), P2 (R1 Synthesis), P3 (R2/R3), P4 (Consolidation)."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path
from time import process_time

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")

HERE = Path(__file__).resolve().parent
CYCLE = HERE.parent
ROOT = CYCLE.parents[3]

sys.path[:0] = [
    str(ROOT),
    str(CYCLE / "miner"),
    str(CYCLE / "synthesis"),
    str(CYCLE / "integration"),
    str(CYCLE / "validator"),
]

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from global_integrator import integrate_replacement, selective_m2_recombine
from regional_adapter import solve_contract
from scaffold_miner import mine_cohort, mine_internal_scaffolds
from validate_g10 import (
    consolidate_g10_portfolios,
    validate_contract_metrics_row,
    validate_program_g10,
    validate_scaffold_contract,
    verify_g10_provenance,
)


def make_metric_row(contract: dict, res: dict, integ: dict | None, base_dag_len: int, base_phys_len: int) -> dict:
    row = {
        "puzzle_id": contract["puzzle_id"],
        "contract_id": contract["contract_id"],
        "region_size": int(contract["region_size"]),
        "input_count": int(contract["input_count"]),
        "output_count": int(contract["output_count"]),
        "target_count": int(contract["target_count"]),
        "slack": int(contract["slack"]),
        "shared_outputs": int(contract["shared_outputs"]),
        "private_producers": int(contract["private_producers"]),
        "expansion_depth": int(contract["expansion_depth"]),
        "method": "S1" if contract["expansion_depth"] > 0 else "S0",
        "status": res["status"],
        "regional_cost_before": int(contract["region_size"]),
        "regional_cost_after": res["regional_cost_after"] if res["regional_cost_after"] is not None else int(contract["region_size"]),
        "global_dag_before": integ["global_dag_before"] if integ else base_dag_len,
        "global_dag_after": integ["global_dag_after"] if integ else base_dag_len,
        "physical_before": integ["physical_before"] if integ else base_phys_len,
        "physical_after": integ["physical_after"] if integ else base_phys_len,
        "cpu_seconds": float(res["cpu_seconds"]) + (float(integ["compile_cpu_s"]) if integ else 0.0),
        "states_explored": int(res["states_explored"]),
        "candidate_hash": integ["candidate_hash"] if integ else None,
        "validation_status": integ["validation_status"] if integ else "not_applicable",
    }
    validate_contract_metrics_row(row)
    return row


def run_p0(manifest: dict, out_dir: Path):
    print("=== PHASE P0: REPRODUCING G9 CONTROLS (practice_0143 & practice_0087) ===", flush=True)
    prac_puz = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(open(ROOT / manifest["baselines"]["practice_puzzles"]))}
    pre_g9 = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(open(ROOT / manifest["baselines"]["practice_pre_g9_portfolio"]))}

    p0_results = {}
    for pid, expected_new in [("practice_0143", 135), ("practice_0087", 219)]:
        puzzle = prac_puz[pid]
        inc = pre_g9[pid]
        contracts, stats = mine_internal_scaffolds(puzzle, inc, include_expansions=True)
        recovered = None
        tested = 0
        for c in contracts[:80]:
            validate_scaffold_contract(puzzle, inc, c)
            tested += 1
            res = solve_contract(puzzle, c, budget_s=0.25, engine_mode="g8")
            if res["status"] == "SAT" and res["path"] is not None:
                integ = integrate_replacement(puzzle, inc, c, res["path"], s4_seconds=0.3, include_program=True)
                if integ["physical_after"] <= expected_new:
                    validate_program_g10(puzzle, integ["program"])
                    recovered = {
                        "puzzle_id": pid,
                        "baseline": len(inc),
                        "recovered_len": integ["physical_after"],
                        "scheduler_winner": integ["scheduler_winner"],
                        "contract_id": c["contract_id"],
                        "region_size": c["region_size"],
                        "input_count": c["input_count"],
                        "output_count": c["output_count"],
                        "slack": c["slack"],
                        "expansion_depth": c["expansion_depth"],
                        "topological_reordered": integ["topological_reordered"],
                        "removed_producers": integ["removed_producers"],
                        "contracts_tested_until_hit": tested,
                        "cpu_seconds": round(res["cpu_seconds"], 5),
                        "candidate_hash": integ["candidate_hash"],
                    }
                    break
        if recovered is None:
            raise RuntimeError(f"P0 FAILED: Could not recover G9 control {pid} -> {expected_new}")
        p0_results[pid] = recovered
        print(
            f"  P0 OK {pid}: {len(inc)} -> {recovered['recovered_len']} ({recovered['scheduler_winner']}) "
            f"size={recovered['region_size']} in={recovered['input_count']} out={recovered['output_count']} "
            f"slack={recovered['slack']} reordered={recovered['topological_reordered']} "
            f"(hit #{tested} in {recovered['cpu_seconds']}s)",
            flush=True,
        )

    (out_dir / "p0_controls.json").write_text(json.dumps(p0_results, indent=2) + "\n")
    return p0_results


def run_p1(manifest: dict, contracts_dir: Path):
    print("\n=== PHASE P1: MINING INTERNAL SCAFFOLDS ACROSS ALL 97 SCORED ELIGIBLE PUZZLES ===", flush=True)
    contracts_dir.mkdir(parents=True, exist_ok=True)
    out_jsonl = contracts_dir / "scored_contracts.jsonl"
    out_manifest = contracts_dir / "scored_contracts_manifest.json"
    summary = mine_cohort(
        ROOT / manifest["baselines"]["scored_puzzles"],
        ROOT / manifest["baselines"]["scored_portfolio"],
        out_jsonl,
        out_manifest,
        min_size=5,
        max_size=12,
        max_inputs=3,
        min_slack=0,
        max_slack=3,
        target_count=0,
        include_expansions=True,
    )
    print(
        f"  Mined {summary['total_contracts']} unique semantic contracts across {summary['puzzles_with_contracts']}/{summary['puzzles']} scored puzzles "
        f"(S0={summary['s0_contracts']}, S1={summary['s1_contracts']}, cpu={summary['mining_cpu_seconds']:.2f}s)",
        flush=True,
    )
    return summary


def run_p2_p3_p4(
    manifest: dict,
    manifest_path: Path,
    contracts_dir: Path,
    bench_dir: Path,
    port_dir: Path,
    p2_cpu_cap: float = 280.0,
    max_contracts_per_puzzle: int = 80,
    r2_limit: int = 24,
    r3_limit: int = 6,
):
    print(f"\n=== PHASE P2: FAST EXACT SYNTHESIS R1=0.25s (cap={p2_cpu_cap}s, max_per_puzzle={max_contracts_per_puzzle}) ===", flush=True)
    scored_puz = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(open(ROOT / manifest["baselines"]["scored_puzzles"]))}
    scored_base = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(open(ROOT / manifest["baselines"]["scored_portfolio"]))}

    all_contracts = [json.loads(l) for l in (contracts_dir / "scored_contracts.jsonl").read_text().splitlines()]
    # Group by puzzle and select top max_contracts_per_puzzle per puzzle (already prioritized by A1)
    by_pid = defaultdict(list)
    for c in all_contracts:
        by_pid[c["puzzle_id"]].append(c)

    selected_r1 = []
    for pid, clist in by_pid.items():
        # Ensure balanced S0 + S1 coverage per puzzle while preserving priority
        selected_r1.extend(clist[:max_contracts_per_puzzle])

    # Global priority sort across all 97 puzzles so lowest input_count & slack run first!
    selected_r1.sort(key=lambda c: (
        c["input_count"],
        c["slack"],
        c["expansion_depth"],
        -c["shared_outputs"],
        -c["private_producers"],
        c["region_size"],
        c["puzzle_id"],
        c["contract_id"],
    ))

    # Precompute base DAG sizes
    from elf_calculator.optimizers.elf_partial import ordered, recipes
    base_dag_len = {}
    for pid, prog in scored_base.items():
        p = scored_puz[pid]
        g = recipes(p, prog)
        base_dag_len[pid] = len(ordered(p.starting_values, p.targets, g))

    r1_rows = []
    r1_tl_candidates = []
    structural_hits = []
    physical_hits = {}
    candidate_graphs_by_pid = defaultdict(list)
    cpu_used = 0.0
    st_counts = Counter()

    for idx, c in enumerate(selected_r1, start=1):
        if cpu_used >= p2_cpu_cap:
            break
        pid = c["puzzle_id"]
        puzzle = scored_puz[pid]
        inc = scored_base[pid]
        res = solve_contract(puzzle, c, budget_s=0.25, engine_mode="g8")
        integ = None
        if res["status"] == "SAT" and res["path"] is not None:
            try:
                integ = integrate_replacement(puzzle, inc, c, res["path"], s4_seconds=0.5, include_program=True)
                if integ["structural_saved"] > 0:
                    structural_hits.append((pid, c["contract_id"], integ["global_dag_before"], integ["global_dag_after"], integ["physical_before"], integ["physical_after"], integ["scheduler_winner"]))
                    # Collect live DAG for selective M2 if multiple distinct hits appear
                    if integ.get("program") is not None:
                        g_new = recipes(puzzle, integ["program"])
                        candidate_graphs_by_pid[pid].append(g_new)
                if integ["physical_saved"] > 0 and integ.get("program") is not None:
                    validate_program_g10(puzzle, integ["program"])
                    if pid not in physical_hits or len(integ["program"]) < len(physical_hits[pid]):
                        physical_hits[pid] = integ["program"]
                        print(
                            f"  *** SCORED PHYSICAL IMPROVEMENT! {pid}: {len(inc)} -> {len(integ['program'])} "
                            f"({integ['scheduler_winner']}) size={c['region_size']} in={c['input_count']} out={c['output_count']} "
                            f"slack={c['slack']} exp={c['expansion_depth']} ***",
                            flush=True,
                        )
            except Exception as exc:
                res["status"] = "ERROR"
                res["reason"] = str(exc)

        row = make_metric_row(c, res, integ, base_dag_len[pid], len(inc))
        r1_rows.append(row)
        cpu_used += row["cpu_seconds"]
        st_counts[row["status"]] += 1

        if res["status"] == "TIME_LIMIT" and res.get("checkpoint"):
            r1_tl_candidates.append((c, res))

        if idx % 250 == 0 or idx == len(selected_r1):
            print(
                f"  [P2 R1] {idx}/{len(selected_r1)} (cpu={cpu_used:.1f}s) | "
                f"SAT={st_counts['SAT']} UNSAT={st_counts['UNSAT']} TL={st_counts['TIME_LIMIT']} | "
                f"struct_hits={len(structural_hits)} phys_hits={len(physical_hits)}",
                flush=True,
            )

    with (bench_dir / "p2_r1_results.jsonl").open("w") as f:
        for r in r1_rows:
            f.write(json.dumps(r) + "\n")

    # Selective M2 if any puzzle has >= 2 distinct candidate graphs
    m2_rows = []
    for pid, graphs in candidate_graphs_by_pid.items():
        if len(graphs) >= 2:
            m2_res = selective_m2_recombine(scored_puz[pid], scored_base[pid], graphs, seconds=5.0, s4_seconds=0.5, include_program=True)
            m2_rows.append({"puzzle_id": pid, **{k: v for k, v in m2_res.items() if k != "program"}})
            if m2_res.get("physical_saved", 0) > 0 and m2_res.get("program") is not None:
                validate_program_g10(scored_puz[pid], m2_res["program"])
                if pid not in physical_hits or len(m2_res["program"]) < len(physical_hits[pid]):
                    physical_hits[pid] = m2_res["program"]
    (bench_dir / "p2_selective_m2.json").write_text(json.dumps(m2_rows, indent=2) + "\n")

    # Phase P3: Selective Promotion to R2 (1.0s) and R3 (5.0s)
    print(f"\n=== PHASE P3: SELECTIVE PROMOTION TO R2 (1.0s, top {r2_limit}) & R3 (5.0s, top {r3_limit}) ===", flush=True)
    # Prioritize TL contracts with lowest remaining slack (region_size - 1 - lower_bound), lowest input_count, diverse puzzles
    r1_tl_candidates.sort(key=lambda item: (
        item[0]["region_size"] - 1 - item[1]["lower_bound"],
        item[0]["input_count"],
        item[0]["slack"],
        -item[0]["shared_outputs"],
        item[0]["puzzle_id"],
        item[0]["contract_id"],
    ))
    promoted_r2 = []
    seen_puz = Counter()
    for c, res in r1_tl_candidates:
        if len(promoted_r2) >= r2_limit:
            break
        if seen_puz[c["puzzle_id"]] >= 2 and len(r1_tl_candidates) > r2_limit:
            continue
        seen_puz[c["puzzle_id"]] += 1
        promoted_r2.append((c, res))

    r2_rows = []
    r3_candidates = []
    for c, prev_res in promoted_r2:
        pid = c["puzzle_id"]
        puzzle = scored_puz[pid]
        inc = scored_base[pid]
        res = solve_contract(puzzle, c, budget_s=1.0, engine_mode="g8", checkpoint=prev_res.get("checkpoint"))
        integ = None
        if res["status"] == "SAT" and res["path"] is not None:
            integ = integrate_replacement(puzzle, inc, c, res["path"], s4_seconds=0.5, include_program=True)
            if integ["structural_saved"] > 0:
                structural_hits.append((pid, c["contract_id"], integ["global_dag_before"], integ["global_dag_after"], integ["physical_before"], integ["physical_after"], integ["scheduler_winner"]))
            if integ["physical_saved"] > 0 and integ.get("program") is not None:
                validate_program_g10(puzzle, integ["program"])
                if pid not in physical_hits or len(integ["program"]) < len(physical_hits[pid]):
                    physical_hits[pid] = integ["program"]
                    print(f"  *** R2 SCORED PHYSICAL IMPROVEMENT! {pid}: {len(inc)} -> {len(integ['program'])} ***", flush=True)
        row = make_metric_row(c, res, integ, base_dag_len[pid], len(inc))
        row["prior_lower_bound"] = prev_res["lower_bound"]
        row["new_lower_bound"] = res["lower_bound"]
        r2_rows.append(row)
        if res["status"] == "TIME_LIMIT" and res.get("checkpoint"):
            bound_gain = res["lower_bound"] - prev_res["lower_bound"]
            r3_candidates.append((bound_gain, c, res))

    with (bench_dir / "p3_r2_results.jsonl").open("w") as f:
        for r in r2_rows:
            f.write(json.dumps(r) + "\n")

    # Promote up to r3_limit to R3 (5.0s) prioritizing those with bound_gain > 0 + lowest remaining slack
    r3_candidates.sort(key=lambda it: (
        -it[0],
        it[1]["region_size"] - 1 - it[2]["lower_bound"],
        it[1]["input_count"],
        it[1]["contract_id"],
    ))
    r3_rows = []
    for bound_gain, c, prev_res in r3_candidates[:r3_limit]:
        pid = c["puzzle_id"]
        puzzle = scored_puz[pid]
        inc = scored_base[pid]
        res = solve_contract(puzzle, c, budget_s=5.0, engine_mode="g8", checkpoint=prev_res.get("checkpoint"))
        integ = None
        if res["status"] == "SAT" and res["path"] is not None:
            integ = integrate_replacement(puzzle, inc, c, res["path"], s4_seconds=0.5, include_program=True)
            if integ["structural_saved"] > 0:
                structural_hits.append((pid, c["contract_id"], integ["global_dag_before"], integ["global_dag_after"], integ["physical_before"], integ["physical_after"], integ["scheduler_winner"]))
            if integ["physical_saved"] > 0 and integ.get("program") is not None:
                validate_program_g10(puzzle, integ["program"])
                if pid not in physical_hits or len(integ["program"]) < len(physical_hits[pid]):
                    physical_hits[pid] = integ["program"]
                    print(f"  *** R3 SCORED PHYSICAL IMPROVEMENT! {pid}: {len(inc)} -> {len(integ['program'])} ***", flush=True)
        row = make_metric_row(c, res, integ, base_dag_len[pid], len(inc))
        row["prior_lower_bound"] = prev_res["lower_bound"]
        row["new_lower_bound"] = res["lower_bound"]
        r3_rows.append(row)

    with (bench_dir / "p3_r3_results.jsonl").open("w") as f:
        for r in r3_rows:
            f.write(json.dumps(r) + "\n")

    print(
        f"  [P3 DONE] R2={len(r2_rows)} ({dict(Counter(r['status'] for r in r2_rows))}) | "
        f"R3={len(r3_rows)} ({dict(Counter(r['status'] for r in r3_rows))}) | "
        f"total struct_hits={len(structural_hits)} phys_hits={len(physical_hits)}",
        flush=True,
    )

    # Phase P4: Independent Validation & Portfolio Consolidation
    print("\n=== PHASE P4: INDEPENDENT VALIDATION & PORTFOLIO CONSOLIDATION ===", flush=True)
    ver = consolidate_g10_portfolios(manifest_path, {"practice": {}, "scored": physical_hits}, port_dir)
    print(json.dumps(ver["datasets"], indent=2), flush=True)

    summary = {
        "total_mined_contracts": len(all_contracts),
        "r1_selected": len(selected_r1),
        "r1_evaluated": len(r1_rows),
        "r1_statuses": dict(Counter(r["status"] for r in r1_rows)),
        "r1_s0_statuses": dict(Counter(r["status"] for r in r1_rows if r["expansion_depth"] == 0)),
        "r1_s1_statuses": dict(Counter(r["status"] for r in r1_rows if r["expansion_depth"] > 0)),
        "r1_cpu_s": round(sum(r["cpu_seconds"] for r in r1_rows), 3),
        "r2_evaluated": len(r2_rows),
        "r2_statuses": dict(Counter(r["status"] for r in r2_rows)),
        "r2_cpu_s": round(sum(r["cpu_seconds"] for r in r2_rows), 3),
        "r3_evaluated": len(r3_rows),
        "r3_statuses": dict(Counter(r["status"] for r in r3_rows)),
        "r3_cpu_s": round(sum(r["cpu_seconds"] for r in r3_rows), 3),
        "structural_improvements_scored": len(structural_hits),
        "structural_hit_details": structural_hits,
        "physical_improvements_scored": len(physical_hits),
        "physical_improved_ids": sorted(physical_hits),
        "scored_total_after": ver["datasets"]["scored"]["final_total"],
        "practice_total_after": ver["datasets"]["practice"]["final_total"],
    }
    (CYCLE / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2), flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("p01", "p234", "all"), default="all")
    parser.add_argument("--p2-cpu-cap", type=float, default=280.0)
    parser.add_argument("--max-per-puzzle", type=int, default=80)
    args = parser.parse_args()

    manifest_path = CYCLE / "manifest.json"
    verify_g10_provenance(manifest_path)
    manifest = json.loads(manifest_path.read_text())

    contracts_dir = CYCLE / "contracts"
    bench_dir = CYCLE / "benchmarks"
    port_dir = CYCLE / "portfolios"
    bench_dir.mkdir(parents=True, exist_ok=True)
    port_dir.mkdir(parents=True, exist_ok=True)

    if args.phase in ("p01", "all"):
        run_p0(manifest, bench_dir)
        run_p1(manifest, contracts_dir)
    if args.phase in ("p234", "all"):
        run_p2_p3_p4(
            manifest,
            manifest_path,
            contracts_dir,
            bench_dir,
            port_dir,
            p2_cpu_cap=args.p2_cpu_cap,
            max_contracts_per_puzzle=args.max_per_puzzle,
        )


if __name__ == "__main__":
    main()
