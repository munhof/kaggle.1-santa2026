"""Independent validator and benchmark auditor for Santa 2026 Competitive Solver v2.

STRICT RULE: This module is validation- and auditing-only. It never modifies any
search algorithm, baseline CSV, puzzle dataset, or frozen frontier.
"""
from __future__ import annotations

from collections import defaultdict, deque
import csv
import hashlib
import json
from pathlib import Path
import sys
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elf_calculator.constructors.elf_baselines import (
    Puzzle,
    validate as baseline_validate,
)
from experiments.competitive_solver.validator.validate_candidate import (
    validate_portfolio,
)
from experiments.research_coordination.runs.cycle_g11_macro01.validator.validate_g11 import (
    ALLOWED_OPS,
    EXCLUDED_SOURCE,
    EXPECTED_EXCLUDED_COUNT,
    NUM_REGISTERS,
    sha256_file,
    validate_dag_independent,
    validate_program_independent,
)

DEFAULT_SOURCES_CSV = ROOT / "reports" / "public_frontier_128182" / "sources.csv"
EXPLICIT_TKM2261_BLOCKLIST = frozenset({"scored_0223", "scored_0287", "scored_0369"})


def _as_puzzle(puzzle: Puzzle | dict[str, Any]) -> Puzzle:
    if isinstance(puzzle, Puzzle):
        return puzzle
    if isinstance(puzzle, dict):
        return Puzzle.from_dict(puzzle)
    raise ValueError(f"Expected Puzzle or dict, got {type(puzzle).__name__}")


def _parse_program(program: list[list[Any]] | str) -> list[list[Any]]:
    if isinstance(program, str):
        try:
            parsed = json.loads(program)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON program: {exc}") from exc
    elif isinstance(program, list):
        parsed = program
    else:
        raise ValueError(f"Program must be a list or JSON string, got {type(program).__name__}")
    if not isinstance(parsed, list):
        raise ValueError("Program must decode to a list of instructions")
    return parsed


def _require_int_list(raw: Any, name: str) -> list[int]:
    if not isinstance(raw, (list, tuple, set, frozenset)):
        raise ValueError(f"Expected sequence or set for '{name}', got {type(raw).__name__}")
    out: list[int] = []
    for item in raw:
        if type(item) is not int:
            raise ValueError(f"Non-integer element in '{name}': {item!r}")
        out.append(item)
    return out


def extract_live_value_dag(
    puzzle: Puzzle | dict[str, Any],
    program: list[list[Any]] | str,
) -> dict[str, Any]:
    """Independently replay a 48-register program and reconstruct its live value DAG.

    Returns:
      - `program_audit`: result of `validate_program_independent`
      - `seeds`: set[int] of starting values
      - `all_producers`: dict[int, tuple[str, int, int]] (first production of each non-seed value)
      - `live_producers`: dict[int, tuple[str, int, int]] (live backward slice from targets)
      - `live_nodes`: set[int]
      - `dead_values`: set[int] (produced non-seed values not in live_nodes)
      - `duplicate_producers`: list[dict] (instructions re-producing a seed or already-produced value)
      - `instruction_count`: int
    """
    p = _as_puzzle(puzzle)
    prog_audit = validate_program_independent(p, program)
    parsed = _parse_program(program)

    # Explicit cross-check with official baseline validator.
    official = baseline_validate(p, parsed)
    if not official.get("valid") or official.get("steps") != len(parsed):
        raise ValueError(f"Official validator disagreement: {official!r}")

    seeds = set(p.starting_values)
    regs: list[int | None] = list(p.starting_values) + [None] * (
        NUM_REGISTERS - len(p.starting_values)
    )

    all_producers: dict[int, tuple[str, int, int]] = {}
    duplicate_producers: list[dict[str, Any]] = []

    for step_idx, instr in enumerate(parsed):
        op, i, j, d = instr
        a = regs[i]
        b = regs[j]
        assert a is not None and b is not None
        if op == "+":
            val = a + b
        elif op == "-":
            val = a - b
        elif op == "*":
            val = a * b
        else:
            val = a // b
        regs[d] = val

        if val in seeds:
            duplicate_producers.append(
                {"step": step_idx, "value": val, "reason": "reproduces_seed", "rule": (op, a, b)}
            )
        elif val in all_producers:
            duplicate_producers.append(
                {
                    "step": step_idx,
                    "value": val,
                    "reason": "duplicate_value_producer",
                    "rule": (op, a, b),
                    "first_rule": all_producers[val],
                }
            )
        else:
            all_producers[val] = (op, a, b)

    # Independent backward reachability from targets to compute live value DAG.
    target_set = set(p.targets)
    live_nodes: set[int] = set()
    stack = [t for t in target_set if t in all_producers]
    while stack:
        cur = stack.pop()
        if cur in live_nodes:
            continue
        live_nodes.add(cur)
        _, a, b = all_producers[cur]
        if a in all_producers and a not in live_nodes:
            stack.append(a)
        if b in all_producers and b not in live_nodes:
            stack.append(b)

    live_producers = {v: all_producers[v] for v in live_nodes}
    dead_values = set(all_producers.keys()) - live_nodes

    return {
        "program_audit": prog_audit,
        "seeds": seeds,
        "all_producers": all_producers,
        "live_producers": live_producers,
        "live_nodes": live_nodes,
        "dead_values": dead_values,
        "duplicate_producers": duplicate_producers,
        "instruction_count": len(parsed),
    }


