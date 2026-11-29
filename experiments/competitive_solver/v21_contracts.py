"""Agent A1 — Contract Dataset & Coverage for Competitive Solver v2.1.

Builds the frozen, deduplicated universe of coupled contracts across all 97
eligible scored puzzles by reusing Competitive Solver v2's `mine_coupled_contracts`
and `expand_flexible_boundaries`.

Key invariants:
- Strictly operates on the 97 eligible scored puzzles (0 tkm2261 IDs).
- Contract identity (`contract_id`) hashes: puzzle_id, live_contract recipes,
  sorted external inputs (including injected anchors), external consumers,
  required outputs, boundary_type, and expansion semantics.
- Contracts with different restrictions/boundaries are NEVER merged.
- Recovers all v2 evaluated contracts, deduplicates them, classifies UNSAT
  proof scopes strictly, and maps them onto the v2.1 universe.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from time import process_time
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered, recipes
from experiments.competitive_solver.boundary_optimizer import expand_flexible_boundaries
from experiments.competitive_solver.coupled_miner import (
    _algebraic_relation_count,
    mine_coupled_contracts,
)
from scripts.global_regions import signature

RUNS = ROOT / "experiments/research_coordination/runs"
V1_PORTFOLIOS = ROOT / "experiments/competitive_solver/runs/campaign_v1/portfolios"
V2_RUN = ROOT / "experiments/competitive_solver/runs/campaign_v2"
V21_RUN = ROOT / "experiments/competitive_solver/runs/campaign_v21"
SOURCES_CSV = ROOT / "reports/public_frontier_128182/sources.csv"
EXCLUDED_S1 = frozenset({"scored_0223", "scored_0287", "scored_0369"})


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_tkm2261_ids(sources_csv: Path = SOURCES_CSV) -> set[str]:
    excluded: set[str] = set()
    with sources_csv.open() as f:
        for row in csv.DictReader(f):
            if "tkm2261" in str(row.values()):
                pid = row.get("id") or row.get("puzzle_id")
                if pid:
                    excluded.add(pid)
    return excluded


def load_eligible_scored_dataset() -> tuple[
    dict[str, Puzzle],
    dict[str, list[list[Any]]],
    dict[str, dict[str, str]],
]:
    inputs_path = RUNS / "cycle_43zo97pl/scored_eligible_puzzles.csv"
    baseline_scored_path = V1_PORTFOLIOS / "scored.csv"
    predictions_path = RUNS / "cycle_g11_macro01/classification/scored_predictions.csv"

    tkm_ids = load_tkm2261_ids()
    puzzles = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(inputs_path.open())}
    programs = {
        r["id"]: json.loads(r["program"]) for r in csv.DictReader(baseline_scored_path.open())
    }
    predictions = {
        r["puzzle_id"]: r for r in csv.DictReader(predictions_path.open())
    }

    if len(puzzles) != 97:
        raise ValueError(f"Expected 97 eligible scored puzzles, got {len(puzzles)}")
    if puzzles.keys() != programs.keys():
        raise ValueError("Puzzle IDs and baseline scored portfolio IDs do not match")
    overlap = (tkm_ids | EXCLUDED_S1) & puzzles.keys()
    if overlap:
        raise ValueError(f"Provenance violation: excluded IDs present: {sorted(overlap)}")

    return puzzles, programs, predictions


def _expansion_semantics(contract: dict[str, Any]) -> dict[str, Any]:
    btype = str(contract.get("boundary_type", "fixed"))
    return {
        "boundary_type": btype,
        "added_anchors": sorted(int(x) for x in (contract.get("added_anchors") or ())),
        "pulled_inputs": sorted(int(x) for x in (contract.get("pulled_inputs") or ())),
        "absorbed_consumers": sorted(
            int(x) for x in (contract.get("absorbed_consumers") or ())
        ),
        "unfrozen_hubs": sorted(int(x) for x in (contract.get("unfrozen_hubs") or ())),
    }


def compute_stable_contract_id(
    puzzle_id: str,
    live_contract: list[list[Any]],
    inputs: list[int],
    external_consumers: list[list[int]],
    outputs: list[int],
    boundary_type: str,
    expansion_semantics: dict[str, Any],
) -> str:
    """Compute a stable SHA-256 contract identity covering all constraints and semantics."""
    payload = [
        str(puzzle_id),
        live_contract,
        sorted(int(x) for x in inputs),
        sorted([int(u), int(v)] for u, v in external_consumers),
        sorted(int(x) for x in outputs),
        str(boundary_type),
        expansion_semantics,
    ]
    return signature(payload)


def classify_v2_proof_scope(row: dict[str, Any]) -> tuple[str, str]:
    """Audit a v2 contract evaluation row and classify (normalized_status, proof_scope).

    Strictly enforces the v2.1 UNSAT epistemology:
    - UNSAT is retained ONLY when backed by exact lower bound, exact slack==0 forced
      closure theorem, or G9 exact C++ guardrails (inputs<=10, max_ops<=10, slack<=3).
    - Otherwise any non-SAT exhausted search is reclassified as UNKNOWN.
    """
    status = str(row.get("solver_status", "UNKNOWN"))
    max_ops = int(row["original_union_cost"]) - 1
    out_cnt = int(row["output_count"])
    in_cnt = int(row["input_count"])
    slack = max_ops - out_cnt

    if status == "SAT":
        return "SAT", "regional_sat"
    if status == "TIME_LIMIT":
        return "TIME_LIMIT", "incomplete_time_limit"
    if status == "UNKNOWN":
        return "UNKNOWN", "heuristic_exhausted"
    if status == "UNSAT":
        if slack < 0:
            return "UNSAT", "regional_exact_bound"
        if slack == 0:
            return "UNSAT", "regional_exact_forced_closure"
        if in_cnt <= 10 and max_ops <= 10 and slack <= 3:
            return "UNSAT", "regional_exact_g9"
        # Should never happen in v2, but enforce strict reclassification rule
        return "UNKNOWN", "reclassified_unverified_unsat"
    return "UNKNOWN", "unclassified"


def audit_v2_results(out_dir: Path = V21_RUN) -> dict[str, Any]:
    """Audit campaign_v2 baselines, provenance, contracts, UNSAT statuses, and CPU."""
    puzzles, programs, predictions = load_eligible_scored_dataset()
    tkm_ids = load_tkm2261_ids()

    hist_path = ROOT / "reports/public_frontier_128182/submission.csv"
    v2_scored_path = V2_RUN / "portfolios/scored.csv"
    v2_practice_path = V2_RUN / "portfolios/practice.csv"
    ce_path = V2_RUN / "coupled_synthesis/contracts_eval.jsonl"
    p3_path = V2_RUN / "integration/p3_results.jsonl"

    hist_steps = sum(
        len(json.loads(r["program"])) for r in csv.DictReader(hist_path.open())
    )
    v2_scored = {
        r["id"]: json.loads(r["program"]) for r in csv.DictReader(v2_scored_path.open())
    }
    v2_practice = {
        r["id"]: json.loads(r["program"])
        for r in csv.DictReader(v2_practice_path.open())
    }

    ce_rows = [json.loads(line) for line in ce_path.open() if line.strip()]
    p3_rows = [json.loads(line) for line in p3_path.open() if line.strip()]

    by_cid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    proof_scope_counts: Counter[str] = Counter()
    reclassified_count = 0
    for row in ce_rows:
        norm_st, scope = classify_v2_proof_scope(row)
        if row["solver_status"] == "UNSAT" and norm_st != "UNSAT":
            reclassified_count += 1
        proof_scope_counts[scope] += 1
        by_cid[row["contract_id"]].append(
            {
                **row,
                "normalized_status": norm_st,
                "proof_scope": scope,
            }
        )

    unique_status_counts: Counter[str] = Counter()
    unique_scope_counts: Counter[str] = Counter()
    status_priority = {"SAT": 4, "UNSAT": 3, "TIME_LIMIT": 2, "UNKNOWN": 1}
    for cid, rows in by_cid.items():
        best_row = max(
            rows, key=lambda r: (status_priority.get(r["normalized_status"], 0), r["cpu_seconds"])
        )
        unique_status_counts[best_row["normalized_status"]] += 1
        unique_scope_counts[best_row["proof_scope"]] += 1

    ckpts = [
        str(p.relative_to(ROOT))
        for p in list(V2_RUN.rglob("*ckpt*")) + list(V2_RUN.rglob("*checkpoint*"))
    ]

    sum_ce_cpu = round(sum(float(r["cpu_seconds"]) for r in ce_rows), 5)
    sum_p3_cpu = round(sum(float(r["cpu_seconds"]) for r in p3_rows), 5)

    audit = {
        "baselines": {
            "historical_scored_steps": hist_steps,
            "scored_eligible_count": len(puzzles),
            "scored_eligible_steps": sum(len(p) for p in programs.values()),
            "v2_scored_steps": sum(len(p) for p in v2_scored.values()),
            "v2_practice_count": len(v2_practice),
            "v2_practice_steps": sum(len(p) for p in v2_practice.values()),
            "tkm2261_excluded_count": len(tkm_ids),
            "tkm2261_overlap_with_eligible": len(tkm_ids & puzzles.keys()),
        },
        "v2_evaluations": {
            "total_rows": len(ce_rows),
            "unique_contract_ids": len(by_cid),
            "duplicate_evaluations": len(ce_rows) - len(by_cid),
            "puzzles_evaluated": len({r["puzzle_id"] for r in p3_rows}),
            "puzzles_untouched": len(puzzles) - len({r["puzzle_id"] for r in p3_rows}),
            "raw_status_counts": dict(Counter(r["solver_status"] for r in ce_rows)),
            "unique_status_counts": dict(unique_status_counts),
            "raw_proof_scope_counts": dict(proof_scope_counts),
            "unique_proof_scope_counts": dict(unique_scope_counts),
            "unsat_reclassified_to_unknown": reclassified_count,
            "checkpoints_found": ckpts,
            "cpu_synthesis_sum_s": sum_ce_cpu,
            "cpu_p3_total_s": sum_p3_cpu,
            "cpu_mining_flex_overhead_s": round(sum_p3_cpu - sum_ce_cpu, 5),
        },
    }

    agents_dir = out_dir / "agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    (agents_dir / "e0_audit.json").write_text(json.dumps(audit, indent=2) + "\n")
    return audit


def extract_contract_features(
    contract: dict[str, Any],
    graph: dict[int, tuple[str, int, int]],
    consumers: dict[int, set[int]],
    seeds: set[int],
    targets: set[int],
) -> dict[str, float]:
    """Compute structural, algebraic, and private-cost features for A2 rankings.

    All features are domain-invariant and puzzle-normalized (no puzzle IDs or raw
    scale artifacts) so R4 learned ranking cannot shortcut on synthetic origin.
    """
    union_nodes = list(contract["union_nodes"])
    union_set = set(union_nodes)
    inputs = list(contract["inputs"])
    outputs = list(contract["outputs"])
    union_size = len(union_nodes)
    in_cnt = len(inputs)
    out_cnt = len(outputs)
    max_ops = max(0, union_size - 1)
    slack = max_ops - out_cnt

    # Structural coupling features
    shared_list = contract.get("shared_producers")
    if isinstance(shared_list, (list, set, tuple)):
        shared_cnt = len(shared_list)
    else:
        shared_cnt = int(shared_list or 0)

    private_nodes = [v for v in union_nodes if v not in set(outputs)]
    private_cnt = len(private_nodes)

    deps = contract.get("dependencies") or []
    cross_edges = len(deps)

    # Common consumers among outputs & internal fanout
    ext_consumer_nodes: set[int] = set()
    ext_consumer_pairs = contract.get("external_consumers") or []
    consumer_out_deg: Counter[int] = Counter()
    for _, usr in ext_consumer_pairs:
        ext_consumer_nodes.add(int(usr))
        consumer_out_deg[int(usr)] += 1
    common_consumers = sum(1 for _, deg in consumer_out_deg.items() if deg >= 2)

    internal_fanout_sum = 0
    hub_nodes_in_union = 0
    for v in union_nodes:
        f_in = len(consumers.get(v, set()) & union_set)
        internal_fanout_sum += f_in
        if f_in >= 2:
            hub_nodes_in_union += 1

    # Algebraic potential features
    n_out = len(outputs)
    out_pairs = max(1, n_out * (n_out - 1) // 2)
    alg_sum_diff_hits = 0
    alg_exact_div_pairs = 0
    alg_gcd_pairs = 0
    alg_small_diff_pairs = 0
    alg_power_mod_pairs = 0

    in_set = set(inputs)
    for i in range(n_out):
        oi = outputs[i]
        for j in range(i + 1, n_out):
            oj = outputs[j]
            lo, hi = (oi, oj) if oi < oj else (oj, oi)
            diff = hi - lo
            if diff <= 16:
                alg_small_diff_pairs += 1
            if diff in in_set or (oi + oj) in in_set:
                alg_sum_diff_hits += 1
            if lo > 1 and hi % lo == 0:
                alg_exact_div_pairs += 1
            elif lo > 2 and (hi % lo) in in_set:
                alg_power_mod_pairs += 1
            g = math.gcd(lo, hi)
            if g > 2:
                alg_gcd_pairs += 1
            # Check if hi is near a small power or square of lo
            if lo > 1 and lo * lo == hi:
                alg_power_mod_pairs += 1

    # Output-to-input 1-step & divisibility alignment
    out_in_div_hits = 0
    out_in_1step_hits = 0
    for o in outputs:
        hit_1 = False
        for x in inputs:
            if x > 1 and o % x == 0:
                out_in_div_hits += 1
            if o > 1 and x % o == 0:
                out_in_div_hits += 1
            if not hit_1:
                if (o - x) in in_set or (o + x) in in_set or (x - o) in in_set:
                    hit_1 = True
                elif x > 0 and o % x == 0 and (o // x) in in_set:
                    hit_1 = True
        if hit_1:
            out_in_1step_hits += 1

    # Private-cost opportunity features
    mult_private_cnt = sum(1 for v in private_nodes if v in graph and graph[v][0] in "*/")
    add_private_cnt = private_cnt - mult_private_cnt
    # Private chain depth: private nodes whose operands are also private nodes
    private_set = set(private_nodes)
    private_chain_edges = sum(
        1
        for v in private_nodes
        if v in graph
        for opnd in graph[v][1:]
        if opnd in private_set
    )
    # Duplicated operand usage across union (signals factorable/reusable hubs)
    opnd_uses: Counter[int] = Counter()
    for v in union_nodes:
        if v in graph:
            _, a, b = graph[v]
            opnd_uses[a] += 1
            if b != a:
                opnd_uses[b] += 1
    reused_input_cnt = sum(1 for x in inputs if opnd_uses[x] >= 2)
    duplicated_dep_score = sum(max(0, c - 1) for c in opnd_uses.values())

    # Boundary type indicators
    btype = str(contract.get("boundary_type", "fixed"))
    sem = _expansion_semantics(contract)
    n_anchors = len(sem["added_anchors"])
    n_pulled = len(sem["pulled_inputs"])
    n_absorbed = len(sem["absorbed_consumers"])
    n_unfrozen = len(sem["unfrozen_hubs"])

    g9_eligible = 1.0 if (in_cnt <= 10 and max_ops <= 10 and 0 <= slack <= 3) else 0.0
    targets_in_union = sum(1 for v in union_nodes if v in targets)

    return {
        "union_size": float(union_size),
        "input_count": float(in_cnt),
        "output_count": float(out_cnt),
        "slack": float(slack),
        "shared_producers": float(shared_cnt),
        "private_producers": float(private_cnt),
        "private_ratio": round(private_cnt / max(1, union_size), 5),
        "shared_ratio": round(shared_cnt / max(1, union_size), 5),
        "input_output_ratio": round(in_cnt / max(1, out_cnt), 5),
        "cross_edges": float(cross_edges),
        "common_consumers": float(common_consumers),
        "internal_fanout_sum": float(internal_fanout_sum),
        "hub_nodes_in_union": float(hub_nodes_in_union),
        "targets_in_union": float(targets_in_union),
        "alg_sum_diff_hits": float(alg_sum_diff_hits),
        "alg_exact_div_pairs": float(alg_exact_div_pairs),
        "alg_gcd_pairs": float(alg_gcd_pairs),
        "alg_small_diff_pairs": float(alg_small_diff_pairs),
        "alg_power_mod_pairs": float(alg_power_mod_pairs),
        "alg_pair_density": round(
            (alg_exact_div_pairs + alg_gcd_pairs + alg_small_diff_pairs + alg_sum_diff_hits)
            / out_pairs,
            5,
        ),
        "out_in_div_hits": float(out_in_div_hits),
        "out_in_1step_hits": float(out_in_1step_hits),
        "out_in_1step_ratio": round(out_in_1step_hits / max(1, out_cnt), 5),
        "mult_private_cnt": float(mult_private_cnt),
        "add_private_cnt": float(add_private_cnt),
        "mult_private_ratio": round(mult_private_cnt / max(1, union_size), 5),
        "private_chain_edges": float(private_chain_edges),
        "reused_input_cnt": float(reused_input_cnt),
        "duplicated_dep_score": float(duplicated_dep_score),
        "is_fixed": 1.0 if btype == "fixed" else 0.0,
        "is_flex_anchors": 1.0 if btype == "flex_anchors" else 0.0,
        "is_flex_backward": 1.0 if btype == "flex_backward_pull" else 0.0,
        "is_flex_forward": 1.0 if btype == "flex_forward_pull" else 0.0,
        "is_flex_combined": 1.0 if btype == "flex_combined" else 0.0,
        "added_anchors_cnt": float(n_anchors),
        "pulled_inputs_cnt": float(n_pulled),
        "absorbed_consumers_cnt": float(n_absorbed),
        "unfrozen_hubs_cnt": float(n_unfrozen),
        "g9_eligible": g9_eligible,
        "v2_priority_score": float(contract.get("priority_score", 0.0)),
    }


def _live_graph_and_maps(
    puzzle: Puzzle, program: list[list[Any]]
) -> tuple[dict[int, tuple[str, int, int]], dict[int, set[int]]]:
    validate(puzzle, program)
    raw = recipes(puzzle, program)
    order = ordered(puzzle.starting_values, puzzle.targets, raw)
    if order is None:
        raise ValueError(f"Cycle in DAG for {puzzle.id}")
    graph = {v: raw[v] for v in order}
    consumers: dict[int, set[int]] = defaultdict(set)
    for v, (_, a, b) in graph.items():
        consumers[a].add(v)
        consumers[b].add(v)
    return graph, consumers


def _index_v2_evaluations() -> dict[str, dict[str, Any]]:
    """Index v2 contract evaluations by v2 contract_id with strict UNSAT classification."""
    ce_path = V2_RUN / "coupled_synthesis/contracts_eval.jsonl"
    if not ce_path.exists():
        return {}
    status_priority = {"SAT": 4, "UNSAT": 3, "TIME_LIMIT": 2, "UNKNOWN": 1}
    indexed: dict[str, dict[str, Any]] = {}
    for line in ce_path.open():
        if not line.strip():
            continue
        row = json.loads(line)
        cid = row["contract_id"]
        norm_st, scope = classify_v2_proof_scope(row)
        rec = {
            "v2_contract_id": cid,
            "v2_status": norm_st,
            "v2_proof_scope": scope,
            "v2_cpu_seconds": float(row.get("cpu_seconds", 0.0)),
            "v2_stage": row.get("stage", "unknown"),
        }
        prev = indexed.get(cid)
        if prev is None or (
            status_priority.get(rec["v2_status"], 0),
            rec["v2_cpu_seconds"],
        ) > (
            status_priority.get(prev["v2_status"], 0),
            prev["v2_cpu_seconds"],
        ):
            indexed[cid] = rec
    return indexed


def build_contract_universe(
    out_dir: Path = V21_RUN,
    *,
    max_base_contracts_per_puzzle: int = 48,
    max_flex_variants_per_base: int = 3,
    max_union_size: int = 12,
    max_inputs: int = 10,
    max_extra_anchors: int = 6,
    max_cpu_seconds: float = 80.0,
) -> dict[str, Any]:
    """Build and freeze the deduplicated contract bank across all 97 eligible scored puzzles."""
    t0 = process_time()
    puzzles, programs, predictions = load_eligible_scored_dataset()
    v2_by_cid = _index_v2_evaluations()

    contracts_dir = out_dir / "contracts"
    contracts_dir.mkdir(parents=True, exist_ok=True)
    bank_path = contracts_dir / "contract_bank.jsonl"

    seen_ids: set[str] = set()
    bank_rows: list[dict[str, Any]] = []
    per_puzzle_stats: dict[str, dict[str, Any]] = {}
    by_boundary: Counter[str] = Counter()
    by_coupling: Counter[str] = Counter()
    by_family: Counter[str] = Counter()
    v2_matched_count = 0
    v2_certified_unsat_count = 0
    total_enumerated_unions = 0
    total_unique_unions = 0

    for pid in sorted(puzzles):
        puzzle = puzzles[pid]
        prog = programs[pid]
        fam = predictions.get(pid, {}).get("predicted_family", "unknown")
        graph, consumers = _live_graph_and_maps(puzzle, prog)
        seeds = set(puzzle.starting_values)
        targets = set(puzzle.targets)

        p_t0 = process_time()
        base_contracts, miner_stats = mine_coupled_contracts(
            puzzle,
            prog,
            max_contracts=max_base_contracts_per_puzzle,
            min_region_size=2,
            max_region_size=5,
            max_union_size=max_union_size,
            max_inputs=max_inputs,
        )
        total_enumerated_unions += int(miner_stats["total_enumerated"])
        total_unique_unions += int(miner_stats["unique_unions"])

        # Expand flexible boundaries for top base contracts (respecting CPU cap)
        candidates_for_puzzle: list[tuple[dict[str, Any], str]] = []
        for idx, base_c in enumerate(base_contracts):
            candidates_for_puzzle.append((base_c, base_c.get("coupling_type", "unknown")))
            if idx < 24 and (process_time() - t0) < max_cpu_seconds * 0.90:
                try:
                    variants = expand_flexible_boundaries(
                        puzzle,
                        prog,
                        base_c,
                        max_variants=max_flex_variants_per_base,
                        max_extra_anchors=max_extra_anchors,
                    )
                    for v in variants:
                        v["coupling_type"] = base_c.get("coupling_type", "unknown")
                        v["priority_score"] = base_c.get("priority_score", 0.0)
                        v["dependencies"] = base_c.get("dependencies", [])
                        candidates_for_puzzle.append((v, v["coupling_type"]))
                except Exception:
                    pass

        p_added = 0
        p_v2_matched = 0
        p_v2_unsat = 0
        for c, ctype in candidates_for_puzzle:
            union_nodes = sorted(int(x) for x in c["union_nodes"])
            inputs = sorted(int(x) for x in c["inputs"])
            outputs = sorted(int(x) for x in c["outputs"])
            ext_cons = sorted([int(u), int(v)] for u, v in c.get("external_consumers", []))
            btype = str(c.get("boundary_type", "fixed"))
            sem = _expansion_semantics(c)
            live_contract = [[v, *graph[v]] for v in union_nodes]

            cid_v21 = compute_stable_contract_id(
                pid, live_contract, inputs, ext_cons, outputs, btype, sem
            )
            if cid_v21 in seen_ids:
                continue
            seen_ids.add(cid_v21)

            # Check provenance match against v2 contract_id
            v2_orig_cid = c.get("contract_id")
            v2_info = v2_by_cid.get(v2_orig_cid) if v2_orig_cid else None
            if v2_info is not None:
                v2_matched_count += 1
                p_v2_matched += 1
                if v2_info["v2_status"] == "UNSAT":
                    v2_certified_unsat_count += 1
                    p_v2_unsat += 1

            feats = extract_contract_features(c, graph, consumers, seeds, targets)
            row = {
                "contract_id": cid_v21,
                "v2_contract_id": v2_orig_cid,
                "puzzle_id": pid,
                "predicted_family": fam,
                "incumbent_physical_steps": len(prog),
                "incumbent_dag_size": len(graph),
                "region_a": sorted(int(x) for x in (c.get("region_a") or [])),
                "region_b": sorted(int(x) for x in (c.get("region_b") or [])),
                "union_nodes": union_nodes,
                "union_size": len(union_nodes),
                "inputs": inputs,
                "outputs": outputs,
                "input_count": len(inputs),
                "output_count": len(outputs),
                "external_consumers": ext_cons,
                "original_union_cost": len(union_nodes),
                "shared_producers": int(feats["shared_producers"]),
                "private_producers": int(feats["private_producers"]),
                "boundary_type": btype,
                "coupling_type": ctype,
                "expansion_semantics": sem,
                "v2_evaluated": v2_info is not None,
                "v2_status": v2_info["v2_status"] if v2_info else None,
                "v2_proof_scope": v2_info["v2_proof_scope"] if v2_info else None,
                "v2_cpu_seconds": v2_info["v2_cpu_seconds"] if v2_info else 0.0,
                "features": feats,
            }
            bank_rows.append(row)
            p_added += 1
            by_boundary[btype] += 1
            by_coupling[ctype] += 1
            by_family[fam] += 1

        per_puzzle_stats[pid] = {
            "predicted_family": fam,
            "incumbent_steps": len(prog),
            "live_dag_size": len(graph),
            "enumerated_unions": int(miner_stats["total_enumerated"]),
            "unique_unions": int(miner_stats["unique_unions"]),
            "contracts_in_bank": p_added,
            "v2_matched": p_v2_matched,
            "v2_certified_unsat": p_v2_unsat,
            "pending_contracts": p_added - p_v2_unsat,
            "cpu_seconds": round(process_time() - p_t0, 4),
        }

    # Write frozen JSONL bank
    with bank_path.open("w") as f:
        for row in bank_rows:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")

    total_cpu = round(process_time() - t0, 4)
    puzzles_with_contracts = sum(
        1 for st in per_puzzle_stats.values() if st["contracts_in_bank"] > 0
    )
    coverage_report = {
        "total_puzzles_eligible": len(puzzles),
        "puzzles_with_contracts": puzzles_with_contracts,
        "puzzles_with_zero_contracts": len(puzzles) - puzzles_with_contracts,
        "total_enumerated_unions": total_enumerated_unions,
        "total_unique_unions_mined": total_unique_unions,
        "total_contracts_in_bank": len(bank_rows),
        "v2_evaluated_matched_in_bank": v2_matched_count,
        "v2_certified_unsat_in_bank": v2_certified_unsat_count,
        "pending_contracts_not_certified_unsat": len(bank_rows) - v2_certified_unsat_count,
        "by_boundary_type": dict(by_boundary),
        "by_coupling_type": dict(by_coupling),
        "by_predicted_family": dict(by_family),
        "cpu_seconds": total_cpu,
        "config": {
            "max_base_contracts_per_puzzle": max_base_contracts_per_puzzle,
            "max_flex_variants_per_base": max_flex_variants_per_base,
            "max_union_size": max_union_size,
            "max_inputs": max_inputs,
            "max_extra_anchors": max_extra_anchors,
        },
        "per_puzzle": per_puzzle_stats,
    }
    cov_path = contracts_dir / "coverage_report.json"
    cov_path.write_text(json.dumps(coverage_report, indent=2) + "\n")

    contracts_manifest = {
        "contract_bank.jsonl": sha256_file(bank_path),
        "coverage_report.json": sha256_file(cov_path),
        "total_contracts": len(bank_rows),
        "total_puzzles": len(puzzles),
    }
    (contracts_dir / "manifest.json").write_text(
        json.dumps(contracts_manifest, indent=2) + "\n"
    )
    return coverage_report


if __name__ == "__main__":
    audit = audit_v2_results()
    print(
        f"[E0 Audit] scored={audit['baselines']['scored_eligible_steps']}/97 | "
        f"v2_unique={audit['v2_evaluations']['unique_contract_ids']} "
        f"(dups={audit['v2_evaluations']['duplicate_evaluations']}, "
        f"reclassified_unsat={audit['v2_evaluations']['unsat_reclassified_to_unknown']})",
        flush=True,
    )
    cov = build_contract_universe()
    print(
        f"[A1 Bank] contracts={cov['total_contracts_in_bank']} across "
        f"{cov['puzzles_with_contracts']}/{cov['total_puzzles_eligible']} puzzles | "
        f"v2_matched={cov['v2_evaluated_matched_in_bank']} "
        f"(certified_unsat={cov['v2_certified_unsat_in_bank']}) | "
        f"cpu={cov['cpu_seconds']}s",
        flush=True,
    )
