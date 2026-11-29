"""Global DAG grafting, physical scheduling (S0/S1/S3/S4), and selective M2 recombination for G10."""
from __future__ import annotations

from collections import defaultdict
from itertools import chain
from pathlib import Path
import sys
from time import process_time
from typing import Any

from elf_calculator.constructors.elf_baselines import validate
from elf_calculator.optimizers.elf_partial import ordered, recipes
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from scripts.experimental_recipe_transfer import checked
from scripts.global_regions import signature

RUNS = Path(__file__).resolve().parents[2]


def _order(initial: Any, goals: Any, graph: dict[int, tuple[str, int, int]]) -> list[int]:
    try:
        order = ordered(initial, sorted(goals), graph)
    except KeyError as exc:
        raise ValueError(f"missing producer {exc}") from exc
    if order is None:
        raise ValueError("cycle in value DAG")
    return order


def _live_graph(puzzle: Any, program: list[list[Any]]) -> dict[int, tuple[str, int, int]]:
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


def _canonical_rule(rule: tuple[str, int, int]) -> tuple[str, int, int]:
    op, a, b = rule
    if op in "+*" and a > b:
        return (op, b, a)
    return (op, a, b)


def _canonical_graph(graph: dict[int, tuple[str, int, int]]) -> frozenset[tuple[int, str, int, int]]:
    return frozenset((v, *_canonical_rule(rule)) for v, rule in graph.items())


def _parse_path(
    puzzle: Any,
    inputs: Any,
    outputs: Any,
    path: Any,
) -> dict[int, tuple[str, int, int]]:
    known = set(inputs)
    graph: dict[int, tuple[str, int, int]] = {}
    for step in path:
        if len(step) != 4:
            raise ValueError(f"malformed step: {step!r}")
        v, op, a, b = step
        if (
            any(type(x) is not int or not 1 <= x <= puzzle.value_limit for x in (v, a, b))
            or op not in ("+", "-", "*", "/")
            or a not in known
            or b not in known
            or v in known
            or checked(op, a, b, puzzle.value_limit) != v
        ):
            raise ValueError(f"invalid or unanchored producer step: {step!r}")
        graph[v] = (op, a, b)
        known.add(v)
    missing = set(outputs) - known
    if missing:
        raise ValueError(f"path missing required outputs: {sorted(missing)}")
    return {v: graph[v] for v in _order(inputs, outputs, graph)}


def _compile(
    puzzle: Any,
    original: list[list[Any]],
    graph: dict[int, tuple[str, int, int]],
    s4_seconds: float,
) -> dict[str, Any]:
    start = process_time()
    code, metadata = select_schedule(puzzle, original, graph)
    lengths = dict(metadata["candidates"])
    errors = dict(metadata["errors"])
    winner = metadata["winner"]

    if s4_seconds > 0 and len(graph) < len(code):
        s4_dir = RUNS / "cycle_gemini_s4_g5" / "s4_compiler"
        if str(s4_dir) not in sys.path:
            sys.path.insert(0, str(s4_dir))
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
    return {
        "program": code,
        "physical_after": len(code),
        "scheduler_winner": winner,
        "scheduler_lengths": lengths,
        "scheduler_errors": errors,
        "compile_cpu_s": process_time() - start,
        "validation_status": "valid",
    }


def _detect_topological_reorder(
    before_graph: dict[int, tuple[str, int, int]],
    after_graph: dict[int, tuple[str, int, int]],
) -> bool:
    """Return True if any pair of kept producers reversed its causal DAG order."""
    kept = before_graph.keys() & after_graph.keys()
    if len(kept) < 2:
        return False
    before_anc = _ancestors(before_graph)
    after_anc = _ancestors(after_graph)
    for v in kept:
        # Was there a kept node u that was an ancestor of v before,
        # and now v is an ancestor of u (i.e. u -> v became v -> u)?
        for u in before_anc[v] & kept:
            if v in after_anc[u]:
                return True
    return False


