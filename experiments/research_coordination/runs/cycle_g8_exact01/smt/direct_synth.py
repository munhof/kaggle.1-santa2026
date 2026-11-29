"""Direct Exact Arithmetic Program Synthesizer (A1) for Santa 2026 G8.

Implements a globally complete, step-by-step MILP formulation using HiGHS
(`scipy.optimize.milp`) that searches for complete valid Santa 2026 programs
of length <= K directly from `starting_values` over the full arithmetic domain
`1..value_limit`, without relying on any pre-generated producer bank.

Global completeness guarantee:
Whenever `value_limit <= max_domain` and `len(starting_values) + K <= registers`
(48 in Santa 2026), every valid Santa 2026 program of length <= K can be mapped
to a write-once program using registers `|S| .. |S| + K - 1` without eviction,
preserving all operand values and historical target coverage. Therefore:
  - SAT returns a validated shortest Santa 2026 program of length <= K.
  - UNSAT certifies that NO valid Santa 2026 program of length <= K exists
    anywhere in the full 48-register semantic space.
"""

from __future__ import annotations

import hashlib
import json
import math
import resource
import time
from typing import Any

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csc_matrix

from elf_calculator.constructors.elf_baselines import Puzzle, validate


Rule = tuple[str, int, int, int]  # (op, a, b, v)


def _peak_rss_kib() -> int:
    return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


