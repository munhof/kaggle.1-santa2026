"""Agent A3 — Engineered MILP Formulations over Finite Producer Banks (Santa 2026 G8).

Implements three mathematically sound MILP formulations over a finite producer bank
(`is_globally_complete = False`, `model_type = "finite_producer_bank_milp"`):

- M0 (`baseline_scc`): Exact reproduction of `milp_backend.build_model` for
  apples-to-apples comparisons on identical pools.
- M1 (`presolve_y_var`): Exact lossless presolve (forward seed-reachability +
  backward target-reachability + dead-cycle pruning) with explicit binary
  node-activation variables `y_v` and sparse dependency coupling.
- M2 (`tightened_cuts`): Builds on M1 with mathematically valid tightenings that
  preserve the exact feasible set of minimal DAGs:
    1. Dominated seed-only rule elimination inside the presolve fixed-point loop.
    2. Active-consumer valid inequalities (`y_v <= sum_{r consuming v} x_r`) for
       all non-target values `v`.
    3. 2-cycle elimination cuts (`e_{u,v} + e_{v,u} <= 1`) for every reciprocal
       arc pair `(u, v), (v, u)`.
    4. Post-presolve SCC MTZ acyclicity constraints and direct variable bounds
       `lb=1, ub=1` for mandatory target `y_v` variables.

Warm-start note:
    `scipy.optimize.milp` (SciPy 1.18.1) wraps HiGHS via `_highs_wrapper` and
    does NOT expose HiGHS MIP warm-start (`setSolution` / `mip_start`) options.
    `WARM_START_SUPPORTED` is recorded as `False` in solver metrics.
"""
from __future__ import annotations

from collections import defaultdict, deque
import math
import os
from resource import RUSAGE_SELF, getrusage
from time import perf_counter, process_time
from typing import Any, Iterable
import warnings

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")

import numpy as np
import scipy
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csc_matrix, csr_matrix
from scipy.sparse.csgraph import connected_components


MODEL_TYPE = "finite_producer_bank_milp"
IS_GLOBALLY_COMPLETE = False
WARM_START_SUPPORTED = False
WARM_START_NOTE = (
    f"scipy.optimize.milp (SciPy {scipy.__version__}) does not expose HiGHS "
    "MIP warm-start (setSolution) parameters."
)

FORMULATION_ALIASES: dict[str, str] = {
    "M0": "M0",
    "baseline_scc": "M0",
    "M1": "M1",
    "presolve_y_var": "M1",
    "M2": "M2",
    "tightened_cuts": "M2",
}

FORMULATION_NAMES: dict[str, str] = {
    "M0": "baseline_scc",
    "M1": "presolve_y_var",
    "M2": "tightened_cuts",
}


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


def canonical_recipe(op: str, a: int, b: int) -> tuple[str, int, int]:
    """Canonicalize recipe (op, a, b) for commutative operations."""
    a_int, b_int = int(a), int(b)
    op_str = str(op)
    if op_str in ("+", "*") and a_int > b_int:
        a_int, b_int = b_int, a_int
    return (op_str, a_int, b_int)


def sanitize_pool(
    puzzle: Any,
    pool: dict[int, Iterable[tuple[str, int, int]]],
) -> dict[int, list[tuple[str, int, int]]]:
    """Filter and canonicalize a producer pool against exact puzzle arithmetic."""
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


def verify_dag_witness(
    puzzle: Any,
    graph: dict[int, tuple[str, int, int]],
    cutoff: int,
) -> tuple[bool, str | None]:
    """Independently verify exact arithmetic, target coverage, acyclicity, and cutoff."""
    seeds = set(puzzle.starting_values)
    required = set(puzzle.targets) - seeds
    if len(graph) > cutoff:
        return False, f"dag length {len(graph)} exceeds cutoff {cutoff}"
    missing_targets = required - set(graph.keys())
    if missing_targets:
        return False, f"missing required targets: {sorted(missing_targets)[:5]}"

    indegree: dict[int, int] = {}
    dependents: dict[int, list[int]] = defaultdict(list)
    for v, recipe in graph.items():
        if type(v) is not int or v in seeds:
            return False, f"invalid producer value: {v}"
        if len(recipe) != 3:
            return False, f"malformed recipe for {v}"
        op, a, b = recipe
        if apply_exact(op, a, b, puzzle.value_limit) != v:
            return False, f"invalid arithmetic for {v}: {a} {op} {b}"
        deps = {a, b} - seeds
        if v in deps:
            return False, f"self-loop on {v}"
        for arg in deps:
            if arg not in graph:
                return False, f"missing producer for operand {arg} of {v}"
            dependents[arg].append(v)
        indegree[v] = len(deps)

    queue = deque(v for v, deg in indegree.items() if deg == 0)
    visited = 0
    while queue:
        u = queue.popleft()
        visited += 1
        for nxt in dependents.get(u, ()):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    if visited != len(graph):
        return False, f"cycle detected ({visited}/{len(graph)} acyclic nodes)"
    return True, None


