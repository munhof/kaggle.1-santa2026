"""Coupled Region Miner (Agent A1) for Santa 2026 Competitive Solver v2.

Mines convex coupled region pairs (region_a U region_b) from an incumbent's
live value DAG across 5 coupling classes:
  - shared_hub: regions sharing >= 1 live producer or hub
  - hub_connected: direct dependency edge between region_a and region_b
  - related_outputs: algebraically related outputs (small diff, exact divisibility, or gcd > 2)
  - shared_predecessors: regions feeding different targets sharing >= 1 non-seed input
  - private_product: pairs containing costly private multiplicative (* or /) producers
"""
from __future__ import annotations

from collections import defaultdict
from math import gcd
from time import process_time
from typing import Any, Iterable

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered, recipes
from scripts.global_regions import signature

_EMPTY_SET: frozenset[int] = frozenset()
COUPLING_CLASSES: tuple[str, ...] = (
    "shared_hub",
    "hub_connected",
    "related_outputs",
    "shared_predecessors",
    "private_product",
)


def _order(
    initial: Iterable[int],
    goals: Iterable[int],
    graph: dict[int, tuple[str, int, int]],
) -> list[int]:
    try:
        order = ordered(list(initial), sorted(goals), graph)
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


def _is_convex(
    nodes: set[int] | frozenset[int],
    inputs: set[int] | frozenset[int],
    ancestors: dict[int, set[int]],
) -> bool:
    return not any(nodes & ancestors.get(inp, _EMPTY_SET) for inp in inputs)


def _are_outputs_related(o1: int, o2: int) -> bool:
    if o1 == o2:
        return False
    lo, hi = (o1, o2) if o1 < o2 else (o2, o1)
    if hi - lo <= 16:
        return True
    if lo > 1 and hi % lo == 0:
        return True
    if gcd(lo, hi) > 2:
        return True
    return False


def _algebraic_relation_count(outputs: list[int]) -> int:
    count = 0
    n = len(outputs)
    for i in range(n):
        oi = outputs[i]
        for j in range(i + 1, n):
            if _are_outputs_related(oi, outputs[j]):
                count += 1
    return count


def _compute_priority_score(
    *,
    union_size: int,
    input_count: int,
    output_count: int,
    private_producers: list[int],
    shared_producers: list[int],
    outputs: list[int],
    graph: dict[int, tuple[str, int, int]],
) -> float:
    mult_private = sum(1 for v in private_producers if graph[v][0] in "*/")
    alg_pairs = _algebraic_relation_count(outputs)
    alg_bonus = min(3.0, 0.75 * alg_pairs)
    score = (
        3.0 * len(private_producers)
        + 1.5 * len(shared_producers)
        + 1.0 * mult_private
        + alg_bonus
        - 1.2 * input_count
        - 0.35 * union_size
        - 0.25 * output_count
    )
    return round(float(score), 6)


