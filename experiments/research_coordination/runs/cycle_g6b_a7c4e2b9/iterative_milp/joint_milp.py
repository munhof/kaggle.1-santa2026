"""Agent A3 — Iterative MILP & Global Cost Optimization for Santa 2026 G6-B.

Implements:
- analyze_dag_cost(puzzle, graph): exact transitive cone, exclusive cost, target support,
  and ranked costly nodes/anchors/target blocks.
- solve_global_milp(puzzle, pool, cutoff, seconds, anchor_values=(), hub_values=()):
  global HiGHS MILP with SCC acyclicity constraints where NO frontier anchor is free.
- compile_candidate(puzzle, baseline, graph, s4_seconds=0.7):
  S0/S1/S3 via select_schedule plus S4 Beam Compiler when len(graph) < len(code),
  with independent validate(puzzle, code) replay.
- iterative_joint_optimize(...):
  iterative G_k -> AnalyzeCost -> Generate -> MILP -> G_{k+1} loop for B3/B4 and
  single-pass matched-budget evaluation for B0/B1/B2, with canonical rule deduplication,
  seen-signature tracking, JSON checkpointing, and all 25 required per-puzzle metrics.
"""
from __future__ import annotations

from collections import defaultdict
import inspect
import json
import math
import os
from pathlib import Path
import sys
from time import process_time
from typing import Any, Callable, Iterable
import warnings

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")

HERE = Path(__file__).resolve().parent
CYCLE = HERE.parent
ROOT = CYCLE.parents[3]
RECOMB_DIR = CYCLE.parent / "cycle_43zo97pl" / "recombination"
S4_DIR = CYCLE.parent / "cycle_gemini_s4_g5" / "s4_compiler"

