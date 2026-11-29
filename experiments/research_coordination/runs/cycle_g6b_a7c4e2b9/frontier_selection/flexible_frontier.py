"""Flexible frontier selection and validated replacement contracts for G6-B."""

from collections import Counter
import hashlib
import json
from math import gcd

from elf_calculator.optimizers.elf_partial import ordered
from scripts.experimental_recipe_transfer import checked


VALID_OPS = ("+", "-", "*", "/")
VALID_STRATEGIES = ("F0", "F1", "F2", "F3")


def canonical_rule(op, a, b):
    """Canonicalize commutative '+' and '*' operands as (min(a, b), max(a, b))."""
    if op not in VALID_OPS:
        raise ValueError(f"Operación inválida: {op}")
    if op in ("+", "*"):
        return (op, a, b) if a <= b else (op, b, a)
    return (op, a, b)


def _signature(value):
    return hashlib.sha256(
        json.dumps(value, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _dag_order(initial, targets, graph):
    try:
        result = ordered(initial, sorted(targets), graph)
    except KeyError as error:
        raise ValueError(f"Dependencia sin productor: {error.args[0]}") from error
    if result is None:
        raise ValueError("Ciclo en el DAG")
    return result


def _validate_rows(rows, limit, label):
    graph = {}
    for row in rows:
        if len(row) != 4:
            raise ValueError(f"Fila inválida en {label}: {row}")
        value, op, left, right = row
        if any(type(x) is not int or not 1 <= x <= limit for x in (value, left, right)):
            raise ValueError(f"Valor fuera de rango en {label}: {row}")
        if op not in VALID_OPS:
            raise ValueError(f"Operación inválida en {label}: {op}")
        if checked(op, left, right, limit) != value:
            raise ValueError(f"Aritmética inválida en {label}: {row}")
        if value in graph:
            raise ValueError(f"Productor duplicado en {label}: {value}")
        graph[value] = canonical_rule(op, left, right)
    return graph


def _choose_initial_frontier(initial, survivor_set, incoming_edges, outputs, limit):
    available = initial | survivor_set
    hits = Counter(operand for operand, _ in incoming_edges if operand in survivor_set)

    def rank(value):
        support = 0
        for target in outputs:
            support += (
                abs(target - value) in available
                or target + value in available
                or (target % value == 0 and target // value in available)
                or (value % target == 0 and value // target in available)
                or (value * target <= limit and value * target in available)
            )
        distance = min(abs(value - target).bit_length() for target in outputs)
        return (-support, -hits[value], distance, value)

    count = min(8, max(0, 48 - len(initial)))
    connected = sorted(hits, key=rank)[: count // 2]
    others = sorted(survivor_set - set(connected), key=rank)
    return sorted(connected + others[: count - len(connected)])


def _compute_node_closures(incumbent_order, inc_graph):
    closures = {}
    for value in incumbent_order:
        _, left, right = inc_graph[value]
        cone = {value}
        if left in closures:
            cone |= closures[left]
        if right in closures:
            cone |= closures[right]
        closures[value] = cone
    return closures


def analyze_region_dependencies(puzzle, inc_graph, block):
    """Analyze dependency structure and frontier candidate costs for a target block."""
    initial = set(puzzle.starting_values)
    all_goals = set(puzzle.targets) - initial
    selected = set(block)
    if not selected or len(selected) != len(block) or not selected <= all_goals:
        raise ValueError("Bloque inválido de metas construidas")

    incumbent_order = _dag_order(initial, all_goals, inc_graph)
    canonical_rows = [
        [value, *canonical_rule(*inc_graph[value])] for value in incumbent_order
    ]
    graph_hash = _signature(canonical_rows)

    external_goals = all_goals - selected
    survivor = _dag_order(initial, external_goals, inc_graph) if external_goals else []
    survivor_set = set(survivor)
    removed = [value for value in incumbent_order if value not in survivor_set]
    removed_set = set(removed)
    outputs = sorted(selected - survivor_set - initial)

    incoming_edges = sorted({
        (operand, consumer)
        for consumer in removed
        for operand in inc_graph[consumer][1:]
        if operand not in removed_set
    })
    outgoing_edges = sorted({
        (operand, consumer)
        for consumer in survivor
        for operand in inc_graph[consumer][1:]
        if operand in removed_set
    })
    if outgoing_edges:
        raise ValueError("Partición inválida del incumbente: aristas salientes al survivor")

    external_required_values = sorted(survivor_set)
    node_closures = _compute_node_closures(incumbent_order, inc_graph)

    ext_consumers = {value: set() for value in survivor_set}
    for goal in external_goals:
        for node in node_closures[goal]:
            if node in ext_consumers:
                ext_consumers[node].add(goal)

    available = initial | survivor_set
    incoming_hits = Counter(
        operand for operand, _ in incoming_edges if operand in survivor_set
    )

    frontier_candidates = {}
    for value in survivor:
        cone = node_closures[value]
        consumers = ext_consumers[value]
        exclusive_nodes = {
            node for node in cone if ext_consumers[node] <= consumers
        }
        exclusive_ancestors = sorted(exclusive_nodes - {value})
        support = 0
        for target in outputs:
            support += int(
                abs(target - value) in available
                or target + value in available
                or (target % value == 0 and target // value in available)
                or (value % target == 0 and value // target in available)
                or (value * target <= puzzle.value_limit and value * target in available)
            )
        frontier_candidates[value] = {
            "full_closure_cost": len(cone),
            "exclusive_closure_cost": len(exclusive_nodes),
            "exclusive_ancestors": exclusive_ancestors,
            "external_consumer_count": len(consumers),
            "external_consumers": sorted(consumers),
            "region_support": support + incoming_hits[value],
            "incoming_hits": incoming_hits[value],
        }

    frontier_initial = (
        _choose_initial_frontier(
            initial, survivor_set, incoming_edges, outputs, puzzle.value_limit
        )
        if outputs and survivor_set
        else []
    )
    frontier_closure_set = set()
    for value in frontier_initial:
        frontier_closure_set |= node_closures[value]
    frontier_closure_nodes = len(frontier_closure_set)
    survivor_nodes = len(survivor)
    frontier_closure_ratio = (
        frontier_closure_nodes / survivor_nodes if survivor_nodes else 0.0
    )

    return {
        "incumbent_order": incumbent_order,
        "survivor": survivor,
        "removed": removed,
        "outputs": outputs,
        "incoming_edges": incoming_edges,
        "outgoing_edges": outgoing_edges,
        "external_required_values": external_required_values,
        "frontier_initial": frontier_initial,
        "frontier_candidates": frontier_candidates,
        "closure_metrics": {
            "frontier_closure_nodes": frontier_closure_nodes,
            "survivor_nodes": survivor_nodes,
            "frontier_closure_ratio": frontier_closure_ratio,
        },
        "incumbent_dag_sha256": graph_hash,
    }


def _select_auto_anchors(frontier_initial, candidates, mode, exclude=(), max_count=2):
    pool = [v for v in frontier_initial if v not in exclude and v in candidates]
    if not pool:
        return []

    if mode == "remove":
        def key(value):
            info = candidates[value]
            has_excl = 1 if info["exclusive_ancestors"] else 0
            low_ext = 1 if info["external_consumer_count"] <= 2 else 0
            return (
                -has_excl,
                -low_ext,
                -info["exclusive_closure_cost"],
                -info["full_closure_cost"],
                info["region_support"],
                info["external_consumer_count"],
                value,
            )
    elif mode == "replace":
        def key(value):
            info = candidates[value]
            has_excl = 1 if info["exclusive_ancestors"] else 0
            low_ext = 1 if info["external_consumer_count"] <= 2 else 0
            return (
                -has_excl,
                -low_ext,
                -info["region_support"],
                -info["exclusive_closure_cost"],
                -info["full_closure_cost"],
                info["external_consumer_count"],
                value,
            )
    else:
        raise ValueError(f"Modo desconocido: {mode}")

    ordered_pool = sorted(pool, key=key)
    limit = min(max_count, len(ordered_pool))
    return ordered_pool[:limit]


def build_contract(
    puzzle,
    inc_graph,
    block,
    strategy="F0",
    remove_anchors=(),
    replace_anchors=(),
):
    """Build a validated flexible-frontier replacement contract for a target block."""
    if strategy not in VALID_STRATEGIES:
        raise ValueError(f"Estrategia inválida: {strategy}")

    analysis = analyze_region_dependencies(puzzle, inc_graph, block)
    if not analysis["outputs"]:
        return None

    initial = set(puzzle.starting_values)
    all_goals = set(puzzle.targets) - initial
    selected = set(block)
    external_goals = all_goals - selected
    incumbent_order = analysis["incumbent_order"]
    survivor_set = set(analysis["survivor"])
    frontier_initial = list(analysis["frontier_initial"])
    candidates = analysis["frontier_candidates"]
    external_required_set = set(analysis["external_required_values"])

    explicit_remove = sorted(set(remove_anchors))
    explicit_replace = sorted(set(replace_anchors))
    if not set(explicit_remove) <= survivor_set:
        raise ValueError("remove_anchors debe ser subconjunto del survivor")
    if not set(explicit_replace) <= survivor_set:
        raise ValueError("replace_anchors debe ser subconjunto del survivor")
    if set(explicit_remove) & set(explicit_replace):
        raise ValueError("remove_anchors y replace_anchors deben ser disjuntos")

    if strategy == "F0":
        to_remove = []
        to_replace = []
    elif strategy == "F1":
        to_remove = (
            explicit_remove
            if explicit_remove
            else _select_auto_anchors(frontier_initial, candidates, "remove", max_count=2)
        )
        to_replace = []
    elif strategy == "F2":
        to_remove = []
        to_replace = (
            explicit_replace
            if explicit_replace
            else _select_auto_anchors(frontier_initial, candidates, "replace", max_count=2)
        )
    else:  # F3
        if explicit_remove or explicit_replace:
            to_remove = explicit_remove
            to_replace = explicit_replace
        else:
            to_remove = _select_auto_anchors(
                frontier_initial, candidates, "remove", max_count=2
            )
            to_replace = _select_auto_anchors(
                frontier_initial,
                candidates,
                "replace",
                exclude=set(to_remove),
                max_count=2,
            )

    explicit_anchors = set(explicit_remove) | set(explicit_replace)
    node_closures = _compute_node_closures(incumbent_order, inc_graph)
    surviving_ext_goals = set(external_goals)
    rebuilt_deps = set()

    for anchor in to_remove + to_replace:
        if anchor not in external_required_set:
            continue
        info = candidates[anchor]
        excl_ancestors = info["exclusive_ancestors"]
        consumers = set(info["external_consumers"])
        max_cut = 4 if anchor in explicit_anchors else 2
        if excl_ancestors and consumers and len(consumers) <= max_cut:
            surviving_ext_goals -= consumers
            rebuilt_deps |= consumers

    new_survivor_set = (
        set().union(*(node_closures[g] for g in surviving_ext_goals))
        if surviving_ext_goals
        else set()
    )
    new_survivor_order = [v for v in incumbent_order if v in new_survivor_set]
    new_removed_order = [v for v in incumbent_order if v not in new_survivor_set]

    new_outputs = sorted((selected - new_survivor_set - initial) | rebuilt_deps)
    frontier_replaced_set = set(to_replace)
    frontier_removed_set = set(to_remove)
    for anchor in frontier_initial:
        if anchor not in new_survivor_set and anchor not in frontier_replaced_set:
            frontier_removed_set.add(anchor)

    frontier_kept = sorted(
        anchor
        for anchor in frontier_initial
        if anchor in new_survivor_set
        and anchor not in frontier_removed_set
        and anchor not in frontier_replaced_set
    )
    frontier_removed = sorted(frontier_removed_set)
    frontier_replaced = sorted(frontier_replaced_set)
    rebuilt_dependencies = sorted(rebuilt_deps)
    block_goals = sorted(selected)

    survivor_rows = [
        [v, *canonical_rule(*inc_graph[v])] for v in new_survivor_order
    ]
    removed_rows = [
        [v, *canonical_rule(*inc_graph[v])] for v in new_removed_order
    ]

    frontier_closure_set = set()
    for anchor in frontier_kept:
        frontier_closure_set |= node_closures[anchor]
    frontier_closure_nodes = len(frontier_closure_set & new_survivor_set)
    survivor_nodes = len(new_survivor_order)
    frontier_closure_ratio = (
        frontier_closure_nodes / survivor_nodes if survivor_nodes else 0.0
    )

    owner_count = Counter(
        node for goal in all_goals for node in node_closures[goal]
    )
    removed_uses = Counter(
        operand
        for consumer in new_removed_order
        for operand in set(inc_graph[consumer][1:])
    )
    private_removed = sum(owner_count[v] == 1 for v in new_removed_order)
    multiplicative_removed = sum(
        inc_graph[v][0] in ("*", "/") for v in new_removed_order
    )
    shared_removed = sum(removed_uses[v] > 1 for v in new_removed_order)

    graph_hash = analysis["incumbent_dag_sha256"]
    region_id = _signature([
        puzzle.id,
        graph_hash,
        block_goals,
        strategy,
        frontier_removed,
        frontier_replaced,
    ])

    contract = {
        "puzzle_id": puzzle.id,
        "region_id": region_id,
        "strategy": strategy,
        "goals": block_goals,
        "outputs": new_outputs,
        "rebuilt_dependencies": rebuilt_dependencies,
        "survivor": survivor_rows,
        "removed": removed_rows,
        "frontier_initial": frontier_initial,
        "frontier_kept": frontier_kept,
        "frontier_removed": frontier_removed,
        "frontier_replaced": frontier_replaced,
        "external_required": sorted(new_survivor_set),
        "incumbent_dag_sha256": graph_hash,
        "metrics": {
            "target_count": len(block_goals),
            "region_size": len(new_removed_order),
            "output_count": len(new_outputs),
            "rebuilt_dependency_count": len(rebuilt_dependencies),
            "survivor_nodes": survivor_nodes,
            "frontier_initial_count": len(frontier_initial),
            "frontier_kept_count": len(frontier_kept),
            "frontier_removed_count": len(frontier_removed),
            "frontier_replaced_count": len(frontier_replaced),
            "frontier_closure_nodes": frontier_closure_nodes,
            "frontier_closure_ratio": frontier_closure_ratio,
            "private_removed": private_removed,
            "multiplicative_removed": multiplicative_removed,
            "shared_removed": shared_removed,
        },
    }
    validate_contract(puzzle, inc_graph, contract)
    return contract


def validate_contract(puzzle, inc_graph, contract):
    """Strictly validate arithmetic, acyclicity, closure, and frontier invariants."""
    required_keys = (
        "puzzle_id",
        "region_id",
        "strategy",
        "goals",
        "outputs",
        "rebuilt_dependencies",
        "survivor",
        "removed",
        "frontier_initial",
        "frontier_kept",
        "frontier_removed",
        "frontier_replaced",
        "external_required",
        "incumbent_dag_sha256",
        "metrics",
    )
    for key in required_keys:
        if key not in contract:
            raise ValueError(f"Falta clave obligatoria en contrato: {key}")

    if contract["puzzle_id"] != puzzle.id:
        raise ValueError("puzzle_id no coincide")
    if contract["strategy"] not in VALID_STRATEGIES:
        raise ValueError(f"Estrategia inválida: {contract['strategy']}")

    seeds = set(puzzle.starting_values)
    all_goals = set(puzzle.targets) - seeds
    limit = puzzle.value_limit

    survivor_map = _validate_rows(contract["survivor"], limit, "survivor")
    removed_map = _validate_rows(contract["removed"], limit, "removed")

    if survivor_map.keys() & removed_map.keys():
        raise ValueError("Solapamiento entre survivor y removed")
    if (survivor_map.keys() | removed_map.keys()) & seeds:
        raise ValueError("Productor sobrescribe una semilla")

    # Verify survivor is acyclic and closed from seeds.
    if survivor_map:
        _dag_order(seeds, survivor_map.keys(), survivor_map)

    # Verify combined graph (survivor | removed) is acyclic and closed from seeds.
    combined_map = {**survivor_map, **removed_map}
    if combined_map:
        _dag_order(seeds, combined_map.keys(), combined_map)

    # Verify incumbent graph itself is acyclic on puzzle targets.
    _dag_order(seeds, all_goals, inc_graph)

    frontier_kept = set(contract["frontier_kept"])
    frontier_removed = set(contract["frontier_removed"])
    frontier_replaced = set(contract["frontier_replaced"])

    if frontier_kept & seeds:
        raise ValueError("frontier_kept se solapa con seeds")
    if not frontier_kept <= survivor_map.keys():
        raise ValueError("frontier_kept contiene valores fuera de survivor")
    if frontier_kept & frontier_removed:
        raise ValueError("frontier_kept se solapa con frontier_removed")
    if frontier_kept & frontier_replaced:
        raise ValueError("frontier_kept se solapa con frontier_replaced")
    if frontier_removed & frontier_replaced:
        raise ValueError("frontier_removed se solapa con frontier_replaced")

    goals = set(contract["goals"])
    outputs = set(contract["outputs"])
    rebuilt_deps = set(contract["rebuilt_dependencies"])

    if not goals or not goals <= all_goals:
        raise ValueError("goals inválidos respecto a puzzle.targets")
    if not outputs:
        raise ValueError("outputs no puede estar vacío")
    if not rebuilt_deps <= outputs:
        raise ValueError("rebuilt_dependencies debe ser subconjunto de outputs")

    external_goals = all_goals - goals
    reachable_after_synthesis = seeds | survivor_map.keys() | outputs
    missing_external = external_goals - reachable_after_synthesis
    if missing_external:
        raise ValueError(
            f"Dependencias externas colgantes no cubiertas: {sorted(missing_external)}"
        )

    uncovered_external = external_goals - (seeds | survivor_map.keys())
    if not uncovered_external <= rebuilt_deps:
        raise ValueError(
            "Metas externas fuera de survivor deben figurar en rebuilt_dependencies"
        )

    missing_goals = goals - reachable_after_synthesis
    if missing_goals:
        raise ValueError(f"Metas del bloque no cubiertas: {sorted(missing_goals)}")

    if not set(contract["external_required"]) <= survivor_map.keys():
        raise ValueError("external_required contiene valores fuera de survivor")

    return True


def select_flexible_contracts(
    puzzle,
    inc_graph,
    strategy="F3",
    block_sizes=(2, 4, 6, 8),
    max_contracts=12,
):
    """Select and validate top flexible-frontier contracts for a puzzle."""
    if strategy not in VALID_STRATEGIES:
        raise ValueError(f"Estrategia inválida: {strategy}")

    initial = set(puzzle.starting_values)
    goals = sorted(set(puzzle.targets) - initial)
    if len(goals) < 2 or max_contracts <= 0:
        return []

    incumbent_order = _dag_order(initial, goals, inc_graph)
    node_closures = _compute_node_closures(incumbent_order, inc_graph)
    closure = {goal: node_closures[goal] for goal in goals}
    owner_count = Counter(value for cone in closure.values() for value in cone)
    private = {
        goal: sum(owner_count[v] == 1 for v in cone) for goal, cone in closure.items()
    }
    multiplicative = {v for v in incumbent_order if inc_graph[v][0] in ("*", "/")}

    depth = {}
    for value in incumbent_order:
        _, left, right = inc_graph[value]
        depth[value] = 1 + max(depth.get(left, 0), depth.get(right, 0))

    by_depth = sorted(goals, key=lambda g: (depth[g], g))
    by_private = sorted(goals, key=lambda g: (-private[g], -len(closure[g]), g))
    by_overlap = {}
    by_products = {}
    for center in goals:
        neighbors = [g for g in goals if g != center]
        by_overlap[center] = [
            center,
            *sorted(
                neighbors,
                key=lambda g: (-len(closure[center] & closure[g]), -private[g], g),
            ),
        ]
        by_products[center] = [
            center,
            *sorted(
                neighbors,
                key=lambda g: (
                    -len(closure[center] & closure[g] & multiplicative),
                    -gcd(center, g).bit_length(),
                    -private[g],
                    g,
                ),
            ),
        ]

    unique_sizes = sorted({min(s, len(goals)) for s in block_sizes if s >= 2})
    candidates_by_size = {}

    for size in unique_sizes:
        proposals = [
            by_private[:size],
            *(by_overlap[g][:size] for g in goals),
            *(by_products[g][:size] for g in goals),
            *(by_depth[i : i + size] for i in range(len(goals) - size + 1)),
        ]
        seen_blocks = set()
        scored_blocks = []
        for block in proposals:
            key = tuple(sorted(block))
            if len(key) < 2 or key in seen_blocks:
                continue
            seen_blocks.add(key)
            choices = set(key)
            outside = (
                set().union(*(closure[g] for g in goals if g not in choices))
                if len(choices) < len(goals)
                else set()
            )
            deleted = set(incumbent_order) - outside
            outputs = choices - outside
            if not outputs:
                continue
            priv_removed = sum(owner_count[v] == 1 for v in deleted)
            mult_removed = sum(v in multiplicative for v in deleted)
            shared_removed = sum(owner_count[v] > 1 for v in deleted)
            # Preliminary rank to select top candidate blocks per size for full analysis.
            prelim = (
                -min(2, len(outputs)),
                -(priv_removed + mult_removed),
                -len(deleted),
                -shared_removed,
                key,
            )
            scored_blocks.append((prelim, key))

        scored_blocks.sort(key=lambda item: item[0])
        top_keys = [key for _, key in scored_blocks[:6]]

        built = []
        for key in top_keys:
            analysis = analyze_region_dependencies(puzzle, inc_graph, key)
            frontier_costs = [
                analysis["frontier_candidates"][f]["exclusive_closure_cost"]
                for f in analysis["frontier_initial"]
            ]
            max_frontier_cost = max(frontier_costs, default=0)
            sum_frontier_cost = sum(frontier_costs)
            contract = build_contract(puzzle, inc_graph, key, strategy=strategy)
            if contract is None:
                continue
            m = contract["metrics"]
            is_preferred_size = 1 if 4 <= len(key) <= 8 else 0
            score = (
                -is_preferred_size,
                -(m["private_removed"] + 2 * m["multiplicative_removed"] + max_frontier_cost),
                -m["region_size"],
                -sum_frontier_cost,
                -m["shared_removed"],
                key,
            )
            built.append((score, contract))
        built.sort(key=lambda item: item[0])
        candidates_by_size[size] = built

    selected_contracts = []
    seen_ids = set()

    # Reserve up to 2 control slots for size-2 blocks if present.
    control_quota = min(2, max_contracts // 4) if 2 in candidates_by_size else 0
    if 2 in candidates_by_size and max_contracts >= 2 and control_quota == 0:
        control_quota = 1

    # First pick best contracts from preferred 4-8 target sizes in round-robin.
    preferred_sizes = [s for s in unique_sizes if 4 <= s <= 8]
    other_sizes = [s for s in unique_sizes if s not in preferred_sizes and s != 2]
    main_budget = max_contracts - control_quota

    def take_round_robin(sizes, budget):
        idx = 0
        while len(selected_contracts) < budget:
            added = False
            for size in sizes:
                pool = candidates_by_size.get(size, [])
                if idx < len(pool):
                    _, contract = pool[idx]
                    cid = contract["region_id"]
                    if cid not in seen_ids:
                        seen_ids.add(cid)
                        selected_contracts.append(contract)
                        added = True
                        if len(selected_contracts) >= budget:
                            break
            if not added:
                break
            idx += 1

    take_round_robin(preferred_sizes, main_budget)
    take_round_robin(other_sizes, main_budget)
    if 2 in candidates_by_size:
        take_round_robin([2], max_contracts)
    # Fill any leftover slots from remaining sizes.
    take_round_robin(preferred_sizes + other_sizes, max_contracts)

    return selected_contracts[:max_contracts]
