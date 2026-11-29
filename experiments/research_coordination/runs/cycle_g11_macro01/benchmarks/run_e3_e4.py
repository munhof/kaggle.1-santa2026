"""E3 (Scored Eligible Evaluation) & E4 (Ablation Study) Runner for G11.

Strictly respects provenance (97 eligible scored IDs, 0 tkm2261), frozen baselines,
matched CPU budgets for E4 ablation, and independent validation via A5.
"""
from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path
from time import process_time

ROOT = Path(__file__).resolve().parents[5]
G11 = Path(__file__).resolve().parents[1]
G10 = ROOT / "experiments" / "research_coordination" / "runs" / "cycle_g10_scaffold01"

sys.path[:0] = [
    str(ROOT),
    str(G11 / "classification"),
    str(G11 / "macro_synthesis"),
    str(G11 / "bidirectional"),
    str(G11 / "integration"),
    str(G11 / "validator"),
]

from bidirectional_engine import synthesize_bidirectional
from circuit_integrator import integrate_candidates
from elf_calculator.constructors.elf_baselines import Puzzle
from macro_generator import synthesize_macro
from validate_g11 import audit_provenance, consolidate_and_verify_portfolios, validate_program_independent


def load_scored_predictions() -> dict[str, dict]:
    preds = {}
    with open(G11 / "classification" / "scored_predictions.csv", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            probs = {
                "independent": float(row["p_independent"]),
                "shared": float(row["p_shared"]),
                "mixed": float(row["p_mixed"]),
                "multiplicative": float(row["p_multiplicative"]),
                "tiny": float(row["p_tiny"]),
            }
            preds[row["puzzle_id"]] = {
                "predicted_family": row["predicted_family"],
                "probs": probs,
                "confidence": float(row["confidence"]),
                "margin": float(row["margin"]),
                "model_hash": row["model_hash"],
                "feature_hash": row["feature_hash"],
            }
    return preds


def select_e3_pilot(puzzles: dict[str, Puzzle], progs: dict[str, list], preds: dict[str, dict]) -> list[str]:
    """Select a stratified 18-puzzle pilot across predicted families, lengths, and uncertainty."""
    by_fam: dict[str, list[tuple[int, float, str]]] = defaultdict(list)
    uncertain = []
    for pid, p in puzzles.items():
        pr = preds[pid]
        plen = len(progs[pid])
        by_fam[pr["predicted_family"]].append((plen, pr["confidence"], pid))
        if pr["confidence"] < 0.70:
            uncertain.append((plen, pr["confidence"], pid))

    chosen: list[str] = []
    seen: set[str] = set()

    def add(pid: str) -> None:
        if pid not in seen:
            seen.add(pid)
            chosen.append(pid)

    # 1. Include all tiny (exact controls)
    for _, _, pid in sorted(by_fam["tiny"]):
        add(pid)

    # 2. For each main family, pick 2 shortest (high deep-reconstruction potential) + 1 medium/hard costly incumbent
    for fam in ["independent", "shared", "mixed", "multiplicative"]:
        items = sorted(by_fam[fam], key=lambda x: x[0])
        if len(items) >= 2:
            add(items[0][2])
            add(items[1][2])
        if len(items) >= 4:
            add(items[len(items) // 2][2])

    # 3. Ensure at least 3 uncertain cases (confidence < 0.70) for multi-strategy testing
    for _, _, pid in sorted(uncertain)[:3]:
        add(pid)

    return chosen[:18]


def run_single_scored(
    puzzle: Puzzle,
    incumbent: list,
    pred: dict,
    *,
    a2_budget_s: float = 0.8,
    a3_budget_ms: int = 800,
    m2_seconds: float = 3.0,
    s4_seconds: float = 0.4,
) -> tuple[dict, list | None]:
    fam = pred["predicted_family"]
    conf = pred["confidence"]
    probs = pred["probs"]

    # A2 macro synthesis (family-aware; auto multi-strategy if conf < 0.70)
    t0 = process_time()
    a2_cands = synthesize_macro(
        puzzle,
        family=fam,
        family_probs=probs,
        confidence=conf,
        budget_s=a2_budget_s,
    )
    a2_cpu = process_time() - t0

    # A3 bidirectional synthesis C++20
    t0 = process_time()
    a3_mode = fam if conf >= 0.70 else "auto"
    a3_res = synthesize_bidirectional(
        puzzle.starting_values,
        puzzle.targets,
        puzzle.value_limit,
        puzzle_id=puzzle.id,
        family=a3_mode,
        budget_ms=a3_budget_ms,
        max_candidates=6,
    )
    a3_cands = a3_res["candidates"] if isinstance(a3_res, dict) else a3_res
    a3_cpu = process_time() - t0

    # A4 global circuit integration + selective M2 MILP recombination
    t0 = process_time()
    all_cands = a2_cands[:4] + a3_cands[:4]
    cand_dags = [c["producers"] for c in all_cands if c.get("producers")]
    integ = integrate_candidates(
        puzzle,
        incumbent,
        cand_dags,
        use_m2=True,
        m2_seconds=m2_seconds,
        s4_seconds=s4_seconds,
        include_program=True,
    )
    integ_cpu = process_time() - t0

    best_a2_dag = min((c["global_dag_cost"] for c in a2_cands), default=None)
    best_a3_dag = min((c["global_dag_cost"] for c in a3_cands), default=None)
    best_hubs = max(
        (
            len(c["shared_hubs"]) if isinstance(c.get("shared_hubs"), list) else int(c.get("shared_hubs", 0))
            for c in all_cands
        ),
        default=0,
    )

    improved_prog = None
    val_status = "no_improvement"
    if integ["physical_saved"] > 0 and integ["program"] is not None:
        validate_program_independent(puzzle, integ["program"])
        improved_prog = integ["program"]
        val_status = "valid"
    elif integ["program"] is not None:
        validate_program_independent(puzzle, integ["program"])
        val_status = "valid"

    row = {
        "puzzle_id": puzzle.id,
        "method": "G11_macro+bidir+M2",
        "family": fam,
        "confidence": round(conf, 4),
        "uncertain_multistrategy": conf < 0.70,
        "candidate_hash": integ.get("candidate_hash"),
        "target_count": len(puzzle.targets),
        "shared_hubs": best_hubs,
        "new_hubs_selected": int(integ.get("new_hubs_selected", 0)),
        "incumbent_dag_cost": int(integ["global_dag_before"]),
        "best_a2_dag_cost": best_a2_dag,
        "best_a3_dag_cost": best_a3_dag,
        "global_dag_cost": int(integ["global_dag_after"]),
        "physical_before": int(integ["physical_before"]),
        "physical_length": int(integ["physical_after"]),
        "structural_saved": int(integ["structural_saved"]),
        "physical_saved": int(integ["physical_saved"]),
        "m2_invoked": bool(integ.get("m2_invoked", False)),
        "m2_status": integ.get("m2_status"),
        "scheduler_winner": integ.get("scheduler_winner"),
        "a2_cpu_s": round(a2_cpu, 4),
        "a3_cpu_s": round(a3_cpu, 4),
        "integ_cpu_s": round(integ_cpu, 4),
        "cpu_seconds": round(a2_cpu + a3_cpu + integ_cpu, 4),
        "status": "IMPROVED" if integ["physical_saved"] > 0 else ("STRUCTURAL_ONLY" if integ["structural_saved"] > 0 else "NO_IMPROVEMENT"),
        "validation_status": val_status,
    }
    return row, improved_prog


def run_e3() -> dict:
    print("\n=== E3 — SCORED ELIGIBLE EVALUATION (STRATIFIED PILOT + PROGRESSIVE CHECK) ===", flush=True)
    scored_puzzles_path = ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv"
    scored_baseline_path = G10 / "portfolios/scored.csv"

    puzzles = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(open(scored_puzzles_path))}
    progs = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(open(scored_baseline_path))}
    preds = load_scored_predictions()

    # Provenance check via A5
    audit_provenance(list(puzzles.keys()))

    pilot_ids = select_e3_pilot(puzzles, progs, preds)
    print(f"Selected {len(pilot_ids)} stratified scored pilot IDs:", pilot_ids, flush=True)

    rows = []
    improved_scored: dict[str, list] = {}
    for pid in pilot_ids:
        row, prog = run_single_scored(puzzles[pid], progs[pid], preds[pid])
        rows.append(row)
        if prog is not None and row["physical_saved"] > 0:
            improved_scored[pid] = prog
        print(
            f"  {pid} (pred={row['family']:14s} c={row['confidence']:.2f}) inc={row['physical_before']:3d} | "
            f"A2={str(row['best_a2_dag_cost']):>4s} A3={str(row['best_a3_dag_cost']):>4s} M2={row['global_dag_cost']:3d} ({row['m2_status']}) | "
            f"saved={row['physical_saved']} cpu={row['cpu_seconds']:.2f}s",
            flush=True,
        )

    # Check if we should expand progressively:
    # If any structural or physical hit in pilot, expand to remaining 79;
    # Else run a targeted deep pass (budget 2.0s A2 + 2.0s A3 + 5.0s M2) on the 6 shortest non-tiny scored puzzles
    # (where ab initio synthesis is closest to incumbent) to map the exact progress curve!
    any_hit = any(r["structural_saved"] > 0 or r["physical_saved"] > 0 for r in rows)
    deep_rows = []
    if any_hit:
        print("\n=== E3b — PROGRESSIVE EXPANSION TO REMAINING ELIGIBLE SCORED IDs ===", flush=True)
        rem_ids = [pid for pid in sorted(puzzles.keys()) if pid not in set(pilot_ids)]
        for pid in rem_ids:
            row, prog = run_single_scored(puzzles[pid], progs[pid], preds[pid], a2_budget_s=0.5, a3_budget_ms=500, m2_seconds=2.0)
            rows.append(row)
            if prog is not None and row["physical_saved"] > 0:
                improved_scored[pid] = prog
    else:
        print("\n=== E3b — PROGRESS CURVE DEEP PASS ON 6 SHORTEST NON-TINY SCORED PUZZLES ===", flush=True)
        short_non_tiny = sorted(
            [(len(progs[pid]), pid) for pid in puzzles if len(progs[pid]) >= 15],
            key=lambda x: x[0],
        )[:6]
        for _, pid in short_non_tiny:
            row, prog = run_single_scored(
                puzzles[pid],
                progs[pid],
                preds[pid],
                a2_budget_s=2.0,
                a3_budget_ms=2000,
                m2_seconds=5.0,
            )
            row["method"] = "G11_deep_macro+bidir+M2"
            deep_rows.append(row)
            if prog is not None and row["physical_saved"] > 0:
                improved_scored[pid] = prog
            print(
                f"  [DEEP] {pid} (pred={row['family']:14s}) inc={row['physical_before']:3d} | "
                f"A2={str(row['best_a2_dag_cost']):>4s} A3={str(row['best_a3_dag_cost']):>4s} M2={row['global_dag_cost']:3d} ({row['m2_status']}) | "
                f"saved={row['physical_saved']} cpu={row['cpu_seconds']:.2f}s",
                flush=True,
            )

    bench_dir = G11 / "benchmarks"
    with (bench_dir / "e3_scored_results.jsonl").open("w", encoding="utf-8") as f:
        for r in rows + deep_rows:
            f.write(json.dumps(r) + "\n")

    # Consolidate portfolios via A5 (even if 0 scored improvements, guarantees verified non-regression!)
    verif = consolidate_and_verify_portfolios(
        baseline_practice_csv=G10 / "portfolios/practice.csv",
        baseline_scored_csv=scored_baseline_path,
        improved_practice={},
        improved_scored=improved_scored,
        out_dir=G11 / "portfolios",
        practice_puzzles_csv=ROOT / "practice_puzzles.csv",
        scored_puzzles_csv=scored_puzzles_path,
    )

    e3_summary = {
        "pilot_count": len(pilot_ids),
        "deep_pass_count": len(deep_rows),
        "total_evaluated_rows": len(rows) + len(deep_rows),
        "expanded_to_all_97": any_hit,
        "scored_structural_improvements": sum(1 for r in rows + deep_rows if r["structural_saved"] > 0),
        "scored_physical_improvements": len(improved_scored),
        "total_physical_saved": sum(r["physical_saved"] for r in rows + deep_rows),
        "total_e3_cpu_s": round(sum(r["cpu_seconds"] for r in rows + deep_rows), 4),
        "portfolio_verification": verif,
    }
    (bench_dir / "e3_summary.json").write_text(json.dumps(e3_summary, indent=2) + "\n")
    print("E3 summary:", json.dumps({k: v for k, v in e3_summary.items() if k != "portfolio_verification"}, indent=2), flush=True)
    return e3_summary


def run_e4_ablation() -> dict:
    """E4 Ablation on E2 holdout (10 puzzles, 2/family) under matched CPU budget (0.40s/puzzle)."""
    print("\n=== E4 — ABLATION STUDY ON E2 HOLDOUT (10 PUZZLES, MATCHED CPU = 0.40s) ===", flush=True)
    bench_dir = G11 / "benchmarks"
    manifest = json.loads((bench_dir / "e2_benchmark_manifest.json").read_text())
    inputs = json.loads((bench_dir / manifest["synthesizer_inputs_path"]).read_text())
    witnesses = json.loads((bench_dir / manifest["witnesses_path"]).read_text())

    # Use A1's trained classifier to predict family on holdout (or family label? Note: E2 holdout is from practice,
    # so we load A1's OOF/model prediction to keep it realistic; let's check cv_results or use model_artifact).
    # Even cleaner: load A1's model_artifact and features.py to predict families cleanly on E2 holdout!
    from features import extract_feature_matrix
    import numpy as np

    model_art = json.loads((G11 / "classification" / "model_artifact.json").read_text())
    holdout_ids = manifest["splits"]["holdout"]

    classes = model_art["families"]
    params = model_art["parameters"]
    mean = np.array(params["mean"], dtype=float)
    std = np.array(params["scale"], dtype=float)
    W = np.array(params["W"], dtype=float)
    b = np.array(params["b"], dtype=float)

    def predict_family(puzzle: Puzzle) -> tuple[str, dict[str, float], float]:
        row = {
            "id": puzzle.id,
            "starting_values": puzzle.starting_values,
            "targets": puzzle.targets,
            "value_limit": puzzle.value_limit,
            "registers": puzzle.registers,
        }
        X, _, _ = extract_feature_matrix([row])
        Xs = (X - mean) / np.where(std == 0, 1.0, std)
        logits = Xs @ W + b
        logits -= logits.max(axis=1, keepdims=True)
        exps = np.exp(logits)
        probs_arr = (exps / exps.sum(axis=1, keepdims=True))[0]
        probs = {c: float(p) for c, p in zip(classes, probs_arr)}
        best_c = max(probs, key=probs.get)
        return best_c, probs, probs[best_c]

    configs = [
        "macro_blind",
        "macro_family_aware",
        "bidir_blind",
        "bidir_family_aware",
        "combined_blind",
        "combined_family_aware",
    ]
    ablation_rows = []
    for pid in holdout_ids:
        inp = inputs[pid]
        puzzle = Puzzle(
            id=pid,
            starting_values=inp["starting_values"],
            targets=inp["targets"],
            value_limit=inp["value_limit"],
            registers=inp["registers"],
        )
        inc_prog = inp["incumbent_longer"]
        true_fam = inp["family"]
        pred_fam, pred_probs, pred_conf = predict_family(puzzle)
        w_len = witnesses[pid]["witness_len"]
        known_gap = len(inc_prog) - w_len

        for cfg in configs:
            t0 = process_time()
            cands = []
            if cfg == "macro_blind":
                cands = synthesize_macro(puzzle, family="auto", confidence=0.0, budget_s=0.40, strategies=["all"])
            elif cfg == "macro_family_aware":
                cands = synthesize_macro(puzzle, family=pred_fam, family_probs=pred_probs, confidence=pred_conf, budget_s=0.40)
            elif cfg == "bidir_blind":
                res = synthesize_bidirectional(puzzle.starting_values, puzzle.targets, puzzle.value_limit, puzzle_id=pid, family="auto", budget_ms=400, max_candidates=5)
                cands = res["candidates"] if isinstance(res, dict) else res
            elif cfg == "bidir_family_aware":
                res = synthesize_bidirectional(puzzle.starting_values, puzzle.targets, puzzle.value_limit, puzzle_id=pid, family=pred_fam, budget_ms=400, max_candidates=5)
                cands = res["candidates"] if isinstance(res, dict) else res
            elif cfg == "combined_blind":
                c1 = synthesize_macro(puzzle, family="auto", confidence=0.0, budget_s=0.20, strategies=["all"])
                res2 = synthesize_bidirectional(puzzle.starting_values, puzzle.targets, puzzle.value_limit, puzzle_id=pid, family="auto", budget_ms=200, max_candidates=4)
                c2 = res2["candidates"] if isinstance(res2, dict) else res2
                cands = c1[:3] + c2[:3]
            elif cfg == "combined_family_aware":
                c1 = synthesize_macro(puzzle, family=pred_fam, family_probs=pred_probs, confidence=pred_conf, budget_s=0.20)
                res2 = synthesize_bidirectional(puzzle.starting_values, puzzle.targets, puzzle.value_limit, puzzle_id=pid, family=pred_fam, budget_ms=200, max_candidates=4)
                c2 = res2["candidates"] if isinstance(res2, dict) else res2
                cands = c1[:3] + c2[:3]
            synth_cpu = process_time() - t0

            t1 = process_time()
            cand_dags = [c["producers"] for c in cands if c.get("producers")]
            integ = integrate_candidates(puzzle, inc_prog, cand_dags, use_m2=False, s4_seconds=0.15, include_program=False)
            integ_cpu = process_time() - t1

            ablation_rows.append({
                "puzzle_id": pid,
                "true_family": true_fam,
                "pred_family": pred_fam,
                "config": cfg,
                "incumbent_len": len(inc_prog),
                "witness_len": w_len,
                "known_gap": known_gap,
                "global_dag_after": int(integ["global_dag_after"]),
                "physical_after": int(integ["physical_after"]),
                "physical_saved": int(integ["physical_saved"]),
                "gap_recovered_pct": round(100.0 * integ["physical_saved"] / known_gap, 2) if known_gap else 0.0,
                "synth_cpu_s": round(synth_cpu, 4),
                "total_cpu_s": round(synth_cpu + integ_cpu, 4),
            })

    with (bench_dir / "e4_ablation_results.jsonl").open("w", encoding="utf-8") as f:
        for r in ablation_rows:
            f.write(json.dumps(r) + "\n")

    e4_summary = {}
    for cfg in configs:
        crows = [r for r in ablation_rows if r["config"] == cfg]
        imp = sum(1 for r in crows if r["physical_saved"] > 0)
        tot_saved = sum(r["physical_saved"] for r in crows)
        tot_gap = sum(r["known_gap"] for r in crows)
        tot_synth_cpu = sum(r["synth_cpu_s"] for r in crows)
        tot_cpu = sum(r["total_cpu_s"] for r in crows)
        e4_summary[cfg] = {
            "cases": len(crows),
            "improved_cases": imp,
            "recall": round(imp / len(crows), 4),
            "total_physical_saved": tot_saved,
            "overall_gap_recovered_pct": round(100.0 * tot_saved / tot_gap, 2) if tot_gap else 0.0,
            "mean_gap_recovered_pct": round(sum(r["gap_recovered_pct"] for r in crows) / len(crows), 2),
            "total_synth_cpu_s": round(tot_synth_cpu, 4),
            "total_cpu_s": round(tot_cpu, 4),
            "saved_per_synth_cpu_s": round(tot_saved / tot_synth_cpu, 2) if tot_synth_cpu > 0 else 0.0,
        }

    (bench_dir / "e4_summary.json").write_text(json.dumps(e4_summary, indent=2) + "\n")
    print("E4 Ablation Summary:", json.dumps(e4_summary, indent=2), flush=True)
    return e4_summary


if __name__ == "__main__":
    if "--e4-only" in sys.argv:
        run_e4_ablation()
    else:
        run_e3()
        run_e4_ablation()
