"""E2 Benchmark Evaluation: A2 (Macro), A3 (Bidirectional C++20), and A2+A3+A4 vs G10 Control.

Strictly respects witness isolation: synthesizers (A2, A3) and integrator (A4) NEVER receive
`e2_witnesses_private.json`. Witness lengths are read only in the post-hoc scoring step.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path
from time import process_time

ROOT = Path(__file__).resolve().parents[5]
G11 = Path(__file__).resolve().parents[1]

sys.path[:0] = [
    str(ROOT),
    str(G11 / "macro_synthesis"),
    str(G11 / "bidirectional"),
    str(G11 / "integration"),
    str(G11 / "validator"),
]

from bidirectional_engine import synthesize_bidirectional
from circuit_integrator import integrate_candidates
from elf_calculator.constructors.elf_baselines import Puzzle
from macro_generator import synthesize_macro
from validate_g11 import validate_program_independent


def evaluate_engine_on_case(
    puzzle: Puzzle,
    incumbent_prog: list,
    family: str,
    method_name: str,
    candidates: list[dict],
    synth_cpu_s: float,
    *,
    use_m2: bool = False,
    m2_seconds: float = 2.0,
    s4_seconds: float = 0.25,
) -> dict:
    t0 = process_time()
    cand_dags = [c["producers"] for c in candidates if c.get("producers")]
    integ = integrate_candidates(
        puzzle,
        incumbent_prog,
        cand_dags,
        use_m2=use_m2,
        m2_seconds=m2_seconds,
        s4_seconds=s4_seconds,
        include_program=True,
    )
    integ_cpu_s = process_time() - t0
    val_status = "valid"
    if integ["program"] is not None:
        validate_program_independent(puzzle, integ["program"])
    else:
        val_status = "no_improvement"

    best_hubs = 0
    if candidates:
        best_hubs = max(
            (len(c["shared_hubs"]) if isinstance(c.get("shared_hubs"), list) else int(c.get("shared_hubs", 0)))
            for c in candidates
        )

    return {
        "puzzle_id": puzzle.id,
        "method": method_name,
        "family": family,
        "candidate_count": len(cand_dags),
        "candidate_hash": integ.get("candidate_hash"),
        "target_count": len(puzzle.targets),
        "shared_hubs": best_hubs,
        "new_hubs_selected": int(integ.get("new_hubs_selected", 0)),
        "global_dag_before": int(integ["global_dag_before"]),
        "global_dag_after": int(integ["global_dag_after"]),
        "global_dag_cost": int(integ["global_dag_after"]),
        "physical_before": int(integ["physical_before"]),
        "physical_length": int(integ["physical_after"]),
        "structural_saved": int(integ["structural_saved"]),
        "physical_saved": int(integ["physical_saved"]),
        "scheduler_winner": integ.get("scheduler_winner"),
        "m2_invoked": bool(integ.get("m2_invoked", False)),
        "m2_status": integ.get("m2_status"),
        "synth_cpu_s": round(synth_cpu_s, 4),
        "integ_cpu_s": round(integ_cpu_s, 4),
        "cpu_seconds": round(synth_cpu_s + integ_cpu_s, 4),
        "status": "IMPROVED" if integ["physical_saved"] > 0 else ("STRUCTURAL_ONLY" if integ["structural_saved"] > 0 else "NO_IMPROVEMENT"),
        "validation_status": val_status,
    }


def main() -> None:
    bench_dir = G11 / "benchmarks"
    manifest = json.loads((bench_dir / "e2_benchmark_manifest.json").read_text())
    inputs = json.loads((bench_dir / manifest["synthesizer_inputs_path"]).read_text())
    # Post-hoc scoring only (never passed to synthesizers/integrator)
    witnesses = json.loads((bench_dir / manifest["witnesses_path"]).read_text())

    all_rows = []
    print("=== RUNNING E2 BENCHMARK EVALUATION (20 CASES, 5 FAMILIES) ===", flush=True)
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

        # 1. A2 Macro Synthesis
        t0 = process_time()
        a2_cands = synthesize_macro(puzzle, family=fam, confidence=1.0, budget_s=0.45)
        a2_cpu = process_time() - t0
        r_a2 = evaluate_engine_on_case(puzzle, inc_prog, fam, "A2_macro", a2_cands, a2_cpu, use_m2=False)
        r_a2["split"] = split

        # 2. A3 Bidirectional C++20
        t0 = process_time()
        a3_res = synthesize_bidirectional(
            puzzle.starting_values,
            puzzle.targets,
            puzzle.value_limit,
            puzzle_id=pid,
            family=fam,
            budget_ms=450,
            max_candidates=5,
        )
        a3_cands = a3_res["candidates"] if isinstance(a3_res, dict) else a3_res
        a3_cpu = process_time() - t0
        r_a3 = evaluate_engine_on_case(puzzle, inc_prog, fam, "A3_bidirectional", a3_cands, a3_cpu, use_m2=False)
        r_a3["split"] = split

        # 3. Combined A2 + A3 + A4 (with M2 recombination)
        comb_cands = a2_cands[:3] + a3_cands[:3]
        r_comb = evaluate_engine_on_case(
            puzzle,
            inc_prog,
            fam,
            "A2+A3_combined",
            comb_cands,
            a2_cpu + a3_cpu,
            use_m2=True,
            m2_seconds=2.0,
        )
        r_comb["split"] = split

        # Post-hoc gap comparison (witnesses used ONLY here for evaluation)
        w_len = witnesses[pid]["witness_len"]
        known_gap = len(inc_prog) - w_len
        for r in (r_a2, r_a3, r_comb):
            r["witness_len"] = w_len
            r["known_gap"] = known_gap
            r["gap_recovered_pct"] = round(100.0 * r["physical_saved"] / known_gap, 2) if known_gap > 0 else 0.0
            all_rows.append(r)

        print(
            f"  {pid} ({fam:14s}/{split:11s}) inc={len(inc_prog):4d} wit={w_len:3d} gap={known_gap:4d} | "
            f"G10=0 | A2=-{r_a2['physical_saved']:4d} ({r_a2['gap_recovered_pct']:5.1f}%, {r_a2['cpu_seconds']:.2f}s) | "
            f"A3=-{r_a3['physical_saved']:4d} ({r_a3['gap_recovered_pct']:5.1f}%, {r_a3['cpu_seconds']:.2f}s) | "
            f"Comb=-{r_comb['physical_saved']:4d} ({r_comb['gap_recovered_pct']:5.1f}%, {r_comb['cpu_seconds']:.2f}s)",
            flush=True,
        )

    # Write results jsonl
    results_path = bench_dir / "e2_results.jsonl"
    with results_path.open("w", encoding="utf-8") as f:
        for r in all_rows:
            f.write(json.dumps(r) + "\n")

    # Aggregate summary by method, family, split
    summary = {
        "benchmark_id": manifest["benchmark_id"],
        "total_cases": manifest["total_cases"],
        "g10_control": manifest["g10_control_protocol"],
        "methods": {},
        "by_family": {},
        "by_split": {},
    }
    for method in ["A2_macro", "A3_bidirectional", "A2+A3_combined"]:
        mrows = [r for r in all_rows if r["method"] == method]
        imp = [r for r in mrows if r["physical_saved"] > 0]
        total_saved = sum(r["physical_saved"] for r in mrows)
        total_gap = sum(r["known_gap"] for r in mrows)
        total_cpu = sum(r["cpu_seconds"] for r in mrows)
        summary["methods"][method] = {
            "cases": len(mrows),
            "improved_cases": len(imp),
            "recall_any_improvement": round(len(imp) / len(mrows), 4),
            "recall_ge_50pct_gap": round(sum(1 for r in mrows if r["gap_recovered_pct"] >= 50.0) / len(mrows), 4),
            "total_physical_saved": total_saved,
            "total_known_gap": total_gap,
            "overall_gap_recovered_pct": round(100.0 * total_saved / total_gap, 2) if total_gap else 0.0,
            "mean_gap_recovered_pct": round(sum(r["gap_recovered_pct"] for r in mrows) / len(mrows), 2),
            "total_cpu_s": round(total_cpu, 4),
            "cpu_per_improvement_s": round(total_cpu / len(imp), 4) if imp else None,
            "valid_physical_programs": sum(1 for r in mrows if r["validation_status"] == "valid"),
        }

    for fam in manifest["families"]:
        summary["by_family"][fam] = {}
        for method in ["A2_macro", "A3_bidirectional", "A2+A3_combined"]:
            frows = [r for r in all_rows if r["method"] == method and r["family"] == fam]
            imp = sum(1 for r in frows if r["physical_saved"] > 0)
            saved = sum(r["physical_saved"] for r in frows)
            gap = sum(r["known_gap"] for r in frows)
            summary["by_family"][fam][method] = {
                "improved": imp,
                "total": len(frows),
                "physical_saved": saved,
                "gap_recovered_pct": round(100.0 * saved / gap, 2) if gap else 0.0,
            }

    for sp in ["dev", "calibration", "holdout"]:
        summary["by_split"][sp] = {}
        for method in ["A2_macro", "A3_bidirectional", "A2+A3_combined"]:
            srows = [r for r in all_rows if r["method"] == method and r["split"] == sp]
            imp = sum(1 for r in srows if r["physical_saved"] > 0)
            saved = sum(r["physical_saved"] for r in srows)
            gap = sum(r["known_gap"] for r in srows)
            summary["by_split"][sp][method] = {
                "improved": imp,
                "total": len(srows),
                "physical_saved": saved,
                "gap_recovered_pct": round(100.0 * saved / gap, 2) if gap else 0.0,
            }

    # Promotion gate check
    a2_imp = summary["methods"]["A2_macro"]["improved_cases"]
    a3_imp = summary["methods"]["A3_bidirectional"]["improved_cases"]
    holdout_comb = summary["by_split"]["holdout"]["A2+A3_combined"]["improved"]
    summary["promotion_to_e3_scored"] = {
        "promoted": bool((a2_imp > 0 or a3_imp > 0) and holdout_comb > 0),
        "reason": (
            f"G10 recovered 0/{manifest['total_cases']} cases; "
            f"A2 improved {a2_imp}/{manifest['total_cases']}, "
            f"A3 improved {a3_imp}/{manifest['total_cases']}, "
            f"holdout combined improved {holdout_comb}/10."
        ),
    }

    sum_path = bench_dir / "e2_summary.json"
    sum_path.write_text(json.dumps(summary, indent=2) + "\n")
    print("\n=== E2 SUMMARY ===", flush=True)
    print(json.dumps(summary["methods"], indent=2), flush=True)
    print("Promotion:", json.dumps(summary["promotion_to_e3_scored"], indent=2), flush=True)


if __name__ == "__main__":
    main()