def presolve_pool(
    initial: set[int],
    targets: Iterable[int],
    clean_pool: dict[int, list[tuple[str, int, int]]],
    *,
    eliminate_dominated_seed_rules: bool = False,
) -> tuple[dict[int, list[tuple[str, int, int]]], dict[str, int]]:
    """Exact lossless presolve before MILP construction.

    Performs fixed-point iterations of:
      1. Self-loop elimination.
      2. Forward reachability from `initial` (eliminates unreachable values and
         dead cycles with no seed-grounded derivation).
      3. Optional dominated seed-only rule elimination (for M2): if a value `v`
         has a rule `(op, a, b)` with both `a, b in initial`, that rule has zero
         non-seed dependencies, cannot participate in any cycle, and strictly
         dominates all other rules for `v`; keep only the first seed-only rule.
      4. Backward reachability from `required = set(targets) - initial`.
    """
    required = set(targets) - initial
    current: dict[int, list[tuple[str, int, int]]] = {}
    for v, recipes in clean_pool.items():
        if v in initial:
            continue
        filtered = [r for r in recipes if r[1] != v and r[2] != v]
        if filtered:
            current[v] = filtered

    dominated_removed = 0
    iterations = 0

    while True:
        iterations += 1
        prev_values = len(current)
        prev_rules = sum(len(rs) for rs in current.values())

        # Step 1: Iterative forward reachability from `initial` (Kahn-style).
        reached = set(initial)
        waiting: dict[int, list[list[int]]] = defaultdict(list)
        queue: deque[int] = deque()
        for v, recipes in current.items():
            for _, a, b in recipes:
                missing = {a, b} - initial
                if not missing:
                    queue.append(v)
                else:
                    task = [v, len(missing)]
                    for opnd in missing:
                        waiting[opnd].append(task)
        while queue:
            v = queue.popleft()
            if v in reached:
                continue
            reached.add(v)
            for task in waiting.get(v, ()):
                task[1] -= 1
                if task[1] == 0:
                    queue.append(task[0])

        if not required.issubset(reached):
            return {}, {
                "presolve_iterations": iterations,
                "dominated_rules_removed": dominated_removed,
            }

        fwd: dict[int, list[tuple[str, int, int]]] = {}
        for v, recipes in current.items():
            if v not in reached:
                continue
            kept = [r for r in recipes if r[1] in reached and r[2] in reached]
            if kept:
                fwd[v] = kept

        # Step 2 (M2): Dominated seed-only rule elimination.
        if eliminate_dominated_seed_rules:
            for v, recipes in list(fwd.items()):
                seed_only = [r for r in recipes if r[1] in initial and r[2] in initial]
                if seed_only and len(recipes) > 1:
                    dominated_removed += len(recipes) - 1
                    fwd[v] = [seed_only[0]]

        # Step 3: Iterative backward reachability from `required`.
        live: dict[int, list[tuple[str, int, int]]] = {}
        stack = [t for t in required if t in fwd]
        if len(stack) < len(required):
            return {}, {
                "presolve_iterations": iterations,
                "dominated_rules_removed": dominated_removed,
            }
        while stack:
            v = stack.pop()
            if v in live:
                continue
            recipes = fwd.get(v)
            if not recipes:
                continue
            live[v] = recipes
            for _, a, b in recipes:
                if a not in initial and a not in live:
                    stack.append(a)
                if b not in initial and b not in live:
                    stack.append(b)

        current = live
        curr_values = len(current)
        curr_rules = sum(len(rs) for rs in current.values())
        if curr_values == prev_values and curr_rules == prev_rules:
            break

    return current, {
        "presolve_iterations": iterations,
        "dominated_rules_removed": dominated_removed,
    }


