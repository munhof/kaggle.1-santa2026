"""Flexible boundary and hub optimizer for coupled regional contracts.

Generates convex, acyclic flexible-boundary contract variants that expand the
local synthesis space without modifying the surviving value DAG:
  1. flex_anchors: zero-cost injection of already-available non-descendant anchors
  2. flex_backward_pull: pulling private / low-fanout input producers into union_nodes
  3. flex_forward_pull: absorbing low-fanout external consumers to unfreeze non-target hubs
  4. flex_combined: combining the best backward/forward pull with available-anchor injection
"""
from collections import defaultdict
import math

from elf_calculator.constructors.elf_baselines import validate
from elf_calculator.optimizers.elf_partial import ordered, recipes
from scripts.global_regions import signature


def _order(initial, goals, graph):
    try:
        order = ordered(initial, sorted(goals), graph)
    except KeyError as exc:
        raise ValueError(f"missing producer {exc}") from exc
    if order is None:
        raise ValueError("cycle in value DAG")
    return order


def _live_graph(puzzle, program):
    """Validate program and return the live value DAG in topological order."""
    validate(puzzle, program)
    graph = recipes(puzzle, program)
    return {v: graph[v] for v in _order(puzzle.starting_values, puzzle.targets, graph)}


def _consumers(graph):
    """Map each value to the set of live producers that directly consume it."""
    consumers = defaultdict(set)
    for value, (_, a, b) in graph.items():
        consumers[a].add(value)
        consumers[b].add(value)
    return consumers


def _ancestors(graph):
    """Map each live producer to the set of all its transitive operand values."""
    closure = {}
    for value, (_, a, b) in graph.items():
        closure[value] = closure.get(a, set()) | closure.get(b, set()) | {a, b}
    return closure


def verify_boundary_convexity(graph, seeds, union_nodes, inputs, ancestors=None):
    """Return True iff (union_nodes, inputs) is non-empty, convex, and acyclic.

    Convexity & acyclicity hold iff:
      - union_nodes is non-empty and a subset of live graph producers,
      - every operand of union_nodes outside union_nodes is present in inputs,
      - every input is available in (seeds | surviving_graph) and not in union_nodes,
      - no input has any ancestor in union_nodes.
    """
    union_set = set(union_nodes)
    input_set = set(inputs)
    seed_set = set(seeds)

    if not union_set or not union_set <= graph.keys():
        return False

    required_inputs = {
        operand
        for v in union_set
        for operand in graph[v][1:]
        if operand not in union_set
    }
    if not required_inputs <= input_set:
        return False

    if ancestors is None:
        ancestors = _ancestors(graph)

    available = seed_set | (graph.keys() - union_set)
    for u in input_set:
        if u in union_set or u not in available:
            return False
        if union_set & ancestors.get(u, set()):
            return False

    return True


def _canonical_inputs(graph, union_set):
    return {
        operand
        for v in union_set
        for operand in graph[v][1:]
        if operand not in union_set
    }