def _build_coupled_contract(
    puzzle: Puzzle,
    graph: dict[int, tuple[str, int, int]],
    consumers: dict[int, set[int]],
    ancestors: dict[int, set[int]],
    region_a: Iterable[int],
    region_b: Iterable[int],
    *,
    coupling_type: str = "manual",
) -> dict[str, Any]:
    set_a = set(region_a)
    set_b = set(region_b)
    if not set_a or not set_b:
        raise ValueError("region_a and region_b must both be non-empty")
    live_keys = graph.keys()
    if not (set_a <= live_keys) or not (set_b <= live_keys):
        raise ValueError("region_a and region_b must contain only live incumbent producers")

    union_set = set_a | set_b
    inputs_set = {operand for v in union_set for operand in graph[v][1:] if operand not in union_set}
    if not _is_convex(union_set, inputs_set, ancestors):
        raise ValueError("coupled union is non-convex: boundary input depends on union producer")

    sorted_a = sorted(set_a)
    sorted_b = sorted(set_b)
    union_nodes = sorted(union_set)
    inputs = sorted(inputs_set)

    external_consumers = [
        [v, user]
        for v in union_nodes
        for user in sorted(consumers.get(v, _EMPTY_SET) - union_set)
    ]
    targets_set = set(puzzle.targets)
    outputs_set = (targets_set & union_set) | {v for v, _ in external_consumers}
    outputs = sorted(outputs_set)

    affected_targets = sorted(
        t
        for t in targets_set
        if t in union_set or bool(ancestors.get(t, _EMPTY_SET) & union_set)
    )

    overlap = set_a & set_b
    shared_producers = sorted(
        v
        for v in union_set
        if v in overlap
        or (bool(consumers.get(v, _EMPTY_SET) & set_a) and bool(consumers.get(v, _EMPTY_SET) & set_b))
        or len(consumers.get(v, _EMPTY_SET) & union_set) >= 2
    )
    private_producers = sorted(v for v in union_set if v not in outputs_set)

    dep_edges: set[tuple[int, int]] = set()
    for u in union_nodes:
        for v in consumers.get(u, _EMPTY_SET) & union_set:
            if (u in set_a and v in set_b) or (u in set_b and v in set_a):
                dep_edges.add((u, v))
    dependencies = [[u, v] for u, v in sorted(dep_edges)]

    live_contract = [[v, *graph[v]] for v in union_nodes]
    contract_id = signature([puzzle.id, live_contract, external_consumers, outputs])
    union_size = len(union_nodes)

    priority_score = _compute_priority_score(
        union_size=union_size,
        input_count=len(inputs),
        output_count=len(outputs),
        private_producers=private_producers,
        shared_producers=shared_producers,
        outputs=outputs,
        graph=graph,
    )

    return {
        "puzzle_id": puzzle.id,
        "contract_id": contract_id,
        "region_a": sorted_a,
        "region_b": sorted_b,
        "union_nodes": union_nodes,
        "union_size": union_size,
        "inputs": inputs,
        "outputs": outputs,
        "input_count": len(inputs),
        "output_count": len(outputs),
        "external_consumers": external_consumers,
        "affected_targets": affected_targets,
        "shared_producers": shared_producers,
        "private_producers": private_producers,
        "dependencies": dependencies,
        "coupling_type": coupling_type,
        "boundary_type": "fixed",
        "original_union_cost": union_size,
        "priority_score": priority_score,
    }


def make_coupled_contract(
    puzzle: Puzzle,
    program: list[Any],
    region_a: Iterable[int],
    region_b: Iterable[int],
    *,
    coupling_type: str = "manual",
) -> dict[str, Any]:
    """Build a validated coupled contract for two non-empty live producer subsets."""
    graph = _live_graph(puzzle, program)
    consumers = _consumers(graph)
    ancestors = _ancestors(graph)
    return _build_coupled_contract(
        puzzle,
        graph,
        consumers,
        ancestors,
        region_a,
        region_b,
        coupling_type=coupling_type,
    )