def integrate_replacement(
    puzzle: Any,
    incumbent_program: list[list[Any]],
    contract: dict[str, Any],
    path: list[list[Any]],
    *,
    s4_seconds: float = 0.5,
    include_program: bool = False,
) -> dict[str, Any]:
    """Graft a regional replacement path onto an incumbent's live DAG, compile, and validate."""
    before_graph = _live_graph(puzzle, incumbent_program)
    nodes = set(contract["nodes"])
    if not nodes or not nodes <= before_graph.keys():
        raise ValueError("contract nodes must be a non-empty subset of the incumbent live DAG")

    seeds = set(puzzle.starting_values)
    surviving = {v: rule for v, rule in before_graph.items() if v not in nodes}
    consumers = _consumers(before_graph)
    ancestors = _ancestors(before_graph)

    # Verify external consumer dependencies and in-region targets are covered by contract["outputs"].
    external_deps = {v for v in nodes if consumers[v] - nodes}
    target_deps = set(puzzle.targets) & nodes
    required_outputs = external_deps | target_deps
    contract_outputs = set(contract["outputs"])
    missing_outputs = required_outputs - contract_outputs
    if missing_outputs:
        raise ValueError(
            f"contract outputs do not cover all external consumers/targets: {sorted(missing_outputs)}"
        )

    # Verify boundary inputs are available outside the removed region and acyclic with respect to nodes.
    actual_inputs = {
        operand
        for v in nodes
        for operand in before_graph[v][1:]
        if operand not in nodes
    }
    allowed_inputs = set(contract["inputs"]) if "inputs" in contract else actual_inputs
    if not allowed_inputs <= (seeds | surviving.keys()):
        unavailable = sorted(allowed_inputs - (seeds | surviving.keys()))
        raise ValueError(f"contract inputs not available outside region: {unavailable}")
    if any(nodes & ancestors.get(inp, set()) for inp in allowed_inputs):
        raise ValueError("boundary input depends on a removed region producer (cycle)")

    # Validate path steps (exact arithmetic in [1, value_limit]) and coverage of contract outputs.
    local = _parse_path(puzzle, allowed_inputs, contract_outputs, path)

    # Graft path onto survivors: preserve surviving producers on value collision,
    # never overwrite starting seeds, and prune dead/redundant producers via ordered().
    joined = {
        **{v: rule for v, rule in local.items() if v not in seeds},
        **surviving,
    }
    after_order = _order(seeds, puzzle.targets, joined)
    after_graph = {v: joined[v] for v in after_order}

    # Verify 100% target coverage explicitly.
    uncovered_targets = set(puzzle.targets) - (seeds | after_graph.keys())
    if uncovered_targets:
        raise ValueError(f"reconstructed DAG does not cover targets: {sorted(uncovered_targets)}")

    global_dag_before = len(before_graph)
    global_dag_after = len(after_graph)
    structural_saved = global_dag_before - global_dag_after
    physical_before = len(incumbent_program)

    compiled = _compile(puzzle, incumbent_program, after_graph, s4_seconds)
    physical_after = compiled["physical_after"]
    physical_saved = physical_before - physical_after

    graph_rows = [[v, *after_graph[v]] for v in after_order]
    removed_producers = sorted(before_graph.keys() - after_graph.keys())
    added_producers = sorted(after_graph.keys() - before_graph.keys())
    changed_recipes = sorted(
        v
        for v in (before_graph.keys() & after_graph.keys())
        if _canonical_rule(before_graph[v]) != _canonical_rule(after_graph[v])
    )
    topological_reordered = _detect_topological_reorder(before_graph, after_graph)

    return {
        "global_dag_before": global_dag_before,
        "global_dag_after": global_dag_after,
        "physical_before": physical_before,
        "physical_after": physical_after,
        "structural_saved": structural_saved,
        "physical_saved": physical_saved,
        "scheduler_winner": compiled["scheduler_winner"],
        "scheduler_lengths": compiled["scheduler_lengths"],
        "scheduler_errors": compiled["scheduler_errors"],
        "program": compiled["program"] if (physical_saved > 0 or include_program) else None,
        "graph": graph_rows,
        "candidate_hash": signature(graph_rows),
        "validation_status": compiled["validation_status"],
        "compile_cpu_s": compiled["compile_cpu_s"],
        "topological_reordered": topological_reordered,
        "removed_producers": removed_producers,
        "added_producers": added_producers,
        "changed_recipes": changed_recipes,
    }


def _normalize_candidate_graph(
    puzzle: Any,
    candidate: Any,
) -> dict[int, tuple[str, int, int]]:
    if isinstance(candidate, dict):
        rows = [[v, *rule] for v, rule in candidate.items()]
    else:
        rows = list(candidate)
    return _parse_path(puzzle, puzzle.starting_values, puzzle.targets, rows)


