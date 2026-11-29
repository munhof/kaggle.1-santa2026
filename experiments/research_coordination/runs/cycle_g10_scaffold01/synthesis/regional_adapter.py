"""Zero-duplication exact regional synthesis adapter for Santa 2026 G10.

Reuses the immutable G8/G9 native C++20 regional synthesizer from
`cycle_g9_regional01/regional_synthesis/solver.py` while enforcing independent
exact arithmetic verification, progressive budget ladders (R1/R2/R3),
checkpoint resumption, and uniform per-contract telemetry.
"""

from __future__ import annotations

from math import isfinite
from typing import Any, Mapping, Sequence

from experiments.research_coordination.runs.cycle_g9_regional01.regional_synthesis.solver import (
    solve as _solve_g9,
    solve_g8 as _solve_g8,
)

BUDGET_LADDER: dict[str, float] = {
    "R1": 0.25,
    "R2": 1.0,
    "R3": 5.0,
}

# Supported regional contract strategies:
# - S0: original extracted convex region
# - S1: 1-hop expanded region
# - S2: multi-output joint synthesis
# - S3: topological reordering (naturally permitted by exact value-set synthesis
#       as long as the grafted global DAG remains acyclic)
STRATEGIES: tuple[str, ...] = ("S0", "S1", "S2", "S3")
ENGINE_MODES: tuple[str, ...] = ("g8", "g9")
VALID_OPS: tuple[str, ...] = ("+", "-", "*", "/")


def _is_strict_int(value: Any) -> bool:
    return type(value) is int


def _extract_value_limit(puzzle: Any) -> int:
    if isinstance(puzzle, Mapping):
        limit = puzzle.get("value_limit")
    else:
        limit = getattr(puzzle, "value_limit", None)
    if not _is_strict_int(limit) or limit < 1:
        raise ValueError(f"Invalid puzzle value_limit: {limit!r}")
    return limit


def _extract_puzzle_id(puzzle: Any) -> str | None:
    if isinstance(puzzle, Mapping):
        return puzzle.get("id")
    return getattr(puzzle, "id", None)


def _checked_op(op: str, a: int, b: int, value_limit: int) -> int:
    if op == "+":
        result = a + b
    elif op == "-":
        if a <= b:
            raise ValueError(f"Non-positive subtraction: {a} - {b}")
        result = a - b
    elif op == "*":
        result = a * b
    elif op == "/":
        if b <= 0 or a % b != 0:
            raise ValueError(f"Inexact division: {a} / {b}")
        result = a // b
    else:
        raise ValueError(f"Unsupported operation: {op!r}")
    if not (1 <= result <= value_limit):
        raise ValueError(f"Arithmetic result {result} outside [1, {value_limit}]")
    return result