def _extract_candidate_subregions(
    puzzle: Puzzle,
    graph: dict[int, tuple[str, int, int]],
    consumers: dict[int, set[int]],
    ancestors: dict[int, set[int]],
    *,
    min_region_size: int,
    max_region_size: int,
    max_subregions: int = 240,
) -> list[dict[str, Any]]:
    topo = list(graph.keys())
    live_set = set(topo)
    rank = {v: i for i, v in enumerate(topo)}
    targets_set = set(puzzle.targets)
    seeds_set = set(puzzle.starting_values)

    seed_roots = [
        v
        for v in topo
        if v in targets_set or len(consumers.get(v, _EMPTY_SET)) >= 2 or graph[v][0] in "*/"
    ]
    if len(seed_roots) < 8:
        seed_roots = topo

    seen: set[frozenset[int]] = set()
    regions: list[dict[str, Any]] = []

    def add_subregion(raw_nodes: set[int]) -> None:
        key = frozenset(raw_nodes)
        if key in seen:
            return
        seen.add(key)
        inputs = frozenset(op for v in key for op in graph[v][1:] if op not in key)
        if not _is_convex(key, inputs, ancestors):
            return
        outputs = frozenset(
            v for v in key if v in targets_set or bool(consumers.get(v, _EMPTY_SET) - key)
        )
        downstream_targets = frozenset(
            t for t in targets_set if t in key or bool(ancestors.get(t, _EMPTY_SET) & key)
        )
        hubs = frozenset(v for v in key if len(consumers.get(v, _EMPTY_SET)) >= 2)
        mult_nodes = frozenset(v for v in key if graph[v][0] in "*/")
        regions.append(
            {
                "nodes": key,
                "size": len(key),
                "inputs": inputs,
                "non_seed_inputs": inputs - seeds_set,
                "outputs": outputs,
                "downstream_targets": downstream_targets,
                "hubs": hubs,
                "mult_nodes": mult_nodes,
                "min_rank": min(rank[v] for v in key),
            }
        )

    for root in seed_roots:
        nodes = {root}
        if len(nodes) >= min_region_size:
            add_subregion(nodes)
        frontier = set(graph[root][1:]) & live_set
        while len(nodes) < max_region_size and frontier:
            val = max(frontier, key=rank.__getitem__)
            nodes.add(val)
            frontier.discard(val)
            frontier.update((set(graph[val][1:]) & live_set) - nodes)
            if len(nodes) >= min_region_size:
                add_subregion(nodes)

    if len(regions) > max_subregions:
        regions.sort(
            key=lambda r: (
                len(r["inputs"]),
                -len(r["mult_nodes"]),
                -len(r["hubs"]),
                r["size"],
                r["min_rank"],
            )
        )
        regions = regions[:max_subregions]

    return regions