def selective_m2_recombine(
    puzzle: Any,
    incumbent_program: list[list[Any]],
    candidate_graphs: list[Any],
    *,
    seconds: float = 5.0,
    s4_seconds: float = 0.5,
    include_program: bool = False,
) -> dict[str, Any]:
    """Recombine >= 2 distinct promising candidate DAGs via G8's M2 MILP, compile, and validate."""
    before_graph = _live_graph(puzzle, incumbent_program)
    baseline_key = _canonical_graph(before_graph)
    physical_before = len(incumbent_program)
    global_dag_before = len(before_graph)

    unique: dict[frozenset[tuple[int, str, int, int]], dict[int, tuple[str, int, int]]] = {}
    invalid_candidates: list[str] = []
    for candidate in candidate_graphs:
        try:
            graph = _normalize_candidate_graph(puzzle, candidate)
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            invalid_candidates.append(str(exc))
            continue
        if len(graph) > global_dag_before:
            continue
        key = _canonical_graph(graph)
        if key != baseline_key:
            unique.setdefault(key, graph)

    if len(unique) < 2:
        return {
            "status": "skipped_fewer_than_two_candidates",
            "invoked_m2": False,
            "distinct_candidates": len(unique),
            "invalid_candidates": invalid_candidates,
            "global_dag_before": global_dag_before,
            "global_dag_after": global_dag_before,
            "physical_before": physical_before,
            "physical_after": physical_before,
            "structural_saved": 0,
            "physical_saved": 0,
            "scheduler_winner": None,
            "program": incumbent_program if include_program else None,
            "graph": None,
            "candidate_hash": None,
            "validation_status": "skipped",
            "compile_cpu_s": 0.0,
            "model_metrics": None,
        }

    pool: dict[int, set[tuple[str, int, int]]] = defaultdict(set)
    for value, rule in chain.from_iterable(g.items() for g in [before_graph, *unique.values()]):
        pool[value].add(rule)

    backend = RUNS / "cycle_g8_exact01" / "solver_engineering"
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    from engineered_milp import solve_formulation

    cutoff = min(global_dag_before, physical_before - 1)
    result, metrics = solve_formulation(puzzle, pool, cutoff, seconds, "M2")
    if result is None:
        return {
            "status": "NO_WITNESS",
            "invoked_m2": True,
            "distinct_candidates": len(unique),
            "invalid_candidates": invalid_candidates,
            "global_dag_before": global_dag_before,
            "global_dag_after": global_dag_before,
            "physical_before": physical_before,
            "physical_after": physical_before,
            "structural_saved": 0,
            "physical_saved": 0,
            "scheduler_winner": None,
            "program": incumbent_program if include_program else None,
            "graph": None,
            "candidate_hash": None,
            "validation_status": "not_applicable",
            "compile_cpu_s": 0.0,
            "model_metrics": metrics,
        }

    after_order = _order(puzzle.starting_values, puzzle.targets, result)
    after_graph = {v: result[v] for v in after_order}
    compiled = _compile(puzzle, incumbent_program, after_graph, s4_seconds)
    physical_after = compiled["physical_after"]
    physical_saved = physical_before - physical_after
    graph_rows = [[v, *after_graph[v]] for v in after_order]

    return {
        "status": "SAT",
        "invoked_m2": True,
        "distinct_candidates": len(unique),
        "invalid_candidates": invalid_candidates,
        "global_dag_before": global_dag_before,
        "global_dag_after": len(after_graph),
        "physical_before": physical_before,
        "physical_after": physical_after,
        "structural_saved": global_dag_before - len(after_graph),
        "physical_saved": physical_saved,
        "scheduler_winner": compiled["scheduler_winner"],
        "scheduler_lengths": compiled["scheduler_lengths"],
        "scheduler_errors": compiled["scheduler_errors"],
        "program": compiled["program"] if (physical_saved > 0 or include_program) else None,
        "graph": graph_rows,
        "candidate_hash": signature(graph_rows),
        "validation_status": compiled["validation_status"],
        "compile_cpu_s": compiled["compile_cpu_s"],
        "topological_reordered": _detect_topological_reorder(before_graph, after_graph),
        "model_metrics": metrics,
    }
