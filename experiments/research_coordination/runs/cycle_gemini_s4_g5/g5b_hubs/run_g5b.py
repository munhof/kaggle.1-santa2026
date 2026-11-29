#!/usr/bin/env python3
"""G5-B Runner: Independent Multi-Target Hub, Relational MST & Joint-Base Constructor.

CRITICAL ISOLATION INVARIANT:
    The C++ constructor receives EXCLUSIVELY (value_limit, starting_values, targets,
    max_nodes = incumbent_len + 30, seconds, seed). It NEVER receives incumbent recipes
    or incumbent values.

Outputs in --out-dir:
    - <dataset>_g5b_bank.jsonl
    - <dataset>_g5b_improved.csv
    - <dataset>_g5b_summary.json
"""
from __future__ import annotations

import argparse
import concurrent.futures
import csv
import hashlib
import json
import statistics
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[5]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from elf_calculator.constructors.elf_baselines import ConstructionError, Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered, recipes
from elf_calculator.optimizers.elf_schedule_select import select_schedule

BLOCKED_IDS: frozenset[str] = frozenset({"scored_0223", "scored_0287", "scored_0369"})

DEFAULT_BIN = Path(__file__).resolve().parent / "g5b_constructor"
DEFAULT_SRC = Path(__file__).resolve().parent / "g5b_constructor.cpp"

