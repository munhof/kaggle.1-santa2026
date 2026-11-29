"""Select and replace closed regions of an incumbent's live value DAG."""
from collections import defaultdict
from itertools import chain
from pathlib import Path
import sys
from time import process_time

from elf_calculator.constructors.elf_baselines import validate
from elf_calculator.optimizers.elf_partial import ordered, recipes
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from scripts.experimental_recipe_transfer import checked
from scripts.global_regions import signature

RUNS = Path(__file__).resolve().parents[2]


def _order(initial, goals, graph):
    try:
        order = ordered(initial, sorted(goals), graph)
    except KeyError as exc:
        raise ValueError(f"missing producer {exc}") from exc
    if order is None:
        raise ValueError("cycle in value DAG")
    return order


def _live_graph(puzzle, program):
    validate(puzzle, program)
    graph = recipes(puzzle, program)
    return {v: graph[v] for v in _order(puzzle.starting_values, puzzle.targets, graph)}


def _consumers(graph):
    consumers = defaultdict(set)
    for value, (_, a, b) in graph.items():
        consumers[a].add(value)
        consumers[b].add(value)
    return consumers


def _ancestors(graph):
    closure = {}
    for value, (_, a, b) in graph.items():
        closure[value] = closure.get(a, set()) | closure.get(b, set()) | {a, b}
    return closure


def _contract(puzzle, graph, nodes, consumers, ancestors):
    if not nodes or not nodes <= graph.keys():
        raise ValueError("region must contain live incumbent producers")
    inputs = {operand for v in nodes for operand in graph[v][1:] if operand not in nodes}
    if any(nodes & ancestors.get(v, set()) for v in inputs):
        raise ValueError("boundary input depends on removed producer")
    external = [[v, user] for v in sorted(nodes) for user in sorted(consumers[v] - nodes)]
    outputs = set(puzzle.targets) & nodes
    outputs.update(v for v, _ in external)
    live_contract = [[v, *graph[v]] for v in sorted(nodes)]
    return dict(
        region_id=signature([puzzle.id, live_contract, external, sorted(outputs)]),
        nodes=sorted(nodes), inputs=sorted(inputs), outputs=sorted(outputs),
        region_size=len(nodes), input_count=len(inputs), output_count=len(outputs),
        external_consumers=external,
        shared_producers=sum(len(consumers[v]) > 1 for v in nodes),
        multiplicative_producers=sum(graph[v][0] in "*/" for v in nodes),
        target_producers=sum(v in puzzle.targets for v in nodes),
    )


def make_region(puzzle, program, nodes):
    """Build a contract for explicitly selected output values of the old producers."""
    graph = _live_graph(puzzle, program)
    return _contract(puzzle, graph, set(nodes), _consumers(graph), _ancestors(graph))


def select_regions(puzzle, program, *, minimum=5, maximum=12, max_regions=32):
    """Stratify connected backward cones and topological intervals by size."""
    if not 1 <= minimum <= maximum or max_regions < 1:
        raise ValueError("invalid region limits")
    graph = _live_graph(puzzle, program)
    topo = list(graph)
    rank = {v: i for i, v in enumerate(topo)}
    consumers, ancestors = _consumers(graph), _ancestors(graph)
    by_size = defaultdict(list)
    seen = set()

    def add(nodes, style):
        key = frozenset(nodes)
        if key in seen:
            return
        seen.add(key)
        try:
            region = _contract(puzzle, graph, key, consumers, ancestors)
        except ValueError:
            return
        if region["output_count"] < len(key):
            by_size[len(key)].append(dict(region, selection=style))

    for end, root in enumerate(topo, 1):
        nodes = {root}
        frontier = set(graph[root][1:]) & graph.keys()
        while len(nodes) < maximum and frontier:
            value = max(frontier, key=rank.get)
            nodes.add(value)
            frontier.discard(value)
            frontier.update((set(graph[value][1:]) & graph.keys()) - nodes)
            if len(nodes) >= minimum:
                add(nodes, "backward")
        for size in range(minimum, min(maximum, end) + 1):
            add(topo[end-size:end], "interval")

    for regions in by_size.values():
        regions.sort(key=lambda r: (
            r["input_count"] + r["output_count"], r["input_count"],
            -r["shared_producers"], -r["multiplicative_producers"],
            -r["target_producers"], r["region_id"],
        ))
    # One request per neighboring size before taking a second of any size.
    picks = []
    index = 0
    while len(picks) < max_regions:
        round_robin = [by_size[size][index] for size in sorted(by_size) if index < len(by_size[size])]
        if not round_robin:
            break
        picks.extend(round_robin[:max_regions-len(picks)])
        index += 1
    return picks


