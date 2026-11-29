"""E3c — Enriched Bidirectional Producer-Bank + Global M2 MILP on 10 Shortest Non-Tiny Scored Puzzles.

Tests whether a dense forward-anchored meet-in-the-middle producer bank (combining A2 macro
decompositions, A3 C++20 bidirectional DAGs, and exhaustive 1-step/2-step forward-anchored
derivations of all targets and incumbent hubs) enables G8's M2 MILP to discover a globally
shorter scored circuit.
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
G10 = ROOT / "experiments" / "research_coordination/runs/cycle_g10_scaffold01"
G8 = ROOT / "experiments" / "research_coordination/runs/cycle_g8_exact01"

sys.path[:0] = [
    "/tmp/santa-cycle-milp",
    str(ROOT),
    str(G11 / "macro_synthesis"),
    str(G11 / "bidirectional"),
    str(G11 / "integration"),
    str(G11 / "validator"),
    str(G8 / "solver_engineering"),
]

from bidirectional_engine import synthesize_bidirectional
from circuit_integrator import compile_and_validate
from elf_calculator.constructors.elf_baselines import Puzzle
from elf_calculator.optimizers.elf_partial import ordered, recipes
from engineered_milp import solve_formulation
from macro_generator import synthesize_macro
from scripts.experimental_recipe_transfer import checked
from validate_g11 import audit_provenance, consolidate_and_verify_portfolios, validate_program_independent


def build_enriched_pool(
    puzzle: Puzzle,
    incumbent_graph: dict[int, tuple[str, int, int]],
    a2_cands: list[dict],
    a3_cands: list[dict],
    max_rules: int = 2400,
) -> tuple[dict[int, set[tuple[str, int, int]]], dict]:
    """Construct a seed-anchored enriched producer bank for global M2 MILP."""
    vlim = puzzle.value_limit
    seeds = set(puzzle.starting_values)
    targets = set(puzzle.targets)
    pool: dict[int, set[tuple[str, int, int]]] = defaultdict(set)

    # 1. Add incumbent live DAG rules
    for v, r in incumbent_graph.items():
        pool[v].add(r)

    # 2. Add top A2 macro + A3 bidirectional candidate DAG rules
    for c in a2_cands[:6] + a3_cands[:6]:
        for step in c.get("producers", []):
            v, op, a, b = step
            if v not in seeds:
                if op in "+*" and a > b:
                    a, b = b, a
                pool[v].add((op, a, b))

    # 3. Forward expansion from seeds (depth 2, capped) to create fresh global constants & hubs
    fwd: set[int] = set(seeds)
    # Seed-derived small constants & powers
    layer = list(seeds)
    fwd_rules: dict[int, tuple[str, int, int]] = {}
    for _depth in range(2):
        new_vals = []
        vals = sorted(fwd)
        if len(vals) > 90:
            vals = vals[:90]
        for i, a in enumerate(vals):
            for b in vals[i:]:
                for op, x, y in (
                    ("+", a, b),
                    ("*", a, b),
                    ("-", b, a),
                    ("/", b, a),
                    ("/", a, b),
                ):
                    try:
                        res = checked(op, x, y, vlim)
                    except ValueError:
                        continue
                    if res not in fwd:
                        fwd.add(res)
                        fwd_rules[res] = (op, x, y)
                        new_vals.append(res)
                        if len(fwd) >= 600:
                            break
                if len(fwd) >= 600:
                    break
            if len(fwd) >= 600:
                break

    # 4. All pairwise exact 1-step relations among (seeds | incumbent_nodes | targets | top fwd hubs)
    # producing any target or any node already in pool!
    interesting_outputs = set(pool.keys()) | targets
    known_sources = sorted((seeds | set(incumbent_graph.keys()) | set(list(fwd)[:250])) - {0})
    known_set = set(known_sources)

    mitm_added = 0
    for out_v in sorted(interesting_outputs):
        if out_v in seeds:
            continue
        # Check out_v = a + b, a - b, a * b, a / b for a in known_sources
        for a in known_sources:
            if a == out_v:
                continue
            # a + b = out_v
            if a < out_v:
                b = out_v - a
                if b in known_set and b != out_v:
                    x, y = (a, b) if a <= b else (b, a)
                    if ("+", x, y) not in pool[out_v]:
                        pool[out_v].add(("+", x, y))
                        mitm_added += 1
            # a - b = out_v -> b = a - out_v
            if a > out_v:
                b = a - out_v
                if b in known_set and b != out_v:
                    if ("-", a, b) not in pool[out_v]:
                        pool[out_v].add(("-", a, b))
                        mitm_added += 1
            # b - a = out_v -> b = out_v + a
            b = out_v + a
            if b <= vlim and b in known_set and b != out_v:
                if ("-", b, a) not in pool[out_v]:
                    pool[out_v].add(("-", b, a))
                    mitm_added += 1
            # a * b = out_v
            if a > 1 and out_v % a == 0:
                b = out_v // a
                if b in known_set and b != out_v:
                    x, y = (a, b) if a <= b else (b, a)
                    if ("*", x, y) not in pool[out_v]:
                        pool[out_v].add(("*", x, y))
                        mitm_added += 1
            # a / b = out_v -> a = out_v * b (so b = a // out_v)
            if out_v > 1 and a % out_v == 0:
                b = a // out_v
                if b in known_set and b != out_v:
                    if ("/", a, b) not in pool[out_v]:
                        pool[out_v].add(("/", a, b))
                        mitm_added += 1
            # Ensure forward rules supporting any newly referenced fwd hub are included
        if sum(len(rs) for rs in pool.values()) >= max_rules:
            break

    # Attach forward producer chains for any referenced fwd value not yet in pool
    referenced = set()
    for rs in pool.values():
        for _, a, b in rs:
            referenced.add(a)
            referenced.add(b)
    queue = [v for v in referenced if v not in seeds and v not in pool and v in fwd_rules]
    while queue:
        v = queue.pop()
        if v in seeds or v in pool or v not in fwd_rules:
            continue
        r = fwd_rules[v]
        pool[v].add(r)
        for opnd in (r[1], r[2]):
            if opnd not in seeds and opnd not in pool and opnd in fwd_rules:
                queue.append(opnd)

    total_rules = sum(len(rs) for rs in pool.values())
    return pool, {
        "pool_values": len(pool),
        "pool_rules": total_rules,
        "mitm_direct_rules_added": mitm_added,
        "fwd_nodes": len(fwd),
    }


def main() -> None:
    scored_puzzles_path = ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv"
    scored_baseline_path = G10 / "portfolios/scored.csv"

    puzzles = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(open(scored_puzzles_path))}
    progs = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(open(scored_baseline_path))}
    preds = {r["puzzle_id"]: r for r in csv.DictReader(open(G11 / "classification/scored_predictions.csv"))}

    audit_provenance(list(puzzles.keys()))

    # 10 shortest non-tiny eligible scored puzzles (lengths 24..73)
    short_10 = sorted(
        [(len(progs[pid]), pid) for pid in puzzles if len(progs[pid]) >= 15],
        key=lambda x: x[0],
    )[:10]

    print("=== E3c — ENRICHED BIDIRECTIONAL POOL + GLOBAL M2 MILP (10 SHORTEST NON-TINY SCORED) ===", flush=True)
    rows = []
    improved_scored: dict[str, list] = {}
    for inc_len, pid in short_10:
        t0 = process_time()
        p = puzzles[pid]
        inc = progs[pid]
        g_raw = recipes(p, inc)
        inc_graph = {v: g_raw[v] for v in ordered(p.starting_values, sorted(p.targets), g_raw)}
        fam = preds[pid]["predicted_family"]
        conf = float(preds[pid]["confidence"])

        a2_cands = synthesize_macro(p, family=fam, confidence=conf, budget_s=0.6)
        a3_res = synthesize_bidirectional(p.starting_values, p.targets, p.value_limit, puzzle_id=pid, family=fam if conf >= 0.7 else "auto", budget_ms=600, max_candidates=6)
        a3_cands = a3_res["candidates"] if isinstance(a3_res, dict) else a3_res

        pool, pool_stats = build_enriched_pool(p, inc_graph, a2_cands, a3_cands, max_rules=2400)
        cutoff = len(inc_graph) - 1
        result, metrics = solve_formulation(p, pool, cutoff, 6.0, "M2")
        cpu_s = process_time() - t0

        phys_after = len(inc)
        struct_saved = 0
        phys_saved = 0
        winner = None
        if result is not None:
            order = ordered(p.starting_values, sorted(p.targets), result)
            live = {v: result[v] for v in order}
            struct_saved = len(inc_graph) - len(live)
            compiled = compile_and_validate(p, inc, live, s4_seconds=0.5)
            phys_after = compiled["physical_length"]
            phys_saved = len(inc) - phys_after
            winner = compiled["scheduler_winner"]
            if phys_saved > 0:
                validate_program_independent(p, compiled["program"])
                improved_scored[pid] = compiled["program"]

        row = {
            "puzzle_id": pid,
            "predicted_family": fam,
            "incumbent_len": len(inc),
            "pool_values": pool_stats["pool_values"],
            "pool_rules": pool_stats["pool_rules"],
            "mitm_direct_rules_added": pool_stats["mitm_direct_rules_added"],
            "m2_status": metrics.get("status"),
            "structural_saved": struct_saved,
            "physical_saved": phys_saved,
            "physical_after": phys_after,
            "scheduler_winner": winner,
            "cpu_seconds": round(cpu_s, 4),
        }
        rows.append(row)
        print(
            f"  {pid} (pred={fam:14s}) inc={len(inc):2d} | pool={pool_stats['pool_values']:3d}v/{pool_stats['pool_rules']:4d}r "
            f"(+{pool_stats['mitm_direct_rules_added']:3d} MITM) | M2={metrics.get('status'):10s} | "
            f"struct_saved={struct_saved} phys_saved={phys_saved} cpu={cpu_s:.2f}s",
            flush=True,
        )

    out_path = G11 / "benchmarks" / "e3c_enriched_m2_results.json"
    out_path.write_text(json.dumps({
        "cases": len(rows),
        "improved_count": len(improved_scored),
        "total_cpu_s": round(sum(r["cpu_seconds"] for r in rows), 4),
        "rows": rows,
    }, indent=2) + "\n")

    if improved_scored:
        print(f"\n!!! FOUND {len(improved_scored)} SCORED PHYSICAL IMPROVEMENTS — CONSOLIDATING PORTFOLIOS !!!", flush=True)
        consolidate_and_verify_portfolios(
            baseline_practice_csv=G10 / "portfolios/practice.csv",
            baseline_scored_csv=scored_baseline_path,
            improved_practice={},
            improved_scored=improved_scored,
            out_dir=G11 / "portfolios",
            practice_puzzles_csv=ROOT / "practice_puzzles.csv",
            scored_puzzles_csv=scored_puzzles_path,
        )


if __name__ == "__main__":
    main()