def verify_regional_path(
    inputs: Sequence[int],
    outputs: Sequence[int],
    value_limit: int,
    path: Sequence[Sequence[Any]],
    *,
    max_steps: int | None = None,
) -> list[list[Any]]:
    """Independently verify a regional synthesis path under exact Elf rules.

    Checks:
    - Exact integer arithmetic (+, -, *, / with strictly positive subtraction
      and exact remainder-free division).
    - All inputs, outputs, operands, and produced values satisfy 1 <= v <= value_limit.
    - No free constants: every operand must be in `inputs` or previously produced in `path`.
    - No redundant re-production of an already known value.
    - All `outputs` are covered.
    - `len(path) <= max_steps` when `max_steps` is provided.
    """
    if not _is_strict_int(value_limit) or value_limit < 1:
        raise ValueError(f"Invalid value_limit: {value_limit!r}")
    input_list = list(inputs)
    output_list = list(outputs)
    for label, values in (("input", input_list), ("output", output_list)):
        for value in values:
            if not _is_strict_int(value) or not (1 <= value <= value_limit):
                raise ValueError(f"Contract {label} {value!r} outside [1, {value_limit}]")

    if path is None or isinstance(path, (str, bytes)):
        raise ValueError("Path must be a sequence of [value, op, a, b] steps")
    if max_steps is not None:
        if not _is_strict_int(max_steps) or max_steps < 0:
            raise ValueError(f"Invalid max_steps: {max_steps!r}")
        if len(path) > max_steps:
            raise ValueError(f"Path length {len(path)} exceeds max_steps {max_steps}")

    known = set(input_list)
    normalized: list[list[Any]] = []
    for idx, step in enumerate(path):
        if not isinstance(step, (list, tuple)) or len(step) != 4:
            raise ValueError(f"Step {idx} is not a 4-element [v, op, a, b] record")
        v, op, a, b = step
        if not (_is_strict_int(v) and _is_strict_int(a) and _is_strict_int(b)):
            raise ValueError(f"Step {idx} contains non-integer value or operand: {step!r}")
        if not (1 <= v <= value_limit and 1 <= a <= value_limit and 1 <= b <= value_limit):
            raise ValueError(f"Step {idx} value/operand outside [1, {value_limit}]: {step!r}")
        if op not in VALID_OPS:
            raise ValueError(f"Step {idx} has invalid op {op!r}")
        if a not in known or b not in known:
            raise ValueError(
                f"Step {idx} uses unavailable operand (free constant forbidden): "
                f"a={a} (known={a in known}), b={b} (known={b in known})"
            )
        if v in known:
            raise ValueError(f"Step {idx} re-produces already known value {v}")
        expected = _checked_op(op, a, b, value_limit)
        if expected != v:
            raise ValueError(
                f"Step {idx} arithmetic mismatch: {a} {op} {b} == {expected}, got {v}"
            )
        known.add(v)
        normalized.append([v, op, a, b])

    missing = sorted(set(output_list) - known)
    if missing:
        raise ValueError(f"Path fails to cover contract outputs: missing {missing}")
    return normalized


def _error_result(
    reason: str,
    *,
    engine_mode: str,
    strategy: str,
    budget_s: float,
    regional_cost_before: int | None,
    input_count: int | None,
    output_count: int | None,
    region_id: str | None,
    puzzle_id: str | None,
    cpu_seconds: float = 0.0,
    states_explored: int = 0,
    lower_bound: int | None = None,
) -> dict[str, Any]:
    strict_max_ops = (regional_cost_before - 1) if regional_cost_before is not None else None
    slack = (
        regional_cost_before - 1 - output_count
        if regional_cost_before is not None and output_count is not None
        else None
    )
    return {
        "status": "ERROR",
        "reason": reason,
        "scope": "regional_value_dag",
        "path": None,
        "lower_bound": lower_bound,
        "cpu_seconds": cpu_seconds,
        "native_cpu_seconds": 0.0,
        "setup_cpu_seconds": 0.0,
        "states_explored": states_explored,
        "forced_targets": 0,
        "tt_hits": 0,
        "checkpoint": None,
        "regional_cost_before": regional_cost_before,
        "regional_cost_after": None,
        "regional_gain": 0,
        "strict_max_ops": strict_max_ops,
        "input_count": input_count,
        "output_count": output_count,
        "slack": slack,
        "strategy": strategy,
        "engine_mode": engine_mode,
        "budget_s": budget_s,
        "region_id": region_id,
        "puzzle_id": puzzle_id,
    }


