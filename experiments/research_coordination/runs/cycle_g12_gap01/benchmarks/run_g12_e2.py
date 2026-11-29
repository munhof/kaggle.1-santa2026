"""G12 E2 — Small-Gap Benchmark Evaluation (G10 vs G11 Macro vs G11 Bidir vs G12 Guided vs G12 Guided+M2).

Strictly isolates witnesses (`small_gap_witnesses_private.json` read ONLY post-hoc for recall/gap).
Audits all gap records with A5 (`audit_gap_metrics`) and independently replays every improved program.
"""
from __future__ import annotations

import json
import sys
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
from targeted_recombiner import compile_dag_strict, recombine_and_compile
from validate_g12 import audit_gap_metrics, live_dag, validate_program_independent


def evaluate_direct_candidates(
    puzzle: Puzzle,
    incumbent_prog: list,
    inc_dag_len: int,
    family: str,
    split: str,
    method: str,
    cands: list[dict],
    synth_cpu: float,
) -> dict:
    """Compile best direct candidate strictly (no M2) and compute Section 18 metrics."""
    inc_len = len(incumbent_prog)
    best_cand = None
    if cands:
        best_cand = min(cands, key=lambda c: len(c.get("producers", [])) if c.get("producers") else 10**9)

    if best_cand is None or not best_cand.get("producers"):
        return {
            "puzzle_id": puzzle.id,
            "split": split,
            "family_predicted": family,
            "family_confidence": 1.0,
            "method": method,
            "candidate_hash": None,
            "global_dag_cost": inc_dag_len,
            "incumbent_dag_cost": inc_dag_len,
            "structural_gap": 0,
            "physical_length": inc_len,
            "incumbent_length": inc_len,
            "physical_gap": 0,
            "shared_hubs": 0,
            "private_producers": 0,
            "useful_overlap": 0.0,
            "subtraction_share": 0.0,
            "exclusive_new_producers_selected": 0,
            "milp_status": "skipped",
            "cpu_seconds": round(synth_cpu, 4),
            "validation_status": "no_candidate",
        }

    t0 = process_time()
    g = {int(v): (str(op), int(a), int(b)) for v, op, a, b in best_cand["producers"]}
    comp = compile_dag_strict(puzzle, incumbent_prog, g, s4_seconds=0.25)
    comp_cpu = process_time() - t0

    dag_cost = len(best_cand["producers"])
    phys_len = comp["physical_length"]
    val_status = comp["validation_status"]
    if phys_len is not None and comp.get("program") is not None:
        validate_program_independent(puzzle, comp["program"])

    sh = best_cand.get("shared_hubs", 0)
    sh_cnt = len(sh) if isinstance(sh, list) else int(sh)
    priv = int(best_cand.get("private_producers", max(0, dag_cost - len(puzzle.targets) - sh_cnt)))
    ov = float(best_cand.get("useful_overlap", 0.0))

    return {
        "puzzle_id": puzzle.id,
        "split": split,
        "family_predicted": family,
        "family_confidence": 1.0,
        "method": method,
        "candidate_hash": best_cand.get("candidate_hash"),
        "global_dag_cost": dag_cost,
        "incumbent_dag_cost": inc_dag_len,
        "structural_gap": dag_cost - inc_dag_len,
        "physical_length": phys_len,
        "incumbent_length": inc_len,
        "physical_gap": (phys_len - inc_len) if phys_len is not None else None,
        "shared_hubs": sh_cnt,
        "private_producers": priv,
        "useful_overlap": ov,
        "subtraction_share": compute_subtraction_share(best_cand["producers"]),
        "exclusive_new_producers_selected": 0,
        "milp_status": "skipped",
        "cpu_seconds": round(synth_cpu + comp_cpu, 4),
        "validation_status": val_status,
    }


