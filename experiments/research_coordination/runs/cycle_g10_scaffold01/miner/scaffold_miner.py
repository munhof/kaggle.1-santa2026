"""G10 Internal Scaffold Miner (Agent A1).

Enumerates convex, connected internal scaffolds within the explicitly defined
family F_G10:
  (a) Backward cones (greedy topological-rank expansion from every live node),
  (b) Topological intervals over the incumbent topological order,
  (c) Low-input forward/neighborhood clusters (greedy min-input_count growth),
  (d) 1-hop frontier expansions (S1, expansion_depth=1) of eligible S0 bases.

Formal slack definition (uniform with G10 protocol.md):
    slack = region_size - 1 - output_count
"""
from __future__ import annotations

import argparse
from collections import defaultdict, deque
import csv
import hashlib
import json
from pathlib import Path
from time import process_time
from typing import Any

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered, recipes
from scripts.global_regions import signature

SLACK_DEFINITION = "region_size - 1 - output_count"
_EMPTY_SET: frozenset[int] = frozenset()


def compute_slack(region_size: int, output_count: int) -> int:
    """Formal slack: exact max non-output auxiliary steps in a strictly shorter replacement."""
    return region_size - 1 - output_count


def _order(initial: list[int] | set[int], goals: list[int] | set[int], graph: dict[int, tuple[str, int, int]]) -> list[int]:
    try:
        order = ordered(initial, sorted(goals), graph)
    except KeyError as exc:
        raise ValueError(f"missing producer {exc}") from exc
    if order is None:
        raise ValueError("cycle in value DAG")
    return order


def _live_graph(puzzle: Puzzle, program: list[Any]) -> dict[int, tuple[str, int, int]]:
    validate(puzzle, program)
    graph = recipes(puzzle, program)
    return {v: graph[v] for v in _order(puzzle.starting_values, puzzle.targets, graph)}


def _consumers(graph: dict[int, tuple[str, int, int]]) -> dict[int, set[int]]:
    consumers: dict[int, set[int]] = defaultdict(set)
    for value, (_, a, b) in graph.items():
        consumers[a].add(value)
        consumers[b].add(value)
    return consumers


def _ancestors(graph: dict[int, tuple[str, int, int]]) -> dict[int, set[int]]:
    closure: dict[int, set[int]] = {}
    for value, (_, a, b) in graph.items():
        closure[value] = closure.get(a, set()) | closure.get(b, set()) | {a, b}
    return closure


def _is_connected_undirected(
    nodes: frozenset[int] | set[int],
    graph: dict[int, tuple[str, int, int]],
    consumers: dict[int, set[int]],
) -> bool:
    if not nodes:
        return False
    if len(nodes) == 1:
        return True
    start = next(iter(nodes))
    visited = {start}
    queue = deque([start])
    while queue:
        cur = queue.popleft()
        _, a, b = graph[cur]
        if a in nodes and a not in visited:
            visited.add(a)
            queue.append(a)
        if b in nodes and b not in visited:
            visited.add(b)
            queue.append(b)
        for user in consumers.get(cur, _EMPTY_SET):
            if user in nodes and user not in visited:
                visited.add(user)
                queue.append(user)
    return len(visited) == len(nodes)