def solve_contract(
    puzzle: Any,
    contract: Mapping[str, Any],
    *,
    budget_s: float = BUDGET_LADDER["R1"],
    engine_mode: str = "g8",
    checkpoint: Mapping[str, Any] | None = None,
    strategy: str | None = None,
) -> dict[str, Any]:
    """Run exact regional synthesis on a single contract using G8/G9 native engine.

    Parameters
    ----------
    puzzle:
        Puzzle object or mapping exposing `value_limit` (and optionally `id`).
    contract:
        Mapping containing `inputs`, `outputs`, and `region_size` (and optionally
        `region_id`, `strategy`).
    budget_s:
        CPU budget in seconds (default R1 = 0.25s).
    engine_mode:
        `"g8"` (default, faster in G9 benchmarks with identical recall) or `"g9"`.
    checkpoint:
        Optional checkpoint dict returned by a previous `TIME_LIMIT` call on the
        exact same contract and engine mode.
    strategy:
        Optional strategy tag in `("S0", "S1", "S2", "S3")`. Defaults to
        `contract.get("strategy", "S0")`.
    """
    puzzle_id = _extract_puzzle_id(puzzle)
    region_id = contract.get("region_id") if isinstance(contract, Mapping) else None
    resolved_strategy = strategy if strategy is not None else (
        contract.get("strategy", "S0") if isinstance(contract, Mapping) else "S0"
    )
    raw_region_size = contract.get("region_size") if isinstance(contract, Mapping) else None
    region_size = raw_region_size if _is_strict_int(raw_region_size) else None
    raw_inputs = contract.get("inputs") if isinstance(contract, Mapping) else None
    raw_outputs = contract.get("outputs") if isinstance(contract, Mapping) else None
    input_count = len(set(raw_inputs)) if isinstance(raw_inputs, (list, tuple, set)) else None
    output_count = len(set(raw_outputs)) if isinstance(raw_outputs, (list, tuple, set)) else None

    def fail(reason: str, **extra: Any) -> dict[str, Any]:
        return _error_result(
            reason,
            engine_mode=str(engine_mode),
            strategy=str(resolved_strategy),
            budget_s=float(budget_s) if isinstance(budget_s, (int, float)) and isfinite(budget_s) else 0.0,
            regional_cost_before=region_size,
            input_count=input_count,
            output_count=output_count,
            region_id=region_id,
            puzzle_id=puzzle_id,
            **extra,
        )

    if engine_mode not in ENGINE_MODES:
        return fail(f"Unsupported engine_mode {engine_mode!r}; expected one of {ENGINE_MODES}")
    if resolved_strategy not in STRATEGIES:
        return fail(f"Unsupported strategy {resolved_strategy!r}; expected one of {STRATEGIES}")
    if isinstance(budget_s, bool) or not isinstance(budget_s, (int, float)) or not isfinite(budget_s) or budget_s < 0:
        return fail(f"Invalid budget_s: {budget_s!r}")

    try:
        value_limit = _extract_value_limit(puzzle)
    except ValueError as exc:
        return fail(str(exc))

    if not isinstance(contract, Mapping):
        return fail("Contract must be a mapping")
    if region_size is None or region_size < 1:
        return fail(f"Invalid contract region_size: {raw_region_size!r}")
    if raw_inputs is None or raw_outputs is None:
        return fail("Contract must define both 'inputs' and 'outputs'")

    inputs = list(raw_inputs)
    outputs = list(raw_outputs)
    for label, values in (("input", inputs), ("output", outputs)):
        for value in values:
            if not _is_strict_int(value) or not (1 <= value <= value_limit):
                return fail(f"Contract {label} {value!r} outside [1, {value_limit}]")

    strict_max_ops = region_size - 1
    unique_inputs = sorted(set(inputs))
    unique_outputs = sorted(set(outputs))
    slack = strict_max_ops - len(unique_outputs)

    solver_fn = _solve_g8 if engine_mode == "g8" else _solve_g9
    try:
        raw = solver_fn(
            unique_inputs,
            unique_outputs,
            value_limit,
            strict_max_ops,
            float(budget_s),
            checkpoint=checkpoint,
        )
    except Exception as exc:
        return fail(f"solver_error: {exc}")

    status = raw.get("status", "UNKNOWN")
    path = raw.get("path")
    cpu_seconds = float(raw.get("cpu_seconds", 0.0))
    states_explored = int(raw.get("states_explored", 0))
    lower_bound = raw.get("lower_bound")

    verified_path: list[list[Any]] | None = None
    regional_cost_after: int | None = None
    regional_gain = 0

    if status == "SAT":
        try:
            verified_path = verify_regional_path(
                unique_inputs,
                unique_outputs,
                value_limit,
                path,
                max_steps=strict_max_ops,
            )
        except ValueError as exc:
            return fail(
                f"path_verification_failed: {exc}",
                cpu_seconds=cpu_seconds,
                states_explored=states_explored,
                lower_bound=lower_bound,
            )
        regional_cost_after = len(verified_path)
        regional_gain = region_size - regional_cost_after

    return {
        "status": status,
        "reason": raw.get("reason", "native"),
        "scope": raw.get("scope", "regional_value_dag"),
        "path": verified_path,
        "lower_bound": lower_bound,
        "cpu_seconds": cpu_seconds,
        "native_cpu_seconds": float(raw.get("native_cpu", 0.0)),
        "setup_cpu_seconds": float(raw.get("setup_cpu", 0.0)),
        "states_explored": states_explored,
        "forced_targets": int(raw.get("forced_targets", 0)),
        "tt_hits": int(raw.get("tt_hits", 0)),
        "checkpoint": raw.get("checkpoint"),
        "regional_cost_before": region_size,
        "regional_cost_after": regional_cost_after,
        "regional_gain": regional_gain,
        "strict_max_ops": strict_max_ops,
        "input_count": len(unique_inputs),
        "output_count": len(unique_outputs),
        "slack": slack,
        "strategy": resolved_strategy,
        "engine_mode": engine_mode,
        "budget_s": float(budget_s),
        "region_id": region_id,
        "puzzle_id": puzzle_id,
    }


