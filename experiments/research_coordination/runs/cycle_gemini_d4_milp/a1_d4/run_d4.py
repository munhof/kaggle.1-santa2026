"""CLI runner for A1 Multi-Target D4 DAG-LNS engine and Guided MILP bank emitter."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
import hashlib
import json
from pathlib import Path
import resource
import subprocess
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.dag_lns_driver import canonical_dag_hash, sha256_file
from elf_calculator.optimizers.elf_partial import ordered, recipes
from elf_calculator.optimizers.elf_schedule_select import select_schedule

CPP_SOURCE = HERE / "dag_lns_d4_multi.cpp"
DEFAULT_BINARY = HERE / "dag_lns_d4_multi"

EXCLUDED_TKM_IDS = {"scored_0223", "scored_0287", "scored_0369"}

DATASET_DEFAULTS = {
    "practice": {
        "puzzles": REPO_ROOT / "practice_puzzles.csv",
        "baseline": REPO_ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/validator/expanded/combined_practice.csv",
        "ids": REPO_ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/practice_ids.json",
    },
    "scored": {
        "puzzles": REPO_ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv",
        "baseline": REPO_ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_baseline.csv",
        "ids": REPO_ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_ids.json",
    },
}


def ensure_d4_binary(binary_path: Path = DEFAULT_BINARY) -> dict:
    """Compile dag_lns_d4_multi.cpp with g++ -O3 -std=c++20 if needed."""
    if not CPP_SOURCE.exists():
        raise FileNotFoundError(f"Missing C++ source: {CPP_SOURCE}")
    needs_build = (not binary_path.exists()) or (binary_path.stat().st_mtime < CPP_SOURCE.stat().st_mtime)
    flags = ["-O3", "-std=c++20"]
    if needs_build:
        cmd = ["g++", *flags, "-o", str(binary_path), str(CPP_SOURCE)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"Compilation failed:\n{proc.stderr}")
    ver = subprocess.check_output(["g++", "--version"], text=True).splitlines()[0].strip()
    return {
        "binary_path": str(binary_path),
        "source_path": str(CPP_SOURCE),
        "source_sha256": sha256_file(CPP_SOURCE),
        "binary_sha256": sha256_file(binary_path),
        "compiler_version": ver,
        "flags": flags,
    }


def serialize_d4_input(
    puzzle: Puzzle,
    graph: dict[int, tuple[str, int, int]],
    *,
    seconds: float = 2.0,
    seed: int = 42,
    delta: int = 1,
    enable_d1_d3: bool = False,
    enable_d4: bool = True,
    enable_d4_multi: bool = True,
    enable_plateau: bool = True,
    max_emit: int = 40,
    max_plateau: int = 24,
    max_cluster: int = 4,
    beam_width: int = 16,
    max_depth: int = 10,
) -> str:
    lines = [
        f"LIMIT {puzzle.value_limit}",
        f"SECONDS {seconds:.4f}",
        f"SEED {seed}",
        f"MAX_CLUSTER {max_cluster}",
        f"BEAM_WIDTH {beam_width}",
        f"MAX_DEPTH {max_depth}",
        f"PERTURB_DELTA {delta}",
        f"MAX_PLATEAU {max_plateau}",
        f"MAX_EMIT {max_emit}",
        f"ENABLE_D1 {1 if enable_d1_d3 else 0}",
        f"ENABLE_D2 {1 if enable_d1_d3 else 0}",
        f"ENABLE_D3 {1 if enable_d1_d3 else 0}",
        f"ENABLE_D4 {1 if enable_d4 else 0}",
        f"ENABLE_D4_MULTI {1 if enable_d4_multi else 0}",
        "ENABLE_HUBS 1",
        "ENABLE_DIVISION 1",
        f"ENABLE_PLATEAU {1 if enable_plateau else 0}",
        "SEEDS " + " ".join(str(v) for v in puzzle.starting_values),
        "TARGETS " + " ".join(str(v) for v in puzzle.targets),
    ]
    for v, (op, a, b) in graph.items():
        lines.append(f"RECIPE {v} {op} {a} {b}")
    lines.append("END")
    return "\n".join(lines) + "\n"


def _cpu_seconds() -> float:
    ranks = (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)
    return sum(r.ru_utime + r.ru_stime for r in (resource.getrusage(k) for k in ranks))


def _load_csv_by_id(path: Path, required_ids: list[str]) -> dict[str, dict]:
    req = set(required_ids)
    rows: dict[str, dict] = {}
    with path.open(newline="") as handle:
        for row in csv.DictReader(handle):
            pid = row["id"]
            if pid in req:
                if pid in rows:
                    raise ValueError(f"Duplicate puzzle id {pid} in {path}")
                rows[pid] = row
    missing = req - set(rows)
    if missing:
        raise ValueError(f"Missing {len(missing)} IDs in {path}: {sorted(missing)[:5]}")
    return rows


def _process_one_puzzle(task: dict) -> dict:
    """Run dag_lns_d4_multi on one puzzle, validate bank DAGs, compile strict improvements."""
    t_wall = perf_counter()
    t_cpu = _cpu_seconds()

    binary_path = task["binary_path"]
    puzzle = Puzzle.from_dict(task["puzzle_row"])
    incumbent = json.loads(task["baseline_program"])
    validate(puzzle, incumbent)

    all_recs = recipes(puzzle, incumbent)
    initial_seeds = set(puzzle.starting_values)
    live = ordered(initial_seeds, puzzle.targets, all_recs)
    if live is None:
        raise ValueError(f"Incumbent DAG has cycle for {puzzle.id}")
    live_graph = {v: all_recs[v] for v in live}
    initial_dag_nodes = len(live_graph)

    payload = serialize_d4_input(
        puzzle,
        live_graph,
        seconds=task["seconds"],
        seed=task["seed"],
        delta=task["delta"],
        enable_d1_d3=task["enable_d1_d3"],
        enable_d4=True,
        enable_d4_multi=True,
        enable_plateau=True,
        max_emit=task["max_emit"],
        max_plateau=task["max_plateau"],
    )

    timeout_s = max(20.0, 4.0 * task["seconds"] + 10.0)
    proc = subprocess.run(
        [binary_path],
        input=payload,
        capture_output=True,
        text=True,
        check=True,
        timeout=timeout_s,
    )

    messages = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    if not messages or messages[-1].get("type") != "summary":
        raise RuntimeError(f"Missing summary message from dag_lns_d4_multi for {puzzle.id}")

    cpp_summary = messages[-1]
    raw_candidates = [m for m in messages[:-1] if m.get("type") == "candidate"]

    seen_hashes: set[str] = {canonical_dag_hash(live_graph)}
    bank_entries: list[dict] = []
    best_program = incumbent
    best_len = len(incumbent)
    best_dag_nodes = initial_dag_nodes
    strict_dag_candidates = 0
    compiled_strict = 0
    compile_errors = 0

    for idx, event in enumerate(raw_candidates):
        cand_recipes = event.get("recipes", [])
        cand_graph = {int(v): (str(op), int(a), int(b)) for v, op, a, b in cand_recipes}
        cand_order = ordered(initial_seeds, puzzle.targets, cand_graph)
        if cand_order is None or len(cand_order) != len(cand_graph):
            continue

        dag_hash = canonical_dag_hash(cand_graph)
        if dag_hash in seen_hashes:
            continue
        seen_hashes.add(dag_hash)

        ordered_recipes = [
            [int(v), str(cand_graph[v][0]), int(cand_graph[v][1]), int(cand_graph[v][2])]
            for v in cand_order
        ]
        dag_nodes = len(ordered_recipes)
        cand_id = f"{puzzle.id}_d4_{idx:03d}_{dag_hash[:8]}"

        bank_entries.append(
            {
                "puzzle_id": puzzle.id,
                "candidate_id": cand_id,
                "source": "d4_multi",
                "dag_nodes": dag_nodes,
                "dag_recipes": ordered_recipes,
            }
        )

        if dag_nodes < best_dag_nodes:
            best_dag_nodes = dag_nodes

        if dag_nodes < initial_dag_nodes:
            strict_dag_candidates += 1
            try:
                program, _sched = select_schedule(puzzle, incumbent, cand_graph)
                compiled_strict += 1
                info = validate(puzzle, program)
                if info["steps"] < best_len:
                    best_len = info["steps"]
                    best_program = program
            except (ValueError, KeyError, IndexError, TypeError, RecursionError):
                compile_errors += 1

    return {
        "puzzle_id": puzzle.id,
        "baseline_steps": len(incumbent),
        "best_steps": best_len,
        "saved_steps": len(incumbent) - best_len,
        "initial_dag_nodes": initial_dag_nodes,
        "best_dag_nodes": best_dag_nodes,
        "strict_dag_candidates": strict_dag_candidates,
        "compiled_strict": compiled_strict,
        "compile_errors": compile_errors,
        "improved": best_len < len(incumbent),
        "best_program": best_program if best_len < len(incumbent) else None,
        "bank_entries": bank_entries,
        "cpp_summary": cpp_summary,
        "cpu_seconds": _cpu_seconds() - t_cpu,
        "wall_seconds": perf_counter() - t_wall,
    }


def run_dataset(
    *,
    dataset: str,
    seconds: float,
    delta: int,
    out_dir: Path,
    workers: int = 1,
    seed: int = 42,
    enable_d1_d3: bool = False,
    max_emit: int = 40,
    max_plateau: int = 24,
    puzzles_csv: Path | None = None,
    baseline_csv: Path | None = None,
    ids_json: Path | None = None,
    binary_path: Path = DEFAULT_BINARY,
) -> dict:
    if dataset not in DATASET_DEFAULTS:
        raise ValueError(f"Unsupported dataset: {dataset}")
    if not (1 <= workers <= 4):
        raise ValueError(f"--workers must be between 1 and 4, got {workers}")

    defaults = DATASET_DEFAULTS[dataset]
    puzzles_path = puzzles_csv or defaults["puzzles"]
    baseline_path = baseline_csv or defaults["baseline"]
    ids_path = ids_json or defaults["ids"]

    ids_data = json.loads(ids_path.read_text())
    ids: list[str] = list(ids_data["selected_ids"] if isinstance(ids_data, dict) else ids_data)

    if dataset == "scored":
        if len(ids) != 97 or len(set(ids)) != 97:
            raise ValueError(f"Scored eligible dataset must have strictly 97 unique IDs, got {len(ids)}")
        forbidden = EXCLUDED_TKM_IDS & set(ids)
        if forbidden:
            raise ValueError(f"Forbidden tkm2261 IDs present: {sorted(forbidden)}")

    bin_meta = ensure_d4_binary(binary_path)
    puzzle_rows = _load_csv_by_id(puzzles_path, ids)
    baseline_rows = _load_csv_by_id(baseline_path, ids)

    out_dir.mkdir(parents=True, exist_ok=True)
    bank_path = out_dir / f"{dataset}_d4_bank.jsonl"
    improved_csv_path = out_dir / f"{dataset}_d4_improved.csv"
    summary_path = out_dir / f"{dataset}_d4_summary.json"

    tasks = [
        {
            "binary_path": bin_meta["binary_path"],
            "puzzle_row": puzzle_rows[pid],
            "baseline_program": baseline_rows[pid]["program"],
            "seconds": seconds,
            "seed": seed,
            "delta": delta,
            "enable_d1_d3": enable_d1_d3,
            "max_emit": max_emit,
            "max_plateau": max_plateau,
        }
        for pid in ids
    ]

    t_wall_all = perf_counter()
    results_by_id: dict[str, dict] = {}
    if workers == 1:
        for task in tasks:
            res = _process_one_puzzle(task)
            results_by_id[res["puzzle_id"]] = res
    else:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(_process_one_puzzle, task) for task in tasks]
            for fut in as_completed(futs):
                res = fut.result()
                results_by_id[res["puzzle_id"]] = res

    total_bank_candidates = 0
    improved_rows: list[tuple[str, list]] = []
    total_baseline_steps = 0
    total_new_steps = 0
    total_dag_saved = 0
    total_cpu_seconds = 0.0
    total_invalid_cycle = 0
    total_invalid_missing = 0
    total_invalid_arith = 0
    total_d4_tries = 0
    total_d4_multi_tries = 0
    per_puzzle: list[dict] = []

    with bank_path.open("w", encoding="utf-8") as bank_f:
        for pid in ids:
            res = results_by_id[pid]
            total_baseline_steps += res["baseline_steps"]
            total_new_steps += res["best_steps"]
            total_dag_saved += res["initial_dag_nodes"] - res["best_dag_nodes"]
            total_cpu_seconds += res["cpu_seconds"]

            cs = res["cpp_summary"]
            total_invalid_cycle += int(cs.get("invalid_cycle", 0))
            total_invalid_missing += int(cs.get("invalid_missing_dep", 0))
            total_invalid_arith += int(cs.get("invalid_arithmetic", 0))
            total_d4_tries += int(cs.get("d4_tries", 0))
            total_d4_multi_tries += int(cs.get("d4_multi_tries", 0))

            for entry in res["bank_entries"]:
                bank_f.write(json.dumps(entry, separators=(",", ":")) + "\n")
                total_bank_candidates += 1

            if res["improved"] and res["best_program"] is not None:
                improved_rows.append((pid, res["best_program"]))

            per_puzzle.append(
                {
                    "puzzle_id": pid,
                    "baseline_steps": res["baseline_steps"],
                    "best_steps": res["best_steps"],
                    "saved_steps": res["saved_steps"],
                    "initial_dag_nodes": res["initial_dag_nodes"],
                    "best_dag_nodes": res["best_dag_nodes"],
                    "bank_candidates": len(res["bank_entries"]),
                    "strict_dag_candidates": res["strict_dag_candidates"],
                    "d4_tries": int(cs.get("d4_tries", 0)),
                    "d4_multi_tries": int(cs.get("d4_multi_tries", 0)),
                    "invalid_cycle": int(cs.get("invalid_cycle", 0)),
                    "cpu_seconds": round(res["cpu_seconds"], 4),
                }
            )

    with improved_csv_path.open("w", newline="", encoding="utf-8") as csv_f:
        writer = csv.writer(csv_f)
        writer.writerow(("id", "program"))
        for pid, prog in improved_rows:
            writer.writerow((pid, json.dumps(prog, separators=(",", ":"))))

    summary = {
        "dataset": dataset,
        "puzzles_evaluated": len(ids),
        "workers": workers,
        "seconds_per_puzzle": seconds,
        "delta": delta,
        "seed": seed,
        "enable_d1_d3": enable_d1_d3,
        "total_baseline_steps": total_baseline_steps,
        "total_new_steps": total_new_steps,
        "total_saved_steps": total_baseline_steps - total_new_steps,
        "improved_puzzles": len(improved_rows),
        "improved_ids": [pid for pid, _ in improved_rows],
        "total_dag_nodes_saved": total_dag_saved,
        "total_bank_candidates": total_bank_candidates,
        "total_d4_tries": total_d4_tries,
        "total_d4_multi_tries": total_d4_multi_tries,
        "total_invalid_cycle": total_invalid_cycle,
        "total_invalid_missing_dep": total_invalid_missing,
        "total_invalid_arithmetic": total_invalid_arith,
        "cpu_seconds": round(total_cpu_seconds, 4),
        "wall_seconds": round(perf_counter() - t_wall_all, 4),
        "binary": bin_meta,
        "inputs_sha256": {
            str(puzzles_path): sha256_file(puzzles_path),
            str(baseline_path): sha256_file(baseline_path),
            str(ids_path): sha256_file(ids_path),
        },
        "outputs": {
            "bank_jsonl": str(bank_path),
            "bank_sha256": sha256_file(bank_path),
            "improved_csv": str(improved_csv_path),
            "improved_csv_sha256": sha256_file(improved_csv_path),
        },
        "per_puzzle": per_puzzle,
    }
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", choices=("practice", "scored"), required=True)
    parser.add_argument("--seconds", type=float, default=2.0)
    parser.add_argument("--delta", type=int, default=1)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-emit", type=int, default=40)
    parser.add_argument("--max-plateau", type=int, default=24)
    parser.add_argument("--enable-d1-d3", action="store_true")
    parser.add_argument("--puzzles-csv", type=Path, default=None)
    parser.add_argument("--baseline-csv", type=Path, default=None)
    parser.add_argument("--ids-json", type=Path, default=None)
    args = parser.parse_args()

    summary = run_dataset(
        dataset=args.dataset,
        seconds=args.seconds,
        delta=args.delta,
        out_dir=args.out_dir.resolve(),
        workers=args.workers,
        seed=args.seed,
        enable_d1_d3=args.enable_d1_d3,
        max_emit=args.max_emit,
        max_plateau=args.max_plateau,
        puzzles_csv=args.puzzles_csv,
        baseline_csv=args.baseline_csv,
        ids_json=args.ids_json,
    )
    print(
        json.dumps(
            {
                "dataset": summary["dataset"],
                "puzzles_evaluated": summary["puzzles_evaluated"],
                "improved_puzzles": summary["improved_puzzles"],
                "total_saved_steps": summary["total_saved_steps"],
                "total_bank_candidates": summary["total_bank_candidates"],
                "cpu_seconds": summary["cpu_seconds"],
                "wall_seconds": summary["wall_seconds"],
            }
        )
    )


if __name__ == "__main__":
    main()
