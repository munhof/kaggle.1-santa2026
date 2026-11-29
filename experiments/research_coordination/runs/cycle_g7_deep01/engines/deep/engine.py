"""Resumable deep backward arithmetic search over dependency-safe cuts."""
import hashlib
import heapq
import importlib.util
import json
from collections import defaultdict
from itertools import combinations_with_replacement
from pathlib import Path
from random import Random
from time import process_time

from elf_calculator.optimizers.elf_partial import ordered, recipes
from scripts.experimental_recipe_transfer import _operations


reference = Path(__file__).resolve().parents[3] / "cycle_43zo97pl/synthesis/bidirectional.py"
spec = importlib.util.spec_from_file_location("g7_deep_backward_reference", reference)
backward = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backward)

MAX_DEPTH = 12
MAX_EXPANSIONS_PER_CALL = float("inf")
MAX_ROOT_EXPANSIONS = 4096
MAX_FRONTIER = 192
BRANCH_WIDTH = 9
EXPORTS_PER_ROOT = 6
STATE_VERSION = 1


def signature(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def incumbent_graph(puzzle, program):
    graph = recipes(puzzle, program)
    order = ordered(puzzle.starting_values, puzzle.targets, graph)
    if order is None:
        raise ValueError("cyclic incumbent")
    return {value: graph[value] for value in order}


def root_context(puzzle, graph, root):
    users = defaultdict(set)
    for value, (_, left, right) in graph.items():
        users[left].add(value)
        users[right].add(value)
    seeds = set(puzzle.starting_values)
    removed = backward.exclusive_cone(root, graph, users, set(puzzle.targets))
    occupied = set(graph) - removed
    anchors = seeds | (occupied - backward.descendants(root, users))
    return removed, occupied, anchors


def _anchor_shortlist(root, graph, removed, anchors):
    border = {value for k in removed for value in graph[k][1:]} & anchors
    scale = root.bit_length()
    close = sorted(anchors, key=lambda v:(abs(v.bit_length()-scale), abs(v-root), v))
    divisors = sorted((v for v in anchors if root % v == 0), reverse=True)
    ranked = dict.fromkeys([*sorted(border), *divisors[:6], *sorted(anchors)[:8], *close])
    return tuple(ranked)[:48]


def _canonical(value, rule):
    op, left, right = rule
    if op in ('+', '*') and left > right:
        left, right = right, left
    return [value, op, left, right]


def _forward(anchors, unavailable, limit):
    table = {}
    for a, b in combinations_with_replacement(anchors[:28], 2):
        for value, rule in _operations(a, b, limit):
            if value not in unavailable:
                table.setdefault(value, _canonical(value, rule))
    return table


def _rank(value, path, anchors):
    size = value.bit_length()
    nearest = min(abs(size-a.bit_length()) for a in anchors)
    return len(path) * 3 + min(8, nearest) + min(8, size // 8)


def _outgoing(value, anchors, limit):
    yield from backward.repeated(value)
    for anchor in anchors:
        yield from backward.inverse(value, anchor, limit)


def _patch_candidate(puzzle, graph, removed, rows):
    patch = {v:(op,a,b) for v,op,a,b in rows}
    challenger = {v:rule for v, rule in graph.items() if v not in removed}
    challenger.update(patch)
    try:
        order = ordered(puzzle.starting_values, puzzle.targets, challenger)
    except KeyError:
        return None
    if order is None or len(order) > len(graph) + 1:
        return None
    return [_canonical(v, challenger[v]) for v in order]


def _initial_state(puzzle, incumbent, graph, seed):
    roots = list(graph)
    Random(seed).shuffle(roots)
    size = {v: len(root_context(puzzle, graph, v)[0]) for v in roots}
    roots.sort(key=lambda v: (v not in puzzle.targets, -size[v]))
    return dict(version=STATE_VERSION, puzzle_id=puzzle.id, incumbent=signature(incumbent),
                seed=seed, roots=roots, index=0, frontier=[], serial=0, visits=0,
                root_visits=0, root_exports=0, best_patch_size=MAX_DEPTH+1, seen=[], graph_hashes=[])


def step(puzzle, incumbent, seed, state, seconds):
    started = process_time()
    deadline = started + max(0, seconds)
    graph = incumbent_graph(puzzle, incumbent)
    if state is None:
        state = _initial_state(puzzle, incumbent, graph, seed)
    elif (state.get("version"), state.get("puzzle_id"), state.get("incumbent"), state.get("seed")) != (
            STATE_VERSION, puzzle.id, signature(incumbent), seed):
        raise ValueError("incompatible deep search checkpoint")
    visits = 0
    products = []
    candidate_hashes = set(state["graph_hashes"])
    old_candidates = signature(sorted(_canonical(v, rule) for v, rule in graph.items()))
    root_starts = 0
    completions = 0
    depths = defaultdict(int)
    while (process_time() < deadline and state["index"] < len(state["roots"])
           and visits < MAX_EXPANSIONS_PER_CALL):
        root = state["roots"][state["index"]]
        removed, occupied, usable = root_context(puzzle, graph, root)
        max_depth = min(MAX_DEPTH, len(removed) + 1)
        anchors = _anchor_shortlist(root, graph, removed, usable)
        forward = _forward(anchors, occupied | {root} | usable, puzzle.value_limit)
        if not state["frontier"]:
            state["serial"] += 1
            state["frontier"] = [[0, state["serial"], root, []]]
            state["root_visits"] = 0
            state["root_exports"] = 0
            state["best_patch_size"] = max_depth+1
            state["seen"] = [[root, 0]]
            root_starts += 1
        frontier = state["frontier"]
        seen = {tuple(x) for x in state["seen"]}
        while (frontier and process_time() < deadline and visits < MAX_EXPANSIONS_PER_CALL
               and state["root_visits"] < MAX_ROOT_EXPANSIONS):
            _, _, value, path = heapq.heappop(frontier)
            forbidden = {row[0] for row in path} | {value}
            visits += 1
            depths[len(path)] += 1
            state["root_visits"] += 1
            expanded = {}
            for missing, producer in _outgoing(value, anchors, puzzle.value_limit):
                if missing in forbidden:
                    continue
                rule = _canonical(value, producer)
                new_path = [*path, rule]
                finished = missing in usable
                if not finished and missing in forward and len(new_path) < max_depth:
                    new_path.append(forward[missing])
                    finished = True
                if finished:
                    completions += 1
                    if (state["root_exports"] < EXPORTS_PER_ROOT
                            or len(new_path) < state["best_patch_size"]):
                        challenger = _patch_candidate(puzzle, graph, removed, new_path)
                        if challenger is not None:
                            key = signature(sorted(challenger))
                            if key != old_candidates and key not in candidate_hashes:
                                candidate_hashes.add(key)
                                products.append(challenger)
                                state["root_exports"] += 1
                                state["best_patch_size"] = min(state["best_patch_size"], len(new_path))
                    # Preserve the genuine backward branch too when a forward
                    # join exists. Deeper chains can use fewer live producers.
                if (missing not in occupied and missing not in usable
                        and len(path)+1 < max_depth and (missing, len(path)+1) not in seen):
                    expanded.setdefault(missing, [*path, rule])
            ranked = sorted(expanded.items(), key=lambda pair:(_rank(*pair, anchors), pair[0]))
            for missing, new_path in ranked[:BRANCH_WIDTH]:
                label = (missing, len(new_path))
                seen.add(label)
                state["seen"].append(list(label))
                state["serial"] += 1
                heapq.heappush(frontier, [_rank(missing, new_path, anchors), state["serial"], missing, new_path])
            if len(frontier) > MAX_FRONTIER:
                frontier[:] = heapq.nsmallest(MAX_FRONTIER, frontier)
                heapq.heapify(frontier)
        if not frontier or state["root_visits"] >= MAX_ROOT_EXPANSIONS:
            state["index"] += 1
            state["frontier"] = []
            state["seen"] = []
            state["root_visits"] = 0
    state["visits"] += visits
    state["graph_hashes"] = sorted(candidate_hashes)
    exhausted = state["index"] == len(state["roots"])
    return dict(state=state, states=visits, dags=products, programs=[],
                status="exhausted" if exhausted else "active",
                metrics=dict(depth_histogram=dict(depths), starts=root_starts, completed_chains=completions,
                             completed_roots=state["index"], queue_size=len(state["frontier"]),
                             total_roots=len(state["roots"]), export_cap_per_root=EXPORTS_PER_ROOT))