def _compute_ancestors(
    live_producers: dict[int, tuple[str, int, int]],
    node: int,
) -> set[int]:
    """Return all proper ancestors of `node` in `live_producers`."""
    ancestors: set[int] = set()
    if node not in live_producers:
        return ancestors
    stack = list(live_producers[node][1:])
    while stack:
        cur = stack.pop()
        if cur in ancestors:
            continue
        ancestors.add(cur)
        if cur in live_producers:
            _, a, b = live_producers[cur]
            if a not in ancestors:
                stack.append(a)
            if b not in ancestors:
                stack.append(b)
    return ancestors


def _check_union_convexity(
    live_producers: dict[int, tuple[str, int, int]],
    union_set: set[int],
) -> tuple[bool, list[int]]:
    """Verify `union_set` is convex in `live_producers`.

    A subset U of a DAG is convex iff no node w outside U lies on a directed path
    from some u1 in U to some u2 in U (i.e., w is both a descendant of U and an
    ancestor of U).
    """
    # Ancestors of U (including U itself).
    anc_of_union: set[int] = set(union_set)
    stack = list(union_set)
    while stack:
        cur = stack.pop()
        if cur in live_producers:
            _, a, b = live_producers[cur]
            for parent in (a, b):
                if parent in live_producers and parent not in anc_of_union:
                    anc_of_union.add(parent)
                    stack.append(parent)

    # Descendants of U (including U itself).
    children: dict[int, list[int]] = defaultdict(list)
    for v, (_, a, b) in live_producers.items():
        if a in live_producers:
            children[a].append(v)
        if b in live_producers:
            children[b].append(v)

    desc_of_union: set[int] = set(union_set)
    stack = list(union_set)
    while stack:
        cur = stack.pop()
        for ch in children.get(cur, ()):
            if ch not in desc_of_union:
                desc_of_union.add(ch)
                stack.append(ch)

    witnesses = sorted((anc_of_union & desc_of_union) - union_set)
    return (len(witnesses) == 0, witnesses)


# ---------------------------------------------------------------------------
# 1. Coupled contract audit
# ---------------------------------------------------------------------------


