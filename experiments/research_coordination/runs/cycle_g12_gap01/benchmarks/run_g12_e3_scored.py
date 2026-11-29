"""G12 E3 — Scored Eligible Frontier-Gap Guided Search & Targeted M2 Recombination.

Runs ONLY after E2 small-gap promotion gate is satisfied (G12+M2: 16/20 all, 9/10 holdout vs G10 0/20, G11 5/20).
Respects strict provenance (97 eligible scored IDs, 0 tkm2261), tiered CPU budgets (T1=2s -> T2=10s),
and independent validation via A5 + external validate_submission.py.
"""
from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path
from time import process_time

ROOT = Path(__file__).resolve().parents[5]
G11 = ROOT / "experiments/research_coordination/runs/cycle_g11_macro01"
G12 = Path(__file__).resolve().parents[1]

sys.path[:0] = [
    "/tmp/santa-cycle-milp",
    str(ROOT),
    str(G11 / "macro_synthesis"),
    str(G11 / "bidirectional"),
    str(G12 / "guided_search"),
    str(G12 / "recombination"),
    str(G12 / "validator"),
]

from bidirectional_engine import synthesize_bidirectional
from elf_calculator.constructors.elf_baselines import Puzzle
from guided_synthesizer import compute_subtraction_share, synthesize_ablation_variant
from macro_generator import synthesize_macro
from targeted_recombiner import recombine_and_compile
from validate_g12 import (
    audit_gap_metrics,
    audit_provenance,
    consolidate_and_verify_portfolios,
    live_dag,
    validate_program_independent,
)


def load_scored_predictions() -> dict[str, dict]:
    preds = {}
    with open(G11 / "classification/scored_predictions.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            preds[r["puzzle_id"]] = {
                "predicted_family": r["predicted_family"],
                "confidence": float(r["confidence"]),
            }
    return preds