def _is_convex(
    nodes: frozenset[int] | set[int],
    inputs: set[int],
    ancestors: dict[int, set[int]],
) -> bool:
    return not any(nodes & ancestors.get(inp, _EMPTY_SET) for inp in inputs)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def mine_internal_scaffolds(
    puzzle: Puzzle,
    program: list[Any],
    *,
    min_size: int = 5,
    max_size: int = 12,
    max_inputs: int = 3,
    min_slack: int = 0,
    max_slack: int = 3,
    target_count: int = 0,
    include_expansions: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Mine convex, connected internal scaffolds in family F_G10 for one puzzle.

    Returns (contracts, stats), where contracts are semantically deduplicated
    and deterministically prioritized.
    """
    if not (1 <= min_size <= max_size):
        raise ValueError("min_size and max_size must satisfy 1 <= min_size <= max_size")
    if max_inputs < 1:
        raise ValueError("max_inputs must be >= 1")
    if min_slack > max_slack:
        raise ValueError("min_slack must be <= max_slack")

    t0 = process_time()
    graph = _live_graph(puzzle, program)
    topo = list(graph.keys())
    live_set = set(topo)
    rank = {v: i for i, v in enumerate(topo)}
    consumers = _consumers(graph)
    ancestors = _ancestors(graph)
    targets_set = set(puzzle.targets)
    seeds_set = set(puzzle.starting_values)

    discard_reasons: dict[str, int] = {
        "non_convex": 0,
        "disconnected": 0,
        "size_out_of_range": 0,
        "too_many_inputs": 0,
        "slack_out_of_range": 0,
        "nonzero_targets": 0,
        "duplicate_subgraph": 0,
        "duplicate_semantic": 0,
    }
    generator_candidates: dict[str, int] = defaultdict(int)
    seen_subgraphs: set[frozenset[int]] = set()
    base_contracts: list[dict[str, Any]] = []
    expanded_contracts: list[dict[str, Any]] = []

    def evaluate_candidate(
        raw_nodes: set[int] | list[int] | frozenset[int],
        source_generator: str,
        expansion_depth: int,
    ) -> dict[str, Any] | None:
        generator_candidates[source_generator] += 1
        key = frozenset(raw_nodes)
        if key in seen_subgraphs:
            discard_reasons["duplicate_subgraph"] += 1
            return None
        seen_subgraphs.add(key)

        region_size = len(key)
        if not (min_size <= region_size <= max_size):
            discard_reasons["size_out_of_range"] += 1
            return None

        if not _is_connected_undirected(key, graph, consumers):
            discard_reasons["disconnected"] += 1
            return None

        inputs = {operand for v in key for operand in graph[v][1:] if operand not in key}
        if not _is_convex(key, inputs, ancestors):
            discard_reasons["non_convex"] += 1
            return None

        t_nodes = key & targets_set
        t_count = len(t_nodes)
        if target_count is not None and t_count != target_count:
            discard_reasons["nonzero_targets"] += 1
            return None

        input_count = len(inputs)
        if input_count < 1 or input_count > max_inputs:
            discard_reasons["too_many_inputs"] += 1
            return None

        sorted_nodes = sorted(key)
        external = [[v, user] for v in sorted_nodes for user in sorted(consumers[v] - key)]
        outputs_set = t_nodes | {v for v, _ in external}
        sorted_outputs = sorted(outputs_set)
        output_count = len(sorted_outputs)
        slack = compute_slack(region_size, output_count)
        if not (min_slack <= slack <= max_slack):
            discard_reasons["slack_out_of_range"] += 1
            return None

        live_contract = [[v, *graph[v]] for v in sorted_nodes]
        region_id = signature([puzzle.id, live_contract, external, sorted_outputs])
        contract_id = f"{puzzle.id}:{region_id[:16]}"
        shared_outputs = sum(1 for v in sorted_outputs if len(consumers[v]) >= 2)
        private_producers = region_size - output_count
        method = "S0" if expansion_depth == 0 else f"S{expansion_depth}"

        return {
            "puzzle_id": puzzle.id,
            "contract_id": contract_id,
            "region_id": region_id,
            "nodes": sorted_nodes,
            "inputs": sorted(inputs),
            "outputs": sorted_outputs,
            "external_consumers": external,
            "region_size": region_size,
            "input_count": input_count,
            "output_count": output_count,
            "target_count": t_count,
            "slack": slack,
            "shared_outputs": shared_outputs,
            "private_producers": private_producers,
            "expansion_depth": expansion_depth,
            "method": method,
            "source_generator": source_generator,
            "surviving_dependencies_count": len(external),
        }

    # Generator (a): Backward cones (greedy topo-rank expansion, exact G9 recovery)
    for root in topo:
        nodes = {root}
        if len(nodes) >= min_size:
            c = evaluate_candidate(nodes, "backward", 0)
            if c is not None:
                base_contracts.append(c)
        frontier = set(graph[root][1:]) & live_set
        while len(nodes) < max_size and frontier:
            value = max(frontier, key=rank.__getitem__)
            nodes.add(value)
            frontier.discard(value)
            frontier.update((set(graph[value][1:]) & live_set) - nodes)
            if len(nodes) >= min_size:
                c = evaluate_candidate(nodes, "backward", 0)
                if c is not None:
                    base_contracts.append(c)

    # Generator (b): Topological intervals topo[i:j]
    n_topo = len(topo)
    for i in range(n_topo):
        max_j = min(n_topo, i + max_size)
        for j in range(i + min_size, max_j + 1):
            c = evaluate_candidate(topo[i:j], "interval", 0)
            if c is not None:
                base_contracts.append(c)

    # Generator (c): Low-input forward/neighborhood clusters
    # Start from every live node whose operands are seeds or small-degree nodes
    # (and in general non-target nodes when target_count == 0).
    for u in topo:
        if target_count == 0 and u in targets_set:
            continue
        _, op_a, op_b = graph[u]
        seed_or_small = (
            op_a in seeds_set
            or op_b in seeds_set
            or len(consumers.get(op_a, _EMPTY_SET)) <= 4
            or len(consumers.get(op_b, _EMPTY_SET)) <= 4
        )
        if not seed_or_small:
            continue

        nodes = {u}
        if len(nodes) >= min_size:
            c = evaluate_candidate(nodes, "low_input_cluster", 0)
            if c is not None:
                base_contracts.append(c)

        while len(nodes) < max_size:
            neighbors: set[int] = set()
            for v in nodes:
                _, a, b = graph[v]
                if a in live_set and a not in nodes:
                    neighbors.add(a)
                if b in live_set and b not in nodes:
                    neighbors.add(b)
                for user in consumers.get(v, _EMPTY_SET):
                    if user in live_set and user not in nodes:
                        neighbors.add(user)

            best_w: int | None = None
            best_score: tuple[int, int, int] | None = None
            for w in neighbors:
                if target_count == 0 and w in targets_set:
                    continue
                trial = nodes | {w}
                trial_inputs = {op for v in trial for op in graph[v][1:] if op not in trial}
                if not _is_convex(trial, trial_inputs, ancestors):
                    continue
                trial_output_count = sum(
                    1 for v in trial if v in targets_set or bool(consumers[v] - trial)
                )
                trial_slack = compute_slack(len(trial), trial_output_count)
                score = (len(trial_inputs), trial_slack, rank[w])
                if best_score is None or score < best_score:
                    best_score = score
                    best_w = w

            if best_w is None:
                break
            nodes.add(best_w)
            if len(nodes) >= min_size:
                c = evaluate_candidate(nodes, "low_input_cluster", 0)
                if c is not None:
                    base_contracts.append(c)

    # 1-hop frontier expansions (S1, expansion_depth=1) from eligible base contracts
    if include_expansions:
        for base in base_contracts:
            if base["region_size"] >= max_size:
                continue
            base_nodes = set(base["nodes"])
            # Upstream: add 1 live producer of an input
            for inp in base["inputs"]:
                if inp in live_set and inp not in base_nodes:
                    c = evaluate_candidate(base_nodes | {inp}, "expansion_upstream", 1)
                    if c is not None:
                        expanded_contracts.append(c)
            # Downstream: add 1 live external consumer of an output
            ext_users = sorted({user for _, user in base["external_consumers"] if user in live_set})
            for user in ext_users:
                if user not in base_nodes:
                    c = evaluate_candidate(base_nodes | {user}, "expansion_downstream", 1)
                    if c is not None:
                        expanded_contracts.append(c)

    # Semantic deduplication by (tuple(inputs), tuple(outputs), region_size)
    # Keep expansion_depth=0 over expansion_depth=1, deterministic tie-break otherwise.
    all_eligible = base_contracts + expanded_contracts
    all_eligible.sort(
        key=lambda c: (
            c["expansion_depth"],
            -c["shared_outputs"],
            -c["private_producers"],
            c["contract_id"],
        )
    )
    semantic_seen: set[tuple[tuple[int, ...], tuple[int, ...], int]] = set()
    deduped: list[dict[str, Any]] = []
    for c in all_eligible:
        sem_key = (tuple(c["inputs"]), tuple(c["outputs"]), c["region_size"])
        if sem_key in semantic_seen:
            discard_reasons["duplicate_semantic"] += 1
            continue
        semantic_seen.add(sem_key)
        deduped.append(c)

    # Deterministic prioritization
    deduped.sort(
        key=lambda c: (
            c["input_count"],
            c["slack"],
            -c["shared_outputs"],
            -c["private_producers"],
            c["region_size"],
            c["expansion_depth"],
            c["contract_id"],
        )
    )

    stats: dict[str, Any] = {
        "puzzle_id": puzzle.id,
        "program_len": len(program),
        "live_dag_size": len(graph),
        "candidates_tested": sum(generator_candidates.values()),
        "unique_subgraphs_tested": len(seen_subgraphs),
        "generator_candidates": dict(sorted(generator_candidates.items())),
        "eligible_before_semantic_dedup": len(all_eligible),
        "eligible_s0_before_dedup": len(base_contracts),
        "eligible_s1_before_dedup": len(expanded_contracts),
        "duplicate_semantic_count": discard_reasons["duplicate_semantic"],
        "contracts_returned": len(deduped),
        "s0_returned": sum(1 for c in deduped if c["expansion_depth"] == 0),
        "s1_returned": sum(1 for c in deduped if c["expansion_depth"] == 1),
        "discard_reasons": discard_reasons,
        "cpu_seconds": process_time() - t0,
    }
    return deduped, stats


def mine_cohort(
    puzzles_csv: str | Path,
    portfolio_csv: str | Path,
    out_jsonl: str | Path,
    manifest_out: str | Path,
    **kwargs: Any,
) -> dict[str, Any]:
    """Mine all puzzles in a cohort, write frozen JSONL + SHA-256 coverage manifest."""
    t0 = process_time()
    puzzles_path = Path(puzzles_csv)
    portfolio_path = Path(portfolio_csv)
    out_path = Path(out_jsonl)
    manifest_path = Path(manifest_out)

    with puzzles_path.open("r", encoding="utf-8", newline="") as f:
        puzzles = [Puzzle.from_dict(row) for row in csv.DictReader(f)]

    with portfolio_path.open("r", encoding="utf-8", newline="") as f:
        programs = {row["id"]: json.loads(row["program"]) for row in csv.DictReader(f)}

    missing = [p.id for p in puzzles if p.id not in programs]
    if missing:
        raise ValueError(f"portfolio missing {len(missing)} puzzle(s), first: {missing[0]}")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)

    agg_discards: dict[str, int] = defaultdict(int)
    by_generator: dict[str, int] = defaultdict(int)
    by_input_count: dict[str, int] = defaultdict(int)
    by_slack: dict[str, int] = defaultdict(int)
    by_region_size: dict[str, int] = defaultdict(int)
    per_puzzle: list[dict[str, Any]] = []

    total_contracts = 0
    s0_total = 0
    s1_total = 0
    puzzles_with_contracts = 0

    with out_path.open("w", encoding="utf-8") as jf:
        for puzzle in puzzles:
            program = programs[puzzle.id]
            contracts, st = mine_internal_scaffolds(puzzle, program, **kwargs)
            if contracts:
                puzzles_with_contracts += 1
            total_contracts += len(contracts)
            s0_total += st["s0_returned"]
            s1_total += st["s1_returned"]
            for reason, count in st["discard_reasons"].items():
                agg_discards[reason] += count
            for c in contracts:
                by_generator[c["source_generator"]] += 1
                by_input_count[str(c["input_count"])] += 1
                by_slack[str(c["slack"])] += 1
                by_region_size[str(c["region_size"])] += 1
                jf.write(json.dumps(c, separators=(",", ":")) + "\n")

            per_puzzle.append(
                {
                    "puzzle_id": puzzle.id,
                    "program_len": st["program_len"],
                    "live_dag_size": st["live_dag_size"],
                    "contracts_count": len(contracts),
                    "s0_count": st["s0_returned"],
                    "s1_count": st["s1_returned"],
                    "duplicate_semantic_count": st["duplicate_semantic_count"],
                    "min_input_count": min((c["input_count"] for c in contracts), default=None),
                    "min_slack": min((c["slack"] for c in contracts), default=None),
                    "cpu_seconds": round(st["cpu_seconds"], 4),
                }
            )

    params = {
        "min_size": kwargs.get("min_size", 5),
        "max_size": kwargs.get("max_size", 12),
        "max_inputs": kwargs.get("max_inputs", 3),
        "min_slack": kwargs.get("min_slack", 0),
        "max_slack": kwargs.get("max_slack", 3),
        "target_count": kwargs.get("target_count", 0),
        "include_expansions": kwargs.get("include_expansions", True),
        "slack_definition": SLACK_DEFINITION,
    }

    manifest = {
        "family": "F_G10",
        "parameters": params,
        "inputs": {
            "puzzles_csv": str(puzzles_path),
            "puzzles_sha256": _sha256_file(puzzles_path),
            "portfolio_csv": str(portfolio_path),
            "portfolio_sha256": _sha256_file(portfolio_path),
        },
        "outputs": {
            "contracts_jsonl": str(out_path),
            "contracts_sha256": _sha256_file(out_path),
        },
        "summary": {
            "puzzles_total": len(puzzles),
            "puzzles_with_contracts": puzzles_with_contracts,
            "puzzles_without_contracts": len(puzzles) - puzzles_with_contracts,
            "total_contracts": total_contracts,
            "s0_contracts": s0_total,
            "s1_contracts": s1_total,
            "duplicate_semantic_count": agg_discards.get("duplicate_semantic", 0),
            "by_generator": dict(sorted(by_generator.items())),
            "by_input_count": dict(sorted(by_input_count.items(), key=lambda kv: int(kv[0]))),
            "by_slack": dict(sorted(by_slack.items(), key=lambda kv: int(kv[0]))),
            "by_region_size": dict(sorted(by_region_size.items(), key=lambda kv: int(kv[0]))),
            "discard_reasons": dict(sorted(agg_discards.items())),
            "cpu_seconds": round(process_time() - t0, 4),
        },
        "per_puzzle": per_puzzle,
    }

    with manifest_path.open("w", encoding="utf-8") as mf:
        json.dump(manifest, mf, indent=2)

    return manifest


def _cli() -> None:
    ap = argparse.ArgumentParser(description="G10 Internal Scaffold Miner (F_G10)")
    ap.add_argument("--puzzles", required=True)
    ap.add_argument("--portfolio", required=True)
    ap.add_argument("--out-jsonl", required=True)
    ap.add_argument("--manifest-out", required=True)
    ap.add_argument("--min-size", type=int, default=5)
    ap.add_argument("--max-size", type=int, default=12)
    ap.add_argument("--max-inputs", type=int, default=3)
    ap.add_argument("--min-slack", type=int, default=0)
    ap.add_argument("--max-slack", type=int, default=3)
    ap.add_argument("--target-count", type=int, default=0)
    ap.add_argument("--no-expansions", action="store_true")
    args = ap.parse_args()
    manifest = mine_cohort(
        args.puzzles,
        args.portfolio,
        args.out_jsonl,
        args.manifest_out,
        min_size=args.min_size,
        max_size=args.max_size,
        max_inputs=args.max_inputs,
        min_slack=args.min_slack,
        max_slack=args.max_slack,
        target_count=args.target_count,
        include_expansions=not args.no_expansions,
    )
    print(json.dumps(manifest["summary"], indent=2))


if __name__ == "__main__":
    _cli()
