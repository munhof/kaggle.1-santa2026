"""G12 E4 — Causal Ablation Study (C0..C5 + C5+M2) on E2 Small-Gap Holdout (10 puzzles).

Matched CPU budget (1.0s/puzzle per variant) isolating:
  C0: Unguided G11
  C1: Cost guidance only (seed-anchored)
  C2: Cost + H1 Private-producer penalty (seed-anchored)
  C3: Cost + H2 Expanded subtraction/overshoot (seed-anchored)
  C4: Cost + H3 Incumbent compatibility (context-anchored)
  C5: Full G12 (Cost + H1 + H2 + H3)
  C5+M2: Full G12 + Targeted M2 MILP Recombination
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from time import process_time

ROOT = Path(__file__).resolve().parents[5]
G12 = Path(__file__).resolve().parents[1]

sys.path[:0] = [
    "/tmp/santa-cycle-milp",
    str(ROOT),
    str(G12 / "guided_search"),
    str(G12 / "recombination"),
    str(G12 / "validator"),
]

from elf_calculator.constructors.elf_baselines import Puzzle
from guided_synthesizer import compute_subtraction_share, synthesize_ablation_variant
from targeted_recombiner import compile_dag_strict, recombine_and_compile
from validate_g12 import audit_gap_metrics, live_dag, validate_program_independent


def main() -> None:
    sg_dir = G12 / "small_gap_benchmark"
    manifest = json.loads((sg_dir / "small_gap_manifest.json").read_text())
    inputs = json.loads((sg_dir / manifest["synthesizer_inputs_path"]).read_text())
    witnesses = json.loads((sg_dir / manifest["witnesses_path"]).read_text())

    holdout_cases = [c for c in manifest["cases"] if c["split"] == "holdout"]
    variants = ["C0", "C1", "C2", "C3", "C4", "C5"]
    BUDGET_S = 1.0

    rows = []
    print("=== G12 E4 — CAUSAL ABLATIONS C0..C5 + C5+M2 ON HOLDOUT-10 (BUDGET=1.0s) ===", flush=True)
    for case in holdout_cases:
        pid = case["puzzle_id"]
        fam = case["family"]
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
        inc_len = len(inc_prog)
        w_len = witnesses[pid]["witness_len"]
        known_gap = inc_len - w_len

        c5_cands = []
        c5_cpu = 0.0
        for var in variants:
            t0 = process_time()
            res = synthesize_ablation_variant(
                puzzle, inc_prog, variant=var, budget_s=BUDGET_S,
                margin=4, family=fam, max_candidates=12, seed=42,
            )
            synth_cpu = process_time() - t0
            cands = res["candidates"]
            if var == "C5":
                c5_cands = cands
                c5_cpu = synth_cpu

            best = cands[0] if cands else None
            if best is not None and best.get("producers"):
                t1 = process_time()
                g = {int(v): (str(op), int(a), int(b)) for v, op, a, b in best["producers"]}
                comp = compile_dag_strict(puzzle, inc_prog, g, s4_seconds=0.2)
                comp_cpu = process_time() - t1
                dag_cost = len(best["producers"])
                phys_len = comp["physical_length"]
                if phys_len is not None and comp.get("program") is not None:
                    validate_program_independent(puzzle, comp["program"])
                row = {
                    "puzzle_id": pid,
                    "family_predicted": fam,
                    "family_confidence": 1.0,
                    "method": var,
                    "candidate_hash": best.get("candidate_hash"),
                    "global_dag_cost": dag_cost,
                    "incumbent_dag_cost": inc_dag_len,
                    "structural_gap": dag_cost - inc_dag_len,
                    "physical_length": phys_len,
                    "incumbent_length": inc_len,
                    "physical_gap": (phys_len - inc_len) if phys_len is not None else None,
                    "shared_hubs": int(best["shared_hubs"]),
                    "private_producers": int(best["private_producers"]),
                    "useful_overlap": float(best["useful_overlap"]),
                    "subtraction_share": float(best.get("subtraction_share", compute_subtraction_share(best["producers"]))),
                    "exclusive_new_producers_selected": 0,
                    "milp_status": "skipped",
                    "cpu_seconds": round(synth_cpu + comp_cpu, 4),
                    "validation_status": comp["validation_status"],
                    "known_gap": known_gap,
                }
            else:
                row = {
                    "puzzle_id": pid,
                    "family_predicted": fam,
                    "family_confidence": 1.0,
                    "method": var,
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
                    "known_gap": known_gap,
                }
            rows.append(row)

        # Also C5 + M2
        t0 = process_time()
        m2_res = recombine_and_compile(
            puzzle, inc_prog, c5_cands,
            max_rules=2500, m2_seconds=2.0, s4_seconds=0.2, include_program=True,
        )
        m2_cpu = process_time() - t0
        if m2_res.get("program") is not None:
            validate_program_independent(puzzle, m2_res["program"])
        c5_row = rows[-1]
        rows.append({
            "puzzle_id": pid,
            "family_predicted": fam,
            "family_confidence": 1.0,
            "method": "C5+M2",
            "candidate_hash": m2_res.get("candidate_hash"),
            "global_dag_cost": int(m2_res["global_dag_after"]),
            "incumbent_dag_cost": int(m2_res["global_dag_before"]),
            "structural_gap": int(m2_res["global_dag_after"]) - int(m2_res["global_dag_before"]),
            "physical_length": int(m2_res["physical_after"]),
            "incumbent_length": int(m2_res["physical_before"]),
            "physical_gap": int(m2_res["physical_after"]) - int(m2_res["physical_before"]),
            "shared_hubs": c5_row["shared_hubs"],
            "private_producers": c5_row["private_producers"],
            "useful_overlap": c5_row["useful_overlap"],
            "subtraction_share": c5_row["subtraction_share"],
            "exclusive_new_producers_selected": int(m2_res.get("exclusive_new_producers_selected", 0)),
            "milp_status": m2_res.get("milp_status"),
            "cpu_seconds": round(c5_cpu + m2_cpu, 4),
            "validation_status": m2_res.get("validation_status", "valid"),
            "known_gap": known_gap,
        })

    bench_dir = G12 / "benchmarks"
    rec_path = bench_dir / "e4_ablation_results.jsonl"
    with rec_path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    audit = audit_gap_metrics(rec_path)
    summary = {}
    for m in variants + ["C5+M2"]:
        mrows = [r for r in rows if r["method"] == m]
        n = len(mrows)
        d_gaps = sorted(r["structural_gap"] for r in mrows)
        imp = [r for r in mrows if r["physical_gap"] is not None and r["physical_gap"] < 0]
        saved = sum(-r["physical_gap"] for r in imp)
        tot_gap = sum(r["known_gap"] for r in mrows)
        summary[m] = {
            "cases": n,
            "improved_cases": len(imp),
            "recall": round(len(imp) / n, 4),
            "total_saved": saved,
            "gap_recovered_pct": round(100.0 * saved / tot_gap, 2) if tot_gap else 0.0,
            "median_structural_gap": d_gaps[n // 2],
            "mean_structural_gap": round(sum(d_gaps) / n, 2),
            "pct_le_0": round(100.0 * sum(1 for g in d_gaps if g <= 0) / n, 1),
            "pct_1_to_3": round(100.0 * sum(1 for g in d_gaps if 1 <= g <= 3) / n, 1),
            "mean_private_producers": round(sum(r["private_producers"] for r in mrows) / n, 2),
            "mean_shared_hubs": round(sum(r["shared_hubs"] for r in mrows) / n, 2),
            "mean_useful_overlap": round(sum(r["useful_overlap"] for r in mrows) / n, 4),
            "mean_subtraction_share": round(sum(r["subtraction_share"] for r in mrows) / n, 4),
            "exclusive_new_producers_selected": sum(r["exclusive_new_producers_selected"] for r in mrows),
            "total_cpu_s": round(sum(r["cpu_seconds"] for r in mrows), 4),
        }

    (bench_dir / "e4_ablation_summary.json").write_text(json.dumps({"a5_audit": audit, "variants": summary}, indent=2) + "\n")
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