def _score_anchor(u, current_inputs, outputs, consumers, union_set, seeds):
    """Score an already-available anchor value by algebraic relevance to outputs."""
    score = 0.0
    input_pool = set(current_inputs) | {u}

    for o in outputs:
        # 1. Direct 1-step arithmetic hit with any existing input (or u itself).
        hit = False
        for x in input_pool:
            if (
                u + x == o
                or (u > x and u - x == o)
                or (x > u and x - u == o)
                or u * x == o
                or (x > 0 and u % x == 0 and u // x == o)
                or (u > 0 and x % u == 0 and x // u == o)
            ):
                hit = True
                break
        if hit:
            score += 50.0

        # 2. Exact divisibility / multiplicity with output.
        if u > 1 and o % u == 0:
            score += 20.0
        if o > 1 and u % o == 0:
            score += 18.0

        # 3. Nontrivial common factor.
        g = math.gcd(o, u)
        if g > 2:
            score += 6.0 * min(math.log2(g), 10.0)

        # 4. Small arithmetic distance |o - u|.
        diff = abs(o - u)
        if diff > 0:
            score += 15.0 / (1.0 + math.log1p(diff))
            if diff <= 16:
                score += 10.0 / diff

    # 5. Shared hub in the surviving DAG.
    surviving_uses = len(consumers.get(u, set()) - union_set)
    if surviving_uses >= 2:
        score += 4.0 * min(surviving_uses, 6)

    # Slight tie-breaker for starting seeds (always live from step 0).
    if u in seeds:
        score += 1.0

    return score


def _rank_available_anchors(graph, seeds, consumers, ancestors, union_set, current_inputs, outputs):
    """Return candidate zero-cost anchors sorted by descending algebraic score."""
    surviving_keys = graph.keys() - union_set
    pool = (seeds | surviving_keys) - current_inputs - union_set
    candidates = []
    for u in pool:
        if union_set & ancestors.get(u, set()):
            continue
        sc = _score_anchor(u, current_inputs, outputs, consumers, union_set, seeds)
        candidates.append((sc, u))
    candidates.sort(key=lambda item: (-item[0], item[1]))
    return [u for _, u in candidates]


def _build_variant(
    puzzle,
    graph,
    seeds,
    targets,
    consumers,
    ancestors,
    base_contract,
    union_set,
    input_set,
    boundary_type,
    extra_fields=None,
):
    """Construct and validate a flexible-boundary contract dict, or return None."""
    if not verify_boundary_convexity(graph, seeds, union_set, input_set, ancestors):
        return None

    sorted_nodes = sorted(union_set)
    sorted_inputs = sorted(input_set)
    external = [
        [v, user]
        for v in sorted_nodes
        for user in sorted(consumers[v] - union_set)
    ]
    outputs_set = (targets & union_set) | {v for v, _ in external}
    sorted_outputs = sorted(outputs_set)
    live_contract = [[v, *graph[v]] for v in sorted_nodes]

    puzzle_id = base_contract.get("puzzle_id", puzzle.id)
    contract_id = signature(
        [puzzle_id, live_contract, sorted_inputs, external, sorted_outputs, boundary_type]
    )

    variant = {
        "puzzle_id": puzzle_id,
        "contract_id": contract_id,
        "parent_contract_id": base_contract.get("contract_id"),
        "region_a": base_contract.get("region_a"),
        "region_b": base_contract.get("region_b"),
        "union_nodes": sorted_nodes,
        "union_size": len(sorted_nodes),
        "inputs": sorted_inputs,
        "outputs": sorted_outputs,
        "input_count": len(sorted_inputs),
        "output_count": len(sorted_outputs),
        "external_consumers": external,
        "original_union_cost": len(sorted_nodes),
        "shared_producers": sum(1 for v in sorted_nodes if len(consumers[v]) > 1),
        "private_producers": len(sorted_nodes) - len(sorted_outputs),
        "boundary_type": boundary_type,
    }
    if extra_fields:
        variant.update(extra_fields)
    return variant


def _generate_anchor_variants(
    puzzle, graph, seeds, targets, consumers, ancestors, base_contract,
    union_set, base_inputs, base_outputs, max_extra_anchors,
):
    if max_extra_anchors <= 0:
        return []
    ranked = _rank_available_anchors(
        graph, seeds, consumers, ancestors, union_set, base_inputs, base_outputs
    )
    if not ranked:
        return []

    variants = []
    # Full anchor injection (up to max_extra_anchors) first for maximum freedom,
    # then a minimal 1-anchor variant if max_extra_anchors > 1 and >= 2 anchors exist.
    k_full = min(max_extra_anchors, len(ranked))
    counts = [k_full]
    if k_full > 1:
        counts.append(1)

    for k in counts:
        added = ranked[:k]
        variant = _build_variant(
            puzzle, graph, seeds, targets, consumers, ancestors, base_contract,
            union_set, base_inputs | set(added), "flex_anchors",
            extra_fields={"added_anchors": added},
        )
        if variant is not None:
            variants.append(variant)
    return variants


def _generate_backward_pull_variants(
    puzzle, graph, seeds, targets, consumers, ancestors, base_contract,
    union_set, base_inputs,
):
    """Pull 1 (or 2) private or <=1-external-consumer input producers into union_nodes."""
    candidates = []
    for x in sorted(base_inputs):
        if x not in graph:
            continue
        ext_users = consumers[x] - union_set
        if len(ext_users) > 1:
            continue
        is_private = (x not in targets) and (len(ext_users) == 0)
        new_in = len({opnd for opnd in graph[x][1:] if opnd not in union_set and opnd not in base_inputs})
        is_mult = graph[x][0] in "*/"
        candidates.append((
            0 if is_private else 1,
            len(ext_users),
            new_in,
            0 if is_mult else 1,
            x,
        ))
    candidates.sort()
    ordered_xs = [item[-1] for item in candidates]

    pull_sets = []
    for x in ordered_xs[:3]:
        pull_sets.append([x])
    if len(ordered_xs) >= 2:
        pull_sets.append(sorted([ordered_xs[0], ordered_xs[1]]))

    variants = []
    for pulled in pull_sets:
        new_union = union_set | set(pulled)
        new_inputs = _canonical_inputs(graph, new_union)
        variant = _build_variant(
            puzzle, graph, seeds, targets, consumers, ancestors, base_contract,
            new_union, new_inputs, "flex_backward_pull",
            extra_fields={"pulled_inputs": sorted(pulled)},
        )
        if variant is not None:
            variants.append(variant)
    return variants


def _generate_forward_pull_variants(
    puzzle, graph, seeds, targets, consumers, ancestors, base_contract,
    union_set, base_inputs, base_outputs,
):
    """Absorb 1-2 external consumers of non-target output hubs to unfreeze those hubs."""
    scored_variants = []
    for h in sorted(base_outputs):
        if h in targets:
            continue
        ext_consumers = consumers[h] - union_set
        if not (1 <= len(ext_consumers) <= 2):
            continue
        new_union = union_set | ext_consumers
        new_inputs = _canonical_inputs(graph, new_union)
        variant = _build_variant(
            puzzle, graph, seeds, targets, consumers, ancestors, base_contract,
            new_union, new_inputs, "flex_forward_pull",
        )
        if variant is None:
            continue
        new_outputs_set = set(variant["outputs"])
        unfrozen = sorted(o for o in base_outputs if o not in new_outputs_set)
        if not unfrozen:
            continue
        variant["absorbed_consumers"] = sorted(ext_consumers)
        variant["unfrozen_hubs"] = unfrozen
        rank_key = (
            len(ext_consumers),
            variant["output_count"] - len(base_outputs),
            len(new_inputs - base_inputs),
            -len(unfrozen),
            h,
        )
        scored_variants.append((rank_key, variant))

    scored_variants.sort(key=lambda item: item[0])
    return [v for _, v in scored_variants[:3]]


def _generate_combined_variants(
    puzzle, graph, seeds, targets, consumers, ancestors, base_contract,
    pull_variants, max_extra_anchors,
):
    """Combine best backward/forward pull variants with top available-anchor injection."""
    if max_extra_anchors <= 0 or not pull_variants:
        return []

    variants = []
    for base_pull in pull_variants[:2]:
        new_union = set(base_pull["union_nodes"])
        new_inputs = set(base_pull["inputs"])
        new_outputs = set(base_pull["outputs"])
        ranked = _rank_available_anchors(
            graph, seeds, consumers, ancestors, new_union, new_inputs, new_outputs
        )
        if not ranked:
            continue
        added = ranked[:max_extra_anchors]
        extra = {"added_anchors": added}
        if "pulled_inputs" in base_pull:
            extra["pulled_inputs"] = list(base_pull["pulled_inputs"])
        if "absorbed_consumers" in base_pull:
            extra["absorbed_consumers"] = list(base_pull["absorbed_consumers"])
        if "unfrozen_hubs" in base_pull:
            extra["unfrozen_hubs"] = list(base_pull["unfrozen_hubs"])

        variant = _build_variant(
            puzzle, graph, seeds, targets, consumers, ancestors, base_contract,
            new_union, new_inputs | set(added), "flex_combined",
            extra_fields=extra,
        )
        if variant is not None:
            variants.append(variant)
    return variants


def expand_flexible_boundaries(
    puzzle,
    program,
    contract,
    *,
    max_variants=6,
    max_extra_anchors=3,
    allow_backward_pull=True,
    allow_forward_pull=True,
) -> list[dict]:
    """Generate convex, acyclic flexible-boundary variants for a coupled contract."""
    if max_variants <= 0:
        return []

    graph = _live_graph(puzzle, program)
    seeds = set(puzzle.starting_values)
    targets = set(puzzle.targets)
    consumers = _consumers(graph)
    ancestors = _ancestors(graph)

    union_set = set(contract["union_nodes"])
    base_inputs = set(contract["inputs"])
    if not verify_boundary_convexity(graph, seeds, union_set, base_inputs, ancestors):
        raise ValueError("base contract is not convex or acyclic in live graph")

    external = [
        [v, user]
        for v in sorted(union_set)
        for user in sorted(consumers[v] - union_set)
    ]
    base_outputs = (targets & union_set) | {v for v, _ in external}

    anchor_variants = _generate_anchor_variants(
        puzzle, graph, seeds, targets, consumers, ancestors, contract,
        union_set, base_inputs, base_outputs, max_extra_anchors,
    )
    backward_variants = (
        _generate_backward_pull_variants(
            puzzle, graph, seeds, targets, consumers, ancestors, contract,
            union_set, base_inputs,
        )
        if allow_backward_pull
        else []
    )
    forward_variants = (
        _generate_forward_pull_variants(
            puzzle, graph, seeds, targets, consumers, ancestors, contract,
            union_set, base_inputs, base_outputs,
        )
        if allow_forward_pull
        else []
    )

    # Prefer forward pull (hub unfreezing) and backward pull as bases for flex_combined.
    pull_bases = []
    if forward_variants:
        pull_bases.append(forward_variants[0])
    if backward_variants:
        pull_bases.append(backward_variants[0])
    combined_variants = _generate_combined_variants(
        puzzle, graph, seeds, targets, consumers, ancestors, contract,
        pull_bases, max_extra_anchors,
    )

    # Round-robin across the 4 variant families so all available types are represented.
    buckets = [anchor_variants, forward_variants, backward_variants, combined_variants]
    base_key = (frozenset(union_set), frozenset(base_inputs), frozenset(base_outputs))
    seen = {base_key}
    result = []

    idx = 0
    while len(result) < max_variants:
        added_any = False
        for bucket in buckets:
            if idx < len(bucket):
                added_any = True
                v = bucket[idx]
                key = (
                    frozenset(v["union_nodes"]),
                    frozenset(v["inputs"]),
                    frozenset(v["outputs"]),
                )
                if key not in seen:
                    seen.add(key)
                    result.append(v)
                    if len(result) >= max_variants:
                        break
        if not added_any:
            break
        idx += 1

    return result
