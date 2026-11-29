"""Guided 4-arm MILP DAG recombination runner for Santa 2026 (A2).

Arms:
  - prev:     M1/M2/M3 candidate banks + cycle_43zo97pl archived valid DAGs
  - d4:       D4 candidate bank (--d4-bank)
  - arith:    Arithmetic synthesis candidate bank (--arith-bank)
  - combined: prev + d4 + arith

Uses SciPy HiGHS (`milp_backend.choose`) + local B&B (`exact.optimize` / `exact.neighborhoods`),
compiles any structurally improved DAG with `select_schedule` (S0/S1/S3) and validates via
`validate()`.

Epistemology note:
  HiGHS MILP status 2 (`infeasible_bank_count`) certifies infeasibility ONLY over the finite
  candidate bank under the strict cutoff `< len(warm)`. It NEVER certifies global optimality.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from resource import RUSAGE_SELF, getrusage
from time import process_time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
CYCLE_PREV = ROOT / "experiments/research_coordination/runs/cycle_43zo97pl"
RECOMB_DIR = CYCLE_PREV / "recombination"
for p in (str(ROOT), str(RECOMB_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import numpy
import scipy

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_a4 import _state
from elf_calculator.optimizers.elf_partial import ordered
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from scripts.experimental_recipe_transfer import checked

import exact
import milp_backend

PUBLIC_SOURCES = ROOT / "reports/public_frontier_128182/sources.csv"
PRACTICE_PUZZLES = ROOT / "practice_puzzles.csv"
PRACTICE_BASELINE = CYCLE_PREV / "validator/expanded/combined_practice.csv"
PRACTICE_IDS = CYCLE_PREV / "practice_ids.json"

SCORED_PUZZLES = CYCLE_PREV / "scored_eligible_puzzles.csv"
SCORED_BASELINE = CYCLE_PREV / "scored_eligible_baseline.csv"
SCORED_IDS = CYCLE_PREV / "scored_eligible_ids.json"

FORBIDDEN_S1_IDS = frozenset({"scored_0223", "scored_0287", "scored_0369"})

WIDTH = 6
WINDOWS = 6
PREV_GRAPH_CAP = 20

EPISTEMOLOGY_NOTE = (
    "MILP status 2 (infeasible_bank_count) certifies infeasibility ONLY over the finite "
    "candidate bank under cutoff < len(incumbent); it does NOT certify global optimality."
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_blocked_ids() -> frozenset[str]:
    blocked = set(FORBIDDEN_S1_IDS)
    if PUBLIC_SOURCES.is_file():
        with PUBLIC_SOURCES.open() as fp:
            for row in csv.DictReader(fp):
                if "tkm2261" in row["source"]:
                    blocked.add(row["id"])
    return frozenset(blocked)


def validate_eligible_ids(ids: list[str], blocked: frozenset[str]) -> list[str]:
    overlap = sorted(set(ids) & blocked)
    if overlap:
        raise ValueError(f"Forbidden provenance IDs requested: {overlap}")
    return list(ids)


def normalize(value: int, op: str, a: int, b: int) -> tuple[int, tuple[str, int, int]]:
    if op in ("+", "*") and a > b:
        a, b = b, a
    return int(value), (str(op), int(a), int(b))


def graph_key(graph: dict[int, tuple[str, int, int]]) -> tuple:
    return tuple(sorted(graph.items()))


def live_graph(puzzle: Puzzle, graph: dict[int, tuple[str, int, int]]) -> dict[int, tuple[str, int, int]] | None:
    order = ordered(puzzle.starting_values, puzzle.targets, graph)
    if order is None:
        return None
    return {v: graph[v] for v in order}


def trace_program(puzzle: Puzzle, code: list) -> tuple[dict[int, tuple[str, int, int]], dict[int, set[tuple[str, int, int]]]]:
    validate(puzzle, code)
    state = _state(puzzle, code)
    first: dict[int, tuple[str, int, int]] = {}
    every: dict[int, set[tuple[str, int, int]]] = defaultdict(set)
    seeds = set(puzzle.starting_values)
    for i, (op, a, b, dest) in enumerate(code):
        value, rule = normalize(state[i + 1][dest], op, state[i][a], state[i][b])
        if value not in seeds:
            first.setdefault(value, rule)
            every[value].add(rule)
    live = live_graph(puzzle, first)
    if live is None:
        raise ValueError(f"Failed to order traced DAG for {puzzle.id}")
    return live, every


def parse_dag_recipes(raw) -> dict[int, tuple[str, int, int]]:
    """Parse dag_recipes from either [[v, op, a, b], ...] or {str(v): [op, a, b]}."""
    graph: dict[int, tuple[str, int, int]] = {}
    if isinstance(raw, dict):
        for k, rule in raw.items():
            v, norm = normalize(int(k), rule[0], rule[1], rule[2])
            graph[v] = norm
    elif isinstance(raw, list):
        for item in raw:
            v, norm = normalize(item[0], item[1], item[2], item[3])
            graph[v] = norm
    else:
        raise ValueError(f"Unsupported dag_recipes type: {type(raw).__name__}")
    return graph


def load_jsonl_bank(
    path: Path,
    eligible_ids: set[str],
    blocked: frozenset[str],
    tag: str,
) -> tuple[dict[str, list[tuple[str, dict[int, tuple[str, int, int]]]]], int]:
    """Load DAG candidates from a JSONL bank, strictly filtering to eligible_ids \\ blocked."""
    dags: dict[str, list[tuple[str, dict[int, tuple[str, int, int]]]]] = defaultdict(list)
    skipped_blocked = 0
    if not path.is_file() or path.stat().st_size == 0:
        return dags, skipped_blocked
    with path.open() as fp:
        for idx, line in enumerate(fp):
            if not line.strip():
                continue
            rec = json.loads(line)
            pid = rec.get("puzzle_id") or rec.get("id")
            if pid in blocked:
                skipped_blocked += 1
                continue
            if pid not in eligible_ids:
                continue
            raw_recipes = rec.get("dag_recipes")
            if raw_recipes is None:
                raw_recipes = rec.get("mixed_dag")
            if not raw_recipes:
                continue
            try:
                graph = parse_dag_recipes(raw_recipes)
            except (ValueError, KeyError, IndexError, TypeError):
                continue
            cid = rec.get("candidate_id") or f"row{idx}"
            dags[pid].append((f"{tag}:{cid}", graph))
    return dags, skipped_blocked


def load_prev_bank(
    dataset: str,
    eligible_ids: set[str],
    blocked: frozenset[str],
    puzzles: dict[str, Puzzle],
) -> tuple[dict[str, list[tuple[str, dict[int, tuple[str, int, int]]]]], list[str], int]:
    """Load M1/M2/M3 banks + cycle_43zo97pl archived valid DAGs, strictly filtered."""
    dags: dict[str, list[tuple[str, dict[int, tuple[str, int, int]]]]] = defaultdict(list)
    sources: list[str] = []
    total_skipped_blocked = 0

    jsonl_paths: list[Path] = []
    # 1. Existing M1/M2/M3 candidate banks under reports/dag_lns_multistart_*
    jsonl_paths.extend(sorted((ROOT / "reports").glob("dag_lns_multistart_*/candidate_bank.jsonl")))
    # 2. cycle_43zo97pl multistart eligible candidate banks
    jsonl_paths.extend(sorted((CYCLE_PREV / "multistart").glob("**/candidate_bank.jsonl")))
    # 3. cycle_43zo97pl recombination mixed DAGs
    jsonl_paths.extend(sorted((CYCLE_PREV / "recombination").glob(f"**/{dataset}_results.jsonl")))

    seen_paths: set[Path] = set()
    for path in jsonl_paths:
        rp = path.resolve()
        if rp in seen_paths or not path.is_file() or path.stat().st_size == 0:
            continue
        seen_paths.add(rp)
        rel = str(path.relative_to(ROOT))
        loaded, skipped = load_jsonl_bank(path, eligible_ids, blocked, tag=rel)
        total_skipped_blocked += skipped
        if loaded:
            sources.append(rel)
            for pid, items in loaded.items():
                dags[pid].extend(items)

    # 4. cycle_43zo97pl archived valid programs (traced to live DAGs)
    program_csvs = [
        CYCLE_PREV / "dag_lns" / f"{dataset}.csv",
        CYCLE_PREV / "multistart/eligible" / f"{dataset}.csv",
        CYCLE_PREV / "arithmetic" / f"{dataset}.csv",
        CYCLE_PREV / "synthesis" / f"{dataset}.csv",
        CYCLE_PREV / "recombination" / f"{dataset}.csv",
    ]
    for path in program_csvs:
        if not path.is_file() or path.stat().st_size == 0:
            continue
        rel = str(path.relative_to(ROOT))
        hit = False
        with path.open() as fp:
            for row in csv.DictReader(fp):
                pid = row.get("id")
                if pid in blocked:
                    total_skipped_blocked += 1
                    continue
                if pid not in eligible_ids:
                    continue
                try:
                    code = json.loads(row["program"])
                    g, _ = trace_program(puzzles[pid], code)
                except (ValueError, KeyError, json.JSONDecodeError):
                    continue
                dags[pid].append((f"{rel}#prog", g))
                hit = True
        if hit:
            sources.append(rel)

    return dags, sources, total_skipped_blocked


def validate_donor_dags(
    puzzle: Puzzle,
    donors: list[tuple[str, dict[int, tuple[str, int, int]]]],
) -> tuple[dict[tuple, tuple[str, dict[int, tuple[str, int, int]]]], int, int]:
    """Validate donor DAGs against puzzle value_limit and acyclicity/reachability."""
    valid_witnesses: dict[tuple, tuple[str, dict[int, tuple[str, int, int]]]] = {}
    valid_count = 0
    invalid_count = 0
    for src, donor in donors:
        try:
            if any(checked(*rule, puzzle.value_limit) != v for v, rule in donor.items()):
                invalid_count += 1
                continue
            full = live_graph(puzzle, donor)
            if full is None:
                invalid_count += 1
                continue
            valid_count += 1
            valid_witnesses.setdefault(graph_key(full), (src, full))
        except (ValueError, KeyError, TypeError, ZeroDivisionError):
            invalid_count += 1
    return valid_witnesses, valid_count, invalid_count


def select_diverse_graphs(
    witnesses: dict[tuple, tuple[str, dict[int, tuple[str, int, int]]]],
    incumbent: dict[int, tuple[str, int, int]],
    cap: int,
) -> list[dict[int, tuple[str, int, int]]]:
    choices = sorted(witnesses.items(), key=lambda item: (len(item[1][1]), item[1][0]))
    selected = [item[1][1] for item in choices[: cap // 2]]
    already = {r for g in [incumbent, *selected] for r in g.items()}
    rest = [(frozenset(key), g) for key, (_, g) in choices[cap // 2 :]]
    while rest and len(selected) < cap:
        idx = max(range(len(rest)), key=lambda i: len(rest[i][0] - already) / max(1, len(rest[i][0])))
        _, g = rest.pop(idx)
        selected.append(g)
        already.update(g.items())
    return selected


def recombine_puzzle(
    puzzle: Puzzle,
    baseline_code: list,
    prev_donors: list[tuple[str, dict[int, tuple[str, int, int]]]],
    priority_donors: list[tuple[str, dict[int, tuple[str, int, int]]]],
    seconds: float,
) -> tuple[list, dict[int, tuple[str, int, int]] | None, dict]:
    """Run B&B + HiGHS MILP recombination on one puzzle, compile via S0/S1/S3, and validate."""
    started = process_time()
    baseline_dag, incumbent_ops = trace_program(puzzle, baseline_code)
    baseline_key = graph_key(baseline_dag)
    baseline_producers = {(v, r) for v, rs in incumbent_ops.items() for r in rs}
    baseline_producers.update(baseline_dag.items())

    # Validate previous donors and priority (d4 / arith) donors separately
    prev_valid, prev_valid_n, prev_invalid_n = validate_donor_dags(puzzle, prev_donors)
    prio_valid, prio_valid_n, prio_invalid_n = validate_donor_dags(puzzle, priority_donors)

    all_witnesses: dict[tuple, tuple[str, dict[int, tuple[str, int, int]]]] = {
        baseline_key: ("baseline", baseline_dag)
    }
    for k, v in prev_valid.items():
        all_witnesses.setdefault(k, v)
    for k, v in prio_valid.items():
        all_witnesses.setdefault(k, v)

    # Keep diverse prev graphs up to cap, and ALWAYS keep all validated priority (d4/arith) graphs
    selected_prev = select_diverse_graphs(prev_valid, baseline_dag, PREV_GRAPH_CAP) if prev_valid else []
    selected_prio = [g for _, g in prio_valid.values()]
    pool_graphs = [baseline_dag, *selected_prev, *selected_prio]

    # Build combined producer pool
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
            found.setdefault(graph_key(g), g)

    # Phase 1: local neighborhood branch-and-bound warm-start
    deadline = started + seconds
    branch_deadline = started + seconds * 0.25
    bnb_stats: Counter[str] = Counter()
    if new_producers > 0:
        for window in exact.neighborhoods(pool, shortest, seed_values, puzzle.targets, WIDTH, WINDOWS):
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
                live = live_graph(puzzle, cand)
                if live is not None:
                    found.setdefault(graph_key(live), live)
            bnb_stats["local_searches"] += 1
            bnb_stats["local_proven"] += int(stats.pop("proven"))
            bnb_stats.update(stats)

    warm = min((shortest, *found.values()), key=len)

    # Phase 2: Full-pool HiGHS MILP under strict cutoff < len(warm)
    time_left = max(0.0, deadline - process_time() - min(0.05, seconds * 0.05))
    if new_producers > 0 and time_left > 0:
        model_best, milp_stats = milp_backend.choose(seed_values, puzzle.targets, pool, warm, time_left)
    else:
        model_best, milp_stats = warm, {
            "milp_status": None,
            "milp_gap": None,
            "milp_dual_bound": None,
            "milp_nodes": None,
            "milp_cpu": 0.0,
        }

    if len(model_best) < len(warm):
        model_live = live_graph(puzzle, model_best)
        if model_live is None or len(model_live) != len(model_best):
            raise ValueError(f"Unexpected invalid MILP incumbent for {puzzle.id}")
        found.setdefault(graph_key(model_live), model_live)

    minimal_dag_nodes = min(len(warm), *(len(g) for g in found.values())) if found else len(warm)
    structural_improved = minimal_dag_nodes < len(baseline_dag)

    # Phase 3: Physical compilation (S0/S1/S3 via select_schedule) + independent validate()
    best_code = baseline_code
    best_graph: dict[int, tuple[str, int, int]] | None = None
    winner = "baseline"
    compilations = 0

    candidates = sorted(
        (g for g in found.values() if len(g) < len(best_code)),
        key=len,
    )
    for cand in candidates[:PREV_GRAPH_CAP]:
        if len(cand) >= len(best_code):
            break
        program, outcome = select_schedule(puzzle, best_code, cand)
        compilations += 1
        if len(program) < len(best_code):
            validate(puzzle, program)
            best_code = program
            best_graph = cand
            winner = outcome["winner"]

    saved = len(baseline_code) - len(best_code)
    physical_improved = saved > 0
    milp_status = milp_stats.get("milp_status")
    infeasible_restricted_bank = milp_status == 2

    metrics = {
        "puzzle_id": puzzle.id,
        "baseline_physical": len(baseline_code),
        "final_physical": len(best_code),
        "saved": saved,
        "baseline_dag_nodes": len(baseline_dag),
        "minimal_dag_nodes": minimal_dag_nodes,
        "structural_improvement": int(structural_improved),
        "physical_improvement": int(physical_improved),
        "winner": winner,
        "valid_dags": prev_valid_n + prio_valid_n,
        "invalid_dags": prev_invalid_n + prio_invalid_n,
        "unique_witnesses": len(all_witnesses),
        "new_producers": new_producers,
        "pool_values": len(pool),
        "pool_rules": sum(len(rs) for rs in pool.values()),
        "compilations": compilations,
        "milp_status": milp_status,
        "infeasible_restricted_bank": infeasible_restricted_bank,
        "milp_cpu": milp_stats.get("milp_cpu", 0.0),
        "milp_nodes": milp_stats.get("milp_nodes"),
        "cpu_s": process_time() - started,
        "bnb_local_searches": bnb_stats["local_searches"],
        "bnb_states": bnb_stats["states"],
    }
    return best_code, best_graph, metrics


def load_dataset(dataset: str, blocked: frozenset[str]) -> tuple[list[str], dict[str, Puzzle], dict[str, list], dict[str, str]]:
    if dataset == "practice":
        puzzles_path, baseline_path, ids_path = PRACTICE_PUZZLES, PRACTICE_BASELINE, PRACTICE_IDS
    elif dataset == "scored":
        puzzles_path, baseline_path, ids_path = SCORED_PUZZLES, SCORED_BASELINE, SCORED_IDS
    else:
        raise ValueError(f"Unknown dataset: {dataset}")

    ids = validate_eligible_ids(json.loads(ids_path.read_text())["selected_ids"], blocked)
    id_set = set(ids)
    with puzzles_path.open() as fp:
        puzzles = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(fp) if r["id"] in id_set}
    with baseline_path.open() as fp:
        baselines = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(fp) if r["id"] in id_set}

    hashes = {
        str(puzzles_path.relative_to(ROOT)): sha256_file(puzzles_path),
        str(baseline_path.relative_to(ROOT)): sha256_file(baseline_path),
        str(ids_path.relative_to(ROOT)): sha256_file(ids_path),
    }
    return ids, puzzles, baselines, hashes


def main() -> None:
    parser = argparse.ArgumentParser(description="Guided 4-arm MILP DAG recombination runner (A2).")
    parser.add_argument("--arm", choices=("prev", "d4", "arith", "combined"), required=True)
    parser.add_argument("--dataset", choices=("practice", "scored"), required=True)
    parser.add_argument("--seconds", type=float, default=2.0, help="MILP + B&B time limit per puzzle.")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--d4-bank", type=Path, default=None, help="Optional D4 JSONL candidate bank.")
    parser.add_argument("--arith-bank", type=Path, default=None, help="Optional arithmetic JSONL candidate bank.")
    parser.add_argument("--ids", type=str, default=None, help="Optional comma-separated subset of eligible IDs.")
    args = parser.parse_args()

    if args.seconds <= 0:
        parser.error("--seconds must be positive")

    blocked = load_blocked_ids()
    ids, puzzles, baselines, input_hashes = load_dataset(args.dataset, blocked)
    if args.ids:
        requested = [x.strip() for x in args.ids.split(",") if x.strip()]
        validate_eligible_ids(requested, blocked)
        missing = [x for x in requested if x not in puzzles]
        if missing:
            parser.error(f"IDs not in eligible {args.dataset} cohort: {missing}")
        ids = requested

    id_set = set(ids)
    prev_dags: dict[str, list] = defaultdict(list)
    priority_dags: dict[str, list] = defaultdict(list)
    bank_sources: list[str] = []
    skipped_blocked = 0

    if args.arm in ("prev", "combined"):
        loaded_prev, prev_sources, sk = load_prev_bank(args.dataset, id_set, blocked, puzzles)
        skipped_blocked += sk
        bank_sources.extend(prev_sources)
        for pid, items in loaded_prev.items():
            prev_dags[pid].extend(items)

    if args.arm in ("d4", "combined") and args.d4_bank is not None:
        loaded_d4, sk = load_jsonl_bank(args.d4_bank, id_set, blocked, tag="d4")
        skipped_blocked += sk
        bank_sources.append(str(args.d4_bank))
        for pid, items in loaded_d4.items():
            priority_dags[pid].extend(items)

    if args.arm in ("arith", "combined") and args.arith_bank is not None:
        loaded_arith, sk = load_jsonl_bank(args.arith_bank, id_set, blocked, tag="arith")
        skipped_blocked += sk
        bank_sources.append(str(args.arith_bank))
        for pid, items in loaded_arith.items():
            priority_dags[pid].extend(items)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = args.out_dir / f"{args.arm}_improved.csv"
    jsonl_path = args.out_dir / f"{args.arm}_results.jsonl"
    summary_path = args.out_dir / f"{args.arm}_summary.json"

    run_start = process_time()
    milp_status_counts: Counter[str] = Counter()
    totals = Counter()

    with csv_path.open("w", newline="") as csv_fp, jsonl_path.open("w") as events_fp:
        writer = csv.writer(csv_fp)
        writer.writerow(("id", "program"))
        for k, pid in enumerate(ids, 1):
            program, graph, row = recombine_puzzle(
                puzzles[pid],
                baselines[pid],
                prev_dags[pid],
                priority_dags[pid],
                args.seconds,
            )
            if len(program) < len(baselines[pid]):
                validate(puzzles[pid], program)
                writer.writerow((pid, json.dumps(program, separators=(",", ":"))))
            totals["evaluated"] += 1
            totals["new_producers"] += row["new_producers"]
            totals["valid_dags"] += row["valid_dags"]
            totals["invalid_dags"] += row["invalid_dags"]
            totals["structural_improvements"] += row["structural_improvement"]
            totals["physical_improvements"] += row["physical_improvement"]
            totals["saved"] += row["saved"]
            totals["infeasible_bank_count"] += int(row["infeasible_restricted_bank"])
            milp_status_counts[str(row["milp_status"])] += 1
            print(json.dumps(row, separators=(",", ":")), file=events_fp, flush=True)
            if k % 10 == 0 or k == len(ids):
                print(
                    f"[{args.arm}/{args.dataset}] {k}/{len(ids)} saved={totals['saved']} "
                    f"phys={totals['physical_improvements']} struct={totals['structural_improvements']}",
                    flush=True,
                )

    summary = {
        "arm": args.arm,
        "dataset": args.dataset,
        "seconds_per_puzzle": args.seconds,
        "epistemology_note": EPISTEMOLOGY_NOTE,
        "evaluated": totals["evaluated"],
        "cpu_s": round(process_time() - run_start, 4),
        "max_rss_kib": getrusage(RUSAGE_SELF).ru_maxrss,
        "new_producers": totals["new_producers"],
        "valid_dags": totals["valid_dags"],
        "invalid_dags": totals["invalid_dags"],
        "structural_improvements": totals["structural_improvements"],
        "physical_improvements": totals["physical_improvements"],
        "saved": totals["saved"],
        "milp_status": dict(milp_status_counts),
        "infeasible_bank_count": totals["infeasible_bank_count"],
        "skipped_blocked_bank_records": skipped_blocked,
        "excluded_provenance_s1": sorted(FORBIDDEN_S1_IDS),
        "solver": {"scipy": scipy.__version__, "numpy": numpy.__version__},
        "input_sha256": input_hashes,
        "bank_sources": bank_sources,
        "outputs": {
            "improved_csv": str(csv_path),
            "results_jsonl": str(jsonl_path),
        },
    }
    summary_path.write_text(json.dumps(summary, indent=2) + "\n")
    print(f"Wrote {summary_path}")


if __name__ == "__main__":
    main()