def audit_coupled_contract(
    puzzle: Puzzle | dict[str, Any],
    program: list[list[Any]] | str,
    contract: dict[str, Any],
) -> dict[str, Any]:
    """Independently audit a coupled replacement contract against `program`'s live value DAG.

    Checks:
      - `region_a` and `region_b` are non-empty subsets of live nodes.
      - `union_nodes` has no duplicates, is a subset of live nodes, equals
        `sorted(set(region_a) | set(region_b))` (unless flexible boundary with
        pulled/absorbed nodes), and `original_union_cost == len(union_nodes)`
        (never double-counted).
      - Convexity: no input in `contract["inputs"]` is inside `union_nodes` or has
        an ancestor in `union_nodes`, and `union_nodes` itself is convex in the live DAG.
      - Input availability: every input is in `seeds | (live_nodes - union_nodes)`.
      - Output completeness: every target in `union_nodes` and every node in
        `union_nodes` consumed outside `union_nodes` is in `contract["outputs"]`.
    """
    p = _as_puzzle(puzzle)
    if not isinstance(contract, dict):
        raise ValueError(f"contract must be a dict, got {type(contract).__name__}")

    dag_info = extract_live_value_dag(p, program)
    seeds: set[int] = dag_info["seeds"]
    live_producers: dict[int, tuple[str, int, int]] = dag_info["live_producers"]
    live_nodes: set[int] = dag_info["live_nodes"]

    for req_key in ("region_a", "region_b", "union_nodes", "inputs", "outputs"):
        if req_key not in contract:
            raise ValueError(f"Coupled contract missing required key '{req_key}'")

    region_a_list = _require_int_list(contract["region_a"], "region_a")
    region_b_list = _require_int_list(contract["region_b"], "region_b")
    union_list = _require_int_list(contract["union_nodes"], "union_nodes")
    inputs_list = _require_int_list(contract["inputs"], "inputs")
    outputs_list = _require_int_list(contract["outputs"], "outputs")

    region_a = set(region_a_list)
    region_b = set(region_b_list)
    if not region_a:
        raise ValueError("region_a must be non-empty")
    if not region_b:
        raise ValueError("region_b must be non-empty")
    if not (region_a <= live_nodes):
        bad = sorted(region_a - live_nodes)
        raise ValueError(f"region_a contains non-live node(s): {bad[:10]}")
    if not (region_b <= live_nodes):
        bad = sorted(region_b - live_nodes)
        raise ValueError(f"region_b contains non-live node(s): {bad[:10]}")

    # Check union_nodes has no duplicates (never double-counted).
    if len(union_list) != len(set(union_list)):
        raise ValueError(
            f"union_nodes contains duplicate entries (len={len(union_list)}, unique={len(set(union_list))})"
        )
    union_set = set(union_list)
    if not union_set:
        raise ValueError("union_nodes must be non-empty")
    if not (union_set <= live_nodes):
        bad = sorted(union_set - live_nodes)
        raise ValueError(f"union_nodes contains non-live node(s): {bad[:10]}")

    base_union = region_a | region_b
    is_flexible = bool(
        contract.get("flexible") is True
        or contract.get("boundary_mode") == "flexible"
        or contract.get("pulled_nodes")
        or contract.get("absorbed_nodes")
    )

    if is_flexible:
        for extra_key in ("pulled_nodes", "absorbed_nodes"):
            if extra_key in contract and contract[extra_key] is not None:
                extra_nodes = set(_require_int_list(contract[extra_key], extra_key))
                if not (extra_nodes <= live_nodes):
                    raise ValueError(
                        f"{extra_key} contains non-live node(s): {sorted(extra_nodes - live_nodes)[:10]}"
                    )
                if not (extra_nodes <= union_set):
                    raise ValueError(
                        f"{extra_key} contains node(s) missing from union_nodes: "
                        f"{sorted(extra_nodes - union_set)[:10]}"
                    )
    else:
        expected_union = sorted(base_union)
        if sorted(union_set) != expected_union:
            raise ValueError(
                f"union_nodes must equal sorted(set(region_a) | set(region_b)): "
                f"expected {expected_union}, got {sorted(union_set)}"
            )

    if "original_union_cost" in contract and contract["original_union_cost"] is not None:
        orig_cost = contract["original_union_cost"]
        if type(orig_cost) is not int or orig_cost != len(union_set):
            raise ValueError(
                f"original_union_cost must equal len(union_nodes)={len(union_set)} "
                f"(never double-counted), got {orig_cost!r}"
            )

    # Check input availability.
    allowed_inputs = seeds | (live_nodes - union_set)
    inputs_set = set(inputs_list)
    unavailable_inputs = sorted(inputs_set - allowed_inputs)
    if unavailable_inputs:
        in_union = sorted(inputs_set & union_set)
        if in_union:
            raise ValueError(
                f"Non-convex/invalid contract: input(s) inside union_nodes: {in_union[:10]}"
            )
        raise ValueError(
            f"Contract input(s) not available in seeds | (live_nodes - union_nodes): "
            f"{unavailable_inputs[:10]}"
        )

    # Check convexity: no input is inside union_nodes or has an ancestor in union_nodes.
    for inp in sorted(inputs_set):
        if inp in union_set:
            raise ValueError(f"Convexity violation: input {inp} is inside union_nodes")
        anc = _compute_ancestors(live_producers, inp)
        bad_anc = sorted(anc & union_set)
        if bad_anc:
            raise ValueError(
                f"Convexity violation: input {inp} has ancestor(s) in union_nodes: {bad_anc[:10]}"
            )

    # Also verify convexity of union_nodes itself in the live DAG.
    is_convex, non_convex_witnesses = _check_union_convexity(live_producers, union_set)
    if not is_convex:
        raise ValueError(
            f"Convexity violation: union_nodes is not convex in live DAG; "
            f"intermediate outside node(s): {non_convex_witnesses[:10]}"
        )

    # Check output completeness.
    target_set = set(p.targets)
    consumed_outside: set[int] = set()
    for v, (_, a, b) in live_producers.items():
        if v not in union_set:
            if a in union_set:
                consumed_outside.add(a)
            if b in union_set:
                consumed_outside.add(b)
    required_outputs = (union_set & target_set) | consumed_outside

    outputs_set = set(outputs_list)
    missing_outputs = sorted(required_outputs - outputs_set)
    if missing_outputs:
        raise ValueError(
            f"Output completeness violation: missing required output(s): {missing_outputs[:10]}"
        )
    non_union_outputs = sorted(outputs_set - union_set)
    if non_union_outputs:
        raise ValueError(
            f"Contract output(s) not in union_nodes: {non_union_outputs[:10]}"
        )

    return {
        "valid": True,
        "id": p.id,
        "union_size": len(union_set),
        "original_union_cost": len(union_set),
        "region_a_size": len(region_a),
        "region_b_size": len(region_b),
        "overlap_size": len(region_a & region_b),
        "flexible": is_flexible,
        "input_count": len(inputs_set),
        "output_count": len(outputs_set),
        "required_outputs": sorted(required_outputs),
        "convex": True,
        "live_dag_size": len(live_nodes),
    }