def _hash_program(program: list[list[Any]]) -> str:
    encoded = json.dumps(program, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _enumerate_all_rules(value_limit: int) -> list[Rule]:
    """Enumerate all legal Santa 2026 arithmetic rules (op, a, b, v) on 1..value_limit.

    Justified lossless reductions:
    - `+` and `*` are commutative: enforce `a <= b` (includes `a == b`).
    - `-` and `/` are non-commutative: enumerate all valid ordered pairs `(a, b)`.
    - Skip no-op rules where `v == a` or `v == b`: since `a` and `b` must already
      be available before the step, producing `v in {a, b}` cannot add any new
      value or cover any new target.
    """
    rules: list[Rule] = []
    vlim = value_limit

    # Addition: a <= b, a + b <= vlim (always v > a, b since a, b >= 1)
    for a in range(1, vlim + 1):
        max_b = vlim - a
        if max_b < a:
            break
        for b in range(a, max_b + 1):
            rules.append(("+", a, b, a + b))

    # Multiplication: a <= b, a * b <= vlim, skip v in {a, b} (i.e. a == 1)
    for a in range(2, vlim + 1):
        max_b = vlim // a
        if max_b < a:
            break
        for b in range(a, max_b + 1):
            rules.append(("*", a, b, a * b))

    # Subtraction: a > b >= 1, v = a - b (v < a always; skip v == b only when a == 2b?
    # Wait: if v == b, b is already available, so a - b = b is a no-op!)
    for a in range(2, vlim + 1):
        for b in range(1, a):
            v = a - b
            if v != b:
                rules.append(("-", a, b, v))

    # Exact division: b >= 1, a = b * v <= vlim, skip v in {a, b}
    # (b == 1 gives v == a; a == b*b gives v == b; both are no-ops.
    # Note: a == b > 1 gives v == 1 != a, b, so a/a = 1 IS included!)
    for b in range(2, vlim + 1):
        max_v = vlim // b
        for v in range(1, max_v + 1):
            a = b * v
            if v != a and v != b:
                rules.append(("/", a, b, v))

    return rules


def _make_result(
    *,
    puzzle_id: str,
    incumbent_length: int | None,
    target_length: int,
    status: str,
    best_found_length: int | None,
    lower_bound: int | float | None,
    gap: float | None,
    variables: int,
    constraints: int,
    states_explored: int,
    cpu_seconds: float,
    wall_seconds: float,
    candidate_hash: str | None,
    validation_status: str,
    program: list[list[Any]] | None,
    certificate: dict[str, Any],
) -> dict[str, Any]:
    return {
        "puzzle_id": puzzle_id,
        "method": "A1_direct_milp",
        "model_type": "direct_step_milp_full_domain",
        "is_globally_complete": True,
        "incumbent_length": incumbent_length,
        "target_length": target_length,
        "status": status,
        "best_found_length": best_found_length,
        "lower_bound": lower_bound,
        "gap": gap,
        "variables": variables,
        "constraints": constraints,
        "states_explored": states_explored,
        "cpu_seconds": round(cpu_seconds, 6),
        "wall_seconds": round(wall_seconds, 6),
        "peak_rss": _peak_rss_kib(),
        "candidate_hash": candidate_hash,
        "validation_status": validation_status,
        "program": program,
        "certificate": certificate,
    }


def synthesize_exact(
    puzzle: Puzzle | dict[str, Any],
    max_steps: int,
    time_limit: float = 5.0,
    max_domain: int = 64,
    incumbent_length: int | None = None,
    mip_rel_gap: float = 0.0,
) -> dict[str, Any]:
    """Search for a shortest valid Santa 2026 program of length <= max_steps.

    Returns a structured dictionary containing all 18 G8 metrics plus
    `program` (when SAT) and `certificate` metadata.
    """
    t_wall0 = time.perf_counter()
    t_cpu0 = time.process_time()

    p = puzzle if isinstance(puzzle, Puzzle) else Puzzle.from_dict(puzzle)
    K = int(max_steps)

    base_cert: dict[str, Any] = {
        "model_description": (
            "Globally complete step-indexed write-once MILP over full arithmetic "
            "domain 1..value_limit with exact forward-reachability pruning."
        ),
        "domain_limit": p.value_limit,
        "max_domain": max_domain,
        "registers": p.registers,
        "starting_count": len(p.starting_values),
        "target_count": len(set(p.targets)),
        "time_limit_s": float(time_limit),
    }

    # Trivial negative step budget
    if K < 0:
        return _make_result(
            puzzle_id=p.id,
            incumbent_length=incumbent_length,
            target_length=K,
            status="UNSAT",
            best_found_length=None,
            lower_bound=0,
            gap=0.0,
            variables=0,
            constraints=0,
            states_explored=0,
            cpu_seconds=time.process_time() - t_cpu0,
            wall_seconds=time.perf_counter() - t_wall0,
            candidate_hash=None,
            validation_status="NOT_APPLICABLE",
            program=None,
            certificate={**base_cert, "reason": "NEGATIVE_MAX_STEPS", "solver_status": None, "solver_message": "K < 0"},
        )

    start_set = set(p.starting_values)
    target_set = set(p.targets)
    uncovered = target_set - start_set
    base_cert["uncovered_targets"] = sorted(uncovered)

    # Impossible targets outside 1..value_limit
    if any(t < 1 or t > p.value_limit for t in uncovered):
        return _make_result(
            puzzle_id=p.id,
            incumbent_length=incumbent_length,
            target_length=K,
            status="UNSAT",
            best_found_length=None,
            lower_bound=None,
            gap=0.0,
            variables=0,
            constraints=0,
            states_explored=0,
            cpu_seconds=time.process_time() - t_cpu0,
            wall_seconds=time.perf_counter() - t_wall0,
            candidate_hash=None,
            validation_status="NOT_APPLICABLE",
            program=None,
            certificate={
                **base_cert,
                "reason": "TARGET_OUT_OF_DOMAIN",
                "solver_status": None,
                "solver_message": "Target outside 1..value_limit",
            },
        )

    # Trivial 0-step SAT when all targets are already in starting_values
    if not uncovered:
        prog: list[list[Any]] = []
        validate(p, prog)
        return _make_result(
            puzzle_id=p.id,
            incumbent_length=incumbent_length,
            target_length=K,
            status="SAT",
            best_found_length=0,
            lower_bound=0,
            gap=0.0,
            variables=0,
            constraints=0,
            states_explored=0,
            cpu_seconds=time.process_time() - t_cpu0,
            wall_seconds=time.perf_counter() - t_wall0,
            candidate_hash=_hash_program(prog),
            validation_status="VALID",
            program=prog,
            certificate={
                **base_cert,
                "reason": "ALL_TARGETS_IN_START",
                "solver_status": 0,
                "solver_message": "All targets already present in starting_values",
            },
        )

    # Global completeness preconditions: NEVER silently restrict the domain or registers
    if p.value_limit > max_domain:
        return _make_result(
            puzzle_id=p.id,
            incumbent_length=incumbent_length,
            target_length=K,
            status="UNKNOWN",
            best_found_length=None,
            lower_bound=None,
            gap=None,
            variables=0,
            constraints=0,
            states_explored=0,
            cpu_seconds=time.process_time() - t_cpu0,
            wall_seconds=time.perf_counter() - t_wall0,
            candidate_hash=None,
            validation_status="NOT_APPLICABLE",
            program=None,
            certificate={
                **base_cert,
                "reason": "DOMAIN_TOO_LARGE",
                "solver_status": None,
                "solver_message": f"value_limit={p.value_limit} exceeds max_domain={max_domain}",
            },
        )

    if len(p.starting_values) + K > p.registers:
        return _make_result(
            puzzle_id=p.id,
            incumbent_length=incumbent_length,
            target_length=K,
            status="UNKNOWN",
            best_found_length=None,
            lower_bound=None,
            gap=None,
            variables=0,
            constraints=0,
            states_explored=0,
            cpu_seconds=time.process_time() - t_cpu0,
            wall_seconds=time.perf_counter() - t_wall0,
            candidate_hash=None,
            validation_status="NOT_APPLICABLE",
            program=None,
            certificate={
                **base_cert,
                "reason": "REGISTER_LIMIT_EXCEEDED",
                "solver_status": None,
                "solver_message": (
                    f"len(starting_values) + max_steps = {len(p.starting_values) + K} > {p.registers}"
                ),
            },
        )

    # Lower bound from number of uncovered distinct targets (each step produces at most 1 value)
    if len(uncovered) > K:
        return _make_result(
            puzzle_id=p.id,
            incumbent_length=incumbent_length,
            target_length=K,
            status="UNSAT",
            best_found_length=None,
            lower_bound=len(uncovered),
            gap=0.0,
            variables=0,
            constraints=0,
            states_explored=0,
            cpu_seconds=time.process_time() - t_cpu0,
            wall_seconds=time.perf_counter() - t_wall0,
            candidate_hash=None,
            validation_status="NOT_APPLICABLE",
            program=None,
            certificate={
                **base_cert,
                "reason": "TARGET_COUNT_UNSAT",
                "solver_status": 2,
                "solver_message": f"Need at least {len(uncovered)} steps for {len(uncovered)} uncovered targets, K={K}",
            },
        )

    # Enumerate all legal rules on 1..value_limit
    all_rules = _enumerate_all_rules(p.value_limit)

    # Exact forward reachability sets R_0, R_1, ..., R_K (100% lossless)
    reachable: list[set[int]] = [set(start_set)]
    rules_by_step: list[list[Rule]] = [[]]  # 1-indexed: rules_by_step[t] for t = 1..K

    for t in range(1, K + 1):
        prev_r = reachable[t - 1]
        is_last = t == K
        step_rules: list[Rule] = []
        next_r = set(prev_r)
        for rule in all_rules:
            _, a, b, v = rule
            if a in prev_r and b in prev_r and v not in start_set:
                if is_last and v not in uncovered:
                    continue
                step_rules.append(rule)
                next_r.add(v)
        rules_by_step.append(step_rules)
        reachable.append(next_r)

    base_cert["forward_reachable_sizes"] = [len(r) for r in reachable]
    base_cert["rules_per_step"] = [len(rules_by_step[t]) for t in range(1, K + 1)]

    # Exact forward-reachability UNSAT check
    missing_after_k = sorted(uncovered - reachable[K])
    if missing_after_k:
        return _make_result(
            puzzle_id=p.id,
            incumbent_length=incumbent_length,
            target_length=K,
            status="UNSAT",
            best_found_length=None,
            lower_bound=K + 1,
            gap=0.0,
            variables=0,
            constraints=0,
            states_explored=0,
            cpu_seconds=time.process_time() - t_cpu0,
            wall_seconds=time.perf_counter() - t_wall0,
            candidate_hash=None,
            validation_status="NOT_APPLICABLE",
            program=None,
            certificate={
                **base_cert,
                "reason": "FORWARD_REACHABILITY_UNSAT",
                "missing_targets_at_K": missing_after_k,
                "solver_status": 2,
                "solver_message": f"Targets {missing_after_k} unreachable within {K} steps",
            },
        )

    # Build MILP variables:
    # 1) use[t, idx] for t = 1..K, idx = 0..len(rules_by_step[t])-1
    # 2) avail[t, v] for t = 1..K-1, v in reachable[t] - start_set
    use_var: dict[tuple[int, int], int] = {}
    avail_var: dict[tuple[int, int], int] = {}
    var_count = 0

    for t in range(1, K + 1):
        for idx in range(len(rules_by_step[t])):
            use_var[(t, idx)] = var_count
            var_count += 1

    num_use_vars = var_count

    for t in range(1, K):
        for v in sorted(reachable[t] - start_set):
            avail_var[(t, v)] = var_count
            var_count += 1

    # Objective: minimize sum_{t, r} use[t, r]
    c = np.zeros(var_count, dtype=np.float64)
    c[:num_use_vars] = 1.0

    # Sparse constraint builder (COO -> CSC)
    rows: list[int] = []
    cols: list[int] = []
    vals: list[float] = []
    lbs: list[float] = []
    ubs: list[float] = []
    row_idx = 0

    def add_row(terms: list[tuple[int, float]], lb: float, ub: float) -> None:
        nonlocal row_idx
        for col, coeff in terms:
            rows.append(row_idx)
            cols.append(col)
            vals.append(coeff)
        lbs.append(lb)
        ubs.append(ub)
        row_idx += 1

    # (1) At most one rule executed per step t = 1..K
    c_step_limit = 0
    for t in range(1, K + 1):
        if rules_by_step[t]:
            add_row([(use_var[(t, idx)], 1.0) for idx in range(len(rules_by_step[t]))], -np.inf, 1.0)
            c_step_limit += 1

    # (2) Lossless idle-step symmetry breaking: sum use[t+1] <= sum use[t] for t = 1..K-1
    c_idle_order = 0
    for t in range(1, K):
        terms = [(use_var[(t + 1, idx)], 1.0) for idx in range(len(rules_by_step[t + 1]))]
        terms.extend((use_var[(t, idx)], -1.0) for idx in range(len(rules_by_step[t])))
        if terms:
            add_row(terms, -np.inf, 0.0)
            c_idle_order += 1

    # (3) Aggregated operand availability constraints for t = 2..K, a in R_{t-1} - start_set
    c_operand = 0
    for t in range(2, K + 1):
        by_operand: dict[int, list[int]] = {}
        for idx, (_, a, b, _) in enumerate(rules_by_step[t]):
            if a not in start_set:
                by_operand.setdefault(a, []).append(idx)
            if b not in start_set and b != a:
                by_operand.setdefault(b, []).append(idx)
        for a, rule_indices in by_operand.items():
            terms = [(use_var[(t, idx)], 1.0) for idx in rule_indices]
            terms.append((avail_var[(t - 1, a)], -1.0))
            add_row(terms, -np.inf, 0.0)
            c_operand += 1

    # (4) Availability transitions for t = 1..K-1, v in R_t - start_set
    c_avail_ub = 0
    c_avail_lb = 0
    for t in range(1, K):
        producers_by_v: dict[int, list[int]] = {}
        for idx, (_, _, _, v) in enumerate(rules_by_step[t]):
            producers_by_v.setdefault(v, []).append(idx)
        for v in sorted(reachable[t] - start_set):
            av_cur = avail_var[(t, v)]
            has_prev = t > 1 and (t - 1, v) in avail_var
            # Upper bound: avail[t, v] - avail[t-1, v] - sum_{r prod v} use[t, r] <= 0
            terms = [(av_cur, 1.0)]
            if has_prev:
                terms.append((avail_var[(t - 1, v)], -1.0))
            for idx in producers_by_v.get(v, ()):
                terms.append((use_var[(t, idx)], -1.0))
            add_row(terms, -np.inf, 0.0)
            c_avail_ub += 1

            # Lower bound (monotonicity): avail[t, v] - avail[t-1, v] >= 0
            if has_prev:
                add_row([(av_cur, 1.0), (avail_var[(t - 1, v)], -1.0)], 0.0, np.inf)
                c_avail_lb += 1

    # (5) Target coverage at t = K: for each v in uncovered,
    #     avail[K-1, v] + sum_{r in rules[K], prod=v} use[K, r] >= 1
    c_target = 0
    last_producers: dict[int, list[int]] = {}
    for idx, (_, _, _, v) in enumerate(rules_by_step[K]):
        last_producers.setdefault(v, []).append(idx)
    for v in sorted(uncovered):
        terms: list[tuple[int, float]] = []
        if K > 1 and (K - 1, v) in avail_var:
            terms.append((avail_var[(K - 1, v)], 1.0))
        for idx in last_producers.get(v, ()):
            terms.append((use_var[(K, idx)], 1.0))
        add_row(terms, 1.0, np.inf)
        c_target += 1

    A = csc_matrix((vals, (rows, cols)), shape=(row_idx, var_count), dtype=np.float64)
    constraints = LinearConstraint(A, np.array(lbs, dtype=np.float64), np.array(ubs, dtype=np.float64))
    integrality = np.ones(var_count, dtype=np.int8)
    bounds = Bounds(np.zeros(var_count, dtype=np.float64), np.ones(var_count, dtype=np.float64))

    res = milp(
        c=c,
        integrality=integrality,
        bounds=bounds,
        constraints=constraints,
        options={
            "time_limit": float(time_limit),
            "mip_rel_gap": float(mip_rel_gap),
            "presolve": True,
            "disp": False,
        },
    )

    cpu_elapsed = time.process_time() - t_cpu0
    wall_elapsed = time.perf_counter() - t_wall0

    states_explored = int(getattr(res, "mip_node_count", 0) or 0)
    dual_bound_raw = getattr(res, "mip_dual_bound", None)
    mip_gap_raw = getattr(res, "mip_gap", None)

    cert = {
        **base_cert,
        "constraints_summary": {
            "step_limit": c_step_limit,
            "idle_order": c_idle_order,
            "operand_availability": c_operand,
            "availability_ub": c_avail_ub,
            "availability_lb": c_avail_lb,
            "target_coverage": c_target,
            "total": row_idx,
        },
        "solver_status": int(res.status),
        "solver_message": str(res.message),
    }

    # Case 1: Feasible or optimal solution found
    if res.x is not None and res.status in (0, 1):
        reg_of: dict[int, int] = {}
        for idx, val in enumerate(p.starting_values):
            if val not in reg_of:
                reg_of[val] = idx
        next_reg = len(p.starting_values)
        program: list[list[Any]] = []

        for t in range(1, K + 1):
            chosen_rule: Rule | None = None
            for idx, rule in enumerate(rules_by_step[t]):
                if res.x[use_var[(t, idx)]] > 0.5:
                    chosen_rule = rule
                    break
            if chosen_rule is None:
                continue
            op, a, b, v = chosen_rule
            program.append([op, reg_of[a], reg_of[b], next_reg])
            if v not in reg_of:
                reg_of[v] = next_reg
            next_reg += 1

        validate(p, program)
        best_len = len(program)

        if res.status == 0:
            lb_val: int | float | None = best_len
            gap_val: float | None = 0.0
            cert["reason"] = "OPTIMAL"
        else:
            if dual_bound_raw is not None and math.isfinite(float(dual_bound_raw)):
                lb_val = max(len(uncovered), int(math.ceil(float(dual_bound_raw) - 1e-6)))
            else:
                lb_val = len(uncovered)
            gap_val = float(mip_gap_raw) if (mip_gap_raw is not None and math.isfinite(float(mip_gap_raw))) else None
            cert["reason"] = "FEASIBLE_TIME_LIMIT"

        return _make_result(
            puzzle_id=p.id,
            incumbent_length=incumbent_length,
            target_length=K,
            status="SAT",
            best_found_length=best_len,
            lower_bound=lb_val,
            gap=gap_val,
            variables=var_count,
            constraints=row_idx,
            states_explored=states_explored,
            cpu_seconds=cpu_elapsed,
            wall_seconds=wall_elapsed,
            candidate_hash=_hash_program(program),
            validation_status="VALID",
            program=program,
            certificate=cert,
        )

    # Case 2: Proven infeasible -> global UNSAT for length <= K
    if res.status == 2:
        cert["reason"] = "INFEASIBLE"
        return _make_result(
            puzzle_id=p.id,
            incumbent_length=incumbent_length,
            target_length=K,
            status="UNSAT",
            best_found_length=None,
            lower_bound=K + 1,
            gap=0.0,
            variables=var_count,
            constraints=row_idx,
            states_explored=states_explored,
            cpu_seconds=cpu_elapsed,
            wall_seconds=wall_elapsed,
            candidate_hash=None,
            validation_status="NOT_APPLICABLE",
            program=None,
            certificate=cert,
        )

    # Case 3: Time/iteration limit without incumbent
    if res.status == 1:
        cert["reason"] = "TIME_LIMIT"
        lb_val = None
        if dual_bound_raw is not None and math.isfinite(float(dual_bound_raw)):
            lb_val = max(len(uncovered), int(math.ceil(float(dual_bound_raw) - 1e-6)))
        return _make_result(
            puzzle_id=p.id,
            incumbent_length=incumbent_length,
            target_length=K,
            status="TIME_LIMIT",
            best_found_length=None,
            lower_bound=lb_val,
            gap=None,
            variables=var_count,
            constraints=row_idx,
            states_explored=states_explored,
            cpu_seconds=cpu_elapsed,
            wall_seconds=wall_elapsed,
            candidate_hash=None,
            validation_status="NOT_APPLICABLE",
            program=None,
            certificate=cert,
        )

    # Case 4: Any other solver status
    cert["reason"] = "SOLVER_UNKNOWN"
    return _make_result(
        puzzle_id=p.id,
        incumbent_length=incumbent_length,
        target_length=K,
        status="UNKNOWN",
        best_found_length=None,
        lower_bound=None,
        gap=None,
        variables=var_count,
        constraints=row_idx,
        states_explored=states_explored,
        cpu_seconds=cpu_elapsed,
        wall_seconds=wall_elapsed,
        candidate_hash=None,
        validation_status="NOT_APPLICABLE",
        program=None,
        certificate=cert,
    )
