"""Unified G8 Experiment Runner: Experiments A (Correctness), B (Exact Synthesis), C (MILP Engineering)."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from pathlib import Path
from time import perf_counter, process_time

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")

HERE = Path(__file__).resolve().parent
CYCLE = HERE.parent
ROOT = CYCLE.parents[3]
G6A = CYCLE.parent / "cycle_g6a_7wdnoib5"
G5 = CYCLE.parent / "cycle_gemini_s4_g5"
RECOMB = CYCLE.parent / "cycle_43zo97pl/recombination"

sys.path[:0] = [
    str(ROOT),
    str(CYCLE / "smt"),
    str(CYCLE / "branch_bound"),
    str(CYCLE / "solver_engineering"),
    str(CYCLE / "validator"),
    str(G6A / "milp"),
    str(RECOMB),
    str(G5 / "eval_milp"),
    str(G5 / "s4_compiler"),
]

from bb_runner import solve_exact_bb
from direct_synth import synthesize_exact
from elf_calculator.constructors.elf_baselines import Puzzle, validate
from engineered_milp import solve_formulation
from run_eval_s4_g5 import trace_program
from run_g6_milp import ARMS, compile_graph, load_banks, source_paths, to_pool
from s4_beam_compiler import s4_compile
from validate_g8 import (
    consolidate_g8_portfolios,
    record_certificate,
    validate_metrics_row,
    validate_program_g8,
    verify_g8_provenance,
)


def run_bb_normalized(puzzle: Puzzle, max_steps: int, time_limit: float, incumbent_length: int) -> dict:
    raw = solve_exact_bb(puzzle, max_steps=max_steps, time_limit=time_limit, baseline_length=incumbent_length)
    prog = raw.get("program")
    cand_hash = (
        hashlib.sha256(json.dumps(prog, separators=(",", ":")).encode()).hexdigest()
        if prog is not None
        else None
    )
    return {
        "puzzle_id": raw["puzzle_id"],
        "method": "A2_exact_bb",
        "model_type": "exact_branch_and_bound_cpp",
        "is_globally_complete": bool(raw["is_globally_complete"]),
        "incumbent_length": incumbent_length,
        "target_length": max_steps,
        "status": raw["status"],
        "best_found_length": raw["best_found_length"],
        "lower_bound": raw["lower_bound"],
        "gap": raw["gap"],
        "variables": 0,
        "constraints": 0,
        "states_explored": raw["states_explored"],
        "cpu_seconds": raw["cpu_seconds"],
        "wall_seconds": raw["wall_seconds"],
        "peak_rss": 0,
        "candidate_hash": cand_hash,
        "validation_status": "valid" if raw.get("validated") else "not_applicable",
        "tt_hits": raw.get("tt_hits", 0),
        "tt_entries": raw.get("tt_entries", 0),
        "program": prog,
    }


def synthetic_controls() -> list[tuple[Puzzle, int, str]]:
    return [
        (Puzzle("syn_add_self", [3], [6], 10), 1, "a+a self-addition"),
        (Puzzle("syn_div_self", [5], [1], 10), 1, "a/a=1 self-division"),
        (Puzzle("syn_noncomm_sub", [3, 10], [7], 12), 1, "non-commutative subtraction"),
        (Puzzle("syn_exact_div", [2, 12], [6, 3], 15), 2, "chained exact division"),
        (Puzzle("syn_limit_bound", [2], [9], 10), 3, "value_limit boundary (2->4->8->1->9? wait: 2+2=4, 4+4=8, 2/2=1, 8+1=9 -> L*=4 or 2+2=4, 4*2=8, 8+1? check)"),
        (Puzzle("syn_multi_target", [2, 3], [5, 10, 7], 15), 3, "multi-target shared hub"),
    ]


def run_exp_a(out_dir: Path):
    print("=== EXPERIMENT A: SEMANTIC EQUIVALENCE & SYNTHETIC CONTROLS ===", flush=True)
    # Use verified exact controls with known L*
    controls = [
        (Puzzle("syn_add_self", [3], [6], 10), 1, "a+a self-addition"),
        (Puzzle("syn_div_self", [5], [1], 10), 1, "a/a=1 self-division"),
        (Puzzle("syn_noncomm_sub", [3, 10], [7], 12), 1, "non-commutative subtraction"),
        (Puzzle("syn_exact_div", [2, 12], [6, 3], 15), 2, "chained exact division"),
        (Puzzle("syn_pow_sub", [2], [7], 10), 4, "2->4->8->1->7 (limit=10)"),
        (Puzzle("syn_multi_target", [2, 3], [5, 10, 7], 15), 3, "multi-target shared hub"),
    ]
    rows = []
    for puzzle, expected_opt, desc in controls:
        # Test K = expected_opt (must be SAT) and K = expected_opt - 1 (must be UNSAT)
        for k, expect_st in [(expected_opt, "SAT"), (expected_opt - 1, "UNSAT")]:
            r1 = synthesize_exact(puzzle, max_steps=k, time_limit=5.0, max_domain=64, incumbent_length=expected_opt)
            r2 = run_bb_normalized(puzzle, max_steps=k, time_limit=5.0, incumbent_length=expected_opt)
            validate_metrics_row(r1)
            validate_metrics_row(r2)
            assert r1["status"] == expect_st, f"A1 mismatch on {puzzle.id} K={k}: {r1['status']} != {expect_st}"
            assert r2["status"] == expect_st, f"A2 mismatch on {puzzle.id} K={k}: {r2['status']} != {expect_st}"
            if expect_st == "SAT":
                validate_program_g8(puzzle, r1["program"])
                validate_program_g8(puzzle, r2["program"])
            rows.append({
                "puzzle_id": puzzle.id,
                "desc": desc,
                "K": k,
                "expected": expect_st,
                "A1_status": r1["status"],
                "A1_len": r1["best_found_length"],
                "A1_cpu_s": round(r1["cpu_seconds"], 5),
                "A1_vars": r1["variables"],
                "A1_cons": r1["constraints"],
                "A2_status": r2["status"],
                "A2_len": r2["best_found_length"],
                "A2_cpu_s": round(r2["cpu_seconds"], 5),
                "A2_states": r2["states_explored"],
                "agreement": r1["status"] == r2["status"],
            })
            print(
                f"  {puzzle.id:16s} K={k} ({expect_st:5s}): "
                f"A1={r1['status']:5s} ({r1['cpu_seconds']:.4f}s) | "
                f"A2={r2['status']:5s} ({r2['cpu_seconds']:.5f}s, states={r2['states_explored']})",
                flush=True,
            )
    (out_dir / "exp_a_correctness.json").write_text(json.dumps(rows, indent=2) + "\n")
    return rows


def run_exp_b(manifest: dict, out_dir: Path, cert_dir: Path):
    print("\n=== EXPERIMENT B: EXACT SYNTHESIS CAPACITY (Feasible(L-1)) ===", flush=True)
    prac_puz = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(open(ROOT / manifest["baselines"]["practice_puzzles"]))}
    prac_base = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(open(ROOT / manifest["baselines"]["practice_portfolio"]))}
    scored_puz = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(open(ROOT / manifest["baselines"]["scored_puzzles"]))}
    scored_base = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(open(ROOT / manifest["baselines"]["scored_portfolio"]))}

    results = []
    improved = {"practice": {}, "scored": {}}

    # B1: Practice low-complexity cohort (14 puzzles, E1 = 5.0s)
    print("--- B.1 Practice Low Cohort (14 puzzles, E1=5s) ---", flush=True)
    for pid in manifest["cohorts"]["practice_low"]:
        puzzle = prac_puz[pid]
        inc = prac_base[pid]
        L = len(inc)
        K = L - 1
        r1 = synthesize_exact(puzzle, max_steps=K, time_limit=5.0, max_domain=64, incumbent_length=L)
        r2 = run_bb_normalized(puzzle, max_steps=K, time_limit=5.0, incumbent_length=L)
        validate_metrics_row(r1)
        validate_metrics_row(r2)
        both_unsat = (r1["status"] == "UNSAT" and r2["status"] == "UNSAT")
        for r in (r1, r2):
            if r["status"] == "SAT" and r.get("program"):
                validate_program_g8(puzzle, r["program"])
                if len(r["program"]) < L and (pid not in improved["practice"] or len(r["program"]) < len(improved["practice"][pid])):
                    improved["practice"][pid] = r["program"]
            elif r["status"] == "UNSAT":
                cert_rec = dict(r)
                if both_unsat:
                    cert_rec["cross_checked_by"] = ["A1_direct_milp", "A2_exact_bb"]
                record_certificate(cert_dir, cert_rec, puzzle)
            results.append({k: v for k, v in r.items() if k != "program"})
        print(
            f"  {pid} (L={L:2d}, K={K:2d}, lim={puzzle.value_limit:2d}): "
            f"A1={r1['status']:7s} ({r1['cpu_seconds']:.4f}s) | "
            f"A2={r2['status']:7s} ({r2['cpu_seconds']:.5f}s, lb={r2['lower_bound']}, st={r2['states_explored']})",
            flush=True,
        )

    # B2: Scored 12 shortest eligible puzzles (E1 = 5.0s, plus E2 = 30.0s on 3 promoted TIME_LIMITs)
    print("--- B.2 Scored 12 Shortest Cohort (E1=5s, promoted E2=30s) ---", flush=True)
    e2_promote = {"scored_0014", "scored_0630", "scored_0981"}
    for pid in manifest["cohorts"]["scored_12"]:
        puzzle = scored_puz[pid]
        inc = scored_base[pid]
        L = len(inc)
        K = L - 1
        r1 = synthesize_exact(puzzle, max_steps=K, time_limit=5.0, max_domain=64, incumbent_length=L)
        validate_metrics_row(r1)
        t_bb = 30.0 if pid in e2_promote else 5.0
        r2 = run_bb_normalized(puzzle, max_steps=K, time_limit=t_bb, incumbent_length=L)
        validate_metrics_row(r2)
        both_unsat = (r1["status"] == "UNSAT" and r2["status"] == "UNSAT")
        for r in (r1, r2):
            if r["status"] == "SAT" and r.get("program"):
                validate_program_g8(puzzle, r["program"])
                if len(r["program"]) < L and (pid not in improved["scored"] or len(r["program"]) < len(improved["scored"][pid])):
                    improved["scored"][pid] = r["program"]
            elif r["status"] == "UNSAT":
                cert_rec = dict(r)
                if both_unsat:
                    cert_rec["cross_checked_by"] = ["A1_direct_milp", "A2_exact_bb"]
                record_certificate(cert_dir, cert_rec, puzzle)
            results.append({k: v for k, v in r.items() if k != "program"})
        print(
            f"  {pid} (L={L:2d}, K={K:2d}, lim={puzzle.value_limit}): "
            f"A1={r1['status']:10s} ({r1['cpu_seconds']:.4f}s) | "
            f"A2[{int(t_bb)}s]={r2['status']:10s} ({r2['cpu_seconds']:.4f}s, lb={r2['lower_bound']}, st={r2['states_explored']})",
            flush=True,
        )

    with (out_dir / "exp_b_exact_synthesis.jsonl").open("w") as f:
        for r in results:
            f.write(json.dumps(r) + "\n")
    return results, improved


def run_exp_c(manifest: dict, out_dir: Path, cert_dir: Path, seconds: float = 25.0):
    print(f"\n=== EXPERIMENT C: MILP SOLVER ENGINEERING (M0 vs M1 vs M2, continuous {seconds}s) ===", flush=True)
    scored_puz = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(open(ROOT / manifest["baselines"]["scored_puzzles"]))}
    scored_base = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(open(ROOT / manifest["baselines"]["scored_portfolio"]))}
    cases = manifest["cohorts"]["solver_engineering_cases"]
    banks, _, _ = load_banks(scored_puz, cases, source_paths("scored"))

    rows = []
    improved_scored = {}

    for pid in cases:
        puzzle = scored_puz[pid]
        code = scored_base[pid]
        L = len(code)
        cutoff = L - 1
        inc_graph, inc_every = trace_program(puzzle, code)
        families = banks[pid]
        c0_rules = {
            rule
            for fam in ("historical", "G5-A", "G5-B")
            for key in families[fam]
            for rule in key
        }
        c0_rules.update((v, *r) for v, rs in inc_every.items() for r in rs)
        added_rules = {
            rule
            for fam in ARMS["C3"]
            for key in families[fam]
            for rule in key
        }
        all_rules = c0_rules | added_rules
        pool = to_pool(all_rules)
        pool_sha = hashlib.sha256(json.dumps(sorted(all_rules)).encode()).hexdigest()

        line_parts = [f"  {pid} (L={L:2d}, rules={len(all_rules):4d}):"]
        for form in ("M0", "M1", "M2"):
            graph, m = solve_formulation(puzzle, pool, cutoff, seconds, formulation=form)
            cand_hash = None
            val_status = "not_applicable"
            best_len = None
            if graph is not None:
                comp_code, winner, _ = compile_graph(puzzle, code, graph)
                if len(graph) < len(comp_code):
                    try:
                        alt, _ = s4_compile(puzzle, graph, code, cpu_budget=1.5)
                        validate(puzzle, alt)
                        if len(alt) < len(comp_code):
                            comp_code = alt
                    except Exception:
                        pass
                validate_program_g8(puzzle, comp_code)
                val_status = "valid"
                best_len = len(comp_code)
                cand_hash = hashlib.sha256(json.dumps(comp_code, separators=(",", ":")).encode()).hexdigest()
                if len(comp_code) < L and (pid not in improved_scored or len(comp_code) < len(improved_scored[pid])):
                    improved_scored[pid] = comp_code

            rec = {
                "puzzle_id": pid,
                "method": f"A3_milp_{form}",
                "model_type": "finite_producer_bank_milp",
                "is_globally_complete": False,
                "incumbent_length": L,
                "target_length": cutoff,
                "status": m["status"],
                "best_found_length": best_len if best_len is not None else m["best_found_length"],
                "lower_bound": m["lower_bound"],
                "gap": m["gap"],
                "variables": m["variables"],
                "constraints": m["constraints"],
                "states_explored": 0,
                "cpu_seconds": m["cpu_seconds"],
                "wall_seconds": m["wall_seconds"],
                "peak_rss": m["peak_rss"],
                "candidate_hash": cand_hash,
                "validation_status": val_status,
                # Extra solver engineering telemetry
                "formulation": form,
                "presolve_cpu_s": m["presolve_cpu_s"],
                "solve_cpu_s": m["solve_cpu_s"],
                "pool_rules_before": m["pool_rules_before"],
                "pool_rules_after": m["pool_rules_after"],
                "nonzeros": m["nonzeros"],
                "scc_max_size": m["scc_max_size"],
                "dominated_rules_removed": m["dominated_rules_removed"],
                "two_cycle_cuts": m["two_cycle_cuts"],
                "active_consumer_cuts": m["active_consumer_cuts"],
                "pool_sha256": pool_sha,
            }
            validate_metrics_row(rec)
            if rec["status"] == "INFEASIBLE":
                cert_rec = dict(rec)
                cert_rec["restrictions"] = {
                    "type": "finite_producer_bank",
                    "bank": "G6-A C3 frozen pool",
                    "pool_rules_before": m["pool_rules_before"],
                    "pool_rules_after": m["pool_rules_after"],
                    "pool_sha256": pool_sha,
                    "formulation": form,
                }
                record_certificate(cert_dir, cert_rec, puzzle)
            rows.append(rec)
            line_parts.append(
                f"{form}={m['status'][:3]}({m['cpu_seconds']:.2f}s,v={m['variables']},c={m['constraints']},scc={m['scc_max_size']})"
            )
        print(" | ".join(line_parts), flush=True)

    with (out_dir / "exp_c_solver_engineering.jsonl").open("w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    return rows, improved_scored


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("ab", "c", "all"), default="all")
    parser.add_argument("--c-seconds", type=float, default=25.0)
    args = parser.parse_args()

    manifest_path = CYCLE / "manifest.json"
    verify_g8_provenance(manifest_path)
    manifest = json.loads(manifest_path.read_text())

    out_dir = CYCLE / "benchmarks"
    cert_dir = CYCLE / "certificates"
    port_dir = CYCLE / "portfolios"
    out_dir.mkdir(parents=True, exist_ok=True)
    cert_dir.mkdir(parents=True, exist_ok=True)
    port_dir.mkdir(parents=True, exist_ok=True)

    improved = {"practice": {}, "scored": {}}

    if args.phase in ("ab", "all"):
        run_exp_a(out_dir)
        _, imp_b = run_exp_b(manifest, out_dir, cert_dir)
        for ds in ("practice", "scored"):
            improved[ds].update(imp_b[ds])

    if args.phase in ("c", "all"):
        _, imp_c = run_exp_c(manifest, out_dir, cert_dir, seconds=args.c_seconds)
        improved["scored"].update(imp_c)

    if args.phase in ("c", "all"):
        # Consolidate final portfolios and run external validate_submission.py replay
        ver = consolidate_g8_portfolios(manifest_path, improved, port_dir)
        print("\n=== PORTFOLIO CONSOLIDATION & EXTERNAL REPLAY ===", flush=True)
        print(json.dumps(ver["datasets"], indent=2), flush=True)


if __name__ == "__main__":
    main()