def solve_contract_progressive(
    puzzle: Any,
    contract: Mapping[str, Any],
    *,
    budgets: Sequence[str | float] = ("R1", "R2", "R3"),
    engine_mode: str = "g8",
    strategy: str | None = None,
    checkpoint: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run progressive budget ladder (R1 -> R2 -> R3) with checkpoint resumption."""
    if not budgets:
        raise ValueError("budgets sequence must be non-empty")

    current_checkpoint = checkpoint
    total_cpu = 0.0
    total_native_cpu = 0.0
    total_setup_cpu = 0.0
    total_states = 0
    stages: list[dict[str, Any]] = []
    last_result: dict[str, Any] | None = None

    for item in budgets:
        if isinstance(item, str):
            if item not in BUDGET_LADDER:
                raise ValueError(f"Unknown budget tier {item!r}; expected one of {tuple(BUDGET_LADDER)}")
            tier_name = item
            budget_s = BUDGET_LADDER[item]
        else:
            tier_name = f"{float(item):.3f}s"
            budget_s = float(item)

        res = solve_contract(
            puzzle,
            contract,
            budget_s=budget_s,
            engine_mode=engine_mode,
            checkpoint=current_checkpoint,
            strategy=strategy,
        )
        total_cpu += res["cpu_seconds"]
        total_native_cpu += res["native_cpu_seconds"]
        total_setup_cpu += res["setup_cpu_seconds"]
        total_states += res["states_explored"]
        stages.append(
            {
                "tier": tier_name,
                "budget_s": budget_s,
                "status": res["status"],
                "lower_bound": res["lower_bound"],
                "cpu_seconds": res["cpu_seconds"],
                "states_explored": res["states_explored"],
            }
        )
        last_result = res
        if res["status"] != "TIME_LIMIT":
            break
        current_checkpoint = res["checkpoint"]
        if current_checkpoint is None:
            break

    assert last_result is not None
    combined = dict(last_result)
    combined["cpu_seconds"] = total_cpu
    combined["native_cpu_seconds"] = total_native_cpu
    combined["setup_cpu_seconds"] = total_setup_cpu
    combined["states_explored"] = total_states
    combined["stages"] = stages
    combined["final_tier"] = stages[-1]["tier"]
    return combined