def _compute_sccs(
    values: list[int],
    position: dict[int, int],
    edges: dict[tuple[int, int], list[int]],
) -> tuple[np.ndarray, np.ndarray, int, int]:
    """Compute strongly connected components on the value dependency graph."""
    n_vals = len(values)
    if n_vals == 0:
        return np.array([], dtype=int), np.array([], dtype=int), 0, 0
    arcs = [(position[v], position[arg]) for v, arg in edges]
    shape = (n_vals, n_vals)
    adj = (
        csr_matrix((np.ones(len(arcs)), tuple(zip(*arcs))), shape=shape)
        if arcs
        else csr_matrix(shape)
    )
    _, labels = connected_components(adj, directed=True, connection="strong")
    sizes = np.bincount(labels)
    scc_max_size = int(sizes.max()) if len(sizes) else 0
    cyclic_nodes = int(sum(1 for v in values if sizes[labels[position[v]]] > 1))
    return labels, sizes, scc_max_size, cyclic_nodes


def build_m0_model(
    initial: set[int],
    targets: Iterable[int],
    clean_pool: dict[int, list[tuple[str, int, int]]],
    cutoff: int,
) -> tuple[list[tuple[int, tuple[str, int, int]]], np.ndarray, np.ndarray, Bounds, LinearConstraint, dict[str, int]]:
    """Formulation M0 (`baseline_scc`): exact reproduction of `milp_backend.build_model`."""
    values = sorted(clean_pool.keys() - initial)
    position = {v: i for i, v in enumerate(values)}
    rules: list[tuple[int, tuple[str, int, int]]] = []
    producer: dict[int, list[int]] = defaultdict(list)
    edges: dict[tuple[int, int], list[int]] = defaultdict(list)
    for v in values:
        for recipe in clean_pool[v]:
            operands = set(recipe[1:]) - initial
            if v in operands or any(arg not in position for arg in operands):
                continue
            index = len(rules)
            rules.append((v, recipe))
            producer[v].append(index)
            for arg in sorted(operands):
                edges[v, arg].append(index)

    labels, sizes, scc_max_size, cyclic_nodes = _compute_sccs(values, position, edges)
    rank = {
        v: index
        for index, v in enumerate(
            (v for v in values if sizes[labels[position[v]]] > 1),
            len(rules),
        )
    }
    height_bounds = [sizes[labels[position[v]]] - 1 for v in rank]
    col_bounds = np.array([1] * len(rules) + height_bounds, dtype=float)
    lowers: list[float] = []
    uppers: list[float] = []
    rows: list[int] = []
    cols: list[int] = []
    coeffs: list[float] = []

    def add(coeff: Iterable[tuple[int, float]], *, lb: float = -np.inf, ub: float = np.inf) -> None:
        row = len(lowers)
        for i, c in coeff:
            rows.append(row)
            cols.append(i)
            coeffs.append(c)
        lowers.append(lb)
        uppers.append(ub)

    required = set(targets) - initial
    for v in sorted(set(values) | required):
        add(((j, 1.0) for j in producer[v]), lb=1.0 if v in required else 0.0, ub=1.0)
    for (v, arg), used in edges.items():
        add([(j, 1.0) for j in used] + [(j, -1.0) for j in producer[arg]], ub=0.0)
        component = labels[position[v]]
        if component == labels[position[arg]]:
            m = float(sizes[component])
            add([(j, m) for j in used] + [(rank[arg], 1.0), (rank[v], -1.0)], ub=m - 1.0)
    add(((j, 1.0) for j in range(len(rules))), ub=float(cutoff))

    n = len(col_bounds)
    matrix = csc_matrix((coeffs, (rows, cols)), shape=(len(lowers), n), dtype=float)
    constraint = LinearConstraint(matrix, np.array(lowers, dtype=float), np.array(uppers, dtype=float))
    objective = np.r_[np.ones(len(rules), dtype=float), np.zeros(len(rank), dtype=float)]
    integer = np.r_[np.ones(len(rules), dtype=np.uint8), np.zeros(len(rank), dtype=np.uint8)]
    meta = {
        "scc_max_size": scc_max_size,
        "scc_cyclic_nodes": cyclic_nodes,
        "two_cycle_cuts": 0,
        "active_consumer_cuts": 0,
        "nonzeros": int(matrix.nnz),
    }
    return rules, objective, integer, Bounds(np.zeros(n, dtype=float), col_bounds), constraint, meta