COHORT_CONFIG = {
    "practice": {
        "puzzles_csv": REPO_ROOT / "practice_puzzles.csv",
        "baseline_csv": REPO_ROOT / "experiments/research_coordination/runs/cycle_gemini_d4_milp/a4_validator/final/combined_practice.csv",
        "ids_json": REPO_ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/practice_ids.json",
        "expected_baseline_total": 31329,
        "cohort_name": "calibration20",
    },
    "scored": {
        "puzzles_csv": REPO_ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv",
        "baseline_csv": REPO_ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_baseline.csv",
        "ids_json": REPO_ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_ids.json",
        "expected_baseline_total": 12372,
        "cohort_name": "scored_eligible_97",
    },
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def assert_clean_provenance(puzzle_ids: list[str] | set[str]) -> None:
    """Strictly block leaked/tainted IDs (tkm2261)."""
    violating = sorted(set(puzzle_ids) & BLOCKED_IDS)
    if violating:
        raise ValueError(f"Provenance guard violation: blocked IDs present: {violating}")


def ensure_binary(bin_path: Path = DEFAULT_BIN, src_path: Path = DEFAULT_SRC) -> Path:
    if not bin_path.exists() or (src_path.exists() and src_path.stat().st_mtime > bin_path.stat().st_mtime):
        cmd = [
            "g++", "-O3", "-std=c++20", "-Wall", "-Wextra",
            "-o", str(bin_path), str(src_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"Failed to compile {src_path}:\n{res.stderr}")
    return bin_path


def verify_dag_exact(
    puzzle: Puzzle,
    dag_recipes_list: list[list[Any]],
) -> tuple[bool, dict[int, tuple[str, int, int]], list[int]]:
    """Verify exact arithmetic, range [1, value_limit], acyclicity, and target coverage via ordered()."""
    initial = set(puzzle.starting_values)
    limit = puzzle.value_limit
    graph: dict[int, tuple[str, int, int]] = {}

    for item in dag_recipes_list:
        if len(item) != 4:
            return False, {}, []
        val, op, a, b = int(item[0]), str(item[1]), int(item[2]), int(item[3])
        if val in initial:
            continue
        if not (1 <= val <= limit and 1 <= a <= limit and 1 <= b <= limit):
            return False, {}, []
        if op == "+":
            chk = a + b
        elif op == "-":
            if a <= b:
                return False, {}, []
            chk = a - b
        elif op == "*":
            chk = a * b
        elif op == "/":
            if b == 0 or (a % b) != 0:
                return False, {}, []
            chk = a // b
        else:
            return False, {}, []
        if chk != val:
            return False, {}, []
        if val not in graph:
            graph[val] = (op, a, b)

    # Check every referenced operand is in initial or graph
    for val, (_, a, b) in graph.items():
        if a not in initial and a not in graph:
            return False, {}, []
        if b not in initial and b not in graph:
            return False, {}, []
    for t in puzzle.targets:
        if t not in initial and t not in graph:
            return False, {}, []

    order = ordered(initial, puzzle.targets, graph)
    if order is None:
        return False, {}, []

    live_graph = {v: graph[v] for v in order}
    return True, live_graph, order


def jaccard_distance(set_a: set[int], set_b: set[int]) -> float:
    union = set_a | set_b
    if not union:
        return 0.0
    return 1.0 - (len(set_a & set_b) / len(union))


def run_g5b_on_puzzle(
    puzzle: Puzzle,
    incumbent_prog: list[list[Any]],
    seconds: float,
    seed: int,
    cap_margin: int = 30,
    bin_path: Path = DEFAULT_BIN,
) -> dict[str, Any]:
    """Run G5-B C++ constructor on a single puzzle strictly from (seeds, targets, limit)."""
    assert_clean_provenance([puzzle.id])
    incumbent_len = len(incumbent_prog)
    max_nodes = incumbent_len + cap_margin

    # Build stdin containing ONLY (LIMIT, MAX_NODES, SECONDS, SEED, SEEDS, TARGETS).
    # Incumbent recipes and values are NEVER passed to the constructor.
    stdin_lines = [
        f"{puzzle.value_limit} {max_nodes} {seconds:.4f} {seed}",
        f"{len(puzzle.starting_values)} " + " ".join(str(x) for x in puzzle.starting_values),
        f"{len(puzzle.targets)} " + " ".join(str(x) for x in puzzle.targets),
    ]
    stdin_payload = "\n".join(stdin_lines) + "\n"

    t0 = time.perf_counter()
    proc = subprocess.run(
        [str(bin_path)],
        input=stdin_payload,
        capture_output=True,
        text=True,
        timeout=max(10.0, seconds * 5.0 + 10.0),
    )
    elapsed = time.perf_counter() - t0
    if proc.returncode != 0:
        raise RuntimeError(f"g5b_constructor failed on {puzzle.id} (rc={proc.returncode}): {proc.stderr}")

    # Incumbent value set used ONLY post-hoc for Jaccard telemetry
    inc_graph = recipes(puzzle, incumbent_prog)
    inc_vals = set(inc_graph.keys())

    bank_entries: list[dict[str, Any]] = []
    seen_canonical: set[tuple[tuple[int, str, int, int], ...]] = set()
    best_prog = incumbent_prog
    best_strategy: str | None = None
    best_schedule_winner: str | None = None
    compile_attempts = 0
    invalid_emitted = 0

    for raw_line in proc.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        rec = json.loads(line)
        strategy = str(rec.get("strategy", "unknown"))
        ok, live_graph, order = verify_dag_exact(puzzle, rec.get("dag_recipes", []))
        if not ok:
            invalid_emitted += 1
            continue
        dag_nodes = len(live_graph)
        if dag_nodes > max_nodes:
            continue

        canon_key = tuple(sorted((v, op, a, b) for v, (op, a, b) in live_graph.items()))
        if canon_key in seen_canonical:
            continue
        seen_canonical.add(canon_key)

        jdist = jaccard_distance(inc_vals, set(live_graph.keys()))
        topo_recipes = [[v, live_graph[v][0], live_graph[v][1], live_graph[v][2]] for v in order]
        cand_idx = len(bank_entries)
        bank_entries.append({
            "puzzle_id": puzzle.id,
            "candidate_id": f"{puzzle.id}__g5b__{cand_idx:03d}__{strategy}",
            "source": "g5b",
            "strategy": strategy,
            "dag_nodes": dag_nodes,
            "jaccard_vs_incumbent": round(jdist, 6),
            "dag_recipes": topo_recipes,
        })

        # Compile strictly improving DAGs via select_schedule (S0/S1/S3) + validate()
        if dag_nodes < len(best_prog):
            compile_attempts += 1
            try:
                cand_code, stats = select_schedule(puzzle, best_prog, live_graph, enabled=True)
                validate(puzzle, cand_code)
                if len(cand_code) < len(best_prog):
                    best_prog = cand_code
                    best_strategy = strategy
                    best_schedule_winner = str(stats.get("winner", "unknown"))
            except (ConstructionError, ValueError, TypeError, KeyError, IndexError):
                pass

    return {
        "puzzle_id": puzzle.id,
        "incumbent_len": incumbent_len,
        "final_len": len(best_prog),
        "saved": incumbent_len - len(best_prog),
        "improved": len(best_prog) < incumbent_len,
        "best_prog": best_prog,
        "best_strategy": best_strategy,
        "best_schedule_winner": best_schedule_winner,
        "bank_entries": bank_entries,
        "min_dag_nodes": min((e["dag_nodes"] for e in bank_entries), default=None),
        "compile_attempts": compile_attempts,
        "invalid_emitted": invalid_emitted,
        "elapsed_s": round(elapsed, 4),
    }


def load_puzzles_csv(path: Path) -> dict[str, Puzzle]:
    puzzles: dict[str, Puzzle] = {}
    with path.open("r", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            p = Puzzle.from_dict(row)
            puzzles[p.id] = p
    return puzzles


def load_programs_csv(path: Path) -> tuple[list[str], dict[str, list[list[Any]]]]:
    order: list[str] = []
    progs: dict[str, list[list[Any]]] = {}
    with path.open("r", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            pid = row["id"]
            order.append(pid)
            progs[pid] = json.loads(row["program"])
    return order, progs


def load_cohort_ids(path: Path) -> list[str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        ids = [str(x) for x in data]
    elif isinstance(data, dict):
        for key in ("selected_ids", "eligible_ids", "ids"):
            if key in data:
                ids = [str(x) for x in data[key]]
                break
        else:
            raise ValueError(f"Unrecognized JSON structure in {path}")
    else:
        raise ValueError(f"Unrecognized JSON type in {path}")
    assert_clean_provenance(ids)
    return ids


def _worker_task(args: tuple[Puzzle, list[list[Any]], float, int, int, Path]) -> dict[str, Any]:
    puzzle, inc_prog, seconds, seed, cap_margin, bin_path = args
    return run_g5b_on_puzzle(
        puzzle=puzzle,
        incumbent_prog=inc_prog,
        seconds=seconds,
        seed=seed,
        cap_margin=cap_margin,
        bin_path=bin_path,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run G5-B independent multi-target hub & joint-base constructor.")
    parser.add_argument("--dataset", choices=["practice", "scored"], required=True)
    parser.add_argument("--seconds", type=float, default=2.0, help="Time budget per puzzle (seconds).")
    parser.add_argument("--workers", type=int, default=4, help="Number of parallel worker processes.")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory.")
    parser.add_argument("--seed", type=int, default=42, help="Base RNG seed.")
    parser.add_argument("--cap-margin", type=int, default=30, help="Upper node cap margin above incumbent_len.")
    args = parser.parse_args()

    cfg = COHORT_CONFIG[args.dataset]
    puzzles_csv: Path = cfg["puzzles_csv"]
    baseline_csv: Path = cfg["baseline_csv"]
    ids_json: Path = cfg["ids_json"]

    bin_path = ensure_binary()
    puzzles = load_puzzles_csv(puzzles_csv)
    prog_order, baseline_progs = load_programs_csv(baseline_csv)
    cohort_ids = load_cohort_ids(ids_json)

    assert_clean_provenance(cohort_ids)
    assert_clean_provenance(prog_order)

    baseline_total = sum(len(baseline_progs[pid]) for pid in prog_order)
    cohort_baseline_total = sum(len(baseline_progs[pid]) for pid in cohort_ids)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    bank_path = args.out_dir / f"{args.dataset}_g5b_bank.jsonl"
    improved_csv_path = args.out_dir / f"{args.dataset}_g5b_improved.csv"
    summary_path = args.out_dir / f"{args.dataset}_g5b_summary.json"

    t_wall0 = time.perf_counter()
    tasks = [
        (puzzles[pid], baseline_progs[pid], args.seconds, args.seed + idx * 1009, args.cap_margin, bin_path)
        for idx, pid in enumerate(cohort_ids)
    ]

    results_by_id: dict[str, dict[str, Any]] = {}
    if args.workers <= 1:
        for task in tasks:
            res = _worker_task(task)
            results_by_id[res["puzzle_id"]] = res
    else:
        with concurrent.futures.ProcessPoolExecutor(max_workers=args.workers) as ex:
            for res in ex.map(_worker_task, tasks):
                results_by_id[res["puzzle_id"]] = res

    wall_elapsed = time.perf_counter() - t_wall0

    # Write bank JSONL
    total_bank_dags = 0
    all_jaccards: list[float] = []
    strategy_counts: Counter[str] = Counter()
    with bank_path.open("w", encoding="utf-8") as bf:
        for pid in cohort_ids:
            res = results_by_id[pid]
            for entry in res["bank_entries"]:
                bf.write(json.dumps(entry, separators=(",", ":")) + "\n")
                total_bank_dags += 1
                all_jaccards.append(float(entry["jaccard_vs_incumbent"]))
                strategy_counts[entry["strategy"]] += 1

    # Write improved CSV preserving full portfolio order
    final_progs = dict(baseline_progs)
    for pid in cohort_ids:
        final_progs[pid] = results_by_id[pid]["best_prog"]

    with improved_csv_path.open("w", newline="", encoding="utf-8") as cf:
        writer = csv.writer(cf)
        writer.writerow(["id", "program"])
        for pid in prog_order:
            writer.writerow([pid, json.dumps(final_progs[pid], separators=(",", ":"))])

    final_total = sum(len(final_progs[pid]) for pid in prog_order)
    cohort_final_total = sum(len(final_progs[pid]) for pid in cohort_ids)

    improved_puzzles = [
        {
            "puzzle_id": pid,
            "incumbent_len": results_by_id[pid]["incumbent_len"],
            "final_len": results_by_id[pid]["final_len"],
            "saved": results_by_id[pid]["saved"],
            "best_strategy": results_by_id[pid]["best_strategy"],
            "schedule_winner": results_by_id[pid]["best_schedule_winner"],
        }
        for pid in cohort_ids
        if results_by_id[pid]["improved"]
    ]

    summary = {
        "generator": "g5b",
        "dataset": args.dataset,
        "cohort_name": cfg["cohort_name"],
        "cohort_size": len(cohort_ids),
        "portfolio_size": len(prog_order),
        "seconds_per_puzzle": args.seconds,
        "workers": args.workers,
        "seed": args.seed,
        "cap_margin": args.cap_margin,
        "wall_seconds": round(wall_elapsed, 4),
        "baseline_portfolio_steps": baseline_total,
        "final_portfolio_steps": final_total,
        "portfolio_saved_steps": baseline_total - final_total,
        "baseline_cohort_steps": cohort_baseline_total,
        "final_cohort_steps": cohort_final_total,
        "cohort_saved_steps": cohort_baseline_total - cohort_final_total,
        "improved_puzzle_count": len(improved_puzzles),
        "improved_puzzles": improved_puzzles,
        "total_bank_dags": total_bank_dags,
        "puzzles_with_bank_dags": sum(1 for pid in cohort_ids if results_by_id[pid]["bank_entries"]),
        "total_invalid_emitted": sum(results_by_id[pid]["invalid_emitted"] for pid in cohort_ids),
        "jaccard_vs_incumbent": {
            "mean": round(statistics.mean(all_jaccards), 6) if all_jaccards else None,
            "median": round(statistics.median(all_jaccards), 6) if all_jaccards else None,
            "min": round(min(all_jaccards), 6) if all_jaccards else None,
            "max": round(max(all_jaccards), 6) if all_jaccards else None,
        },
        "strategy_counts": dict(strategy_counts.most_common()),
        "per_puzzle": [
            {
                "puzzle_id": pid,
                "incumbent_len": results_by_id[pid]["incumbent_len"],
                "final_len": results_by_id[pid]["final_len"],
                "saved": results_by_id[pid]["saved"],
                "bank_dags": len(results_by_id[pid]["bank_entries"]),
                "min_dag_nodes": results_by_id[pid]["min_dag_nodes"],
                "compile_attempts": results_by_id[pid]["compile_attempts"],
                "elapsed_s": results_by_id[pid]["elapsed_s"],
            }
            for pid in cohort_ids
        ],
        "sha256": {
            "puzzles_csv": sha256_file(puzzles_csv),
            "baseline_csv": sha256_file(baseline_csv),
            "bank_jsonl": sha256_file(bank_path),
            "improved_csv": sha256_file(improved_csv_path),
            "g5b_constructor_cpp": sha256_file(DEFAULT_SRC),
        },
        "command": " ".join(sys.argv),
    }

    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(
        f"[G5-B {args.dataset}] cohort={len(cohort_ids)} bank_dags={total_bank_dags} "
        f"portfolio={baseline_total}->{final_total} (saved={baseline_total - final_total}) "
        f"wall={wall_elapsed:.2f}s"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
