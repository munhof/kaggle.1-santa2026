"""Extract and freeze the 4 MILP-improved DAGs from cycle_gemini_d4_milp (combined arm).

Targets:
  - practice_0076 (baseline 289 -> expected minimal DAG 286)
  - practice_0078 (baseline 239 -> expected minimal DAG 237)
  - practice_0057 (baseline 224 -> expected minimal DAG 223)
  - practice_0035 (baseline 233 -> expected minimal DAG 232)
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from time import process_time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
A2_DIR = ROOT / "experiments/research_coordination/runs/cycle_gemini_d4_milp/a2_milp"
RECOMB_DIR = ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/recombination"

for p in (str(ROOT), str(A2_DIR), str(RECOMB_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered
from scripts.experimental_recipe_transfer import checked

import exact
import milp_backend
import run_guided_milp as rgm

TARGET_IDS = ["practice_0076", "practice_0078", "practice_0057", "practice_0035"]
EXPECTED_NODES = {
    "practice_0076": (289, 286),
    "practice_0078": (239, 237),
    "practice_0057": (224, 223),
    "practice_0035": (233, 232),
}

PRACTICE_PUZZLES = ROOT / "practice_puzzles.csv"
BASELINE_CSV = ROOT / "experiments/research_coordination/runs/cycle_gemini_d4_milp/a4_validator/final/combined_practice.csv"
D4_BANK = ROOT / "experiments/research_coordination/runs/cycle_gemini_d4_milp/a1_d4/out_practice/practice_d4_bank.jsonl"
ARITH_BANK = ROOT / "experiments/research_coordination/runs/cycle_gemini_d4_milp/a3_arithmetic/out_practice/practice_arith_bank.jsonl"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def extract_minimal_dag(
    puzzle: Puzzle,
    baseline_code: list,
    prev_donors: list,
    priority_donors: list,
    seconds: float = 2.0,
) -> tuple[dict[int, tuple[str, int, int]], list[dict[int, tuple[str, int, int]]], dict]:
    """Run exact same B&B + HiGHS MILP logic as run_guided_milp.recombine_puzzle and return minimal DAG."""
    started = process_time()
    baseline_dag, incumbent_ops = rgm.trace_program(puzzle, baseline_code)
    baseline_producers = {(v, r) for v, rs in incumbent_ops.items() for r in rs}
    baseline_producers.update(baseline_dag.items())

    prev_valid, prev_valid_n, prev_invalid_n = rgm.validate_donor_dags(puzzle, prev_donors)
    prio_valid, prio_valid_n, prio_invalid_n = rgm.validate_donor_dags(puzzle, priority_donors)

    selected_prev = rgm.select_diverse_graphs(prev_valid, baseline_dag, rgm.PREV_GRAPH_CAP) if prev_valid else []
    selected_prio = [g for _, g in prio_valid.values()]
    pool_graphs = [baseline_dag, *selected_prev, *selected_prio]

    pool_sets = exact.pool_of(pool_graphs)
    pool: dict[int, tuple[tuple[str, int, int], ...]] = {
        v: tuple(sorted(set(rs) | set(incumbent_ops.get(v, ())))) for v, rs in pool_sets.items()
    }
    pool.update({v: tuple(sorted(rules)) for v, rules in incumbent_ops.items() if v not in pool})

    pool_producers = {(v, r) for v, rs in pool.items() for r in rs}
    new_producers = len(pool_producers - baseline_producers)

    seed_values = set(puzzle.starting_values)
    shortest = min(pool_graphs, key=len)
    found: dict[tuple, dict[int, tuple[str, int, int]]] = {}
    for g in pool_graphs:
        if len(g) < len(baseline_dag):
            found.setdefault(rgm.graph_key(g), g)

    # Phase 1: local neighborhood B&B
    deadline = started + seconds
    branch_deadline = started + seconds * 0.25
    if new_producers > 0:
        for window in exact.neighborhoods(pool, shortest, seed_values, puzzle.targets, rgm.WIDTH, rgm.WINDOWS):
            time_left = branch_deadline - process_time()
            if time_left <= 0.02:
                break
            _, stats = exact.optimize(
                seed_values,
                puzzle.targets,
                window,
                shortest,
                seconds=min(seconds * 0.045, time_left),
                state_cap=1800,
            )
            for cand in stats.pop("discoveries"):
                live = rgm.live_graph(puzzle, cand)
                if live is not None:
                    found.setdefault(rgm.graph_key(live), live)

    warm = min((shortest, *found.values()), key=len)

    # Phase 2: Full-pool HiGHS MILP
    time_left = max(0.0, deadline - process_time() - min(0.05, seconds * 0.05))
    if new_producers > 0 and time_left > 0:
        model_best, milp_stats = milp_backend.choose(seed_values, puzzle.targets, pool, warm, time_left)
    else:
        model_best, milp_stats = warm, {"milp_status": None, "milp_cpu": 0.0}

    if len(model_best) < len(warm):
        model_live = rgm.live_graph(puzzle, model_best)
        if model_live is None or len(model_live) != len(model_best):
            raise ValueError(f"Unexpected invalid MILP incumbent for {puzzle.id}")
        found.setdefault(rgm.graph_key(model_live), model_live)

    all_improved = sorted(found.values(), key=lambda g: (len(g), rgm.graph_key(g)))
    if not all_improved:
        raise ValueError(f"No structurally improved DAG found for {puzzle.id}")

    best_dag = all_improved[0]

    # Independent verification of acyclicity, arithmetic, and reachability
    order = ordered(puzzle.starting_values, puzzle.targets, best_dag)
    if order is None or len(order) != len(best_dag):
        raise ValueError(f"Frozen DAG for {puzzle.id} failed ordered() check")
    for v, (op, a, b) in best_dag.items():
        if checked(op, a, b, puzzle.value_limit) != v:
            raise ValueError(f"Arithmetic mismatch in frozen DAG for {puzzle.id}: {v} != {op}({a}, {b})")
    if not set(puzzle.targets) <= (set(puzzle.starting_values) | set(best_dag.keys())):
        raise ValueError(f"Targets not covered by frozen DAG for {puzzle.id}")

    meta = {
        "baseline_physical": len(baseline_code),
        "baseline_dag_nodes": len(baseline_dag),
        "minimal_dag_nodes": len(best_dag),
        "latent_steps": len(baseline_code) - len(best_dag),
        "num_improved_dags_found": len(all_improved),
        "milp_status": milp_stats.get("milp_status"),
        "milp_cpu": round(milp_stats.get("milp_cpu", 0.0), 4),
        "extract_cpu_s": round(process_time() - started, 4),
        "valid_dags": prev_valid_n + prio_valid_n,
        "new_producers": new_producers,
    }
    return best_dag, all_improved, meta


def main() -> None:
    blocked = rgm.load_blocked_ids()
    id_set = set(TARGET_IDS)
    with PRACTICE_PUZZLES.open() as fp:
        puzzles = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(fp) if r["id"] in id_set}
    with BASELINE_CSV.open() as fp:
        baselines = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(fp) if r["id"] in id_set}

    prev_dags, prev_sources, _ = rgm.load_prev_bank("practice", id_set, blocked, puzzles)
    d4_dags, _ = rgm.load_jsonl_bank(D4_BANK, id_set, blocked, tag="d4")
    arith_dags, _ = rgm.load_jsonl_bank(ARITH_BANK, id_set, blocked, tag="arith")

    priority_dags: dict[str, list] = defaultdict(list)
    for pid in TARGET_IDS:
        priority_dags[pid].extend(d4_dags.get(pid, []))
        priority_dags[pid].extend(arith_dags.get(pid, []))

    frozen: dict[str, dict] = {}
    for pid in TARGET_IDS:
        p = puzzles[pid]
        base_code = baselines[pid]
        validate(p, base_code)
        exp_base, exp_nodes = EXPECTED_NODES[pid]
        if len(base_code) != exp_base:
            raise ValueError(f"{pid}: expected baseline {exp_base}, got {len(base_code)}")

        best_dag, all_improved, meta = extract_minimal_dag(
            p, base_code, prev_dags.get(pid, []), priority_dags.get(pid, []), seconds=2.0
        )
        if len(best_dag) != exp_nodes:
            raise ValueError(f"{pid}: expected minimal DAG nodes {exp_nodes}, got {len(best_dag)}")

        serialized_dag = {str(v): [op, a, b] for v, (op, a, b) in sorted(best_dag.items())}
        dag_sha = sha256_bytes(json.dumps(serialized_dag, sort_keys=True, separators=(",", ":")).encode())

        frozen[pid] = {
            "id": pid,
            "starting_values": p.starting_values,
            "targets": p.targets,
            "value_limit": p.value_limit,
            "baseline_length": len(base_code),
            "dag_nodes": len(best_dag),
            "latent_steps": len(base_code) - len(best_dag),
            "dag_sha256": dag_sha,
            "dag": serialized_dag,
            "meta": meta,
        }
        print(
            f"[OK] {pid}: baseline={len(base_code)}, dag_nodes={len(best_dag)}, "
            f"latent={len(base_code) - len(best_dag)}, sha256={dag_sha[:12]}, "
            f"extract_cpu={meta['extract_cpu_s']}s"
        )

    out_path = HERE / "four_dags.json"
    payload = {
        "schema_version": 1,
        "source_cycle": "cycle_gemini_d4_milp",
        "baseline_csv": str(BASELINE_CSV.relative_to(ROOT)),
        "baseline_csv_sha256": rgm.sha256_file(BASELINE_CSV),
        "puzzles_csv": str(PRACTICE_PUZZLES.relative_to(ROOT)),
        "puzzles_csv_sha256": rgm.sha256_file(PRACTICE_PUZZLES),
        "target_ids": TARGET_IDS,
        "total_latent_steps": sum(frozen[pid]["latent_steps"] for pid in TARGET_IDS),
        "dags": frozen,
    }
    out_path.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"Wrote {out_path} (total latent steps = {payload['total_latent_steps']})")


if __name__ == "__main__":
    main()