for _path in (str(ROOT), str(RECOMB_DIR), str(S4_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from milp_backend import build_model, milp
from s4_beam_compiler import s4_compile


REQUIRED_RECORD_FIELDS: tuple[str, ...] = (
    "puzzle_id",
    "arm",
    "region_id",
    "target_count",
    "region_size",
    "frontier_values_initial",
    "frontier_values_kept",
    "frontier_values_removed",
    "frontier_values_replaced",
    "new_shared_hubs",
    "new_producers",
    "producers_selected_by_milp",
    "regional_cost_before",
    "regional_cost_after",
    "global_dag_cost_before",
    "global_dag_cost_after",
    "physical_length_before",
    "physical_length_after",
    "scheduler_winner",
    "milp_status",
    "milp_gap",
    "generation_cpu_s",
    "milp_cpu_s",
    "compilation_cpu_s",
    "validation_status",
)

ITERATIVE_ARMS = frozenset({"B3", "B4"})
SINGLE_PASS_ARMS = frozenset({"B0", "B1", "B2"})


def apply_exact(op: str, a: int, b: int, limit: int) -> int | None:
    """Evaluate exact Santa 2026 arithmetic; return None if invalid."""
    if type(a) is not int or type(b) is not int:
        return None
    if a <= 0 or b <= 0 or a > limit or b > limit:
        return None
    if op == "+":
        v = a + b
    elif op == "-":
        if a <= b:
            return None
        v = a - b
    elif op == "*":
        v = a * b
    elif op == "/":
        if b <= 0 or a % b != 0:
            return None
        v = a // b
    else:
        return None
    return v if 1 <= v <= limit else None


def canonical_rule(v: int, op: str, a: int, b: int) -> tuple[int, str, int, int]:
    """Canonicalize commutative (+, *) rules by sorting operands."""
    v_int, a_int, b_int = int(v), int(a), int(b)
    op_str = str(op)
    if op_str in ("+", "*") and a_int > b_int:
        a_int, b_int = b_int, a_int
    return (v_int, op_str, a_int, b_int)


def canonical_recipe(op: str, a: int, b: int) -> tuple[str, int, int]:
    """Canonicalize recipe (op, a, b) for commutative ops."""
    a_int, b_int = int(a), int(b)
    op_str = str(op)
    if op_str in ("+", "*") and a_int > b_int:
        a_int, b_int = b_int, a_int
    return (op_str, a_int, b_int)


def graph_to_rules(graph: dict[int, tuple[str, int, int]]) -> set[tuple[int, str, int, int]]:
    """Convert a DAG dict {v: (op, a, b)} to a set of canonical 4-tuple rules."""
    return {canonical_rule(v, op, a, b) for v, (op, a, b) in graph.items()}


def rules_to_pool(
    rules: Iterable[tuple[int, str, int, int]],
    puzzle: Puzzle | None = None,
) -> dict[int, list[tuple[str, int, int]]]:
    """Build a deduplicated, canonically ordered producer pool {v: [(op, a, b), ...]}."""
    seeds = set(puzzle.starting_values) if puzzle is not None else set()
    seen: set[tuple[int, str, int, int]] = set()
    for rec in rules:
        if len(rec) != 4:
            continue
        v, op, a, b = rec
        if any(type(x) is not int for x in (v, a, b)):
            continue
        if v in seeds:
            continue
        if puzzle is not None and apply_exact(op, a, b, puzzle.value_limit) != v:
            continue
        seen.add(canonical_rule(v, op, a, b))
    pool: dict[int, list[tuple[str, int, int]]] = defaultdict(list)
    for v, op, a, b in sorted(seen):
        pool[v].append((op, a, b))
    return dict(pool)


def sanitize_pool(
    puzzle: Puzzle,
    pool: dict[int, Iterable[tuple[str, int, int]]],
) -> dict[int, list[tuple[str, int, int]]]:
    """Filter and canonicalize a pool {v: [(op, a, b), ...]} against puzzle arithmetic rules."""
    seeds = set(puzzle.starting_values)
    clean: dict[int, list[tuple[str, int, int]]] = {}
    for v, recipes in pool.items():
        if type(v) is not int or v in seeds or v < 1 or v > puzzle.value_limit:
            continue
        dedup: set[tuple[str, int, int]] = set()
        for recipe in recipes:
            if len(recipe) != 3:
                continue
            op, a, b = recipe
            if apply_exact(op, a, b, puzzle.value_limit) != v:
                continue
            dedup.add(canonical_recipe(op, a, b))
        if dedup:
            clean[v] = sorted(dedup)
    return clean


def checked_graph(
    puzzle: Puzzle,
    raw_rules: Iterable[tuple[int, str, int, int]],
) -> dict[int, tuple[str, int, int]]:
    """Validate exact arithmetic, no seed producers, no duplicates, acyclicity, and full target coverage."""
    seeds = set(puzzle.starting_values)
    graph: dict[int, tuple[str, int, int]] = {}
    for rec in raw_rules:
        if len(rec) != 4:
            raise ValueError("malformed rule")
        v, op, a, b = rec
        if any(type(x) is not int for x in (v, a, b)):
            raise ValueError("non-integer value or operand")
        if apply_exact(op, a, b, puzzle.value_limit) != v:
            raise ValueError(f"invalid arithmetic: {a} {op} {b} != {v}")
        if v in seeds:
            raise ValueError(f"seed has a producer: {v}")
        if v in graph:
            raise ValueError(f"duplicate producer: {v}")
        graph[v] = canonical_recipe(op, a, b)
    try:
        complete = ordered(seeds, list(graph), graph)
        target_order = ordered(seeds, puzzle.targets, graph)
    except KeyError as exc:
        raise ValueError(f"missing producer: {exc}") from exc
    if complete is None or target_order is None:
        raise ValueError("cycle detected")
    return {v: graph[v] for v in target_order}


def _reachable_without(
    graph: dict[int, tuple[str, int, int]],
    start_targets: set[int],
    blocked: int | None,
) -> set[int]:
    """Return all producers in graph reachable from start_targets without visiting blocked."""
    visited: set[int] = set()
    stack = [t for t in start_targets if t in graph and t != blocked]
    while stack:
        u = stack.pop()
        if u in visited or u == blocked:
            continue
        visited.add(u)
        _, a, b = graph[u]
        if a in graph and a != blocked and a not in visited:
            stack.append(a)
        if b in graph and b != blocked and b not in visited:
            stack.append(b)
    return visited


def analyze_dag_cost(
    puzzle: Puzzle,
    graph: dict[int, tuple[str, int, int]],
) -> dict[str, Any]:
    """Compute exact per-producer cost metrics and rank costly nodes/anchors and target blocks.

    For every producer v in graph computes:
      - cone_size: size of transitive dependency cone of v from seeds (in graph)
      - exclusive_cost: number of live producers in graph that would become dead if v were removed
        (i.e., only reachable from puzzle.targets through v)
      - target_support: number of distinct targets in puzzle.targets that depend on v
      - is_multiplicative: op in ("*", "/")
    """
    seeds = set(puzzle.starting_values)
    target_set = set(puzzle.targets)
    live_targets = target_set & set(graph.keys())

    # 1. Compute transitive dependency cone for every v in graph.
    cones: dict[int, set[int]] = {}
    visiting: set[int] = set()

    def get_cone(v: int) -> set[int]:
        if v in cones:
            return cones[v]
        if v not in graph or v in seeds or v in visiting:
            return set()
        visiting.add(v)
        _, a, b = graph[v]
        c = {v}
        if a in graph:
            c |= get_cone(a)
        if b in graph:
            c |= get_cone(b)
        visiting.remove(v)
        cones[v] = c
        return c

    for v in graph:
        get_cone(v)

    # 2. Target support: how many distinct targets depend on v.
    target_dependents: dict[int, set[int]] = defaultdict(set)
    for t in live_targets:
        for u in cones.get(t, ()):
            target_dependents[u].add(t)

    # 3. Live set reachable from targets, and exclusive_cost per producer v.
    live_nodes = _reachable_without(graph, live_targets, blocked=None)
    nodes_info: dict[int, dict[str, Any]] = {}
    for v, (op, a, b) in graph.items():
        cone_v = cones.get(v, {v})
        if v in live_nodes:
            without_v = _reachable_without(graph, live_targets, blocked=v)
            exclusive_set = live_nodes - without_v
            excl_cost = len(exclusive_set)
        else:
            exclusive_set = set()
            excl_cost = 0
        is_mult = op in ("*", "/")
        t_supp = len(target_dependents.get(v, ()))
        # Savings potential prioritizes exclusive_cost, then multiplicative bottlenecks and cone size.
        savings_potential = float(excl_cost) + (0.25 if is_mult else 0.0) + 0.05 * len(cone_v)
        nodes_info[v] = {
            "value": v,
            "op": op,
            "a": a,
            "b": b,
            "cone_size": len(cone_v),
            "exclusive_cost": excl_cost,
            "exclusive_nodes": sorted(exclusive_set),
            "target_support": t_supp,
            "targets": sorted(target_dependents.get(v, ())),
            "is_multiplicative": is_mult,
            "is_target": v in target_set,
            "savings_potential": round(savings_potential, 4),
        }

    def _rank_key(item: dict[str, Any]) -> tuple:
        return (
            -item["exclusive_cost"],
            -int(item["is_multiplicative"]),
            -item["cone_size"],
            -item["target_support"],
            item["value"],
        )

    ranked_nodes = sorted(nodes_info.values(), key=_rank_key)
    ranked_anchors = [n for n in ranked_nodes if not n["is_target"] and n["exclusive_cost"] > 0]

    # 4. Build ranked target blocks grouped by costly anchors / target cones.
    seen_blocks: set[tuple[int, ...]] = set()
    target_blocks: list[dict[str, Any]] = []

    def _add_block(t_list: list[int], anchor_vals: list[int]) -> None:
        key = tuple(sorted(set(t_list)))
        if not key or key in seen_blocks:
            return
        seen_blocks.add(key)
        union_cone: set[int] = set()
        for t in key:
            union_cone |= cones.get(t, set())
        other_targets = live_targets - set(key)
        outside_live = _reachable_without(graph, other_targets, blocked=None)
        block_exclusive = live_nodes - outside_live
        mult_count = sum(1 for u in block_exclusive if graph[u][0] in ("*", "/"))
        potential = float(len(block_exclusive)) + 0.2 * mult_count + 0.05 * len(union_cone)
        target_blocks.append({
            "targets": list(key),
            "target_count": len(key),
            "anchor_values": sorted(set(anchor_vals)),
            "union_cone_size": len(union_cone),
            "exclusive_cost": len(block_exclusive),
            "multiplicative_nodes": mult_count,
            "savings_potential": round(potential, 4),
        })

    # Anchor-induced target blocks (all targets sharing a costly internal anchor).
    for anchor in ranked_anchors[:16]:
        if anchor["targets"]:
            _add_block(anchor["targets"], [anchor["value"]])

    # High-exclusive-cost individual targets and pairs of top targets with overlapping cones.
    ranked_targets = [n for n in ranked_nodes if n["is_target"]]
    for tn in ranked_targets[:12]:
        _add_block([tn["value"]], [])
    for i in range(min(6, len(ranked_targets))):
        t1 = ranked_targets[i]["value"]
        c1 = cones.get(t1, set())
        for j in range(i + 1, min(8, len(ranked_targets))):
            t2 = ranked_targets[j]["value"]
            c2 = cones.get(t2, set())
            shared_anchors = sorted((c1 & c2) - target_set)
            if shared_anchors:
                _add_block([t1, t2], shared_anchors[:4])

    target_blocks.sort(
        key=lambda b: (-b["exclusive_cost"], -b["savings_potential"], b["target_count"], b["targets"])
    )

    return {
        "nodes": nodes_info,
        "ranked_nodes": ranked_nodes,
        "ranked_anchors": ranked_anchors,
        "target_blocks": target_blocks,
        "total_nodes": len(graph),
        "live_nodes": len(live_nodes),
    }


def solve_global_milp(
    puzzle: Puzzle,
    pool: dict[int, Iterable[tuple[str, int, int]]],
    cutoff: int,
    seconds: float,
    anchor_values: Iterable[int] = (),
    hub_values: Iterable[int] = (),
) -> tuple[dict[int, tuple[str, int, int]] | None, dict[str, Any]]:
    """Solve the global DAG producer-selection MILP with SCC acyclicity constraints.

    Enforces:
      - Full coverage of all puzzle.targets.
      - Existence of a valid producer for every non-seed operand (NO frontier anchor is free).
      - Exact arithmetic and acyclicity.
      - Global DAG cost <= cutoff.
    """
    start = process_time()
    initial = set(puzzle.starting_values)
    required = set(puzzle.targets) - initial
    anchor_set = {int(v) for v in anchor_values}
    hub_set = {int(v) for v in hub_values}

    base_stats: dict[str, Any] = {
        "milp_status": "ERROR",
        "milp_gap": None,
        "mip_dual_bound": None,
        "num_vars": 0,
        "num_constraints": 0,
        "milp_cpu_s": 0.0,
        "anchors_kept": [],
        "hubs_selected": [],
        "producers_selected_by_milp": 0,
        "cutoff": int(cutoff),
        "num_rules": 0,
        "valid_witness": False,
        "invalid_witness": None,
        "solver_status": None,
        "solver_message": None,
    }

    if cutoff < 0:
        base_stats["milp_status"] = "INFEASIBLE"
        base_stats["milp_cpu_s"] = process_time() - start
        return None, base_stats

    if not required:
        base_stats["milp_status"] = "OPTIMAL"
        base_stats["milp_gap"] = 0.0
        base_stats["mip_dual_bound"] = 0.0
        base_stats["valid_witness"] = True
        base_stats["milp_cpu_s"] = process_time() - start
        return {}, base_stats

    if seconds <= 0:
        base_stats["milp_status"] = "TIME_LIMIT"
        base_stats["milp_cpu_s"] = process_time() - start
        return None, base_stats

    clean_pool = sanitize_pool(puzzle, pool)
    if not required.issubset(clean_pool.keys()):
        base_stats["milp_status"] = "INFEASIBLE"
        base_stats["solver_message"] = "missing required target producer in pool"
        base_stats["milp_cpu_s"] = process_time() - start
        return None, base_stats

    # Check that at least one eligible rule exists (all non-seed operands present in pool, no self-loop)
    # before calling build_model, since SciPy Bounds() rejects 0-variable models.
    pool_keys = set(clean_pool.keys())
    has_eligible = False
    for v, recipes in clean_pool.items():
        for _, a, b in recipes:
            ops = {a, b} - initial
            if v not in ops and ops.issubset(pool_keys):
                has_eligible = True
                break
        if has_eligible:
            break
    if not has_eligible:
        base_stats["milp_status"] = "INFEASIBLE"
        base_stats["solver_message"] = "no eligible rules (unproduced non-seed operands)"
        base_stats["milp_cpu_s"] = process_time() - start
        return None, base_stats

    rules, objective, integer, bounds, constraint = build_model(
        initial, puzzle.targets, clean_pool, int(cutoff)
    )
    base_stats["num_rules"] = len(rules)
    base_stats["num_vars"] = int(len(objective))
    base_stats["num_constraints"] = int(constraint.A.shape[0])

    if not rules:
        base_stats["milp_status"] = "INFEASIBLE"
        base_stats["solver_message"] = "no eligible rules after model construction"
        base_stats["milp_cpu_s"] = process_time() - start
        return None, base_stats

    # Quick check: every required target must still have at least one eligible rule.
    eligible_values = {v for v, _ in rules}
    if not required.issubset(eligible_values):
        base_stats["milp_status"] = "INFEASIBLE"
        base_stats["solver_message"] = "required target has no eligible rule"
        base_stats["milp_cpu_s"] = process_time() - start
        return None, base_stats

    remaining = seconds - (process_time() - start)
    if remaining <= 0:
        base_stats["milp_status"] = "TIME_LIMIT"
        base_stats["solver_message"] = "budget exhausted during model build"
        base_stats["milp_cpu_s"] = process_time() - start
        return None, base_stats

    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Unrecognized options detected")
            result = milp(
                objective,
                integrality=integer,
                bounds=bounds,
                constraints=constraint,
                options={
                    "time_limit": remaining,
                    "threads": 1,
                    "parallel": False,
                    "mip_rel_gap": 0.0,
                },
            )
    except Exception as exc:
        base_stats["milp_status"] = "ERROR"
        base_stats["solver_message"] = f"milp exception: {exc}"
        base_stats["milp_cpu_s"] = process_time() - start
        return None, base_stats

    raw_status = getattr(result, "status", None)
    base_stats["solver_status"] = raw_status
    base_stats["solver_message"] = str(getattr(result, "message", ""))

    gap = getattr(result, "mip_gap", None)
    dual_bound = getattr(result, "mip_dual_bound", None)
    base_stats["milp_gap"] = float(gap) if gap is not None and math.isfinite(gap) else None
    base_stats["mip_dual_bound"] = (
        float(dual_bound) if dual_bound is not None and math.isfinite(dual_bound) else None
    )

    graph: dict[int, tuple[str, int, int]] | None = None
    invalid_note: str | None = None
    if result.x is not None:
        chosen = result.x[: len(rules)]
        if any(not math.isfinite(x) or min(abs(x), abs(x - 1.0)) > 1e-5 for x in chosen):
            invalid_note = "nonintegral producer selection"
        else:
            raw = [(v, *r) for (v, r), x in zip(rules, chosen) if x > 0.5]
            if len(raw) > cutoff:
                invalid_note = f"cutoff exceeded: {len(raw)} > {cutoff}"
            else:
                try:
                    graph = checked_graph(puzzle, raw)
                    if len(graph) > cutoff:
                        graph = None
                        invalid_note = "pruned graph exceeds cutoff"
                except ValueError as exc:
                    invalid_note = str(exc)

    # Map SciPy/HiGHS status codes cleanly:
    # 0 = optimal, 1 = time/iteration limit, 2 = infeasible, 3 = unbounded, 4 = other
    if invalid_note is not None:
        status_label = "ERROR"
    elif raw_status == 0:
        status_label = "OPTIMAL" if graph is not None else "ERROR"
    elif raw_status == 2:
        status_label = "INFEASIBLE"
    elif raw_status == 1:
        status_label = "FEASIBLE_NOT_PROVEN" if graph is not None else "TIME_LIMIT"
    else:
        status_label = "FEASIBLE_NOT_PROVEN" if graph is not None else "ERROR"

    base_stats["milp_status"] = status_label
    base_stats["valid_witness"] = graph is not None
    base_stats["invalid_witness"] = invalid_note
    base_stats["milp_cpu_s"] = process_time() - start
    if graph is not None:
        graph_keys = set(graph.keys())
        base_stats["anchors_kept"] = sorted(anchor_set & graph_keys)
        base_stats["hubs_selected"] = sorted(hub_set & graph_keys)
        base_stats["producers_selected_by_milp"] = len(graph)
    return graph, base_stats


def compile_candidate(
    puzzle: Puzzle,
    baseline: list[list[Any]],
    graph: dict[int, tuple[str, int, int]],
    s4_seconds: float = 0.7,
) -> tuple[list[list[Any]], str, float, dict[str, Any]]:
    """Compile a DAG candidate via S0/S1/S3 (select_schedule) and optionally S4 Beam Compiler.

    Every compiled program is validated independently with validate(puzzle, code).
    """
    start = process_time()
    code, details = select_schedule(puzzle, baseline, graph)
    validate(puzzle, code)
    winner = str(details.get("winner", "original"))
    details = dict(details)
    details.setdefault("candidates", {})
    details.setdefault("errors", {})

    if s4_seconds > 0 and len(graph) < len(code):
        s4_start = process_time()
        try:
            alternative, s4_info = s4_compile(puzzle, graph, baseline, cpu_budget=s4_seconds)
            validate(puzzle, alternative)
            details["candidates"]["S4"] = len(alternative)
            details["s4_meta"] = s4_info
            if len(alternative) < len(code):
                code = alternative
                winner = "S4"
        except (ValueError, RuntimeError, TypeError, IndexError, KeyError) as exc:
            details["errors"]["S4"] = str(exc)
        details["s4_cpu_s"] = process_time() - s4_start

    # Final safety guard: never return worse than baseline and always validate.
    if len(code) > len(baseline):
        code = baseline
        winner = "original"
    validate(puzzle, code)
    elapsed = process_time() - start
    details["compile_cpu_s"] = elapsed
    return code, winner, elapsed, details


def _call_flexible(fn: Callable, positional: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    """Invoke a callback passing only the keyword arguments it accepts (unless **kwargs is present)."""
    sig = inspect.signature(fn)
    params = sig.parameters
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    if has_var_kw:
        return fn(*positional, **kwargs)
    filtered_kw = {k: v for k, v in kwargs.items() if k in params}
    max_pos = sum(
        1
        for p in params.values()
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    )
    has_var_pos = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params.values())
    pos_to_pass = positional if has_var_pos else positional[:max_pos]
    return fn(*pos_to_pass, **filtered_kw)


def _as_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "__dict__"):
        return dict(vars(obj))
    raise TypeError(f"Expected dict or object with __dict__, got {type(obj).__name__}")


def _extract_int_list(d: dict[str, Any], *keys: str) -> list[int]:
    for k in keys:
        if k in d and d[k] is not None:
            val = d[k]
            if isinstance(val, (list, tuple, set, frozenset)):
                return sorted({int(x) for x in val})
    return []


def _contract_signature(contract: dict[str, Any]) -> tuple[str, str, tuple[int, ...], tuple[int, ...]]:
    region_id = str(contract.get("region_id", "default"))
    strategy = str(contract.get("strategy", "default"))
    f_kept = tuple(_extract_int_list(contract, "frontier_kept", "frontier_values_kept"))
    f_removed = tuple(_extract_int_list(contract, "frontier_removed", "frontier_values_removed"))
    return (region_id, strategy, f_kept, f_removed)


def _extract_rules_from_synth(
    puzzle: Puzzle,
    synth_out: Any,
) -> tuple[set[tuple[int, str, int, int]], list[dict[int, tuple[str, int, int]]], dict[str, Any]]:
    """Parse flexible synth_fn output into canonical rules, valid full DAGs, and metadata."""
    rules: set[tuple[int, str, int, int]] = set()
    dags: list[dict[int, tuple[str, int, int]]] = []
    meta: dict[str, Any] = {}
    seeds = set(puzzle.starting_values)

    def _add_rule_obj(item: Any) -> None:
        if isinstance(item, dict):
            for v, recs in item.items():
                if isinstance(recs, tuple) and len(recs) == 3 and isinstance(recs[0], str):
                    recs = [recs]
                for op, a, b in recs:
                    if int(v) not in seeds and apply_exact(op, int(a), int(b), puzzle.value_limit) == int(v):
                        rules.add(canonical_rule(int(v), op, int(a), int(b)))
        elif isinstance(item, (list, tuple, set, frozenset)):
            for rec in item:
                if len(rec) == 4:
                    v, op, a, b = rec
                    if int(v) not in seeds and apply_exact(op, int(a), int(b), puzzle.value_limit) == int(v):
                        rules.add(canonical_rule(int(v), op, int(a), int(b)))

    if isinstance(synth_out, dict):
        meta = synth_out
        for key in ("rules", "producers", "new_rules", "pool"):
            if key in synth_out and synth_out[key] is not None:
                _add_rule_obj(synth_out[key])
        for key in ("dags", "circuits", "witnesses"):
            for raw_dag in synth_out.get(key) or ():
                if isinstance(raw_dag, dict):
                    raw_list = [(int(v), op, int(a), int(b)) for v, (op, a, b) in raw_dag.items()]
                else:
                    raw_list = list(raw_dag)
                try:
                    g = checked_graph(puzzle, raw_list)
                    dags.append(g)
                    rules |= graph_to_rules(g)
                except ValueError:
                    # Even if a partial circuit is not a full DAG, keep any exact rules it contains.
                    _add_rule_obj(raw_list)
    elif isinstance(synth_out, (list, tuple, set, frozenset)):
        _add_rule_obj(synth_out)

    return rules, dags, meta


def _serialize_graph(graph: dict[int, tuple[str, int, int]]) -> list[list[Any]]:
    return [[int(v), op, int(a), int(b)] for v, (op, a, b) in sorted(graph.items())]


def _deserialize_graph(rows: list[list[Any]]) -> dict[int, tuple[str, int, int]]:
    return {int(v): (str(op), int(a), int(b)) for v, op, a, b in rows}


def _save_checkpoint(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _load_checkpoint(path: Path, puzzle_id: str, arm: str) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if data.get("puzzle_id") != puzzle_id or data.get("arm") != arm:
        return None
    return data


def iterative_joint_optimize(
    puzzle: Puzzle,
    baseline: list[list[Any]],
    inc_graph: dict[int, tuple[str, int, int]],
    base_pool_rules: Iterable[tuple[int, str, int, int]],
    contract_fn: Callable,
    synth_fn: Callable,
    *,
    arm: str,
    total_cpu_budget: float = 3.0,
    max_iters: int = 3,
    s4_seconds: float = 0.5,
    seed: int = 42,
    checkpoint_path: str | Path | None = None,
) -> tuple[list[list[Any]], dict[str, Any], list[dict[str, Any]]]:
    """Run iterative (B3/B4) or single-pass (B0/B1/B2) joint frontier-synthesis-MILP optimization.

    Returns (best_code, record_dict, witness_dags) where record_dict contains all 25 required
    per-puzzle metrics.
    """
    loop_start = process_time()
    effective_max_iters = max(1, int(max_iters)) if arm in ITERATIVE_ARMS else 1
    ckpt_file = Path(checkpoint_path) if checkpoint_path is not None else None

    # Validate incumbent baseline and graph.
    validate(puzzle, baseline)
    inc_checked = checked_graph(puzzle, [(v, *r) for v, r in inc_graph.items()])
    global_dag_cost_before = len(inc_checked)
    physical_length_before = len(baseline)

    # Canonicalize base pool rules (always include incumbent graph rules).
    seeds = set(puzzle.starting_values)
    canonical_base: set[tuple[int, str, int, int]] = set(graph_to_rules(inc_checked))
    for rec in base_pool_rules:
        if len(rec) != 4:
            continue
        v, op, a, b = rec
        if (
            all(type(x) is int for x in (v, a, b))
            and v not in seeds
            and apply_exact(op, a, b, puzzle.value_limit) == v
        ):
            canonical_base.add(canonical_rule(v, op, a, b))

    # State variables (potentially restored from checkpoint).
    accumulated_rules: set[tuple[int, str, int, int]] = set(canonical_base)
    current_graph: dict[int, tuple[str, int, int]] = dict(inc_checked)
    best_graph: dict[int, tuple[str, int, int]] = dict(inc_checked)
    best_code: list[list[Any]] = baseline
    scheduler_winner = "original"
    seen_signatures: set[tuple[str, str, tuple[int, ...], tuple[int, ...]]] = set()
    witness_dags: list[dict[str, Any]] = []
    start_iter = 0

    generation_cpu_s = 0.0
    milp_cpu_s = 0.0
    compilation_cpu_s = 0.0

    last_region_id: str | None = None
    last_target_count = len(puzzle.targets)
    last_region_size = 0
    frontier_initial_all: set[int] = set()
    frontier_kept_last: list[int] = []
    frontier_removed_all: set[int] = set()
    frontier_replaced_all: set[int] = set()
    new_shared_hubs_all: set[int] = set()
    regional_cost_before = 0
    regional_cost_after = 0
    last_milp_status = "SKIPPED"
    last_milp_gap: float | None = None
    best_milp_producers = 0

    if ckpt_file is not None:
        saved = _load_checkpoint(ckpt_file, puzzle.id, arm)
        if saved is not None:
            if saved.get("completed"):
                return saved["best_code"], saved["record"], saved["witness_dags"]
            start_iter = int(saved.get("next_iter", 0))
            current_graph = _deserialize_graph(saved["current_graph"])
            best_graph = _deserialize_graph(saved["best_graph"])
            best_code = saved["best_code"]
            scheduler_winner = str(saved.get("scheduler_winner", "original"))
            accumulated_rules |= {
                canonical_rule(int(v), str(op), int(a), int(b))
                for v, op, a, b in saved.get("accumulated_rules", [])
            }
            seen_signatures = {
                (str(s[0]), str(s[1]), tuple(int(x) for x in s[2]), tuple(int(x) for x in s[3]))
                for s in saved.get("seen_signatures", [])
            }
            witness_dags = list(saved.get("witness_dags", []))
            generation_cpu_s = float(saved.get("generation_cpu_s", 0.0))
            milp_cpu_s = float(saved.get("milp_cpu_s", 0.0))
            compilation_cpu_s = float(saved.get("compilation_cpu_s", 0.0))
            last_region_id = saved.get("last_region_id")
            last_target_count = int(saved.get("last_target_count", last_target_count))
            last_region_size = int(saved.get("last_region_size", 0))
            frontier_initial_all = set(int(x) for x in saved.get("frontier_initial_all", []))
            frontier_kept_last = [int(x) for x in saved.get("frontier_kept_last", [])]
            frontier_removed_all = set(int(x) for x in saved.get("frontier_removed_all", []))
            frontier_replaced_all = set(int(x) for x in saved.get("frontier_replaced_all", []))
            new_shared_hubs_all = set(int(x) for x in saved.get("new_shared_hubs_all", []))
            regional_cost_before = int(saved.get("regional_cost_before", 0))
            regional_cost_after = int(saved.get("regional_cost_after", 0))
            last_milp_status = str(saved.get("last_milp_status", "SKIPPED"))
            last_milp_gap = saved.get("last_milp_gap")
            best_milp_producers = int(saved.get("best_milp_producers", 0))

    # Reserve a modest slice for compilation at the end; split the rest across iterations.
    search_budget = max(0.05, float(total_cpu_budget) - min(0.35 * float(total_cpu_budget), s4_seconds))

    for iteration in range(start_iter, effective_max_iters):
        used_search_cpu = generation_cpu_s + milp_cpu_s
        remaining_search = search_budget - used_search_cpu
        if remaining_search <= 1e-4:
            break

        iters_left = effective_max_iters - iteration
        iter_budget = remaining_search / iters_left
        gen_budget = iter_budget * 0.45
        milp_budget = iter_budget * 0.55

        # Step 1: Analyze current global DAG cost.
        cost_analysis = analyze_dag_cost(puzzle, current_graph)

        # Step 2: Obtain region/frontier contract(s) from contract_fn, skipping seen signatures.
        raw_contracts = _call_flexible(
            contract_fn,
            (puzzle, current_graph, cost_analysis),
            {
                "arm": arm,
                "iteration": iteration,
                "seen_signatures": frozenset(seen_signatures),
                "seed": seed + iteration,
            },
        )
        if raw_contracts is None:
            candidate_contracts: list[dict[str, Any]] = []
        elif isinstance(raw_contracts, (list, tuple)):
            candidate_contracts = [_as_dict(c) for c in raw_contracts]
        else:
            candidate_contracts = [_as_dict(raw_contracts)]

        selected_contract: dict[str, Any] | None = None
        for cand in candidate_contracts:
            sig = _contract_signature(cand)
            if sig not in seen_signatures:
                seen_signatures.add(sig)
                selected_contract = cand
                break

        if selected_contract is None:
            # No unseen (region_id, strategy, frontier_kept, frontier_removed) left -> converged.
            break

        last_region_id = str(selected_contract.get("region_id", f"iter_{iteration}"))
        c_targets = _extract_int_list(selected_contract, "target_values", "targets")
        last_target_count = len(c_targets) if c_targets else len(puzzle.targets)
        c_region_nodes = _extract_int_list(selected_contract, "region_nodes")
        last_region_size = int(
            selected_contract.get("region_size", len(c_region_nodes) if c_region_nodes else 0)
        )
        c_f_init = _extract_int_list(selected_contract, "frontier_initial", "frontier_values_initial")
        c_f_kept = _extract_int_list(selected_contract, "frontier_kept", "frontier_values_kept")
        c_f_removed = _extract_int_list(selected_contract, "frontier_removed", "frontier_values_removed")
        c_f_replaced = _extract_int_list(selected_contract, "frontier_replaced", "frontier_values_replaced")
        c_hubs = _extract_int_list(selected_contract, "hub_candidates", "new_shared_hubs")

        frontier_initial_all.update(c_f_init)
        frontier_kept_last = list(c_f_kept)
        frontier_removed_all.update(c_f_removed)
        frontier_replaced_all.update(c_f_replaced)
        new_shared_hubs_all.update(c_hubs)

        reg_before_this = int(selected_contract.get("regional_cost_before", last_region_size))
        if iteration == 0 or regional_cost_before == 0:
            regional_cost_before = reg_before_this

        # Step 3: Synthesize candidate producers / circuits for the contract.
        gen_start = process_time()
        synth_out = _call_flexible(
            synth_fn,
            (puzzle, current_graph, selected_contract),
            {
                "cpu_budget": gen_budget,
                "seconds": gen_budget,
                "seed": seed + iteration,
                "arm": arm,
                "iteration": iteration,
            },
        )
        gen_elapsed = process_time() - gen_start
        new_rules_iter, direct_dags, synth_meta = _extract_rules_from_synth(puzzle, synth_out)
        if isinstance(synth_meta.get("generation_cpu_s"), (int, float)):
            generation_cpu_s += float(synth_meta["generation_cpu_s"])
        else:
            generation_cpu_s += gen_elapsed

        synth_hubs = _extract_int_list(synth_meta, "new_shared_hubs", "hub_values")
        synth_replaced = _extract_int_list(synth_meta, "frontier_replaced", "frontier_values_replaced")
        new_shared_hubs_all.update(synth_hubs)
        frontier_replaced_all.update(synth_replaced)

        if isinstance(synth_meta.get("regional_cost_after"), int):
            regional_cost_after = int(synth_meta["regional_cost_after"])
        else:
            regional_cost_after = reg_before_this

        accumulated_rules |= new_rules_iter

        # Check any direct full DAGs returned by synth_fn for strict global DAG improvement.
        improved_this_iter = False
        for dg in direct_dags:
            if len(dg) < len(best_graph):
                best_graph = dict(dg)
                current_graph = dict(dg)
                improved_this_iter = True
                witness_dags.append({
                    "iteration": iteration,
                    "source": "synth_direct",
                    "region_id": last_region_id,
                    "dag_nodes": len(dg),
                    "dag_recipes": _serialize_graph(dg),
                    "anchors_kept": sorted(set(c_f_kept) & set(dg.keys())),
                    "hubs_selected": sorted(new_shared_hubs_all & set(dg.keys())),
                    "selected_for_export": False,
                })

        # Step 4: Global MILP with strict global cutoff = min(len(baseline) - 1, len(current_graph) - 1).
        cutoff = min(physical_length_before - 1, len(current_graph) - 1)
        pool = rules_to_pool(accumulated_rules, puzzle)
        all_anchors = frontier_initial_all | set(c_f_kept) | set(c_f_removed)
        milp_graph, milp_stats = solve_global_milp(
            puzzle,
            pool,
            cutoff=cutoff,
            seconds=max(0.01, milp_budget),
            anchor_values=all_anchors,
            hub_values=new_shared_hubs_all,
        )
        milp_cpu_s += float(milp_stats["milp_cpu_s"])
        last_milp_status = str(milp_stats["milp_status"])
        last_milp_gap = milp_stats["milp_gap"]

        if milp_graph is not None and len(milp_graph) < len(best_graph):
            best_graph = dict(milp_graph)
            current_graph = dict(milp_graph)
            improved_this_iter = True
            best_milp_producers = int(milp_stats["producers_selected_by_milp"])
            frontier_kept_last = list(milp_stats["anchors_kept"])
            # Update regional_cost_after relative to the global witness on the region targets.
            if c_targets:
                c_analysis_after = analyze_dag_cost(puzzle, milp_graph)
                reg_nodes_after: set[int] = set()
                for t in c_targets:
                    node_info = c_analysis_after["nodes"].get(t)
                    if node_info is not None:
                        reg_nodes_after.update(node_info["exclusive_nodes"])
                if reg_nodes_after:
                    regional_cost_after = len(reg_nodes_after)
            witness_dags.append({
                "iteration": iteration,
                "source": "MILP",
                "region_id": last_region_id,
                "dag_nodes": len(milp_graph),
                "dag_recipes": _serialize_graph(milp_graph),
                "anchors_kept": list(milp_stats["anchors_kept"]),
                "hubs_selected": list(milp_stats["hubs_selected"]),
                "milp_status": last_milp_status,
                "milp_gap": last_milp_gap,
                "selected_for_export": False,
            })

        if ckpt_file is not None:
            _save_checkpoint(
                ckpt_file,
                {
                    "puzzle_id": puzzle.id,
                    "arm": arm,
                    "completed": False,
                    "next_iter": iteration + 1,
                    "current_graph": _serialize_graph(current_graph),
                    "best_graph": _serialize_graph(best_graph),
                    "best_code": best_code,
                    "scheduler_winner": scheduler_winner,
                    "accumulated_rules": [list(r) for r in sorted(accumulated_rules)],
                    "seen_signatures": [
                        [s[0], s[1], list(s[2]), list(s[3])] for s in sorted(seen_signatures)
                    ],
                    "witness_dags": witness_dags,
                    "generation_cpu_s": generation_cpu_s,
                    "milp_cpu_s": milp_cpu_s,
                    "compilation_cpu_s": compilation_cpu_s,
                    "last_region_id": last_region_id,
                    "last_target_count": last_target_count,
                    "last_region_size": last_region_size,
                    "frontier_initial_all": sorted(frontier_initial_all),
                    "frontier_kept_last": frontier_kept_last,
                    "frontier_removed_all": sorted(frontier_removed_all),
                    "frontier_replaced_all": sorted(frontier_replaced_all),
                    "new_shared_hubs_all": sorted(new_shared_hubs_all),
                    "regional_cost_before": regional_cost_before,
                    "regional_cost_after": regional_cost_after,
                    "last_milp_status": last_milp_status,
                    "last_milp_gap": last_milp_gap,
                    "best_milp_producers": best_milp_producers,
                },
            )

        # For single-pass arms we only run 1 iteration; for iterative arms, if no improvement
        # and no further time, loop naturally ends or tries the next unseen contract.
        if not improved_this_iter and arm in SINGLE_PASS_ARMS:
            break

    # Step 5: Compile the best global DAG if it is strictly shorter than baseline (or incumbent).
    if len(best_graph) < physical_length_before and len(best_graph) < global_dag_cost_before:
        compiled_code, winner, comp_cpu, comp_details = compile_candidate(
            puzzle, baseline, best_graph, s4_seconds=s4_seconds
        )
        compilation_cpu_s += comp_cpu
        if len(compiled_code) < len(best_code):
            best_code = compiled_code
            scheduler_winner = winner
            if witness_dags:
                witness_dags[-1]["physical_length"] = len(best_code)
                witness_dags[-1]["scheduler_winner"] = scheduler_winner
                witness_dags[-1]["selected_for_export"] = True
        elif witness_dags:
            witness_dags[-1]["physical_length"] = len(compiled_code)
            witness_dags[-1]["scheduler_winner"] = winner

    # Step 6: Independent validation of final exported program.
    try:
        validate(puzzle, best_code)
        validation_status = "VALID"
    except Exception as exc:
        best_code = baseline
        scheduler_winner = "original"
        validate(puzzle, best_code)
        validation_status = f"FALLBACK_BASELINE: {exc}"

    new_producers_count = len(accumulated_rules - canonical_base)
    global_dag_cost_after = len(best_graph)
    physical_length_after = len(best_code)

    record_dict: dict[str, Any] = {
        "puzzle_id": puzzle.id,
        "arm": arm,
        "region_id": last_region_id,
        "target_count": last_target_count,
        "region_size": last_region_size,
        "frontier_values_initial": sorted(frontier_initial_all),
        "frontier_values_kept": sorted(frontier_kept_last),
        "frontier_values_removed": sorted(frontier_removed_all),
        "frontier_values_replaced": sorted(frontier_replaced_all),
        "new_shared_hubs": sorted(new_shared_hubs_all),
        "new_producers": new_producers_count,
        "producers_selected_by_milp": best_milp_producers,
        "regional_cost_before": regional_cost_before,
        "regional_cost_after": regional_cost_after,
        "global_dag_cost_before": global_dag_cost_before,
        "global_dag_cost_after": global_dag_cost_after,
        "physical_length_before": physical_length_before,
        "physical_length_after": physical_length_after,
        "scheduler_winner": scheduler_winner,
        "milp_status": last_milp_status,
        "milp_gap": last_milp_gap,
        "generation_cpu_s": round(generation_cpu_s, 6),
        "milp_cpu_s": round(milp_cpu_s, 6),
        "compilation_cpu_s": round(compilation_cpu_s, 6),
        "validation_status": validation_status,
    }

    if ckpt_file is not None:
        _save_checkpoint(
            ckpt_file,
            {
                "puzzle_id": puzzle.id,
                "arm": arm,
                "completed": True,
                "elapsed_cpu_s": process_time() - loop_start,
                "best_code": best_code,
                "record": record_dict,
                "witness_dags": witness_dags,
            },
        )

    return best_code, record_dict, witness_dags