def mine_coupled_contracts(
    puzzle: Puzzle,
    program: list[Any],
    *,
    max_contracts: int = 32,
    min_region_size: int = 2,
    max_region_size: int = 6,
    max_union_size: int = 12,
    max_inputs: int = 10,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Mine, deduplicate, and prioritize coupled region contracts for one puzzle."""
    if not (1 <= min_region_size <= max_region_size):
        raise ValueError("min_region_size and max_region_size must satisfy 1 <= min <= max")
    if max_union_size < min_region_size:
        raise ValueError("max_union_size must be >= min_region_size")
    if max_inputs < 1 or max_contracts < 1:
        raise ValueError("max_inputs and max_contracts must be >= 1")

    t0 = process_time()
    graph = _live_graph(puzzle, program)
    consumers = _consumers(graph)
    ancestors = _ancestors(graph)

    subregions = _extract_candidate_subregions(
        puzzle,
        graph,
        consumers,
        ancestors,
        min_region_size=min_region_size,
        max_region_size=max_region_size,
    )

    by_node: dict[int, list[int]] = defaultdict(list)
    by_input: dict[int, list[int]] = defaultdict(list)
    for idx, reg in enumerate(subregions):
        for v in reg["nodes"]:
            by_node[v].append(idx)
        for inp in reg["inputs"]:
            by_input[inp].append(idx)

    total_enumerated = 0
    seen_unions: set[frozenset[int]] = set()
    contracts: list[dict[str, Any]] = []
    by_coupling_type: dict[str, int] = {ctype: 0 for ctype in COUPLING_CLASSES}

    def try_pair(i: int, j: int, coupling_type: str, *, require_private_mult: bool = False) -> None:
        nonlocal total_enumerated
        if i == j:
            return
        ra = subregions[i]["nodes"]
        rb = subregions[j]["nodes"]
        if ra <= rb or rb <= ra:
            return
        union_key = ra | rb
        if len(union_key) > max_union_size:
            return
        total_enumerated += 1
        if union_key in seen_unions:
            return
        inputs_set = {op for v in union_key for op in graph[v][1:] if op not in union_key}
        if len(inputs_set) > max_inputs:
            return
        if not _is_convex(union_key, inputs_set, ancestors):
            return
        contract = _build_coupled_contract(
            puzzle,
            graph,
            consumers,
            ancestors,
            ra,
            rb,
            coupling_type=coupling_type,
        )
        if require_private_mult and not any(
            graph[v][0] in "*/" for v in contract["private_producers"]
        ):
            return
        seen_unions.add(union_key)
        contracts.append(contract)
        by_coupling_type[coupling_type] += 1

    # 1. private_product: prioritize pairing regions containing multiplicative producers
    #    that overlap or connect so costly private */ producers can be eliminated.
    mult_indices = [idx for idx, reg in enumerate(subregions) if reg["mult_nodes"]]
    for i in mult_indices:
        reg_i = subregions[i]
        neighbors: set[int] = set()
        for v in reg_i["nodes"]:
            neighbors.update(by_node[v])
            neighbors.update(by_input[v])
        for inp in reg_i["non_seed_inputs"]:
            neighbors.update(by_node.get(inp, ()))
            neighbors.update(by_input[inp])
        for j in sorted(neighbors):
            if j != i:
                try_pair(i, j, "private_product", require_private_mult=True)

    # 2. shared_hub: regions sharing >= 1 live producer or hub
    seen_shared_pairs: set[tuple[int, int]] = set()
    for v, idxs in by_node.items():
        if len(idxs) < 2:
            continue
        limit = min(len(idxs), 32)
        for a_pos in range(limit):
            i = idxs[a_pos]
            for b_pos in range(a_pos + 1, limit):
                j = idxs[b_pos]
                pair = (i, j) if i < j else (j, i)
                if pair in seen_shared_pairs:
                    continue
                seen_shared_pairs.add(pair)
                try_pair(pair[0], pair[1], "shared_hub")

    # 3. hub_connected: direct dependency edge between region_a and region_b
    seen_conn_pairs: set[tuple[int, int]] = set()
    for i, reg_i in enumerate(subregions):
        connected: set[int] = set()
        for v in reg_i["nodes"]:
            connected.update(by_input.get(v, ()))
        for j in sorted(connected):
            if j == i:
                continue
            pair = (i, j) if i < j else (j, i)
            if pair in seen_conn_pairs:
                continue
            seen_conn_pairs.add(pair)
            try_pair(pair[0], pair[1], "hub_connected")

    # 4. shared_predecessors: regions feeding different targets sharing >= 1 non-seed input
    seen_pred_pairs: set[tuple[int, int]] = set()
    for inp, idxs in by_input.items():
        if inp not in graph or len(idxs) < 2:
            continue
        limit = min(len(idxs), 32)
        for a_pos in range(limit):
            i = idxs[a_pos]
            dt_i = subregions[i]["downstream_targets"]
            if not dt_i:
                continue
            for b_pos in range(a_pos + 1, limit):
                j = idxs[b_pos]
                dt_j = subregions[j]["downstream_targets"]
                if not dt_j or dt_i == dt_j:
                    continue
                pair = (i, j) if i < j else (j, i)
                if pair in seen_pred_pairs:
                    continue
                seen_pred_pairs.add(pair)
                try_pair(pair[0], pair[1], "shared_predecessors")

    # 5. related_outputs: algebraically related outputs between regions
    rel_limit = min(len(subregions), 80)
    for a_pos in range(rel_limit):
        outs_a = subregions[a_pos]["outputs"]
        if not outs_a:
            continue
        for b_pos in range(a_pos + 1, rel_limit):
            outs_b = subregions[b_pos]["outputs"]
            if not outs_b:
                continue
            if any(_are_outputs_related(oa, ob) for oa in outs_a for ob in outs_b):
                try_pair(a_pos, b_pos, "related_outputs")

    contracts.sort(
        key=lambda c: (
            -c["priority_score"],
            c["input_count"],
            c["union_size"],
            c["contract_id"],
        )
    )
    selected = contracts[:max_contracts]

    stats: dict[str, Any] = {
        "puzzle_id": puzzle.id,
        "subregions_extracted": len(subregions),
        "total_enumerated": total_enumerated,
        "unique_unions": len(seen_unions),
        "contracts_returned": len(selected),
        "by_coupling_type": by_coupling_type,
        "cpu_seconds": round(process_time() - t0, 6),
    }
    return selected, stats