# ---------------------------------------------------------------------------
# 2. Coupled replacement audit
# ---------------------------------------------------------------------------


def _normalize_path_step(step: Any, idx: int) -> tuple[int, str, int, int]:
    """Normalize a replacement path step into `(v, op, a, b)` with strict type checks."""
    if isinstance(step, dict):
        v = step.get("value", step.get("val", step.get("v")))
        op = step.get("op")
        a = step.get("a", step.get("lhs"))
        b = step.get("b", step.get("rhs"))
    elif isinstance(step, (tuple, list)) and len(step) == 4:
        v, op, a, b = step
    else:
        raise ValueError(f"Malformed path step at index {idx}: {step!r}")

    if type(v) is not int:
        raise ValueError(f"Path step {idx} produced value must be int, got {v!r}")
    if op not in ALLOWED_OPS:
        raise ValueError(f"Path step {idx} invalid operator: {op!r}")
    if type(a) is not int or type(b) is not int:
        raise ValueError(f"Path step {idx} operands must be int, got ({a!r}, {b!r})")
    return (v, op, a, b)


def _eval_exact_op(op: str, a: int, b: int, value_limit: int, ctx: str) -> int:
    if not (1 <= a <= value_limit) or not (1 <= b <= value_limit):
        raise ValueError(f"{ctx}: operand out of bounds [1, {value_limit}]: ({a}, {b})")
    if op == "+":
        res = a + b
    elif op == "-":
        if a <= b:
            raise ValueError(f"{ctx}: non-positive subtraction {a} - {b}")
        res = a - b
    elif op == "*":
        res = a * b
    elif op == "/":
        if b == 0 or a % b != 0:
            raise ValueError(f"{ctx}: non-exact division {a} / {b}")
        res = a // b
    else:
        raise ValueError(f"{ctx}: invalid operator {op!r}")
    if not (1 <= res <= value_limit):
        raise ValueError(f"{ctx}: result {res} out of bounds [1, {value_limit}]")
    return res


def _verify_path_acyclic(
    inputs_set: set[int],
    path_producers: dict[int, tuple[str, int, int]],
) -> None:
    """Verify strict acyclicity of `path_producers` over `inputs_set` via Kahn's algorithm."""
    known = inputs_set | set(path_producers.keys())
    adj: dict[int, set[int]] = defaultdict(set)
    indeg: dict[int, int] = {node: 0 for node in known}

    for v, (_, a, b) in path_producers.items():
        if a not in known or b not in known:
            missing = [x for x in (a, b) if x not in known]
            raise ValueError(f"Unanchored operand(s) {missing} in path producer {v}")
        for src in (a, b):
            if v not in adj[src]:
                adj[src].add(v)
                indeg[v] += 1

    queue = deque(sorted(node for node, deg in indeg.items() if deg == 0))
    visited = 0
    while queue:
        cur = queue.popleft()
        visited += 1
        for nxt in sorted(adj[cur]):
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                queue.append(nxt)

    if visited != len(known):
        raise ValueError(
            f"Cycle detected in replacement path ({visited}/{len(known)} acyclic nodes)"
        )