def _parse_path(puzzle, inputs, outputs, path):
    known = set(inputs)
    graph = {}
    for v, op, a, b in path:
        if (any(type(x) is not int or not 1 <= x <= puzzle.value_limit for x in (v, a, b))
                or a not in known or b not in known or v in known
                or checked(op, a, b, puzzle.value_limit) != v):
            raise ValueError("invalid or unanchored regional producer")
        graph[v] = (op, a, b)
        known.add(v)
    return {v: graph[v] for v in _order(inputs, outputs, graph)}


def _compile(puzzle, original, graph, s4_seconds):
    start = process_time()
    code, metadata = select_schedule(puzzle, original, graph)
    lengths, errors, winner = dict(metadata["candidates"]), dict(metadata["errors"]), metadata["winner"]
    if s4_seconds > 0 and len(graph) < len(code):
        path = RUNS / "cycle_gemini_s4_g5" / "s4_compiler"
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
        from s4_beam_compiler import s4_compile
        try:
            alternative, _ = s4_compile(puzzle, graph, original, cpu_budget=s4_seconds)
            validate(puzzle, alternative)
            lengths["S4"] = len(alternative)
            if len(alternative) < len(code):
                code, winner = alternative, "S4"
        except (ValueError, RuntimeError, TypeError, KeyError, IndexError, RecursionError) as exc:
            errors["S4"] = str(exc)
    validate(puzzle, code)
    return dict(program=code, physical_after=len(code), winner=winner,
                scheduler_lengths=lengths, scheduler_errors=errors,
                compile_cpu_seconds=process_time()-start, validation_status="valid")


def evaluate(puzzle, program, region, path, *, s4_seconds=0.2):
    """Validate a strict local shortening, reconstruct a paid graph, and compile."""
    graph = _live_graph(puzzle, program)
    nodes = set(region["nodes"])
    contract = _contract(puzzle, graph, nodes, _consumers(graph), _ancestors(graph))
    for field in ("region_id", "nodes", "inputs", "outputs", "external_consumers"):
        if contract[field] != region[field]:
            raise ValueError(f"region contract mismatch in {field}")
    local = _parse_path(puzzle, contract["inputs"], contract["outputs"], path)
    if len(local) >= len(nodes):
        raise ValueError("regional witness is not strictly shorter")
    seeds = set(puzzle.starting_values)
    surviving = {v: rule for v, rule in graph.items() if v not in nodes}
    # Preserve the surviving producer in a value collision. The full closure
    # pays for its dependencies and verifies that aliasing introduces no cycle.
    joined = {
        **{v: rule for v, rule in local.items() if v not in seeds},
        **surviving,
    }
    live = _order(seeds, puzzle.targets, joined)
    global_graph = {v: joined[v] for v in live}
    if len(global_graph) > len(graph):
        raise ValueError("regional witness increases global producer cost")
    return {
        **_compile(puzzle, program, global_graph, s4_seconds),
        "graph": [[v, *global_graph[v]] for v in live],
        "candidate_regional_cost": len(local),
        "global_dag_before": len(graph),
        "global_dag_after": len(global_graph),
        "physical_before": len(program),
        "candidate_hash": signature([[v, *global_graph[v]] for v in live]),
    }


def recombine(puzzle, program, alternative_rows, *, seconds, s4_seconds=0.2):
    """M2 on a finite pool containing incumbent and independently valid grafts."""
    graph = _live_graph(puzzle, program)
    pool = defaultdict(set)
    graphs = [graph]
    for rows in alternative_rows:
        alternative = _parse_path(puzzle, puzzle.starting_values, puzzle.targets, rows)
        graphs.append(alternative)
    for value, rule in chain.from_iterable(g.items() for g in graphs):
        pool[value].add(rule)
    backend = RUNS / "cycle_g8_exact01" / "solver_engineering"
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    from engineered_milp import solve_formulation
    cutoff = min(len(graph), len(program) - 1)
    result, metrics = solve_formulation(puzzle, pool, cutoff, seconds, "M2")
    if result is None:
        return {"model": metrics, "graph": None, "program": program}
    return {
        **_compile(puzzle, program, result, s4_seconds),
        "model": metrics,
        "graph": [[v, *result[v]] for v in _order(puzzle.starting_values, puzzle.targets, result)],
    }