def select_stratified_20(puzzles: dict[str, Puzzle], progs: dict[str, list], preds: dict[str, dict]) -> list[str]:
    by_fam: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for pid in puzzles:
        by_fam[preds[pid]["predicted_family"]].append((len(progs[pid]), pid))
    chosen: list[str] = []
    seen: set[str] = set()
    # Include all 3 tiny as exact controls + 4-5 per main family (shortest + medium + hard)
    for fam in ["tiny", "multiplicative", "shared", "mixed", "independent"]:
        items = sorted(by_fam[fam])
        picks = items[:3] + (items[len(items) // 2 : len(items) // 2 + 1] if len(items) > 4 else []) + (items[-1:] if len(items) > 6 else [])
        for _, pid in picks:
            if pid not in seen:
                seen.add(pid)
                chosen.append(pid)
    return chosen[:20]


def run_puzzle_g12(
    puzzle: Puzzle,
    inc_prog: list,
    fam: str,
    conf: float,
    *,
    tier: str = "T1",
    guided_budget_s: float = 2.0,
    m2_seconds: float = 4.0,
    s4_seconds: float = 0.4,
    margin: int = 5,
    seed: int = 42,
) -> tuple[dict, list | None]:
    inc_dag = live_dag(puzzle, inc_prog)
    inc_dag_len = len(inc_dag)
    inc_len = len(inc_prog)

    # 1. G12 Full Guided Search (C5: Cost + H1 Private Penalty + H2 Subtraction + H3 Compat)
    t0 = process_time()
    g_res = synthesize_ablation_variant(
        puzzle, inc_prog, variant="C5", budget_s=guided_budget_s,
        margin=margin, family=fam if conf >= 0.70 else "auto",
        max_candidates=16, seed=seed,
    )
    g_cpu = process_time() - t0
    g_cands = g_res["candidates"]

    # 2. Quick G11 complementary pool slice (0.3s each) for M2 diversity
    t1 = process_time()
    m_cands = synthesize_macro(puzzle, family=fam if conf >= 0.70 else "auto", confidence=conf, budget_s=0.3)
    b_res = synthesize_bidirectional(
        puzzle.starting_values, puzzle.targets, puzzle.value_limit,
        puzzle_id=puzzle.id, family=fam if conf >= 0.70 else "auto",
        budget_ms=300, max_candidates=4,
    )
    b_cands = b_res["candidates"] if isinstance(b_res, dict) else b_res
    g11_cpu = process_time() - t1

    best_g11_dag = min(
        [len(c["producers"]) for c in (m_cands + b_cands) if c.get("producers")],
        default=inc_dag_len,
    )
    best_g12_dag = g_res["best_dag_cost"] if g_res["best_dag_cost"] is not None else inc_dag_len

    # 3. A4 Targeted M2 MILP Recombination & S0/S1/S3/S4 Physical Compilation
    t2 = process_time()
    pool_cands = g_cands[:14] + m_cands[:2] + b_cands[:2]
    m2_res = recombine_and_compile(
        puzzle, inc_prog, pool_cands,
        max_rules=2500, m2_seconds=m2_seconds, s4_seconds=s4_seconds,
        include_program=True,
    )
    m2_cpu = process_time() - t2

    dag_after = int(m2_res["global_dag_after"])
    phys_after = int(m2_res["physical_after"])
    improved_prog = None
    if phys_after < inc_len and m2_res.get("program") is not None:
        validate_program_independent(puzzle, m2_res["program"])
        improved_prog = m2_res["program"]
    elif m2_res.get("program") is not None:
        validate_program_independent(puzzle, m2_res["program"])

    near_1_3 = sum(1 for c in g_cands if 1 <= c["structural_gap"] <= 3)
    near_le_0 = sum(1 for c in g_cands if c["structural_gap"] <= 0)

    row = {
        "puzzle_id": puzzle.id,
        "tier": tier,
        "family_predicted": fam,
        "family_confidence": round(conf, 4),
        "method": f"G12_C5+M2_{tier}",
        "candidate_hash": m2_res.get("candidate_hash"),
        "incumbent_dag_cost": inc_dag_len,
        "best_g11_dag_cost": best_g11_dag,
        "best_g12_direct_dag_cost": best_g12_dag,
        "global_dag_cost": dag_after,
        "structural_gap": dag_after - inc_dag_len,
        "physical_length": phys_after,
        "incumbent_length": inc_len,
        "physical_gap": phys_after - inc_len,
        "shared_hubs": int(g_res["best_shared_hubs"] or 0),
        "private_producers": int(g_res["best_private_producers"] or 0),
        "useful_overlap": float(g_res["best_useful_overlap"] or 0.0),
        "subtraction_share": float(g_res["best_subtraction_share"] or 0.0),
        "g12_candidates_le_0": near_le_0,
        "g12_candidates_1_to_3": near_1_3,
        "exclusive_new_producers_selected": int(m2_res.get("exclusive_new_producers_selected", 0)),
        "milp_status": m2_res.get("milp_status"),
        "milp_rules": m2_res.get("milp_rules"),
        "milp_variables": m2_res.get("milp_variables"),
        "milp_constraints": m2_res.get("milp_constraints"),
        "scheduler_winner": m2_res.get("scheduler_winner"),
        "cpu_seconds": round(g_cpu + g11_cpu + m2_cpu, 4),
        "validation_status": m2_res.get("validation_status", "valid"),
    }
    return row, improved_prog


def main() -> None:
    scored_puzzles_path = ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv"
    scored_baseline_path = G11 / "portfolios/scored.csv"

    puzzles = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(open(scored_puzzles_path))}
    progs = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(open(scored_baseline_path))}
    preds = load_scored_predictions()

    # Strict provenance check via A5
    audit_provenance(list(puzzles.keys()))

    pilot_20 = select_stratified_20(puzzles, progs, preds)
    print(f"=== G12 E3a — SCORED ELIGIBLE STRATIFIED PILOT (20 IDs, T1=2.0s) ===", flush=True)
    rows = []
    improved_scored: dict[str, list] = {}

    for pid in pilot_20:
        row, prog = run_puzzle_g12(
            puzzles[pid], progs[pid], preds[pid]["predicted_family"], preds[pid]["confidence"],
            tier="T1", guided_budget_s=2.0, m2_seconds=4.0,
        )
        rows.append(row)
        if prog is not None and row["physical_gap"] < 0:
            improved_scored[pid] = prog
        print(
            f"  {pid} ({row['family_predicted']:14s} c={row['family_confidence']:.2f}) inc={row['incumbent_length']:3d} | "
            f"G11={row['best_g11_dag_cost']:3d} G12={row['best_g12_direct_dag_cost']:3d} M2={row['global_dag_cost']:3d} "
            f"(dL={row['physical_gap']:+2d}, {row['milp_status']}, newP={row['exclusive_new_producers_selected']}, "
            f"c<=0:{row['g12_candidates_le_0']} c1-3:{row['g12_candidates_1_to_3']}) cpu={row['cpu_seconds']:.2f}s",
            flush=True,
        )

    # Check if we should expand to remaining 77 eligible scored IDs (on any structural/physical hit OR near-frontier progress!)
    any_hit = any(r["structural_gap"] < 0 or r["physical_gap"] < 0 for r in rows)
    near_progress = sum(1 for r in rows if r["g12_candidates_le_0"] > 0 or r["g12_candidates_1_to_3"] > 0)
    print(f"\nPilot E3a done: hits={len(improved_scored)}, puzzles_with_near_frontier_cands={near_progress}/20, cpu={sum(r['cpu_seconds'] for r in rows):.2f}s", flush=True)

    # Run E3b across ALL remaining 77 eligible scored IDs at T1 (1.5s guided + 2.5s M2) if we have budget and near-frontier candidates!
    # Notice from E2 that G12+M2 takes ~0.15-0.4s per puzzle, so 77 puzzles takes ~30-50s total!
    rem_ids = [pid for pid in sorted(puzzles.keys()) if pid not in set(pilot_20)]
    if any_hit or near_progress >= 10:
        print(f"\n=== G12 E3b — PROGRESSIVE EXPANSION TO REMAINING {len(rem_ids)} ELIGIBLE SCORED IDs (T1) ===", flush=True)
        for pid in rem_ids:
            row, prog = run_puzzle_g12(
                puzzles[pid], progs[pid], preds[pid]["predicted_family"], preds[pid]["confidence"],
                tier="T1_exp", guided_budget_s=1.5, m2_seconds=2.5,
            )
            rows.append(row)
            if prog is not None and row["physical_gap"] < 0:
                improved_scored[pid] = prog
                print(
                    f"  [HIT!!] {pid} ({row['family_predicted']:14s}) inc={row['incumbent_length']:3d} -> {row['physical_length']:3d} "
                    f"(dL={row['physical_gap']:+2d}, {row['milp_status']}, newP={row['exclusive_new_producers_selected']}) cpu={row['cpu_seconds']:.2f}s",
                    flush=True,
                )

    # E3c: Tier T2 (10.0s guided + 8.0s M2) on top 6 shortest non-tiny scored puzzles (highest exact-discovery chance!)
    print("\n=== G12 E3c — TIER T2 DEEP PASS (10s GUIDED + 8s M2) ON 6 SHORTEST NON-TINY SCORED ===", flush=True)
    short_6 = sorted([(len(progs[pid]), pid) for pid in puzzles if len(progs[pid]) >= 15])[:6]
    t2_rows = []
    for _, pid in short_6:
        base_prog = improved_scored.get(pid, progs[pid])
        row, prog = run_puzzle_g12(
            puzzles[pid], base_prog, preds[pid]["predicted_family"], preds[pid]["confidence"],
            tier="T2", guided_budget_s=10.0, m2_seconds=8.0, margin=6, seed=1337,
        )
        t2_rows.append(row)
        if prog is not None and len(prog) < len(progs[pid]):
            improved_scored[pid] = prog
        print(
            f"  [T2] {pid} ({row['family_predicted']:14s}) inc={row['incumbent_length']:3d} | "
            f"G12={row['best_g12_direct_dag_cost']:3d} M2={row['global_dag_cost']:3d} "
            f"(dL={row['physical_gap']:+2d}, {row['milp_status']}, newP={row['exclusive_new_producers_selected']}) cpu={row['cpu_seconds']:.2f}s",
            flush=True,
        )

    bench_dir = G12 / "benchmarks"
    rec_path = bench_dir / "e3_scored_results.jsonl"
    with rec_path.open("w", encoding="utf-8") as f:
        for r in rows + t2_rows:
            f.write(json.dumps(r) + "\n")

    audit = audit_gap_metrics(rec_path)

    # Also check if E2 small-gap discovered any practice frontier improvements!
    verif = consolidate_and_verify_portfolios(
        baseline_practice_csv=G11 / "portfolios/practice.csv",
        baseline_scored_csv=scored_baseline_path,
        improved_practice={},
        improved_scored=improved_scored,
        out_dir=G12 / "portfolios",
        practice_puzzles_csv=ROOT / "practice_puzzles.csv",
        scored_puzzles_csv=scored_puzzles_path,
    )

    e3_summary = {
        "pilot_count": len(pilot_20),
        "total_unique_scored_evaluated": len({r["puzzle_id"] for r in rows}),
        "t2_deep_count": len(t2_rows),
        "scored_structural_improvements": sum(1 for r in rows + t2_rows if r["structural_gap"] < 0),
        "scored_physical_improvements": len(improved_scored),
        "improved_scored_ids": sorted(improved_scored.keys()),
        "total_scored_saved": sum(len(progs[pid]) - len(p) for pid, p in improved_scored.items()),
        "total_e3_cpu_s": round(sum(r["cpu_seconds"] for r in rows + t2_rows), 4),
        "a5_gap_audit": audit,
        "portfolio_verification": verif,
    }
    (bench_dir / "e3_scored_summary.json").write_text(json.dumps(e3_summary, indent=2) + "\n")
    print("\n=== G12 E3 SUMMARY ===", flush=True)
    print(json.dumps({k: v for k, v in e3_summary.items() if k != "portfolio_verification"}, indent=2), flush=True)


if __name__ == "__main__":
    main()