def audit_coupled_replacement(
    puzzle: Puzzle | dict[str, Any],
    incumbent_program: list[list[Any]] | str,
    contract: dict[str, Any],
    path: list[Any] | tuple[Any, ...] | dict[int, Any],
    candidate_program: list[list[Any]] | str | None = None,
) -> dict[str, Any]:
    """Independently audit a coupled replacement `path` (and optional `candidate_program`).

    Checks:
      - Contract validity via `audit_coupled_contract`.
      - Exact integer arithmetic of every step in `path` (types are `int`,
        `1 <= v <= value_limit`, op in `+-*/`, `a > b` for `-`, `a % b == 0` for `/`,
        operands in `contract["inputs"]` or earlier steps, no free constants,
        acyclicity, all `contract["outputs"]` covered).
      - Independent grafting of `path` onto the surviving live DAG, checking
        acyclicity and 100% target coverage, computing exact `global_dag_before`
        and `global_dag_after`.
      - If `candidate_program` is provided: cross-checks via BOTH
        `validate_program_independent` and `elf_baselines.validate`, verifies
        non-regression (`len(candidate_program) <= len(incumbent_program)`), and
        reports exact physical costs.
    """
    p = _as_puzzle(puzzle)
    contract_audit = audit_coupled_contract(p, incumbent_program, contract)
    dag_info = extract_live_value_dag(p, incumbent_program)
    seeds: set[int] = dag_info["seeds"]
    live_producers: dict[int, tuple[str, int, int]] = dag_info["live_producers"]
    live_nodes: set[int] = dag_info["live_nodes"]

    union_set = set(_require_int_list(contract["union_nodes"], "union_nodes"))
    inputs_set = set(_require_int_list(contract["inputs"], "inputs"))
    outputs_set = set(_require_int_list(contract["outputs"], "outputs"))

    path_producers: dict[int, tuple[str, int, int]] = {}
    if isinstance(path, dict):
        for raw_v, rule in path.items():
            if type(raw_v) is not int:
                raise ValueError(f"Path dict key must be int, got {raw_v!r}")
            if not isinstance(rule, (tuple, list)) or len(rule) != 3:
                raise ValueError(f"Malformed path rule for {raw_v}: {rule!r}")
            op, a, b = rule
            v, op, a, b = _normalize_path_step((raw_v, op, a, b), 0)
            if v in seeds:
                raise ValueError(f"Path cannot redefine starting value {v}")
            if v in inputs_set:
                raise ValueError(f"Path cannot redefine contract input {v}")
            expected = _eval_exact_op(op, a, b, p.value_limit, f"Path producer {v}")
            if expected != v:
                raise ValueError(
                    f"Path arithmetic mismatch for {v}: {a} {op} {b} = {expected} != {v}"
                )
            path_producers[v] = (op, a, b)

        known_path = inputs_set | set(path_producers.keys())
        for v, (_, a, b) in path_producers.items():
            if a not in known_path or b not in known_path:
                missing = [x for x in (a, b) if x not in known_path]
                raise ValueError(
                    f"Free/unanchored constant(s) {missing} used in path producer {v}"
                )
        _verify_path_acyclic(inputs_set, path_producers)
        path_len = len(path_producers)
    elif isinstance(path, (list, tuple)):
        available = set(inputs_set)
        for idx, raw_step in enumerate(path):
            v, op, a, b = _normalize_path_step(raw_step, idx)
            if not (1 <= v <= p.value_limit):
                raise ValueError(
                    f"Path step {idx} value out of bounds [1, {p.value_limit}]: {v}"
                )
            if v in seeds:
                raise ValueError(f"Path step {idx} cannot redefine starting value {v}")
            if v in path_producers:
                raise ValueError(f"Path step {idx} duplicates produced value {v}")
            if a not in available or b not in available:
                missing = [x for x in (a, b) if x not in available]
                raise ValueError(
                    f"Path step {idx} uses free/unavailable operand(s) {missing} "
                    f"(must be in contract inputs or earlier path steps)"
                )
            expected = _eval_exact_op(op, a, b, p.value_limit, f"Path step {idx}")
            if expected != v:
                raise ValueError(
                    f"Path step {idx} arithmetic mismatch: {a} {op} {b} = {expected} != {v}"
                )
            path_producers[v] = (op, a, b)
            available.add(v)
        _verify_path_acyclic(inputs_set, path_producers)
        path_len = len(path)
    else:
        raise ValueError(f"path must be a list, tuple, or dict, got {type(path).__name__}")

    # Verify all contract outputs are covered by inputs | path_producers.
    covered_by_path = inputs_set | set(path_producers.keys())
    missing_outputs = sorted(outputs_set - covered_by_path)
    if missing_outputs:
        raise ValueError(
            f"Replacement path does not cover required contract output(s): {missing_outputs[:10]}"
        )

    # Independently graft path onto surviving live DAG.
    surviving = {v: rule for v, rule in live_producers.items() if v not in union_set}
    grafted = dict(surviving)
    for v, rule in path_producers.items():
        grafted[v] = rule

    grafted_audit = validate_dag_independent(p, grafted)

    global_dag_before = len(live_nodes)
    global_dag_after = grafted_audit["live_dag_size"]

    result: dict[str, Any] = {
        "valid": True,
        "id": p.id,
        "contract_audit": contract_audit,
        "path_steps": path_len,
        "original_union_cost": len(union_set),
        "local_saving": len(union_set) - path_len,
        "global_dag_before": global_dag_before,
        "global_dag_after": global_dag_after,
        "global_dag_saved": global_dag_before - global_dag_after,
        "grafted_dag_valid": True,
    }

    if candidate_program is not None:
        inc_parsed = _parse_program(incumbent_program)
        cand_parsed = _parse_program(candidate_program)

        cand_indep = validate_program_independent(p, candidate_program)
        cand_official = baseline_validate(p, cand_parsed)
        if (
            not cand_official.get("valid")
            or cand_official.get("steps") != len(cand_parsed)
            or cand_indep.get("steps") != len(cand_parsed)
        ):
            raise ValueError(
                f"Candidate program independent/official replay disagreement: "
                f"indep={cand_indep!r}, official={cand_official!r}"
            )

        phys_before = len(inc_parsed)
        phys_after = len(cand_parsed)
        if phys_after > phys_before:
            raise ValueError(
                f"Physical regression detected: candidate ({phys_after}) > incumbent ({phys_before})"
            )

        result.update(
            {
                "candidate_validated": True,
                "physical_before": phys_before,
                "physical_after": phys_after,
                "physical_saved": phys_before - phys_after,
                "candidate_sha256": cand_indep["sha256"],
            }
        )

    return result