def build_m1_or_m2_model(
    initial: set[int],
    targets: Iterable[int],
    presolved_pool: dict[int, list[tuple[str, int, int]]],
    cutoff: int,
    *,
    tightened: bool,
) -> tuple[list[tuple[int, tuple[str, int, int]]], np.ndarray, np.ndarray, Bounds, LinearConstraint, dict[str, int]]:
    """Build Formulation M1 (`presolve_y_var`) or M2 (`tightened_cuts`)."""
    values = sorted(presolved_pool.keys() - initial)
    position = {v: i for i, v in enumerate(values)}
    required = set(targets) - initial

    rules: list[tuple[int, tuple[str, int, int]]] = []
    producer: dict[int, list[int]] = defaultdict(list)
    edges: dict[tuple[int, int], list[int]] = defaultdict(list)
    consumers: dict[int, list[int]] = defaultdict(list)

    for v in values:
        for recipe in presolved_pool[v]:
            operands = set(recipe[1:]) - initial
            if v in operands or any(arg not in position for arg in operands):
                continue
            index = len(rules)
            rules.append((v, recipe))
            producer[v].append(index)
            for arg in sorted(operands):
                edges[v, arg].append(index)
                consumers[arg].append(index)

    n_rules = len(rules)
    n_vals = len(values)
    y_idx = {v: n_rules + i for i, v in enumerate(values)}

    labels, sizes, scc_max_size, cyclic_nodes = _compute_sccs(values, position, edges)
    rank = {
        v: index
        for index, v in enumerate(
            (v for v in values if sizes[labels[position[v]]] > 1),
            n_rules + n_vals,
        )
    }

    lb_vec = np.zeros(n_rules + n_vals + len(rank), dtype=float)
    ub_vec = np.ones(n_rules + n_vals + len(rank), dtype=float)
    for v, idx in rank.items():
        ub_vec[idx] = float(sizes[labels[position[v]]] - 1)
    if tightened:
        # Fix y_v = 1 directly as variable bounds for mandatory targets.
        for v in required:
            if v in y_idx:
                lb_vec[y_idx[v]] = 1.0
                ub_vec[y_idx[v]] = 1.0

    lowers: list[float] = []
    uppers: list[float] = []
    rows: list[int] = []
    cols: list[int] = []
    coeffs: list[float] = []

    def add(coeff: Iterable[tuple[int, float]], *, lb: float = -np.inf, ub: float = np.inf) -> None:
        row = len(lowers)
        for i, c in coeff:
            rows.append(row)
            cols.append(i)
            coeffs.append(c)
        lowers.append(lb)
        uppers.append(ub)

    # 1. Node activation definition: sum_{r in producer[v]} x_r - y_v == 0.
    for v in values:
        add([(j, 1.0) for j in producer[v]] + [(y_idx[v], -1.0)], lb=0.0, ub=0.0)
        if not tightened and v in required:
            add([(y_idx[v], 1.0)], lb=1.0, ub=1.0)

    # 2. Sparse dependency coupling + SCC MTZ acyclicity.
    for (v, arg), used in edges.items():
        add([(j, 1.0) for j in used] + [(y_idx[arg], -1.0)], ub=0.0)
        component = labels[position[v]]
        if component == labels[position[arg]]:
            m = float(sizes[component])
            add([(j, m) for j in used] + [(rank[arg], 1.0), (rank[v], -1.0)], ub=m - 1.0)

    active_consumer_cuts = 0
    two_cycle_cuts = 0
    if tightened:
        # 3. Active-consumer valid inequality: y_v <= sum_{r using v} x_r for non-targets.
        for v in values:
            if v in required:
                continue
            add([(y_idx[v], 1.0)] + [(j, -1.0) for j in consumers[v]], ub=0.0)
            active_consumer_cuts += 1

        # 4. 2-cycle elimination cuts: sum(e_{u,v}) + sum(e_{v,u}) <= 1.
        for (u, v), used_uv in edges.items():
            if u < v and (v, u) in edges:
                used_vu = edges[v, u]
                add([(j, 1.0) for j in used_uv] + [(j, 1.0) for j in used_vu], ub=1.0)
                two_cycle_cuts += 1

    # 5. Cutoff constraint on sum_v y_v.
    add([(y_idx[v], 1.0) for v in values], ub=float(cutoff))

    n = len(lb_vec)
    matrix = csc_matrix((coeffs, (rows, cols)), shape=(len(lowers), n), dtype=float)
    constraint = LinearConstraint(matrix, np.array(lowers, dtype=float), np.array(uppers, dtype=float))
    objective = np.r_[
        np.zeros(n_rules, dtype=float),
        np.ones(n_vals, dtype=float),
        np.zeros(len(rank), dtype=float),
    ]
    integer = np.r_[
        np.ones(n_rules + n_vals, dtype=np.uint8),
        np.zeros(len(rank), dtype=np.uint8),
    ]
    meta = {
        "scc_max_size": scc_max_size,
        "scc_cyclic_nodes": cyclic_nodes,
        "two_cycle_cuts": two_cycle_cuts,
        "active_consumer_cuts": active_consumer_cuts,
        "nonzeros": int(matrix.nnz),
    }
    return rules, objective, integer, Bounds(lb_vec, ub_vec), constraint, meta


