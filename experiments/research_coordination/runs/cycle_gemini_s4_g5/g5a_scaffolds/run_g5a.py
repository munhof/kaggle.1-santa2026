#!/usr/bin/env python3
"""G5-A Runner: Independent C++20 Multi-Base / Power-Ladder / Signed-Residue Backward Constructor.

CRITICAL CONSTRAINT:
The C++ constructor receives EXCLUSIVELY (value_limit, starting_values, targets, max_nodes, seconds, seed).
Incumbent recipes and values are NEVER passed to or read by the constructor during generation.
`incumbent_len` is used ONLY for the `max_nodes = incumbent_len + 30` upper filter and post-hoc comparison.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[5]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered, recipes as extract_recipes
from elf_calculator.optimizers.elf_schedule_select import select_schedule

THIS_DIR = Path(__file__).resolve().parent
CPP_SRC = THIS_DIR / "g5a_constructor.cpp"
CPP_BIN = THIS_DIR / "g5a_constructor"

BLOCKED_TKM_IDS: frozenset[str] = frozenset({
    "scored_0223",
    "scored_0287",
    "scored_0369",
})

DATASET_CONFIG = {
    "practice": {
        "puzzles_csv": REPO_ROOT / "practice_puzzles.csv",
        "baseline_csv": REPO_ROOT / "experiments/research_coordination/runs/cycle_gemini_d4_milp/a4_validator/final/combined_practice.csv",
        "ids_json": REPO_ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/practice_ids.json",
    },
    "scored": {
        "puzzles_csv": REPO_ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv",
        "baseline_csv": REPO_ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_baseline.csv",
        "ids_json": REPO_ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_ids.json",
    },
}


def load_blocked_tkm_ids() -> set[str]:
    blocked = set(BLOCKED_TKM_IDS)
    sources_csv = REPO_ROOT / "reports/public_frontier_128182/sources.csv"
    if sources_csv.exists():
        with sources_csv.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                src = (row.get("source") or row.get("author") or "").strip().lower()
                if "tkm2261" in src:
                    pid = (row.get("id") or row.get("puzzle_id") or "").strip()
                    if pid:
                        blocked.add(pid)
    return blocked


def assert_clean_provenance(puzzle_ids: list[str] | set[str]) -> None:
    blocked = load_blocked_tkm_ids()
    violations = sorted(set(puzzle_ids) & blocked)
    if violations:
        raise ValueError(
            f"Provenance guard violation: blocked tkm2261 IDs detected: {violations}"
        )


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_binary() -> Path:
    if not CPP_BIN.exists() or CPP_BIN.stat().st_mtime < CPP_SRC.stat().st_mtime:
        cmd = [
            "g++", "-O3", "-std=c++20", "-Wall", "-Wextra",
            "-o", str(CPP_BIN), str(CPP_SRC),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"Failed to compile {CPP_SRC}:\n{res.stderr}")
    return CPP_BIN


def verify_dag(
    p: Puzzle, raw_recipes: list[list]
) -> tuple[dict[int, tuple[str, int, int]], list[int]]:
    """Independently verify exact arithmetic, bounds, acyclicity via ordered(), and target coverage."""
    initial = set(p.starting_values)
    graph: dict[int, tuple[str, int, int]] = {}
    for rec in raw_recipes:
        if not isinstance(rec, list) or len(rec) != 4:
            raise ValueError(f"Malformed recipe: {rec}")
        v, op, a, b = int(rec[0]), str(rec[1]), int(rec[2]), int(rec[3])
        if not (1 <= v <= p.value_limit):
            raise ValueError(f"Value out of bounds: {v} not in [1, {p.value_limit}]")
        if not (1 <= a <= p.value_limit and 1 <= b <= p.value_limit):
            raise ValueError(f"Operand out of bounds in {rec}")
        if op == "+":
            expected = a + b
        elif op == "-":
            if a <= b:
                raise ValueError(f"Non-positive subtraction in {rec}")
            expected = a - b
        elif op == "*":
            expected = a * b
        elif op == "/":
            if b <= 0 or a % b != 0:
                raise ValueError(f"Non-exact division in {rec}")
            expected = a // b
        else:
            raise ValueError(f"Unknown operator {op} in {rec}")
        if expected != v:
            raise ValueError(f"Arithmetic mismatch: {a} {op} {b} = {expected} != {v}")
        if v not in initial:
            graph[v] = (op, a, b)

    for t in p.targets:
        if t not in initial and t not in graph:
            raise ValueError(f"Target {t} missing from DAG")

    order = ordered(initial, p.targets, graph)
    if order is None:
        raise ValueError("Cycle detected in candidate DAG")

    live_graph = {v: graph[v] for v in order}
    return live_graph, order


def canonical_recipe_set(graph: dict[int, tuple[str, int, int]]) -> set[tuple[int, str, int, int]]:
    out = set()
    for v, (op, a, b) in graph.items():
        if op in ("+", "*") and a > b:
            a, b = b, a
        out.add((v, op, a, b))
    return out


def jaccard_distance(a: set, b: set) -> float:
    union = a | b
    if not union:
        return 0.0
    return 1.0 - (len(a & b) / len(union))


def run_constructor_on_puzzle(
    p: Puzzle,
    max_nodes: int,
    seconds: float,
    seed: int,
    binary: Path | None = None,
) -> list[dict]:
    """Invoke g5a_constructor using ONLY (value_limit, starting_values, targets, max_nodes, seconds, seed)."""
    bin_path = binary or ensure_binary()
    lines = [
        f"LIMIT {p.value_limit}",
        f"SEEDS {len(p.starting_values)} " + " ".join(str(x) for x in p.starting_values),
        f"TARGETS {len(p.targets)} " + " ".join(str(x) for x in p.targets),
        f"MAX_NODES {max_nodes}",
        f"SECONDS {seconds:.4f}",
        f"SEED {seed}",
    ]
    payload = "\n".join(lines) + "\n"
    timeout_s = max(15.0, seconds * 4.0 + 10.0)
    proc = subprocess.run(
        [str(bin_path)],
        input=payload,
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"g5a_constructor failed on {p.id} (rc={proc.returncode}): {proc.stderr}"
        )

    candidates = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        if obj.get("type") == "candidate":
            candidates.append(obj)
    return candidates


def _solve_one_worker(task: tuple) -> dict:
    p_dict, inc_program, seconds, seed, margin = task
    p = Puzzle.from_dict(p_dict)
    validate(p, inc_program)
    inc_len = len(inc_program)
    max_nodes = inc_len + margin

    inc_raw = extract_recipes(p, inc_program)
    inc_order = ordered(set(p.starting_values), p.targets, inc_raw)
    inc_graph = {v: inc_raw[v] for v in inc_order} if inc_order is not None else inc_raw
    inc_vals = set(inc_graph.keys())
    inc_recs = canonical_recipe_set(inc_graph)

    t0 = time.perf_counter()
    raw_cands = run_constructor_on_puzzle(p, max_nodes, seconds, seed, CPP_BIN)
    elapsed = time.perf_counter() - t0

    bank_entries = []
    best_code = inc_program
    best_len = inc_len
    best_strategy = None
    best_schedule = "original"
    best_dag_nodes = None
    val_dists = []
    rec_dists = []

    for idx, cand in enumerate(raw_cands):
        live_graph, order = verify_dag(p, cand["recipes"])
        dag_nodes = len(live_graph)
        if dag_nodes > max_nodes:
            continue

        cand_vals = set(live_graph.keys())
        cand_recs = canonical_recipe_set(live_graph)
        v_dist = jaccard_distance(cand_vals, inc_vals)
        r_dist = jaccard_distance(cand_recs, inc_recs)
        val_dists.append(v_dist)
        rec_dists.append(r_dist)

        if best_dag_nodes is None or dag_nodes < best_dag_nodes:
            best_dag_nodes = dag_nodes

        dag_recipes = [
            [v, live_graph[v][0], live_graph[v][1], live_graph[v][2]]
            for v in order
        ]
        bank_entries.append({
            "puzzle_id": p.id,
            "candidate_id": f"{p.id}_g5a_{idx:03d}",
            "source": "g5a",
            "strategy": cand.get("strategy", "unknown"),
            "seed": cand.get("seed", seed),
            "dag_nodes": dag_nodes,
            "val_jaccard_dist": round(v_dist, 6),
            "rec_jaccard_dist": round(r_dist, 6),
            "dag_recipes": dag_recipes,
        })

        # Compile strictly improving DAGs via select_schedule (S0/S1/S3) + validate()
        if dag_nodes < best_len:
            code, sched_stats = select_schedule(p, best_code, live_graph, enabled=True)
            validate(p, code)
            if len(code) < best_len:
                best_code = code
                best_len = len(code)
                best_strategy = cand.get("strategy", "unknown")
                best_schedule = sched_stats.get("winner", "unknown")

    return {
        "puzzle_id": p.id,
        "incumbent_len": inc_len,
        "incumbent_dag_nodes": len(inc_graph),
        "best_len": best_len,
        "saved": inc_len - best_len,
        "best_dag_nodes": best_dag_nodes,
        "best_strategy": best_strategy,
        "best_schedule": best_schedule,
        "best_program": best_code,
        "n_candidates": len(bank_entries),
        "mean_val_jaccard_dist": (sum(val_dists) / len(val_dists)) if val_dists else None,
        "mean_rec_jaccard_dist": (sum(rec_dists) / len(rec_dists)) if rec_dists else None,
        "elapsed_s": round(elapsed, 4),
        "bank_entries": bank_entries,
    }


def load_puzzles_csv(path: Path) -> dict[str, dict]:
    puzzles = {}
    with path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            puzzles[row["id"]] = row
    return puzzles


def load_programs_csv(path: Path) -> dict[str, list]:
    programs = {}
    with path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            programs[row["id"]] = json.loads(row["program"])
    return programs


def main() -> None:
    parser = argparse.ArgumentParser(description="Run G5-A independent scaffold constructor")
    parser.add_argument("--dataset", choices=("practice", "scored"), required=True)
    parser.add_argument("--seconds", type=float, default=2.0)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--max-nodes-margin", type=int, default=30)
    parser.add_argument("--ids", type=str, default="", help="Optional comma-separated subset of IDs")
    args = parser.parse_args()

    cfg = DATASET_CONFIG[args.dataset]
    puzzles_csv: Path = cfg["puzzles_csv"]
    baseline_csv: Path = cfg["baseline_csv"]
    ids_json: Path = cfg["ids_json"]

    ids_data = json.loads(ids_json.read_text(encoding="utf-8"))
    selected_ids: list[str] = list(ids_data["selected_ids"])
    if args.ids.strip():
        requested = [x.strip() for x in args.ids.split(",") if x.strip()]
        assert_clean_provenance(requested)
        selected_ids = requested
    else:
        assert_clean_provenance(selected_ids)

    puzzles_map = load_puzzles_csv(puzzles_csv)
    baseline_map = load_programs_csv(baseline_csv)

    ensure_binary()
    args.out_dir.mkdir(parents=True, exist_ok=True)

    tasks = []
    for i, pid in enumerate(selected_ids):
        assert_clean_provenance([pid])
        if pid not in puzzles_map:
            raise KeyError(f"Puzzle {pid} not found in {puzzles_csv}")
        if pid not in baseline_map:
            raise KeyError(f"Baseline program for {pid} not found in {baseline_csv}")
        tasks.append((
            puzzles_map[pid],
            baseline_map[pid],
            args.seconds,
            args.seed + i * 97,
            args.max_nodes_margin,
        ))

    t_all = time.perf_counter()
    results_by_id: dict[str, dict] = {}
    if args.workers <= 1:
        for task in tasks:
            res = _solve_one_worker(task)
            results_by_id[res["puzzle_id"]] = res
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            futs = [pool.submit(_solve_one_worker, t) for t in tasks]
            for fut in as_completed(futs):
                res = fut.result()
                results_by_id[res["puzzle_id"]] = res

    total_wall = time.perf_counter() - t_all

    bank_path = args.out_dir / f"{args.dataset}_g5a_bank.jsonl"
    improved_csv_path = args.out_dir / f"{args.dataset}_g5a_improved.csv"
    summary_path = args.out_dir / f"{args.dataset}_g5a_summary.json"

    total_candidates = 0
    total_inc_len = 0
    total_best_len = 0
    improved_puzzles = 0
    all_val_dists = []
    all_rec_dists = []
    per_puzzle = []

    with bank_path.open("w", encoding="utf-8") as bf, \
         improved_csv_path.open("w", encoding="utf-8", newline="") as cf:
        writer = csv.writer(cf)
        writer.writerow(["id", "program"])

        for pid in selected_ids:
            res = results_by_id[pid]
            for entry in res["bank_entries"]:
                bf.write(json.dumps(entry, separators=(",", ":")) + "\n")
            writer.writerow([pid, json.dumps(res["best_program"], separators=(",", ":"))])

            total_candidates += res["n_candidates"]
            total_inc_len += res["incumbent_len"]
            total_best_len += res["best_len"]
            if res["saved"] > 0:
                improved_puzzles += 1
            if res["mean_val_jaccard_dist"] is not None:
                all_val_dists.append(res["mean_val_jaccard_dist"])
            if res["mean_rec_jaccard_dist"] is not None:
                all_rec_dists.append(res["mean_rec_jaccard_dist"])

            per_puzzle.append({
                "puzzle_id": pid,
                "incumbent_len": res["incumbent_len"],
                "incumbent_dag_nodes": res["incumbent_dag_nodes"],
                "best_len": res["best_len"],
                "saved": res["saved"],
                "best_dag_nodes": res["best_dag_nodes"],
                "best_strategy": res["best_strategy"],
                "best_schedule": res["best_schedule"],
                "n_candidates": res["n_candidates"],
                "mean_val_jaccard_dist": res["mean_val_jaccard_dist"],
                "mean_rec_jaccard_dist": res["mean_rec_jaccard_dist"],
                "elapsed_s": res["elapsed_s"],
            })

    summary = {
        "dataset": args.dataset,
        "n_puzzles": len(selected_ids),
        "seconds_per_puzzle": args.seconds,
        "workers": args.workers,
        "max_nodes_margin": args.max_nodes_margin,
        "seed": args.seed,
        "wall_seconds": round(total_wall, 4),
        "total_candidates": total_candidates,
        "avg_candidates_per_puzzle": round(total_candidates / max(1, len(selected_ids)), 3),
        "puzzles_with_candidates": sum(1 for r in per_puzzle if r["n_candidates"] > 0),
        "total_incumbent_len": total_inc_len,
        "total_best_len": total_best_len,
        "total_saved": total_inc_len - total_best_len,
        "improved_puzzles": improved_puzzles,
        "mean_val_jaccard_dist": round(sum(all_val_dists) / len(all_val_dists), 6) if all_val_dists else None,
        "mean_rec_jaccard_dist": round(sum(all_rec_dists) / len(all_rec_dists), 6) if all_rec_dists else None,
        "sha256": {
            "puzzles_csv": sha256_file(puzzles_csv),
            "baseline_csv": sha256_file(baseline_csv),
            "cpp_src": sha256_file(CPP_SRC),
            "bank_jsonl": sha256_file(bank_path),
            "improved_csv": sha256_file(improved_csv_path),
        },
        "per_puzzle": per_puzzle,
    }
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(
        f"[G5-A {args.dataset}] puzzles={len(selected_ids)} "
        f"cands={total_candidates} improved={improved_puzzles} "
        f"saved={total_inc_len - total_best_len} "
        f"mean_val_jdist={summary['mean_val_jaccard_dist']} "
        f"wall={total_wall:.2f}s"
    )


if __name__ == "__main__":
    main()
