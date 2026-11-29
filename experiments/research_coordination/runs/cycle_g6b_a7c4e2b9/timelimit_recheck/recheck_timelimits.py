"""Recheck the 11 G6-A C3 TIME_LIMIT scored models at 15s and 30s budgets."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import sys
import warnings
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
    str(G6A / "milp"),
    str(RECOMB),
    str(G5 / "eval_milp"),
    str(G5 / "s4_compiler"),
]

from elf_calculator.constructors.elf_baselines import validate
from milp_backend import build_model, milp
from run_eval_s4_g5 import sha256_file, trace_program
from run_g6_milp import (
    ARMS,
    checked_graph,
    compile_graph,
    graph_key,
    load_banks,
    load_inputs,
    source_paths,
    to_pool,
)
from s4_beam_compiler import s4_compile


def classify_status(raw_status: int, valid_witness: bool, error: str | None) -> str:
    if error is not None:
        return "ERROR"
    if raw_status == 0:
        return "OPTIMAL"
    if raw_status == 2:
        return "INFEASIBLE"
    if raw_status == 1:
        return "FEASIBLE_NOT_PROVEN" if valid_witness else "TIME_LIMIT"
    return "ERROR"


def solve_once(puzzle, pool, cutoff: int, seconds: float):
    t_cpu0 = process_time()
    t_wall0 = perf_counter()
    initial = set(puzzle.starting_values)
    rules, objective, integer, bounds, constraint = build_model(
        initial, puzzle.targets, pool, cutoff
    )
    num_vars = len(objective)
    num_constraints = constraint.A.shape[0]
    prep_cpu = process_time() - t_cpu0
    remaining = max(0.1, seconds - prep_cpu)

    if not rules:
        return None, {
            "status": "INFEASIBLE",
            "num_vars": num_vars,
            "num_constraints": num_constraints,
            "best_bound": None,
            "best_solution": None,
            "gap": None,
            "cpu_s": process_time() - t_cpu0,
            "wall_s": perf_counter() - t_wall0,
            "valid_witness": False,
            "error": None,
        }

    error = None
    graph = None
    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Unrecognized options detected")
            result = milp(
                objective,
                integrality=integer,
                bounds=bounds,
                constraints=constraint,
                options=dict(
                    time_limit=remaining,
                    threads=1,
                    parallel=False,
                    mip_rel_gap=0.0,
                ),
            )
    except Exception as exc:
        return None, {
            "status": "ERROR",
            "num_vars": num_vars,
            "num_constraints": num_constraints,
            "best_bound": None,
            "best_solution": None,
            "gap": None,
            "cpu_s": process_time() - t_cpu0,
            "wall_s": perf_counter() - t_wall0,
            "valid_witness": False,
            "error": str(exc),
        }

    note = None
    if result.x is not None:
        chosen = result.x[: len(rules)]
        if any(not math.isfinite(x) or min(abs(x), abs(x - 1)) > 1e-5 for x in chosen):
            note = "nonintegral producer selection"
        else:
            raw = [(v, *r) for (v, r), x in zip(rules, chosen) if x > 0.5]
            try:
                if len(raw) > cutoff:
                    raise ValueError("physical cutoff exceeded")
                graph = checked_graph(puzzle, raw)
            except ValueError as exc:
                note = str(exc)

    status = classify_status(result.status, graph is not None, error)
    bound = getattr(result, "mip_dual_bound", None)
    gap = getattr(result, "mip_gap", None)
    return graph, {
        "status": status,
        "raw_status": int(result.status),
        "solver_message": str(result.message),
        "num_vars": num_vars,
        "num_constraints": num_constraints,
        "best_bound": float(bound) if bound is not None and math.isfinite(bound) else None,
        "best_solution": len(graph) if graph is not None else None,
        "gap": float(gap) if gap is not None and math.isfinite(gap) else None,
        "cpu_s": process_time() - t_cpu0,
        "wall_s": perf_counter() - t_wall0,
        "valid_witness": graph is not None,
        "invalid_witness": note,
        "error": error,
    }


def main():
    g6a_manifest = json.loads((G6A / "manifest.json").read_text())
    g6b_manifest = json.loads((CYCLE / "manifest.json").read_text())
    target_ids = g6b_manifest["timelimit_recheck_ids"]

    puzzles, baseline, all_ids = load_inputs("scored", g6a_manifest)
    banks, _, files = load_banks(puzzles, all_ids, source_paths("scored"))

    records = []
    improved_programs = {}
    witness_dags = []

    for pid in target_ids:
        p = puzzles[pid]
        code = baseline[pid]
        families = banks[pid]
        inc_graph, inc_every = trace_program(p, code)
        common = {
            key: (g, fam, reg)
            for fam in ("historical", "G5-A", "G5-B")
            for key, (g, reg) in families[fam].items()
        }
        c0_rules = {rule for key in common for rule in key}
        c0_rules.update((v, *r) for v, rs in inc_every.items() for r in rs)
        added_rules = {
            rule
            for fam in ARMS["C3"]
            for key in families[fam]
            for rule in key
        }
        pool = to_pool(c0_rules | added_rules)
        cutoff = len(code) - 1

        graph15, info15 = solve_once(p, pool, cutoff, 15.0)
        best_graph = graph15
        info30 = None
        if info15["status"] in ("TIME_LIMIT", "FEASIBLE_NOT_PROVEN"):
            graph30, info30 = solve_once(p, pool, cutoff, 30.0)
            if graph30 is not None and (
                best_graph is None or len(graph30) < len(best_graph)
            ):
                best_graph = graph30

        final_info = info30 if info30 is not None else info15
        compile_meta = None
        physical_after = len(code)
        scheduler_winner = "original"

        if best_graph is not None:
            comp_code, winner, details = compile_graph(p, code, best_graph)
            if len(best_graph) < len(comp_code):
                try:
                    alt, s4_info = s4_compile(p, best_graph, code, cpu_budget=2.0)
                    validate(p, alt)
                    details["candidates"]["S4"] = len(alt)
                    details["s4_meta"] = s4_info
                    if len(alt) < len(comp_code):
                        comp_code, winner = alt, "S4"
                except Exception as exc:
                    details["errors"]["S4"] = str(exc)
            validate(p, comp_code)
            compile_meta = details
            if len(comp_code) < len(code):
                physical_after = len(comp_code)
                scheduler_winner = winner
                improved_programs[pid] = comp_code
            witness_dags.append(
                {
                    "puzzle_id": pid,
                    "baseline_len": len(code),
                    "baseline_dag": len(inc_graph),
                    "witness_dag": len(best_graph),
                    "physical_after": physical_after,
                    "scheduler": scheduler_winner,
                    "dag_recipes": list(graph_key(best_graph)),
                }
            )

        rec = {
            "puzzle_id": pid,
            "baseline_len": len(code),
            "baseline_dag": len(inc_graph),
            "cutoff": cutoff,
            "pool_rules": len(c0_rules | added_rules),
            "num_vars": info15["num_vars"],
            "num_constraints": info15["num_constraints"],
            "status_prev": "TIME_LIMIT",
            "status_15s": info15["status"],
            "status_30s": info30["status"] if info30 is not None else "NOT_RUN",
            "best_bound": final_info["best_bound"],
            "best_solution": final_info["best_solution"],
            "gap": final_info["gap"],
            "cpu_15s": round(info15["cpu_s"], 4),
            "wall_15s": round(info15["wall_s"], 4),
            "cpu_30s": round(info30["cpu_s"], 4) if info30 is not None else 0.0,
            "wall_30s": round(info30["wall_s"], 4) if info30 is not None else 0.0,
            "physical_after": physical_after,
            "saved": len(code) - physical_after,
            "scheduler_winner": scheduler_winner,
        }
        records.append(rec)
        print(
            f"{pid}: 15s={rec['status_15s']} ({rec['cpu_15s']}s) "
            f"30s={rec['status_30s']} ({rec['cpu_30s']}s) "
            f"sol={rec['best_solution']} bound={rec['best_bound']} saved={rec['saved']}",
            flush=True,
        )

    out_jsonl = HERE / "recheck_results.jsonl"
    with out_jsonl.open("w") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")

    out_dags = HERE / "witness_dags.jsonl"
    with out_dags.open("w") as f:
        for d in witness_dags:
            f.write(json.dumps(d) + "\n")

    out_csv = HERE / "improved_programs.csv"
    with out_csv.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "program"])
        for pid, prog in improved_programs.items():
            w.writerow([pid, json.dumps(prog, separators=(",", ":"))])

    summary = {
        "total_models": len(records),
        "status_15s_counts": {},
        "status_30s_counts": {},
        "final_status_counts": {},
        "structural_improvements": len(witness_dags),
        "physical_improvements": len(improved_programs),
        "total_saved": sum(r["saved"] for r in records),
        "total_cpu_s": round(sum(r["cpu_15s"] + r["cpu_30s"] for r in records), 4),
        "total_wall_s": round(sum(r["wall_15s"] + r["wall_30s"] for r in records), 4),
        "output_sha256": {
            "recheck_results.jsonl": sha256_file(out_jsonl),
            "witness_dags.jsonl": sha256_file(out_dags),
            "improved_programs.csv": sha256_file(out_csv),
        },
    }
    for r in records:
        summary["status_15s_counts"][r["status_15s"]] = (
            summary["status_15s_counts"].get(r["status_15s"], 0) + 1
        )
        summary["status_30s_counts"][r["status_30s"]] = (
            summary["status_30s_counts"].get(r["status_30s"], 0) + 1
        )
        final_st = r["status_30s"] if r["status_30s"] != "NOT_RUN" else r["status_15s"]
        summary["final_status_counts"][final_st] = (
            summary["final_status_counts"].get(final_st, 0) + 1
        )

    (HERE / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