# ---------------------------------------------------------------------------
# 3. B0 Coupled Improvements Benchmark case audit
# ---------------------------------------------------------------------------


def _build_induced_coupled_contract(
    puzzle: Puzzle,
    live_producers: dict[int, tuple[str, int, int]],
    region_a: Iterable[int],
    region_b: Iterable[int],
) -> dict[str, Any]:
    ra = sorted(set(region_a))
    rb = sorted(set(region_b))
    union_set = set(ra) | set(rb)
    union_nodes = sorted(union_set)

    inputs_set: set[int] = set()
    for u in union_nodes:
        if u in live_producers:
            _, a, b = live_producers[u]
            if a not in union_set:
                inputs_set.add(a)
            if b not in union_set:
                inputs_set.add(b)

    target_set = set(puzzle.targets)
    consumed_outside: set[int] = set()
    for v, (_, a, b) in live_producers.items():
        if v not in union_set:
            if a in union_set:
                consumed_outside.add(a)
            if b in union_set:
                consumed_outside.add(b)
    outputs_nodes = sorted((union_set & target_set) | consumed_outside)

    return {
        "region_a": ra,
        "region_b": rb,
        "union_nodes": union_nodes,
        "original_union_cost": len(union_nodes),
        "inputs": sorted(inputs_set),
        "outputs": outputs_nodes,
    }


