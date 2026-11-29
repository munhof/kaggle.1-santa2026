"""Experimental multi-output G5 extension with paid external frontier values."""
from collections import Counter
from dataclasses import dataclass
from math import log2

from elf_calculator.optimizers.elf_partial import ordered
from scripts.experimental_recipe_transfer import checked


def recipe_map(rows, limit):
    graph = {}
    for value, op, left, right in rows:
        if any(type(x) is not int or not 1 <= x <= limit for x in (value, left, right)):
            raise ValueError("value_out_of_range")
        if checked(op, left, right, limit) != value:
            raise ValueError("arithmetic")
        if op in ("+", "*"):
            left, right = sorted((left, right))
        if value in graph:
            raise ValueError("duplicate_producer")
        graph[value] = (op, left, right)
    return graph


def graph_rows(graph):
    return [[value, *rule] for value, rule in graph.items()]


def closure(seeds, outputs, graph):
    try:
        order = ordered(seeds, sorted(outputs), graph)
    except KeyError as exc:
        raise ValueError("missing_operand") from exc
    if order is None:
        raise ValueError("cycle")
    return {value: graph[value] for value in order}


def leaves(graph):
    return {source for _, left, right in graph.values() for source in (left, right)} - graph.keys()


def compose(native, terminal):
    """Apply additional terminal identities over a native G5 helper circuit."""
    return {**native, **terminal}


def graft(puzzle, region, candidate, anchor_set):
    """Validate a local witness and charge every live survivor in the resulting DAG."""
    seeds = set(puzzle.starting_values)
    survivor = recipe_map(region["survivor"], puzzle.value_limit)
    closure(seeds, survivor, survivor)
    declared = set(region["frontier"])
    if not declared <= survivor.keys() or not anchor_set <= declared or declared & seeds:
        raise ValueError("unsupported_frontier")
    available = seeds | anchor_set
    outputs = set(region["outputs"])
    if not outputs <= set(region["goals"]) <= set(puzzle.targets):
        raise ValueError("invalid_region_outputs")
    graph = recipe_map(graph_rows(candidate), puzzle.value_limit)
    local = closure(available, outputs, graph)
    used = (leaves(local) | outputs) & anchor_set
    global_graph = closure(seeds, puzzle.targets, {**local, **survivor})
    return global_graph, local, used


@dataclass(frozen=True)
class Projection:
    rules: tuple
    helpers: frozenset


def _choose(variants, magnitude):
    supports = Counter(value for choices in variants.values()
                       for value in {v for choice in choices for v in choice.helpers})
    selected = {}
    introduced = set()
    for target, choices in sorted(variants.items(), key=lambda it: (len(it[1]), it[0])):
        if not choices:
            continue

        def rank(choice):
            fresh = choice.helpers - introduced
            weighted = sum((1 + value.bit_length() / magnitude) / supports[value]
                           for value in fresh)
            return (len(choice.rules) + weighted, len(fresh), tuple(sorted(fresh)), choice.rules)

        for choice in sorted(choices, key=rank):
            if any(v in selected and selected[v] != (op, a, b) for v, op, a, b in choice.rules):
                continue
            selected.update({v: (op, a, b) for v, op, a, b in choice.rules})
            introduced.update(choice.helpers)
            break
    return introduced, selected


def regional_plan(kind, available, outputs, limit):
    """Reduce selected outputs to helper targets before running the native constructor."""
    available = set(available)
    goals = set(outputs) - available
    variants = {value: [] for value in goals}
    magnitude = max(4, max(goals, default=1).bit_length() // 3)
    for target in sorted(goals):
        for anchor in sorted(available):
            if kind == "B":
                # The same unknown hub can serve several targets through signed
                # offsets and exact multiplicative identities.
                inverses = [(target - anchor, "+", anchor, False),
                            (target + anchor, "-", anchor, True),
                            (anchor - target, "-", anchor, False)]
                if target % anchor == 0:
                    inverses.append((target // anchor, "*", anchor, False))
                if anchor % target == 0:
                    inverses.append((anchor // target, "/", anchor, False))
                if target * anchor in available:
                    inverses.append((target * anchor, "/", anchor, True))
                for helper, op, known, reverse in inverses:
                    if helper in goals or not 1 <= helper <= limit:
                        continue
                    left, right = (helper, known) if reverse else (known, helper)
                    helpers = frozenset({helper} - available)
                    variants[target].append(Projection(((target, op, left, right),), helpers))
                continue
            if kind != "A":
                raise ValueError("unknown_constructor")
            if anchor == 1:
                continue
            q = target // anchor
            for quotient in (q, q + 1):
                multiple = quotient * anchor
                if not 1 <= multiple <= limit:
                    continue
                offset = target - multiple
                helper_values = {quotient}
                if offset:
                    if multiple in goals or abs(offset) in goals:
                        continue
                    helper_values.add(abs(offset))
                elif multiple != target:
                    continue
                if helper_values & goals:
                    continue
                # A unit quotient is permitted when the selected base is already live.
                prefix = () if multiple in available else ((multiple, "*", anchor, quotient),)
                if not prefix:
                    helper_values.discard(quotient)
                correction = ((target, "+" if offset > 0 else "-", multiple, abs(offset)),) if offset else ()
                variants[target].append(Projection(prefix + correction, frozenset(helper_values - available)))

    helpers, plan = _choose(variants, magnitude)
    helpers.update(goals - plan.keys())
    return helpers, plan


def producer_signature(graph):
    return frozenset((v, *rule) for v, rule in graph.items())


def metrics(incumbent, graph, regional, used, region):
    base, current = map(producer_signature, (incumbent, graph))
    references = Counter(value for _, a, b in regional.values() for value in {a, b})
    # Distinct selected outputs, rather than total edge count, defines a hub.
    output_uses = Counter()
    for output in region["outputs"]:
        footprint = closure(leaves(regional), [output], regional) if output in regional else {}
        output_uses.update(set(footprint) | leaves(footprint))
    union = current | base
    return {
        "block_nodes": len(region["removed"]),
        "goals": len(region["goals"]),
        "frontier_values": len(region["frontier"]),
        "used_frontier_values": len(used),
        "survivor_nodes": len(region["survivor"]),
        "regional_nodes": len(regional),
        "global_nodes": len(graph),
        "new_producers": len(current - base),
        "multioutput_hubs": sum(count >= 2 for v, count in output_uses.items()
                                if v in regional or (v in used and references[v])),
        "jaccard_distance": 1 - len(current & base) / len(union) if union else 0.0,
        "global_structural_savings": len(incumbent) - len(graph),
    }
