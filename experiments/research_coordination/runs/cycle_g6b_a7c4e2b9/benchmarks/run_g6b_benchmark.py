"""Unified G6-B Benchmark Runner (Arms B0-B4) with matched per-puzzle CPU budgets."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import resource
import sys
from collections import Counter, defaultdict
from pathlib import Path
from time import perf_counter, process_time
from typing import Any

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
    str(CYCLE / "frontier_selection"),
    str(CYCLE / "hub_synthesis"),
    str(CYCLE / "iterative_milp"),
    str(CYCLE / "validator"),
    str(G6A / "milp"),
    str(RECOMB),
    str(G5 / "eval_milp"),
    str(G5 / "s4_compiler"),
]

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from flexible_frontier import (
    select_flexible_contracts,
    validate_contract,
)
from joint_milp import (
    REQUIRED_RECORD_FIELDS,
    iterative_joint_optimize,
)
from run_eval_s4_g5 import sha256_file, trace_program
from run_g6_milp import load_banks, source_paths
from shared_hub_synth import canonical_rule, synthesize_for_contract
from validate_g6b import verify_provenance_and_baselines

ARM_CONFIGS = {
    "B0": {
        "strategy": "F0",
        "synth_mode": "anchored_fixed",
        "max_iters": 1,
        "contracts_per_call": 4,
        "description": "G6-A fixed frontier control",
    },
    "B1": {
        "strategy": "F1",
        "synth_mode": "flexible_no_hubs",
        "max_iters": 1,
        "contracts_per_call": 4,
        "description": "Selective removal of 1-2 frontier anchors (F1)",
    },
    "B2": {
        "strategy": "F2",
        "synth_mode": "hubs",
        "max_iters": 1,
        "contracts_per_call": 4,
        "description": "Anchor substitution by new shared hubs (F2 + A2)",
    },
    "B3": {
        "strategy": "F1",
        "synth_mode": "flexible_no_hubs",
        "max_iters": 3,
        "contracts_per_call": 2,
        "description": "Iterative frontier-synthesis-MILP (A3 loop, F1)",
    },
    "B4": {
        "strategy": "F3",
        "synth_mode": "hubs",
        "max_iters": 3,
        "contracts_per_call": 2,
        "description": "Combined B1 + B2 + B3 (F3 + A2 hubs + iterative MILP)",
    },
}


def load_g6b_cohort(dataset: str, manifest_path: Path):
    verify_provenance_and_baselines(manifest_path)
    manifest = json.loads(manifest_path.read_text())
    spec = manifest["datasets"][dataset]
    puzzles_path = ROOT / spec["puzzles"]
    baseline_path = ROOT / spec["baseline"]
    ids_path = ROOT / spec["ids_file"]

    ids = json.loads(ids_path.read_text())["selected_ids"]
    with puzzles_path.open(newline="") as f:
        puzzles = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(f)}
    with baseline_path.open(newline="") as f:
        baseline = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(f)}

    if dataset == "scored":
        assert len(ids) == 97
        assert set(ids) == set(puzzles) == set(baseline)
    else:
        assert len(ids) == 20
        assert set(ids) <= set(puzzles) and set(ids) <= set(baseline)

    return puzzles, baseline, ids, manifest


def make_arm_callbacks(arm: str, block_sizes: tuple[int, ...], extra_contracts_cache: dict):
    cfg = ARM_CONFIGS[arm]
    strategy = cfg["strategy"]
    synth_mode = cfg["synth_mode"]
    contracts_per_call = cfg["contracts_per_call"]

    def contract_fn(puzzle, current_graph, cost_analysis, arm=arm, iteration=0, seen_signatures=frozenset(), seed=42):
        contracts = select_flexible_contracts(
            puzzle,
            current_graph,
            strategy=strategy,
            block_sizes=block_sizes,
            max_contracts=8,
        )
        # Re-rank contracts using cost_analysis exclusive_cost if available
        node_costs = {}
        if isinstance(cost_analysis, dict):
            for node, info in cost_analysis.get("nodes", {}).items():
                if isinstance(info, dict):
                    node_costs[int(node)] = int(info.get("exclusive_cost", 0))

        def score_contract(c):
            removed_vals = [row[0] for row in c.get("removed", [])]
            f_rem = c.get("frontier_removed", [])
            f_rep = c.get("frontier_replaced", [])
            cost_hit = sum(node_costs.get(v, 0) for v in removed_vals) + 2 * sum(
                node_costs.get(v, 0) for v in (list(f_rem) + list(f_rep))
            )
            # Prioritize 4-8 target blocks while keeping 2-target control
            g_cnt = len(c.get("goals", []))
            preferred_size = 1 if 4 <= g_cnt <= 8 else 0
            return (-preferred_size, -cost_hit, -len(removed_vals), c.get("region_id", ""))

        contracts.sort(key=score_contract)
        for c in contracts:
            validate_contract(puzzle, current_graph, c)
            # Normalize fields expected by joint_milp
            c["target_values"] = list(c.get("goals", []))
            c["region_nodes"] = [row[0] for row in c.get("removed", [])]
            c["region_size"] = len(c["region_nodes"])
            c["regional_cost_before"] = len(c["region_nodes"])

        extra_contracts_cache["contracts"] = contracts
        return contracts

    def synth_fn(puzzle, current_graph, selected_contract, cpu_budget=0.5, seconds=0.5, seed=42, arm=arm, iteration=0):
        t0 = process_time()
        budget = float(cpu_budget if cpu_budget is not None else seconds)
        all_contracts = extra_contracts_cache.get("contracts", [selected_contract])
        # Build batch starting with selected_contract + up to contracts_per_call - 1 others
        batch = [selected_contract]
        seen_rids = {selected_contract.get("region_id")}
        for c in all_contracts:
            if len(batch) >= contracts_per_call:
                break
            rid = c.get("region_id")
            if rid not in seen_rids:
                seen_rids.add(rid)
                batch.append(c)

        per_budget = max(0.05, budget / max(1, len(batch)))
        all_rules = set()
        all_dags = []
        all_hubs = set()
        best_reg_after = selected_contract.get("regional_cost_before", len(selected_contract.get("removed", [])))

        for idx, c in enumerate(batch):
            elapsed = process_time() - t0
            rem = budget - elapsed
            if idx > 0 and rem <= 0.02:
                break
            res = synthesize_for_contract(
                puzzle,
                current_graph,
                c,
                mode=synth_mode,
                cpu_budget=min(per_budget, max(0.04, rem)),
                seed=seed + idx,
            )
            # Keep only rules from the top-2 lowest-global-cost DAGs per contract
            # to avoid bloating the MILP pool with noisy high-cost fallback rules.
            valid_dags = [d for d in res.get("dags", []) if isinstance(d, dict) and "graph" in d]
            valid_dags.sort(key=lambda d: (d.get("global_cost", 10**9), d.get("regional_cost", 10**9)))
            top_dags = valid_dags[:2]
            for d in top_dags:
                g = d["graph"]
                all_dags.append(g)
                for v, (op, a, b) in g.items():
                    all_rules.add((int(v), *canonical_rule(op, int(a), int(b))))
                for h in d.get("new_shared_hubs", []):
                    all_hubs.add(int(h))
                # Measure regional_cost_after apples-to-apples on the primary selected_contract only
                if idx == 0:
                    rc = d.get("regional_cost")
                    if isinstance(rc, int) and rc < best_reg_after:
                        best_reg_after = rc

        return {
            "producer_rules": sorted(all_rules),
            "dags": all_dags,
            "new_shared_hubs": sorted(all_hubs),
            "frontier_replaced": list(selected_contract.get("frontier_replaced", [])),
            "regional_cost_after": best_reg_after,
            "generation_cpu_s": process_time() - t0,
        }

    return contract_fn, synth_fn


def run_benchmark(
    dataset: str,
    arms: list[str],
    cpu_budget: float,
    s4_seconds: float,
    block_sizes: tuple[int, ...],
    out_dir: Path,
    manifest_path: Path,
    limit_ids: int | None = None,
):
    out_dir.mkdir(parents=True, exist_ok=True)
    puzzles, baseline, ids, manifest = load_g6b_cohort(dataset, manifest_path)
    if limit_ids is not None:
        ids = ids[:limit_ids]

    t_load0 = process_time()
    banks, bank_diag, bank_files = load_banks(puzzles, ids, source_paths(dataset))
    bank_load_cpu = process_time() - t_load0

    all_results = defaultdict(list)
    all_witnesses = defaultdict(list)
    improved_programs = defaultdict(dict)

    for idx, pid in enumerate(ids, start=1):
        puzzle = puzzles[pid]
        base_code = baseline[pid]
        inc_graph, inc_every = trace_program(puzzle, base_code)

        # Build common frozen base producer pool (incumbent + historical + G5-A + G5-B + G6-A)
        families = banks[pid]
        base_rules = set()
        for fam in ("historical", "G5-A", "G5-B", "G6-A", "G6-B"):
            for key in families.get(fam, {}):
                base_rules.update(key)
        for v, rs in inc_every.items():
            for r in rs:
                base_rules.add((v, *canonical_rule(r[0], r[1], r[2])))

        for arm in arms:
            cfg = ARM_CONFIGS[arm]
            cache = {}
            contract_fn, synth_fn = make_arm_callbacks(arm, block_sizes, cache)
            ckpt_path = out_dir / "checkpoints" / f"{dataset}_{arm}_{pid}.json"
            best_code, record, witnesses = iterative_joint_optimize(
                puzzle,
                base_code,
                inc_graph,
                base_rules,
                contract_fn,
                synth_fn,
                arm=arm,
                total_cpu_budget=cpu_budget,
                max_iters=cfg["max_iters"],
                s4_seconds=s4_seconds,
                seed=42,
                checkpoint_path=ckpt_path,
            )
            # Ensure all 25 required fields exist
            missing = set(REQUIRED_RECORD_FIELDS) - set(record.keys())
            if missing:
                raise RuntimeError(f"Missing required metrics for {pid}/{arm}: {missing}")
            all_results[arm].append(record)
            for w in witnesses:
                w["puzzle_id"] = pid
                w["arm"] = arm
                all_witnesses[arm].append(w)
            if len(best_code) < len(base_code):
                validate(puzzle, best_code)
                improved_programs[arm][pid] = best_code

        if idx % 5 == 0 or idx == len(ids):
            status_str = " ".join(
                f"{a}:phys={sum(r['physical_length_before'] - r['physical_length_after'] for r in all_results[a])}/"
                f"str={sum(1 for r in all_results[a] if r['global_dag_cost_after'] < r['global_dag_cost_before'])}"
                for a in arms
            )
            print(f"[{dataset}] {idx}/{len(ids)} | {status_str}", flush=True)

    # Export per-arm artifacts and summary
    arm_summaries = {}
    for arm in arms:
        rows = all_results[arm]
        csv_path = out_dir / f"{arm}.csv"
        with csv_path.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["id", "program"])
            for pid, prog in improved_programs[arm].items():
                w.writerow([pid, json.dumps(prog, separators=(",", ":"))])

        res_path = out_dir / f"{arm}_results.jsonl"
        with res_path.open("w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

        dag_path = out_dir / f"{arm}_dags.jsonl"
        with dag_path.open("w") as f:
            for w_row in all_witnesses[arm]:
                f.write(json.dumps(w_row) + "\n")

        total_saved = sum(r["physical_length_before"] - r["physical_length_after"] for r in rows)
        struct_impr = sum(1 for r in rows if r["global_dag_cost_after"] < r["global_dag_cost_before"])
        phys_impr = len(improved_programs[arm])
        gen_cpu = sum(r["generation_cpu_s"] for r in rows)
        milp_cpu = sum(r["milp_cpu_s"] for r in rows)
        comp_cpu = sum(r["compilation_cpu_s"] for r in rows)
        total_cpu = gen_cpu + milp_cpu + comp_cpu

        arm_summaries[arm] = {
            "puzzles": len(rows),
            "baseline_len": sum(r["physical_length_before"] for r in rows),
            "final_len": sum(r["physical_length_after"] for r in rows),
            "total_saved": total_saved,
            "mean_saved_per_puzzle": round(total_saved / max(1, len(rows)), 4),
            "structural_improvements": struct_impr,
            "physical_improvements": phys_impr,
            "total_new_shared_hubs": sum(len(r["new_shared_hubs"]) if isinstance(r["new_shared_hubs"], list) else int(r["new_shared_hubs"]) for r in rows),
            "total_new_producers": sum(int(r["new_producers"]) for r in rows),
            "total_producers_selected_by_milp": sum(int(r["producers_selected_by_milp"]) for r in rows),
            "total_frontier_removed": sum(len(r["frontier_values_removed"]) if isinstance(r["frontier_values_removed"], list) else int(r["frontier_values_removed"]) for r in rows),
            "total_frontier_replaced": sum(len(r["frontier_values_replaced"]) if isinstance(r["frontier_values_replaced"], list) else int(r["frontier_values_replaced"]) for r in rows),
            "milp_statuses": dict(Counter(r["milp_status"] for r in rows)),
            "schedulers": dict(Counter(r["scheduler_winner"] for r in rows)),
            "generation_cpu_s": round(gen_cpu, 4),
            "milp_cpu_s": round(milp_cpu, 4),
            "compilation_cpu_s": round(comp_cpu, 4),
            "total_cpu_s": round(total_cpu, 4),
            "cpu_per_instruction_saved": round(total_cpu / total_saved, 4) if total_saved > 0 else None,
        }

    summary = {
        "dataset": dataset,
        "arms": arm_summaries,
        "bank_load_cpu_s": round(bank_load_cpu, 4),
        "cpu_budget_per_puzzle_arm": cpu_budget,
        "s4_seconds": s4_seconds,
        "block_sizes": list(block_sizes),
        "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "output_sha256": {
            p.name: sha256_file(p)
            for p in sorted(out_dir.iterdir())
            if p.is_file()
        },
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, choices=("practice", "scored"))
    parser.add_argument("--arms", default="B0,B1,B2,B3,B4")
    parser.add_argument("--cpu-budget", type=float, default=2.0)
    parser.add_argument("--s4-seconds", type=float, default=0.5)
    parser.add_argument("--block-sizes", default="2,4,6,8")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=CYCLE / "manifest.json")
    parser.add_argument("--limit-ids", type=int, default=None)
    args = parser.parse_args()

    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    block_sizes = tuple(int(x) for x in args.block_sizes.split(",") if x.strip())
    run_benchmark(
        dataset=args.dataset,
        arms=arms,
        cpu_budget=args.cpu_budget,
        s4_seconds=args.s4_seconds,
        block_sizes=block_sizes,
        out_dir=args.out_dir,
        manifest_path=args.manifest,
        limit_ids=args.limit_ids,
    )


if __name__ == "__main__":
    main()
