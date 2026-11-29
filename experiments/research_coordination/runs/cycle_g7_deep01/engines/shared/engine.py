"""Resumable search over G6-B target blocks, flexible frontiers and circuit lineages."""

from hashlib import sha256
import json
from time import process_time

from elf_calculator.optimizers.elf_partial import ordered, recipes
from experiments.research_coordination.runs.cycle_g6b_a7c4e2b9.frontier_selection import (
    flexible_frontier as frontier,
)
from experiments.research_coordination.runs.cycle_g6b_a7c4e2b9.hub_synthesis import (
    shared_hub_synth as hubs,
)


STRATEGIES = ("F3", "F0", "F1", "F2")
MAX_BRANCHES = 6


def _graph(rows):
    return {value: (op, a, b) for value, op, a, b in rows}


def _hash(value):
    return sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def _initialize(puzzle, incumbent):
    graph = recipes(puzzle, incumbent)
    order = ordered(set(puzzle.starting_values), puzzle.targets, graph)
    if order is None:
        raise ValueError("Ciclo en el DAG del incumbente")
    rows = hubs.canonical_graph_key({v: graph[v] for v in order})
    key = _hash(rows)
    enough_goals = len(set(puzzle.targets) - set(puzzle.starting_values)) >= 2
    return {
        "completed": 0, "root_nodes": len(rows), "root": key,
        "lineages": {key: {"rows": rows, "depth": 0, "pending": None}} if enough_goals else {},
        "seen": [key], "branches": 0,
    }


def _blocks(puzzle, graph):
    contracts = frontier.select_flexible_contracts(
        puzzle, graph, strategy="F3", block_sizes=(2, 4, 6, 8, 10, 12), max_contracts=18,
    )
    return [contract["goals"] for contract in contracts]


def _jobs(puzzle, graph, depth):
    blocks = _blocks(puzzle, graph)
    # Each flexible cut is evaluated before the ablations, with ample variation in
    # retained anchors and the external consumers that must be reconstructed.
    return [[block, strategy] for strategy in STRATEGIES for block in blocks[:18 if not depth else 8]]


def _choose_lineage(state):
    lineages = state["lineages"]
    root = state["root"]
    if root in lineages and state["completed"] % 4 != 3:
        return root
    return min(lineages, key=lambda k: (k == root, len(lineages[k]["rows"]), k))


def step(puzzle, incumbent, seed, state, seconds):
    """Advance a persistent frontier. A checkpoint is taken between complete contracts."""
    start = process_time()
    if state is None:
        state = _initialize(puzzle, incumbent)
    seen = set(state["seen"])
    dags = []
    visits = tested = rebuilds = 0
    operating = state["lineages"]
    while seconds + start - process_time() >= 0.02 and operating:
        key = _choose_lineage(state)
        work = operating[key]
        graph = _graph(work["rows"])
        if work["pending"] is None:
            work["pending"] = _jobs(puzzle, graph, work["depth"])
        if not work["pending"]:
            del operating[key]
            continue
        if seconds + start - process_time() < 0.02:
            break
        block, strategy = work["pending"].pop(0)
        contract = frontier.build_contract(puzzle, graph, block, strategy=strategy)
        state["completed"] += 1
        visits += 1
        if contract is None:
            continue
        rebuilds += bool(contract["rebuilt_dependencies"])
        task_seed = int(_hash([seed, key, block, strategy])[:14], 16)
        per_contract = min(0.36, max(0.01, seconds + start - process_time()))
        result = hubs.synthesize_for_contract(
            puzzle, graph, contract, mode="hubs", cpu_budget=per_contract, seed=task_seed,
        )
        tested += result["metrics"]["candidates_tested"]
        spawned = False
        for candidate in result["dags"]:
            rows = hubs.canonical_graph_key(candidate["graph"])
            candidate_key = _hash(rows)
            if candidate_key in seen:
                continue
            seen.add(candidate_key)
            dags.append([list(row) for row in rows])
            # A circuit a few steps above the physical base may unlock a better
            # second cut. Preserve it as exploratory state, separate from any winner.
            if (not spawned and work["depth"] < 2 and state["branches"] < MAX_BRANCHES
                    and len(rows) <= min(len(incumbent), state["root_nodes"]) + 6):
                operating[candidate_key] = {
                    "rows": rows, "depth": work["depth"] + 1, "pending": None,
                }
                state["branches"] += 1
                spawned = True
    state["seen"] = sorted(seen)
    return {
        "state": state, "states": visits, "dags": dags, "programs": [],
        "status": "running" if operating else "exhausted",
        "metrics": {"circuits_tested": tested, "contracts_with_rebuilt_dependencies": rebuilds,
                    "lineages_active": len(operating), "branches_admitted_total": state["branches"]},
    }