def audit_benchmark_case(case: dict[str, Any]) -> dict[str, Any]:
    """Independently audit a B0 Coupled Improvements Benchmark case.

    Required keys in `case`:
      `puzzle`, `incumbent_program`, `witness_program`, `region_a`, `region_b`, `split`.

    Verifies:
      - Both `incumbent_program` and `witness_program` are valid via independent +
        official replay.
      - Physical difference `1 <= len(incumbent_program) - len(witness_program) <= 5`.
      - Structural difference `len(live_dag(witness)) < len(live_dag(incumbent))`
        (not purely a scheduling degradation).
      - Incumbent has ZERO dead instructions (`len(incumbent_program) == len(live_dag(incumbent))`).
      - Incumbent has NO trivial duplicate producers.
      - `region_a` and `region_b` form a valid coupled contract.
    """
    if not isinstance(case, dict):
        raise ValueError(f"Benchmark case must be a dict, got {type(case).__name__}")

    for req_key in ("puzzle", "incumbent_program", "witness_program", "region_a", "region_b", "split"):
        if req_key not in case:
            raise ValueError(f"Benchmark case missing required key '{req_key}'")

    split = case["split"]
    if not isinstance(split, str) or not split.strip():
        raise ValueError(f"Benchmark case 'split' must be a non-empty string, got {split!r}")

    p = _as_puzzle(case["puzzle"])
    inc_prog = case["incumbent_program"]
    wit_prog = case["witness_program"]

    # Independent + official replay and live value DAG reconstruction.
    inc_dag = extract_live_value_dag(p, inc_prog)
    wit_dag = extract_live_value_dag(p, wit_prog)

    inc_steps = inc_dag["instruction_count"]
    wit_steps = wit_dag["instruction_count"]
    phys_diff = inc_steps - wit_steps
    if not (1 <= phys_diff <= 5):
        raise ValueError(
            f"Benchmark case physical difference must be in [1, 5], got {phys_diff} "
            f"(incumbent={inc_steps}, witness={wit_steps})"
        )

    inc_live_size = len(inc_dag["live_nodes"])
    wit_live_size = len(wit_dag["live_nodes"])
    if not (wit_live_size < inc_live_size):
        raise ValueError(
            f"Benchmark case lacks strict structural DAG improvement "
            f"(witness live DAG={wit_live_size}, incumbent live DAG={inc_live_size})"
        )

    if inc_dag["duplicate_producers"]:
        raise ValueError(
            f"Benchmark incumbent has {len(inc_dag['duplicate_producers'])} duplicate producer(s): "
            f"{inc_dag['duplicate_producers'][:3]}"
        )

    if inc_steps != inc_live_size:
        raise ValueError(
            f"Benchmark incumbent has dead instructions: "
            f"len(incumbent_program)={inc_steps} != len(live_dag)={inc_live_size} "
            f"(dead_values={sorted(inc_dag['dead_values'])[:10]})"
        )

    region_a = _require_int_list(case["region_a"], "region_a")
    region_b = _require_int_list(case["region_b"], "region_b")

    if "contract" in case and case["contract"] is not None:
        contract = case["contract"]
        if not isinstance(contract, dict):
            raise ValueError("Benchmark case 'contract' must be a dict")
        if set(_require_int_list(contract.get("region_a", []), "contract.region_a")) != set(region_a):
            raise ValueError("Benchmark case contract.region_a does not match case.region_a")
        if set(_require_int_list(contract.get("region_b", []), "contract.region_b")) != set(region_b):
            raise ValueError("Benchmark case contract.region_b does not match case.region_b")
    else:
        contract = _build_induced_coupled_contract(
            p, inc_dag["live_producers"], region_a, region_b
        )

    contract_audit = audit_coupled_contract(p, inc_prog, contract)

    return {
        "valid": True,
        "id": p.id,
        "split": split,
        "incumbent_steps": inc_steps,
        "witness_steps": wit_steps,
        "physical_diff": phys_diff,
        "incumbent_live_dag": inc_live_size,
        "witness_live_dag": wit_live_size,
        "structural_diff": inc_live_size - wit_live_size,
        "incumbent_dead_instructions": 0,
        "incumbent_duplicate_producers": 0,
        "contract_audit": contract_audit,
    }


# ---------------------------------------------------------------------------
# 4. Provenance and full portfolio audit
# ---------------------------------------------------------------------------


def _load_excluded_ids(sources_path: str | Path | None) -> tuple[set[str], Path | None]:
    excluded = set(EXPLICIT_TKM2261_BLOCKLIST)
    resolved_sources: Path | None = None

    if sources_path is not None:
        p = Path(sources_path)
        if not p.is_file():
            raise ValueError(f"sources_path not found: {p}")
        resolved_sources = p.resolve()
    elif DEFAULT_SOURCES_CSV.is_file():
        resolved_sources = DEFAULT_SOURCES_CSV.resolve()

    if resolved_sources is not None:
        with resolved_sources.open(newline="", encoding="utf-8") as fp:
            rows = list(csv.DictReader(fp))
        from_csv = {row["id"] for row in rows if row.get("source") == EXCLUDED_SOURCE}
        if len(from_csv) != EXPECTED_EXCLUDED_COUNT:
            raise ValueError(
                f"Expected {EXPECTED_EXCLUDED_COUNT} {EXCLUDED_SOURCE} IDs in {resolved_sources}, "
                f"found {len(from_csv)}"
            )
        excluded |= from_csv

    return excluded, resolved_sources


def _load_portfolio_lengths(path: Path) -> dict[str, int]:
    lengths: dict[str, int] = {}
    with path.open(newline="", encoding="utf-8") as fp:
        reader = csv.DictReader(fp)
        if reader.fieldnames != ["id", "program"]:
            raise ValueError(f"Unexpected CSV header in {path}: {reader.fieldnames}")
        for row in reader:
            pid = row["id"]
            if pid in lengths:
                raise ValueError(f"Duplicate puzzle ID in {path}: {pid}")
            prog = json.loads(row["program"])
            if not isinstance(prog, list):
                raise ValueError(f"Program for {pid} in {path} is not a JSON list")
            lengths[pid] = len(prog)
    return lengths


