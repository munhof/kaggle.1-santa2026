"""Línea 3 — 4-arm MILP Evaluation & Complementarity Analysis (prev, g5a, g5b, combined)."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import sys
from time import process_time

REPO_ROOT = Path(__file__).resolve().parents[5]
CYCLE_PREV = REPO_ROOT / "experiments/research_coordination/runs/cycle_gemini_d4_milp"
CYCLE_43 = REPO_ROOT / "experiments/research_coordination/runs/cycle_43zo97pl"
RECOMB_DIR = CYCLE_43 / "recombination"
PUBLIC_SOURCES = REPO_ROOT / "reports/public_frontier_128182/sources.csv"

for p in (str(REPO_ROOT), str(RECOMB_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_a4 import _state
from elf_calculator.optimizers.elf_partial import ordered
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from exact import neighborhoods, optimize
from milp_backend import choose as milp_choose

STATUS_NAMES = {0: "OPTIMAL", 1: "TIME_LIMIT", 2: "INFEASIBLE", 3: "UNBOUNDED", 4: "OTHER", None: "SKIPPED"}
FORBIDDEN_S1_IDS = frozenset({"scored_0223", "scored_0287", "scored_0369"})


def load_blocked_ids() -> frozenset[str]:
    blocked = set(FORBIDDEN_S1_IDS)
    if PUBLIC_SOURCES.is_file():
        with PUBLIC_SOURCES.open() as f:
            for r in csv.DictReader(f):
                if r.get("source") == "tkm2261":
                    blocked.add(r["id"])
    return frozenset(blocked)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize(value: int, op: str, a: int, b: int) -> tuple[int, tuple[str, int, int]]:
    if op in ("+", "*") and a > b:
        a, b = b, a
    return int(value), (str(op), int(a), int(b))


def canon_set(graph: dict[int, tuple[str, int, int]]) -> set[tuple[int, str, int, int]]:
    out = set()
    for v, (op, a, b) in graph.items():
        if op in ("+", "*") and a > b:
            a, b = b, a
        out.add((v, op, a, b))
    return out


def jaccard_dist(a: set, b: set) -> float:
    u = len(a | b)
    return 1.0 - len(a & b) / u if u else 0.0


def apply_exact(op: str, a: int, b: int, limit: int) -> int | None:
    if a <= 0 or b <= 0 or a > limit or b > limit:
        return None
    if op == "+":
        v = a + b
    elif op == "-":
        if a <= b:
            return None
        v = a - b
    elif op == "*":
        v = a * b
    elif op == "/":
        if b <= 0 or a % b != 0:
            return None
        v = a // b
    else:
        return None
    return v if 1 <= v <= limit else None


def validate_and_prune_dag(p: Puzzle, raw_recipes: list) -> dict[int, tuple[str, int, int]] | None:
    seeds = set(p.starting_values)
    g: dict[int, tuple[str, int, int]] = {}
    for rec in raw_recipes:
        v, op, a, b = int(rec[0]), str(rec[1]), int(rec[2]), int(rec[3])
        if v in seeds:
            continue
        chk = apply_exact(op, a, b, p.value_limit)
        if chk != v:
            return None
        _, nr = normalize(v, op, a, b)
        g[v] = nr
    order = ordered(seeds, p.targets, g)
    if order is None:
        return None
    return {v: g[v] for v in order}


def trace_program(p: Puzzle, code: list[list]):
    validate(p, code)
    state = _state(p, code)
    first: dict[int, tuple[str, int, int]] = {}
    every: dict[int, set[tuple[str, int, int]]] = defaultdict(set)
    seeds = set(p.starting_values)
    for i, (op, a, b, dest) in enumerate(code):
        val, rule = normalize(state[i + 1][dest], op, state[i][a], state[i][b])
        if val not in seeds:
            first.setdefault(val, rule)
            every[val].add(rule)
    order = ordered(seeds, p.targets, first)
    return {v: first[v] for v in order}, every


def load_jsonl_bank(
    path: Path,
    id_set: set[str],
    puzzles: dict[str, Puzzle],
    blocked: frozenset[str],
) -> dict[str, list[dict[int, tuple[str, int, int]]]]:
    by_id: dict[str, list[dict[int, tuple[str, int, int]]]] = defaultdict(list)
    if not path.is_file():
        return by_id
    with path.open() as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            pid = rec.get("puzzle_id")
            if pid in blocked or pid not in id_set:
                continue
            g = validate_and_prune_dag(puzzles[pid], rec["dag_recipes"])
            if g is not None:
                by_id[pid].append(g)
    return by_id


def load_dataset(dataset: str):
    blocked = load_blocked_ids()
    if dataset == "practice":
        puz_path = REPO_ROOT / "practice_puzzles.csv"
        base_path = CYCLE_PREV / "a4_validator/final/combined_practice.csv"
        raw_ids = json.loads((CYCLE_43 / "practice_ids.json").read_text())
    else:
        puz_path = CYCLE_43 / "scored_eligible_puzzles.csv"
        base_path = CYCLE_43 / "scored_eligible_baseline.csv"
        raw_ids = json.loads((CYCLE_43 / "scored_eligible_ids.json").read_text())
    ids = raw_ids.get("selected_ids", raw_ids.get("ids")) if isinstance(raw_ids, dict) else list(raw_ids)
    if dataset == "scored":
        bad = set(ids) & blocked
        if bad:
            raise ValueError(f"Forbidden tkm2261 IDs in cohort: {sorted(bad)}")

    with puz_path.open() as f:
        puzzles = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(f)}
    with base_path.open() as f:
        baseline = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(f)}
    return puzzles, baseline, ids, puz_path, base_path, blocked


def load_prev_cycle_combined_banks(
    dataset: str,
    ids: list[str],
    puzzles: dict[str, Puzzle],
    blocked: frozenset[str],
):
    """Load the exact previous combined bank (M1-M3 + cycle_gemini_d4_milp D4 + Arith)."""
    id_set = set(ids)
    merged: dict[str, list[dict[int, tuple[str, int, int]]]] = defaultdict(list)

    # M1-M3 candidate banks
    for bank_path in sorted((REPO_ROOT / "reports").glob("dag_lns_multistart_*/candidate_bank.jsonl")):
        if not bank_path.stat().st_size:
            continue
        sub = load_jsonl_bank(bank_path, id_set, puzzles, blocked)
        for pid, gs in sub.items():
            merged[pid].extend(gs)

    # D4 + Arith banks from cycle_gemini_d4_milp
    for extra in (
        CYCLE_PREV / f"a1_d4/out_{dataset}/{dataset}_d4_bank.jsonl",
        CYCLE_PREV / f"a3_arithmetic/out_{dataset}/{dataset}_arith_bank.jsonl",
    ):
        sub = load_jsonl_bank(extra, id_set, puzzles, blocked)
        for pid, gs in sub.items():
            merged[pid].extend(gs)

    return merged


def build_pool_from_graphs(
    inc_graph: dict[int, tuple[str, int, int]],
    inc_every: dict[int, set[tuple[str, int, int]]],
    graphs: list[dict[int, tuple[str, int, int]]],
) -> dict[int, tuple[tuple[str, int, int], ...]]:
    pool_sets: dict[int, set[tuple[str, int, int]]] = defaultdict(set)
    for v, r in inc_graph.items():
        pool_sets[v].add(r)
    for v, rs in inc_every.items():
        pool_sets[v].update(rs)
    for g in graphs:
        for v, r in g.items():
            _, nr = normalize(v, *r)
            pool_sets[v].add(nr)
    return {v: tuple(sorted(rs)) for v, rs in pool_sets.items()}


def run_arm(
    dataset: str,
    arm: str,
    puzzles: dict[str, Puzzle],
    baseline: dict[str, list[list]],
    ids: list[str],
    bank_by_id: dict[str, list[dict[int, tuple[str, int, int]]]],
    seconds: float,
    out_dir: Path,
):
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = process_time()
    rows_out = []
    improved_progs: dict[str, list[list]] = {}
    status_counts: Counter[str] = Counter()
    tot_new_prods = 0
    tot_pool_rules = 0
    tot_valid_dags = 0
    tot_struct_imp = 0
    tot_phys_imp = 0
    tot_saved = 0
    dists = []

    for idx, pid in enumerate(ids, 1):
        p = puzzles[pid]
        inc_prog = baseline[pid]
        inc_graph, inc_every = trace_program(p, inc_prog)
        inc_set = canon_set(inc_graph)
        seeds = set(p.starting_values)

        graphs = bank_by_id.get(pid, [])
        tot_valid_dags += len(graphs)
        for g in graphs:
            dists.append(jaccard_dist(inc_set, canon_set(g)))

        pool = build_pool_from_graphs(inc_graph, inc_every, graphs)
        pool_rules = sum(len(rs) for rs in pool.values())
        new_prods = len({(v, *r) for v, rs in pool.items() for r in rs} - inc_set)
        tot_pool_rules += pool_rules
        tot_new_prods += new_prods

        p_t0 = process_time()
        best_witness = inc_graph
        for g in graphs:
            if len(g) < len(best_witness):
                best_witness = g

        for nb in neighborhoods(pool, best_witness, seeds, p.targets, width=6, maximum=4):
            cand, _ = optimize(seeds, p.targets, nb, best_witness, seconds=0.05, state_cap=15000)
            if len(cand) < len(best_witness):
                best_witness = cand

        milp_graph, milp_info = milp_choose(seeds, p.targets, pool, best_witness, seconds=seconds)
        if milp_graph is not None and len(milp_graph) < len(best_witness):
            chk = ordered(seeds, p.targets, milp_graph)
            if chk is not None and len(chk) < len(best_witness):
                best_witness = {v: milp_graph[v] for v in chk}

        st_name = STATUS_NAMES.get(milp_info.get("milp_status"), str(milp_info.get("milp_status")))
        status_counts[st_name] += 1

        struct_saved = len(inc_graph) - len(best_witness)
        final_prog = inc_prog
        winner = "baseline"
        if struct_saved > 0:
            tot_struct_imp += 1
            compiled, s_stats = select_schedule(p, inc_prog, best_witness, enabled=True)
            validate(p, compiled)
            if len(compiled) < len(inc_prog):
                final_prog = compiled
                winner = s_stats["winner"]
                tot_phys_imp += 1
                tot_saved += len(inc_prog) - len(compiled)
                improved_progs[pid] = final_prog

        p_cpu = process_time() - p_t0
        rows_out.append({
            "puzzle_id": pid,
            "baseline_len": len(inc_prog),
            "baseline_dag": len(inc_graph),
            "minimal_dag": len(best_witness),
            "final_len": len(final_prog),
            "saved": len(inc_prog) - len(final_prog),
            "structural_saved": struct_saved,
            "valid_dags": len(graphs),
            "pool_rules": pool_rules,
            "new_producers": new_prods,
            "milp_status": st_name,
            "milp_cpu": round(float(milp_info.get("milp_cpu", 0.0)), 4),
            "cpu_s": round(p_cpu, 4),
            "winner": winner,
        })
        if idx % 20 == 0 or idx == len(ids):
            print(f"[{arm}/{dataset}] {idx}/{len(ids)} saved={tot_saved} phys={tot_phys_imp} struct={tot_struct_imp}", flush=True)

    tot_cpu = process_time() - t0
    with (out_dir / f"{arm}_results.jsonl").open("w") as f:
        for r in rows_out:
            f.write(json.dumps(r) + "\n")
    with (out_dir / f"{arm}_improved.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "program"])
        for pid in sorted(improved_progs):
            w.writerow([pid, json.dumps(improved_progs[pid], separators=(",", ":"))])

    summary = {
        "dataset": dataset,
        "arm": arm,
        "puzzles": len(ids),
        "valid_dags": tot_valid_dags,
        "pool_rules": tot_pool_rules,
        "new_producers": tot_new_prods,
        "mean_jaccard_to_incumbent": round(sum(dists) / len(dists), 4) if dists else 0.0,
        "structural_improvements": tot_struct_imp,
        "physical_improvements": tot_phys_imp,
        "saved": tot_saved,
        "cpu_s": round(tot_cpu, 3),
        "solver_statuses": dict(status_counts),
        "improved_ids": sorted(improved_progs.keys()),
        "epistemology_note": "MILP INFEASIBLE certifies no strictly shorter DAG exists within this finite producer bank only; it does NOT prove global optimality.",
    }
    (out_dir / f"{arm}_summary.json").write_text(json.dumps(summary, indent=2))
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", choices=["practice", "scored"], required=True)
    ap.add_argument("--g5a-bank", required=True)
    ap.add_argument("--g5b-bank", required=True)
    ap.add_argument("--seconds", type=float, default=2.0)
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args()

    out_root = Path(args.out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    puzzles, baseline, ids, puz_path, base_path, blocked = load_dataset(args.dataset)
    id_set = set(ids)

    prev_bank = load_prev_cycle_combined_banks(args.dataset, ids, puzzles, blocked)
    g5a_bank = load_jsonl_bank(Path(args.g5a_bank), id_set, puzzles, blocked)
    g5b_bank = load_jsonl_bank(Path(args.g5b_bank), id_set, puzzles, blocked)

    comp_stats = {
        "prev_exclusive_producers": 0,
        "g5a_exclusive_vs_inc": 0,
        "g5b_exclusive_vs_inc": 0,
        "g5a_exclusive_vs_prev": 0,
        "g5b_exclusive_vs_prev": 0,
        "g5a_g5b_overlap_new": 0,
        "g5a_mean_dist": [],
        "g5b_mean_dist": [],
    }
    for pid in ids:
        p = puzzles[pid]
        inc_graph, _ = trace_program(p, baseline[pid])
        inc_s = canon_set(inc_graph)
        prev_s = {r for g in prev_bank.get(pid, []) for r in canon_set(g)} - inc_s
        g5a_s = {r for g in g5a_bank.get(pid, []) for r in canon_set(g)} - inc_s
        g5b_s = {r for g in g5b_bank.get(pid, []) for r in canon_set(g)} - inc_s
        comp_stats["prev_exclusive_producers"] += len(prev_s)
        comp_stats["g5a_exclusive_vs_inc"] += len(g5a_s)
        comp_stats["g5b_exclusive_vs_inc"] += len(g5b_s)
        comp_stats["g5a_exclusive_vs_prev"] += len(g5a_s - prev_s)
        comp_stats["g5b_exclusive_vs_prev"] += len(g5b_s - prev_s)
        comp_stats["g5a_g5b_overlap_new"] += len(g5a_s & g5b_s)
        for g in g5a_bank.get(pid, []):
            comp_stats["g5a_mean_dist"].append(jaccard_dist(inc_s, canon_set(g)))
        for g in g5b_bank.get(pid, []):
            comp_stats["g5b_mean_dist"].append(jaccard_dist(inc_s, canon_set(g)))

    comp_summary = {
        k: (round(sum(v) / len(v), 4) if isinstance(v, list) and v else (0.0 if isinstance(v, list) else v))
        for k, v in comp_stats.items()
    }

    combined_bank = {
        pid: prev_bank.get(pid, []) + g5a_bank.get(pid, []) + g5b_bank.get(pid, [])
        for pid in ids
    }

    summaries = {}
    for arm, bdict in (
        ("prev", prev_bank),
        ("g5a", g5a_bank),
        ("g5b", g5b_bank),
        ("combined", combined_bank),
    ):
        summaries[arm] = run_arm(args.dataset, arm, puzzles, baseline, ids, bdict, args.seconds, out_root / arm)

    report = {
        "dataset": args.dataset,
        "puzzles_sha256": sha256_file(puz_path),
        "baseline_sha256": sha256_file(base_path),
        "g5a_bank_sha256": sha256_file(Path(args.g5a_bank)),
        "g5b_bank_sha256": sha256_file(Path(args.g5b_bank)),
        "complementarity": comp_summary,
        "arms": summaries,
    }
    (out_root / "comparison_summary.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
