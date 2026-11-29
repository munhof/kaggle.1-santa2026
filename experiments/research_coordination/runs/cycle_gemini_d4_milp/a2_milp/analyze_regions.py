"""Analyze expensive DAG regions on practice (calibration20) and S1 eligible (97) baselines.

Inspects:
- Practice 31,334 baseline (`combined_practice.csv`, `calibration20` IDs in `practice_ids.json`)
- S1 eligible 97 baseline (`scored_eligible_puzzles.csv`, `scored_eligible_baseline.csv`, `scored_eligible_ids.json`)
- Existing M1/M2/M3 candidate banks (`reports/dag_lns_multistart_*/candidate_bank.jsonl`),
  strictly filtered to eligible IDs and excluding all tkm2261 provenance IDs.

Writes `guided_regions.json` in this directory.
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_a4 import _state
from elf_calculator.optimizers.elf_partial import ordered

CYCLE_PREV = ROOT / "experiments/research_coordination/runs/cycle_43zo97pl"
PUBLIC_SOURCES = ROOT / "reports/public_frontier_128182/sources.csv"

PRACTICE_PUZZLES = ROOT / "practice_puzzles.csv"
PRACTICE_BASELINE = CYCLE_PREV / "validator/expanded/combined_practice.csv"
PRACTICE_IDS = CYCLE_PREV / "practice_ids.json"

SCORED_PUZZLES = CYCLE_PREV / "scored_eligible_puzzles.csv"
SCORED_BASELINE = CYCLE_PREV / "scored_eligible_baseline.csv"
SCORED_IDS = CYCLE_PREV / "scored_eligible_ids.json"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_blocked_ids() -> set[str]:
    blocked: set[str] = set()
    with PUBLIC_SOURCES.open() as fp:
        for row in csv.DictReader(fp):
            if "tkm2261" in row["source"]:
                blocked.add(row["id"])
    return blocked


def normalize_rule(op: str, a: int, b: int) -> tuple[str, int, int]:
    if op in ("+", "*") and a > b:
        a, b = b, a
    return (op, a, b)


def trace_live_dag(puzzle: Puzzle, program: list) -> dict[int, tuple[str, int, int]]:
    validate(puzzle, program)
    state = _state(puzzle, program)
    first: dict[int, tuple[str, int, int]] = {}
    seeds = set(puzzle.starting_values)
    for i, (op, a, b, dest) in enumerate(program):
        val = state[i + 1][dest]
        if val not in seeds:
            first.setdefault(val, normalize_rule(op, state[i][a], state[i][b]))
    order = ordered(puzzle.starting_values, puzzle.targets, first)
    if order is None:
        raise ValueError(f"Live DAG ordering failed for {puzzle.id}")
    return {v: first[v] for v in order}


def load_puzzles(path: Path, ids: set[str]) -> dict[str, Puzzle]:
    with path.open() as fp:
        return {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(fp) if r["id"] in ids}


def load_programs(path: Path, ids: set[str]) -> dict[str, list]:
    with path.open() as fp:
        return {r["id"]: json.loads(r["program"]) for r in csv.DictReader(fp) if r["id"] in ids}


def load_m_banks(eligible_ids: set[str], blocked_ids: set[str]) -> tuple[dict[str, dict], list[str]]:
    """Load M1/M2/M3 candidate banks strictly filtered to eligible_ids and excluding blocked_ids."""
    bank_paths = sorted((ROOT / "reports").glob("dag_lns_multistart_*/candidate_bank.jsonl"))
    stats: dict[str, dict] = {
        pid: {"bank_dags": 0, "bank_producers": set(), "strategies": Counter()}
        for pid in eligible_ids
    }
    used_files: list[str] = []
    for path in bank_paths:
        if not path.is_file() or path.stat().st_size == 0:
            continue
        file_hit = False
        with path.open() as fp:
            for line in fp:
                if not line.strip():
                    continue
                rec = json.loads(line)
                pid = rec.get("puzzle_id")
                if pid in blocked_ids or pid not in eligible_ids:
                    continue
                file_hit = True
                entry = stats[pid]
                entry["bank_dags"] += 1
                entry["strategies"][rec.get("source_strategy", "unknown")] += 1
                for recipe in rec.get("dag_recipes", ()):
                    val, op, a, b = recipe
                    entry["bank_producers"].add((val, normalize_rule(op, a, b)))
        if file_hit:
            used_files.append(str(path.relative_to(ROOT)))
    return stats, used_files


def analyze_puzzle(puzzle: Puzzle, program: list, bank_info: dict) -> dict:
    dag = trace_live_dag(puzzle, program)
    seeds = set(puzzle.starting_values)
    target_set = set(puzzle.targets)
    non_seed_targets = [t for t in puzzle.targets if t not in seeds]

    # Out-degree within DAG (consumers among DAG nodes)
    consumers: dict[int, set[int]] = defaultdict(set)
    for v, (_, a, b) in dag.items():
        for arg in (a, b):
            if arg in dag:
                consumers[arg].add(v)

    # Ancestor cones per target (excluding seeds)
    ancestors: dict[int, set[int]] = {}
    for t in non_seed_targets:
        cone: set[int] = set()
        stack = [t]
        while stack:
            cur = stack.pop()
            if cur in cone or cur not in dag:
                continue
            cone.add(cur)
            _, a, b = dag[cur]
            if a in dag:
                stack.append(a)
            if b in dag:
                stack.append(b)
        ancestors[t] = cone

    # Target membership count per DAG node
    node_target_count: Counter[int] = Counter()
    for t, cone in ancestors.items():
        for node in cone:
            node_target_count[node] += 1

    # Exclusive cones per target
    target_regions = []
    for t in non_seed_targets:
        cone = ancestors[t]
        excl = sorted(n for n in cone if node_target_count[n] == 1)
        target_regions.append(
            {
                "target": t,
                "exclusive_cone_size": len(excl),
                "total_cone_size": len(cone),
                "exclusive_nodes": excl[:25],
            }
        )
    target_regions.sort(key=lambda r: (-r["exclusive_cone_size"], -r["total_cone_size"], -r["target"]))

    # Low-reuse auxiliaries (non-target nodes with out-degree <= 1)
    low_reuse_aux = sorted(
        v for v in dag if v not in target_set and len(consumers[v]) <= 1
    )
    single_target_aux = sorted(
        v for v in dag if v not in target_set and node_target_count[v] == 1
    )

    # High-cost subgraphs: pairs of targets sharing <= 2 non-seed nodes with large combined exclusive cost,
    # and individual targets with largest exclusive cones.
    top_exclusive = target_regions[:5]
    top_exclusive_sum = sum(r["exclusive_cone_size"] for r in top_exclusive)

    # Bank coverage vs baseline
    baseline_producers = set(dag.items())
    bank_producers: set = bank_info["bank_producers"]
    new_bank_producers = bank_producers - baseline_producers
    values_with_bank_alt = {v for v, _ in new_bank_producers}
    covered_top_targets = sum(
        1 for r in top_exclusive if any(n in values_with_bank_alt for n in r["exclusive_nodes"])
    )

    # Priority score for guided D4/arithmetic/MILP targeting:
    # favors puzzles with large exclusive cones, many low-reuse auxiliaries, and physical overhead.
    physical_ops = len(program)
    dag_nodes = len(dag)
    register_overhead = physical_ops - dag_nodes
    priority_score = (
        top_exclusive_sum
        + 0.5 * len(low_reuse_aux)
        + 2.0 * register_overhead
    )

    return {
        "puzzle_id": puzzle.id,
        "physical_ops": physical_ops,
        "dag_nodes": dag_nodes,
        "register_overhead": register_overhead,
        "num_targets": len(puzzle.targets),
        "low_reuse_aux_count": len(low_reuse_aux),
        "low_reuse_aux_fraction": round(len(low_reuse_aux) / max(1, dag_nodes), 4),
        "single_target_aux_count": len(single_target_aux),
        "low_reuse_aux_sample": low_reuse_aux[:20],
        "top_exclusive_targets": top_exclusive,
        "top5_exclusive_cone_sum": top_exclusive_sum,
        "bank_dags": bank_info["bank_dags"],
        "bank_strategies": dict(bank_info["strategies"]),
        "bank_new_producers": len(new_bank_producers),
        "bank_values_with_alternatives": len(values_with_bank_alt),
        "top5_targets_with_bank_alts": covered_top_targets,
        "priority_score": round(priority_score, 2),
    }


def analyze_cohort(
    name: str,
    puzzles_csv: Path,
    baseline_csv: Path,
    ids_json: Path,
    blocked_ids: set[str],
) -> dict:
    ids = json.loads(ids_json.read_text())["selected_ids"]
    if set(ids) & blocked_ids:
        raise ValueError(f"Blocked provenance ID found in {name}: {sorted(set(ids) & blocked_ids)}")
    id_set = set(ids)
    puzzles = load_puzzles(puzzles_csv, id_set)
    programs = load_programs(baseline_csv, id_set)
    bank_stats, bank_files = load_m_banks(id_set, blocked_ids)

    entries = [analyze_puzzle(puzzles[pid], programs[pid], bank_stats[pid]) for pid in ids]
    ranked = sorted(entries, key=lambda e: (-e["priority_score"], -e["physical_ops"], e["puzzle_id"]))

    return {
        "cohort": name,
        "count": len(entries),
        "total_physical_ops": sum(e["physical_ops"] for e in entries),
        "total_dag_nodes": sum(e["dag_nodes"] for e in entries),
        "total_register_overhead": sum(e["register_overhead"] for e in entries),
        "total_low_reuse_aux": sum(e["low_reuse_aux_count"] for e in entries),
        "total_bank_dags": sum(e["bank_dags"] for e in entries),
        "puzzles_with_bank_dags": sum(1 for e in entries if e["bank_dags"] > 0),
        "bank_files_used": bank_files,
        "top_priority_puzzles": [
            {
                "puzzle_id": e["puzzle_id"],
                "priority_score": e["priority_score"],
                "physical_ops": e["physical_ops"],
                "dag_nodes": e["dag_nodes"],
                "top5_exclusive_cone_sum": e["top5_exclusive_cone_sum"],
                "low_reuse_aux_count": e["low_reuse_aux_count"],
                "bank_dags": e["bank_dags"],
                "bank_new_producers": e["bank_new_producers"],
            }
            for e in ranked[:15]
        ],
        "puzzles": {e["puzzle_id"]: e for e in entries},
    }


def main() -> None:
    blocked_ids = load_blocked_ids()
    practice_report = analyze_cohort(
        "practice_calibration20",
        PRACTICE_PUZZLES,
        PRACTICE_BASELINE,
        PRACTICE_IDS,
        blocked_ids,
    )
    scored_report = analyze_cohort(
        "scored_eligible_97",
        SCORED_PUZZLES,
        SCORED_BASELINE,
        SCORED_IDS,
        blocked_ids,
    )

    output = {
        "provenance_policy": {
            "sources_csv": str(PUBLIC_SOURCES.relative_to(ROOT)),
            "sources_csv_sha256": sha256_file(PUBLIC_SOURCES),
            "excluded_source": "tkm2261",
            "excluded_ids_count": len(blocked_ids),
            "excluded_s1_ids": ["scored_0223", "scored_0287", "scored_0369"],
        },
        "inputs_sha256": {
            str(PRACTICE_PUZZLES.relative_to(ROOT)): sha256_file(PRACTICE_PUZZLES),
            str(PRACTICE_BASELINE.relative_to(ROOT)): sha256_file(PRACTICE_BASELINE),
            str(PRACTICE_IDS.relative_to(ROOT)): sha256_file(PRACTICE_IDS),
            str(SCORED_PUZZLES.relative_to(ROOT)): sha256_file(SCORED_PUZZLES),
            str(SCORED_BASELINE.relative_to(ROOT)): sha256_file(SCORED_BASELINE),
            str(SCORED_IDS.relative_to(ROOT)): sha256_file(SCORED_IDS),
        },
        "cohorts": {
            "practice": practice_report,
            "scored": scored_report,
        },
    }

    out_path = HERE / "guided_regions.json"
    out_path.write_text(json.dumps(output, indent=2) + "\n")
    print(f"Wrote {out_path}")
    for key in ("practice", "scored"):
        c = output["cohorts"][key]
        print(
            f"[{key}] n={c['count']} phys={c['total_physical_ops']} dag={c['total_dag_nodes']} "
            f"overhead={c['total_register_overhead']} low_reuse={c['total_low_reuse_aux']} "
            f"bank_dags={c['total_bank_dags']} ({c['puzzles_with_bank_dags']}/{c['count']} puzzles)"
        )


if __name__ == "__main__":
    main()