def main() -> None:
    sg_dir = G12 / "small_gap_benchmark"
    manifest = json.loads((sg_dir / "small_gap_manifest.json").read_text())
    inputs = json.loads((sg_dir / manifest["synthesizer_inputs_path"]).read_text())
    # Witnesses loaded ONLY for post-hoc gap/recall computation
    witnesses = json.loads((sg_dir / manifest["witnesses_path"]).read_text())

    BUDGET_S = 1.5
    rows = []
    print("=== G12 E2 — SMALL-GAP BENCHMARK EVALUATION (20 CASES, BUDGET=1.5s/METHOD) ===", flush=True)

    for case in manifest["cases"]:
        pid = case["puzzle_id"]
        fam = case["family"]
        split = case["split"]
        inp = inputs[pid]
        puzzle = Puzzle(
            id=pid,
            starting_values=inp["starting_values"],
            targets=inp["targets"],
            value_limit=inp["value_limit"],
            registers=inp["registers"],
        )
        inc_prog = inp["incumbent_longer"]
        inc_dag = live_dag(puzzle, inc_prog)
        inc_dag_len = len(inc_dag)
        w_len = witnesses[pid]["witness_len"]
        known_gap = len(inc_prog) - w_len

        # 1. G11 Macro (1.5s)
        t0 = process_time()
        m_cands = synthesize_macro(puzzle, family=fam, confidence=1.0, budget_s=BUDGET_S)
        m_cpu = process_time() - t0
        r_m = evaluate_direct_candidates(puzzle, inc_prog, inc_dag_len, fam, split, "G11_Macro", m_cands, m_cpu)

        # 2. G11 Bidirectional C++20 (1.5s)
        t0 = process_time()
        b_res = synthesize_bidirectional(
            puzzle.starting_values, puzzle.targets, puzzle.value_limit,
            puzzle_id=pid, family=fam, budget_ms=int(BUDGET_S * 1000), max_candidates=6,
        )
        b_cands = b_res["candidates"] if isinstance(b_res, dict) else b_res
        b_cpu = process_time() - t0
        r_b = evaluate_direct_candidates(puzzle, inc_prog, inc_dag_len, fam, split, "G11_Bidirectional", b_cands, b_cpu)

        # 3. G12 Guided (C5: Cost + Private Penalty + Subtraction + Compat, 1.5s)
        t0 = process_time()
        g_res = synthesize_ablation_variant(
            puzzle, inc_prog, variant="C5", budget_s=BUDGET_S, margin=4, family=fam, max_candidates=12, seed=42,
        )
        g_cpu = process_time() - t0
        g_cands = g_res["candidates"]
        r_g = evaluate_direct_candidates(puzzle, inc_prog, inc_dag_len, fam, split, "G12_Guided", g_cands, g_cpu)

        # 4. G12 Guided + M2 (recombining C5 + top G11 candidates via A4 M2 MILP)
        t0 = process_time()
        pool_cands = g_cands[:10] + m_cands[:2] + b_cands[:2]
        m2_res = recombine_and_compile(
            puzzle, inc_prog, pool_cands,
            max_rules=2500, m2_seconds=2.0, s4_seconds=0.25,
            include_program=True,
        )
        m2_cpu = process_time() - t0
        if m2_res.get("program") is not None:
            validate_program_independent(puzzle, m2_res["program"])

        m2_dag_after = int(m2_res["global_dag_after"])
        m2_dag_before = int(m2_res["global_dag_before"])
        m2_phys_after = int(m2_res["physical_after"])
        m2_phys_before = int(m2_res["physical_before"])
        r_m2 = {
            "puzzle_id": pid,
            "split": split,
            "family_predicted": fam,
            "family_confidence": 1.0,
            "method": "G12_Guided+M2",
            "candidate_hash": m2_res.get("candidate_hash"),
            "global_dag_cost": m2_dag_after,
            "incumbent_dag_cost": m2_dag_before,
            "structural_gap": m2_dag_after - m2_dag_before,
            "physical_length": m2_phys_after,
            "incumbent_length": m2_phys_before,
            "physical_gap": m2_phys_after - m2_phys_before,
            "shared_hubs": int(r_g["shared_hubs"]),
            "private_producers": int(r_g["private_producers"]),
            "useful_overlap": float(r_g["useful_overlap"]),
            "subtraction_share": float(r_g["subtraction_share"]),
            "exclusive_new_producers_selected": int(m2_res.get("exclusive_new_producers_selected", 0)),
            "milp_status": m2_res.get("milp_status"),
            "milp_rules": m2_res.get("milp_rules"),
            "milp_variables": m2_res.get("milp_variables"),
            "milp_constraints": m2_res.get("milp_constraints"),
            "cpu_seconds": round(g_cpu + m2_cpu, 4),
            "validation_status": m2_res.get("validation_status", "valid"),
        }

        for r in (r_m, r_b, r_g, r_m2):
            r["known_gap"] = known_gap
            r["witness_len"] = w_len
            rows.append(r)

        print(
            f"  {pid} ({fam:14s}/{split:11s}) inc={len(inc_prog):3d} wit={w_len:3d} gap=+{known_gap:2d} | "
            f"G11M={r_m['physical_gap']:+4d} | G11B={r_b['physical_gap']:+4d} | "
            f"G12={r_g['physical_gap']:+4d} ({r_g['cpu_seconds']:.2f}s) | "
            f"G12+M2={r_m2['physical_gap']:+4d} [{r_m2['milp_status']}, newP={r_m2['exclusive_new_producers_selected']}]",
            flush=True,
        )

    bench_dir = G12 / "benchmarks"
    bench_dir.mkdir(parents=True, exist_ok=True)
    rec_path = bench_dir / "e2_small_gap_results.jsonl"
    with rec_path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    # Audit gap metrics with A5!
    audit = audit_gap_metrics(rec_path)
    print("\nA5 E2 GAP METRICS AUDIT:", json.dumps(audit, indent=2), flush=True)

    # Aggregate summary
    def summarize(subrows: list[dict]) -> dict:
        n = len(subrows)
        if not n:
            return {}
        d_gaps = sorted(r["structural_gap"] for r in subrows)
        p_gaps = sorted(r["physical_gap"] for r in subrows if r["physical_gap"] is not None)
        imp = [r for r in subrows if r["physical_gap"] is not None and r["physical_gap"] < 0]
        saved = sum(-r["physical_gap"] for r in imp)
        tot_gap = sum(r["known_gap"] for r in subrows)
        tot_cpu = sum(r["cpu_seconds"] for r in subrows)
        return {
            "cases": n,
            "improved_cases": len(imp),
            "recall": round(len(imp) / n, 4),
            "total_saved": saved,
            "total_known_gap": tot_gap,
            "gap_recovered_pct": round(100.0 * saved / tot_gap, 2) if tot_gap else 0.0,
            "median_structural_gap": d_gaps[n // 2],
            "min_structural_gap": d_gaps[0],
            "pct_le_0": round(100.0 * sum(1 for g in d_gaps if g <= 0) / n, 1),
            "pct_1_to_3": round(100.0 * sum(1 for g in d_gaps if 1 <= g <= 3) / n, 1),
            "pct_4_to_10": round(100.0 * sum(1 for g in d_gaps if 4 <= g <= 10) / n, 1),
            "pct_gt_10": round(100.0 * sum(1 for g in d_gaps if g > 10) / n, 1),
            "mean_private_producers": round(sum(r["private_producers"] for r in subrows) / n, 2),
            "mean_shared_hubs": round(sum(r["shared_hubs"] for r in subrows) / n, 2),
            "mean_subtraction_share": round(sum(r["subtraction_share"] for r in subrows) / n, 4),
            "total_exclusive_new_producers": sum(r["exclusive_new_producers_selected"] for r in subrows),
            "total_cpu_s": round(tot_cpu, 4),
            "cpu_per_improvement_s": round(tot_cpu / len(imp), 4) if imp else None,
        }

    methods = ["G11_Macro", "G11_Bidirectional", "G12_Guided", "G12_Guided+M2"]
    summary = {
        "g10_control_recovered": 0,
        "methods_all_20": {m: summarize([r for r in rows if r["method"] == m]) for m in methods},
        "methods_holdout_10": {m: summarize([r for r in rows if r["method"] == m and r["split"] == "holdout"]) for m in methods},
        "by_family": {
            fam: {m: summarize([r for r in rows if r["method"] == m and r["family_predicted"] == fam]) for m in methods}
            for fam in manifest["families"]
        },
        "a5_audit": audit,
    }
    g11_best_imp = max(summary["methods_all_20"]["G11_Macro"]["improved_cases"], summary["methods_all_20"]["G11_Bidirectional"]["improved_cases"])
    g12_imp = summary["methods_all_20"]["G12_Guided+M2"]["improved_cases"]
    g12_holdout_imp = summary["methods_holdout_10"]["G12_Guided+M2"]["improved_cases"]
    g11_holdout_best = max(summary["methods_holdout_10"]["G11_Macro"]["improved_cases"], summary["methods_holdout_10"]["G11_Bidirectional"]["improved_cases"])
    summary["promotion_to_e3_scored"] = {
        "promoted": bool(g12_imp > g11_best_imp and g12_holdout_imp > g11_holdout_best),
        "reason": f"All-20: G10=0, G11_best={g11_best_imp}, G12+M2={g12_imp}; Holdout-10: G11_best={g11_holdout_best}, G12+M2={g12_holdout_imp}.",
    }

    (bench_dir / "e2_small_gap_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print("\n=== E2 ALL-20 SUMMARY ===", flush=True)
    print(json.dumps(summary["methods_all_20"], indent=2), flush=True)
    print("\n=== E2 HOLDOUT-10 SUMMARY ===", flush=True)
    print(json.dumps(summary["methods_holdout_10"], indent=2), flush=True)
    print("PROMOTION:", json.dumps(summary["promotion_to_e3_scored"], indent=2), flush=True)


if __name__ == "__main__":
    main()