def audit_provenance_and_portfolio(
    puzzles_path: str | Path,
    baseline_path: str | Path,
    candidate_path: str | Path,
    sources_path: str | Path | None = None,
) -> dict[str, Any]:
    """Audit provenance (zero tkm2261 overlap), full portfolio validity, and zero regressions.

    Checks:
      - No `tkm2261` IDs present in puzzles, baseline, or candidate CSVs
        (checked against `reports/public_frontier_128182/sources.csv` if available,
        plus explicit blocklist `{"scored_0223", "scored_0287", "scored_0369"}`).
      - Full candidate portfolio validated via `validate_portfolio` (official +
        independent replay).
      - Zero regressions against `baseline_path` on every single puzzle.
    """
    p_path = Path(puzzles_path)
    b_path = Path(baseline_path)
    c_path = Path(candidate_path)
    for label, p in (
        ("puzzles_path", p_path),
        ("baseline_path", b_path),
        ("candidate_path", c_path),
    ):
        if not p.is_file():
            raise ValueError(f"{label} not found: {p}")

    excluded_ids, resolved_sources = _load_excluded_ids(sources_path)

    with p_path.open(newline="", encoding="utf-8") as fp:
        puzzle_ids = [row["id"] for row in csv.DictReader(fp)]
    if len(puzzle_ids) != len(set(puzzle_ids)):
        raise ValueError(f"Duplicate puzzle IDs in {p_path}")

    baseline_lengths = _load_portfolio_lengths(b_path)
    candidate_lengths = _load_portfolio_lengths(c_path)

    for label, id_iter in (
        ("puzzles_path", puzzle_ids),
        ("baseline_path", baseline_lengths.keys()),
        ("candidate_path", candidate_lengths.keys()),
    ):
        overlap = sorted(set(id_iter) & excluded_ids)
        if overlap:
            raise ValueError(
                f"Provenance violation: excluded {EXCLUDED_SOURCE} ID(s) in {label}: {overlap[:10]}"
            )

    puzzle_id_set = set(puzzle_ids)
    if set(baseline_lengths.keys()) != puzzle_id_set:
        raise ValueError(
            f"Baseline ID mismatch vs puzzles: "
            f"missing={sorted(puzzle_id_set - set(baseline_lengths))[:5]}, "
            f"extra={sorted(set(baseline_lengths) - puzzle_id_set)[:5]}"
        )
    if set(candidate_lengths.keys()) != puzzle_id_set:
        raise ValueError(
            f"Candidate ID mismatch vs puzzles: "
            f"missing={sorted(puzzle_id_set - set(candidate_lengths))[:5]}, "
            f"extra={sorted(set(candidate_lengths) - puzzle_id_set)[:5]}"
        )

    # Full candidate portfolio validation via official + independent replay.
    portfolio_audit = validate_portfolio(p_path, c_path)

    # Strict zero-regression check on every single puzzle.
    regressions: list[dict[str, Any]] = []
    improved: list[dict[str, Any]] = []
    for pid in puzzle_ids:
        b_len = baseline_lengths[pid]
        c_len = candidate_lengths[pid]
        if c_len > b_len:
            regressions.append({"id": pid, "baseline_steps": b_len, "candidate_steps": c_len})
        elif c_len < b_len:
            improved.append(
                {
                    "id": pid,
                    "baseline_steps": b_len,
                    "candidate_steps": c_len,
                    "saved": b_len - c_len,
                }
            )

    if regressions:
        raise ValueError(
            f"Regression detected on {len(regressions)} puzzle(s): {regressions[:5]}"
        )

    baseline_total = sum(baseline_lengths.values())
    candidate_total = sum(candidate_lengths.values())
    if candidate_total != portfolio_audit["steps"]:
        raise ValueError(
            f"Step count mismatch: counted {candidate_total}, "
            f"validate_portfolio reported {portfolio_audit['steps']}"
        )

    return {
        "valid": True,
        "provenance_clean": True,
        "excluded_source": EXCLUDED_SOURCE,
        "excluded_count": len(excluded_ids),
        "sources_path": str(resolved_sources) if resolved_sources else None,
        "sources_sha256": sha256_file(resolved_sources) if resolved_sources else None,
        "puzzle_count": len(puzzle_ids),
        "baseline_steps": baseline_total,
        "candidate_steps": candidate_total,
        "net_saved": baseline_total - candidate_total,
        "improved_count": len(improved),
        "improved": improved,
        "regression_count": 0,
        "puzzles_sha256": sha256_file(p_path),
        "baseline_sha256": sha256_file(b_path),
        "candidate_sha256": portfolio_audit["sha256"],
        "official_replay": portfolio_audit["official_replay"],
        "independent_replay": portfolio_audit["independent_replay"],
    }