def _finite_or_none(val: Any) -> float | None:
    if val is None:
        return None
    f = float(val)
    return f if math.isfinite(f) else None


def solve_formulation(
    puzzle: Any,
    pool: dict[int, Iterable[tuple[str, int, int]]],
    cutoff: int,
    seconds: float,
    formulation: str = "M2",
) -> tuple[dict[int, tuple[str, int, int]] | None, dict[str, Any]]:
    """Solve a finite producer bank MILP using formulation M0, M1, or M2.

    Returns `(graph, metrics_dict)` where `graph` is `{v: (op, a, b)}` when a
    valid witness is found and `None` otherwise.
    """
    if formulation not in FORMULATION_ALIASES:
        raise ValueError(f"Unknown formulation {formulation!r}; expected one of M0, M1, M2")
    code = FORMULATION_ALIASES[formulation]
    form_name = f"{code}:{FORMULATION_NAMES[code]}"

    wall_start = perf_counter()
    cpu_start = process_time()
    initial = set(puzzle.starting_values)
    required = set(puzzle.targets) - initial

    metrics: dict[str, Any] = {
        "formulation": form_name,
        "formulation_code": code,
        "model_type": MODEL_TYPE,
        "is_globally_complete": IS_GLOBALLY_COMPLETE,
        "warm_start_supported": WARM_START_SUPPORTED,
        "warm_start_note": WARM_START_NOTE,
        "presolve_cpu_s": 0.0,
        "solve_cpu_s": 0.0,
        "cpu_seconds": 0.0,
        "wall_seconds": 0.0,
        "variables": 0,
        "constraints": 0,
        "nonzeros": 0,
        "pool_rules_before": 0,
        "pool_rules_after": 0,
        "scc_max_size": 0,
        "scc_cyclic_nodes": 0,
        "dominated_rules_removed": 0,
        "two_cycle_cuts": 0,
        "active_consumer_cuts": 0,
        "status": "ERROR",
        "best_found_length": None,
        "lower_bound": None,
        "gap": None,
        "peak_rss": getrusage(RUSAGE_SELF).ru_maxrss,
        "valid_witness": False,
        "solver_message": None,
    }

    def _finish(
        graph: dict[int, tuple[str, int, int]] | None,
        status: str,
        message: str | None = None,
    ) -> tuple[dict[int, tuple[str, int, int]] | None, dict[str, Any]]:
        metrics["status"] = status
        if message is not None:
            metrics["solver_message"] = message
        metrics["cpu_seconds"] = process_time() - cpu_start
        metrics["wall_seconds"] = perf_counter() - wall_start
        metrics["peak_rss"] = getrusage(RUSAGE_SELF).ru_maxrss
        return graph, metrics

    if cutoff < 0:
        return _finish(None, "INFEASIBLE", "negative cutoff")

    if not required:
        metrics["best_found_length"] = 0
        metrics["lower_bound"] = 0.0
        metrics["gap"] = 0.0
        metrics["valid_witness"] = True
        return _finish({}, "OPTIMAL", "all targets are seeds")

    if seconds <= 0:
        return _finish(None, "TIME_LIMIT", "non-positive time budget")

    presolve_start = process_time()
    clean_pool = sanitize_pool(puzzle, pool)
    metrics["pool_rules_before"] = sum(len(rs) for rs in clean_pool.values())

    if cutoff < len(required):
        metrics["presolve_cpu_s"] = process_time() - presolve_start
        return _finish(None, "INFEASIBLE", f"cutoff {cutoff} < required targets {len(required)}")

    if not required.issubset(clean_pool.keys()):
        metrics["presolve_cpu_s"] = process_time() - presolve_start
        return _finish(None, "INFEASIBLE", "missing required target producer in pool")

    if code == "M0":
        rules, objective, integer, bounds, constraint, meta = build_m0_model(
            initial, puzzle.targets, clean_pool, int(cutoff)
        )
        metrics["pool_rules_after"] = len(rules)
        if not rules or not required.issubset({v for v, _ in rules}):
            metrics["presolve_cpu_s"] = process_time() - presolve_start
            metrics.update(meta)
            return _finish(None, "INFEASIBLE", "no eligible rules for all required targets")
    else:
        presolved_pool, p_stats = presolve_pool(
            initial,
            puzzle.targets,
            clean_pool,
            eliminate_dominated_seed_rules=(code == "M2"),
        )
        metrics["dominated_rules_removed"] = p_stats["dominated_rules_removed"]
        metrics["pool_rules_after"] = sum(len(rs) for rs in presolved_pool.values())
        if not presolved_pool or not required.issubset(presolved_pool.keys()):
            metrics["presolve_cpu_s"] = process_time() - presolve_start
            return _finish(None, "INFEASIBLE", "infeasible after lossless presolve")
        rules, objective, integer, bounds, constraint, meta = build_m1_or_m2_model(
            initial,
            puzzle.targets,
            presolved_pool,
            int(cutoff),
            tightened=(code == "M2"),
        )
        if not rules or not required.issubset({v for v, _ in rules}):
            metrics["presolve_cpu_s"] = process_time() - presolve_start
            metrics.update(meta)
            return _finish(None, "INFEASIBLE", "no eligible rules after presolve model build")

    metrics["presolve_cpu_s"] = process_time() - presolve_start
    metrics["variables"] = int(len(objective))
    metrics["constraints"] = int(constraint.A.shape[0])
    metrics["nonzeros"] = int(meta["nonzeros"])
    metrics["scc_max_size"] = int(meta["scc_max_size"])
    metrics["scc_cyclic_nodes"] = int(meta["scc_cyclic_nodes"])
    metrics["two_cycle_cuts"] = int(meta["two_cycle_cuts"])
    metrics["active_consumer_cuts"] = int(meta["active_consumer_cuts"])

    remaining = seconds - (process_time() - cpu_start)
    if remaining <= 0:
        return _finish(None, "TIME_LIMIT", "budget exhausted during presolve/model build")

    solve_start = process_time()
    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Unrecognized options detected")
            result = milp(
                objective,
                integrality=integer,
                bounds=bounds,
                constraints=constraint,
                options={
                    "time_limit": float(remaining),
                    "threads": 1,
                    "parallel": False,
                    "mip_rel_gap": 0.0,
                },
            )
    except Exception as exc:
        metrics["solve_cpu_s"] = process_time() - solve_start
        return _finish(None, "ERROR", f"milp exception: {exc}")

    metrics["solve_cpu_s"] = process_time() - solve_start
    metrics["solver_message"] = str(getattr(result, "message", ""))
    metrics["lower_bound"] = _finite_or_none(getattr(result, "mip_dual_bound", None))
    metrics["gap"] = _finite_or_none(getattr(result, "mip_gap", None))

    graph: dict[int, tuple[str, int, int]] | None = None
    if result.x is not None:
        candidate = {
            v: recipe
            for i, (v, recipe) in enumerate(rules)
            if result.x[i] > 0.5
        }
        ok, err = verify_dag_witness(puzzle, candidate, int(cutoff))
        if ok:
            graph = candidate
            metrics["valid_witness"] = True
            metrics["best_found_length"] = len(candidate)
        else:
            metrics["valid_witness"] = False
            return _finish(None, "ERROR", f"invalid witness extracted: {err}")

    if result.status == 0:
        if graph is None:
            return _finish(None, "ERROR", "solver reported optimal without witness")
        metrics["gap"] = 0.0
        return _finish(graph, "OPTIMAL")
    if result.status == 2:
        metrics["lower_bound"] = None
        metrics["gap"] = None
        return _finish(None, "INFEASIBLE")
    if result.status == 1:
        if graph is not None:
            return _finish(graph, "FEASIBLE_NOT_PROVEN")
        return _finish(None, "TIME_LIMIT")
    return _finish(None, "ERROR", f"unexpected scipy status {result.status}: {result.message}")
