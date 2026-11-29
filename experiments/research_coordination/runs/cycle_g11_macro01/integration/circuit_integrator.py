"""Global Circuit Integration for G11 — Family-Aware Macro Arithmetic Synthesis (Santa 2026).

Provides:
1. `clean_and_verify_dag(puzzle, producers)`:
   Exact arithmetic verification, operand/type/range checks, cycle rejection,
   target coverage verification, deduplication, dead-producer pruning via `ordered()`,
   canonicalization, SHA-256 hashing, and shared-hub counting.
2. `compile_and_validate(puzzle, incumbent_program, graph, s4_seconds=0.5)`:
   Physical compilation via S0/S1/S3 (`select_schedule`) and optional S4 (`s4_compile`)
   when spilling overhead exists, followed by strict independent `validate()`.
3. `integrate_candidates(puzzle, incumbent_program, candidate_dags, ...)`:
   Multi-candidate verification, selective M2 MILP recombination over a bounded union
   producer pool, physical compilation, strict non-regression enforcement, and
   Section 17 metric reporting.
"""
from __future__ import annotations

from collections import defaultdict, deque
import hashlib
import json
from pathlib import Path
import sys
from time import process_time
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[5]
RUNS_DIR = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered, recipes
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from scripts.experimental_recipe_transfer import checked

MILP_SCIPY_PATH = "/tmp/santa-cycle-milp"
S4_DIR = RUNS_DIR / "cycle_gemini_s4_g5" / "s4_compiler"
G8_MILP_DIR = RUNS_DIR / "cycle_g8_exact01" / "solver_engineering"


def _ensure_scipy_path() -> None:
    try:
        import scipy  # noqa: F401
        return
    except ImportError:
        pass
    if Path(MILP_SCIPY_PATH).is_dir() and MILP_SCIPY_PATH not in sys.path:
        sys.path.insert(0, MILP_SCIPY_PATH)


def _canonical_rule(op: str, a: int, b: int) -> tuple[str, int, int]:
    if op in ("+", "*") and a > b:
        return (op, b, a)
    return (op, a, b)


def _canonical_hash(rows: list[list[Any]]) -> str:
    payload = json.dumps(rows, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _iter_producer_steps(producers: Any) -> list[tuple[Any, Any, Any, Any]]:
    if isinstance(producers, dict):
        steps: list[tuple[Any, Any, Any, Any]] = []
        for v, rule in producers.items():
            if not isinstance(rule, (tuple, list)) or len(rule) != 3:
                raise ValueError(f"malformed recipe for {v!r}: {rule!r}")
            op, a, b = rule
            steps.append((v, op, a, b))
        return steps
    if isinstance(producers, (list, tuple)):
        steps = []
        for step in producers:
            if not isinstance(step, (tuple, list)) or len(step) != 4:
                raise ValueError(f"malformed producer step: {step!r}")
            v, op, a, b = step
            steps.append((v, op, a, b))
        return steps
    raise TypeError(f"unsupported producers container: {type(producers).__name__}")


def _verify_acyclic_full(seeds: set[int], graph: dict[int, tuple[str, int, int]]) -> None:
    """Verify every operand is available and the full producer graph has no cycles."""
    available = seeds | graph.keys()
    indegree: dict[int, int] = {}
    dependents: dict[int, list[int]] = defaultdict(list)

    for v, (_, a, b) in graph.items():
        if a not in available or b not in available:
            missing = [x for x in (a, b) if x not in available]
            raise ValueError(f"unavailable operand(s) {missing} for producer {v}")
        deps = {a, b} - seeds
        if v in deps:
            raise ValueError(f"self-loop detected on producer {v}")
        indegree[v] = len(deps)
        for dep in deps:
            dependents[dep].append(v)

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
        raise ValueError(f"cycle detected in value DAG ({visited}/{len(graph)} acyclic nodes)")


def _compute_shared_hubs(graph: dict[int, tuple[str, int, int]]) -> list[int]:
    """Return sorted live non-seed producer values consumed by >= 2 distinct live producers."""
    consumers: dict[int, set[int]] = defaultdict(set)
    for v, (_, a, b) in graph.items():
        consumers[a].add(v)
        consumers[b].add(v)
    return sorted(v for v in graph if len(consumers[v]) >= 2)


def clean_and_verify_dag(
    puzzle: Puzzle,
    producers: dict[int, tuple[str, int, int]] | Iterable[Any],
) -> dict[str, Any]:
    """Verify, deduplicate, prune dead producers, canonicalize, and hash a value DAG.

    Returns a dict with:
        graph, order, rows, dag_cost, pruned_count, duplicate_count,
        candidate_hash, shared_hubs, shared_hub_values.
    """
    seeds = set(puzzle.starting_values)
    steps = _iter_producer_steps(producers)

    graph: dict[int, tuple[str, int, int]] = {}
    duplicate_count = 0

    for v, op, a, b in steps:
        if any(type(x) is not int for x in (v, a, b)):
            raise ValueError(f"non-integer value in producer step: {(v, op, a, b)!r}")
        if not (
            1 <= v <= puzzle.value_limit
            and 1 <= a <= puzzle.value_limit
            and 1 <= b <= puzzle.value_limit
        ):
            raise ValueError(
                f"value out of [1, {puzzle.value_limit}] in producer step: {(v, op, a, b)!r}"
            )
        if not isinstance(op, str) or op not in ("+", "-", "*", "/"):
            raise ValueError(f"invalid operator in producer step: {(v, op, a, b)!r}")
        if checked(op, a, b, puzzle.value_limit) != v:
            raise ValueError(f"arithmetic mismatch in producer step: {(v, op, a, b)!r}")

        if v in seeds or v in graph:
            duplicate_count += 1
            continue
        graph[v] = _canonical_rule(op, a, b)

    # Verify operand availability and full-graph acyclicity (rejects any cycle).
    _verify_acyclic_full(seeds, graph)

    # Verify 100% target coverage.
    uncovered = set(puzzle.targets) - (seeds | graph.keys())
    if uncovered:
        raise ValueError(f"DAG does not cover all targets: {sorted(uncovered)[:10]}")

    # Prune dead producers via ordered().
    try:
        order = ordered(puzzle.starting_values, sorted(puzzle.targets), graph)
    except KeyError as exc:
        raise ValueError(f"missing producer during topological ordering: {exc}") from exc
    if order is None:
        raise ValueError("cycle detected in value DAG during ordered()")

    live_graph = {v: graph[v] for v in order}
    pruned_count = len(graph) - len(live_graph)
    rows = [[v, *live_graph[v]] for v in order]
    dag_hash = _canonical_hash(rows)
    hub_values = _compute_shared_hubs(live_graph)

    return {
        "graph": live_graph,
        "order": order,
        "rows": rows,
        "dag_cost": len(live_graph),
        "pruned_count": pruned_count,
        "duplicate_count": duplicate_count,
        "candidate_hash": dag_hash,
        "shared_hubs": len(hub_values),
        "shared_hub_values": hub_values,
    }


def compile_and_validate(
    puzzle: Puzzle,
    incumbent_program: list[list[Any]],
    graph: dict[int, tuple[str, int, int]],
    s4_seconds: float = 0.5,
) -> dict[str, Any]:
    """Compile a live value DAG physically via S0/S1/S3 (+ optional S4) and validate."""
    start = process_time()
    validate(puzzle, incumbent_program)

    if len(graph) == 0 and set(puzzle.targets) <= set(puzzle.starting_values):
        code: list[list[Any]] = []
        validate(puzzle, code)
        winner = "trivial" if len(code) < len(incumbent_program) else "original"
        if winner == "original":
            code = incumbent_program
        return {
            "program": code,
            "global_dag_cost": 0,
            "physical_length": len(code),
            "scheduler_winner": winner,
            "scheduler_lengths": {"original": len(incumbent_program), "trivial": 0},
            "scheduler_errors": {},
            "compile_cpu_s": process_time() - start,
            "validation_status": "valid",
        }

    code, metadata = select_schedule(puzzle, incumbent_program, graph)
    lengths = dict(metadata.get("candidates", {}))
    errors = dict(metadata.get("errors", {}))
    winner = str(metadata.get("winner", "original"))

    if s4_seconds > 0 and len(graph) < len(code):
        if str(S4_DIR) not in sys.path:
            sys.path.insert(0, str(S4_DIR))
        from s4_beam_compiler import s4_compile

        try:
            alternative, _ = s4_compile(puzzle, graph, incumbent_program, cpu_budget=s4_seconds)
            validate(puzzle, alternative)
            lengths["S4"] = len(alternative)
            if len(alternative) < len(code):
                code = alternative
                winner = "S4"
        except (ValueError, RuntimeError, TypeError, KeyError, IndexError, RecursionError) as exc:
            errors["S4"] = str(exc)

    validate(puzzle, code)
    return {
        "program": code,
        "global_dag_cost": len(graph),
        "physical_length": len(code),
        "scheduler_winner": winner,
        "scheduler_lengths": lengths,
        "scheduler_errors": errors,
        "compile_cpu_s": process_time() - start,
        "validation_status": "valid",
    }


def _unpack_candidate(item: Any, index: int) -> tuple[str, Any]:
    if isinstance(item, dict) and ("dag" in item or "producers" in item):
        dag_obj = item["dag"] if "dag" in item else item["producers"]
        method = str(item.get("method") or item.get("source") or f"candidate_{index}")
        return method, dag_obj
    if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str):
        return item[0], item[1]
    return f"candidate_{index}", item


def _build_m2_pool(
    before_graph: dict[int, tuple[str, int, int]],
    candidates: list[dict[str, Any]],
    max_pool_rules: int,
    max_m2_candidates: int,
) -> tuple[dict[int, set[tuple[str, int, int]]], int]:
    """Build bounded union producer pool from incumbent + top-K lowest-cost/diverse candidates."""
    pool: dict[int, set[tuple[str, int, int]]] = defaultdict(set)
    for v, rule in before_graph.items():
        pool[v].add(rule)
    rule_count = sum(len(rs) for rs in pool.values())

    before_rules = set(before_graph.items())

    def _rank_key(cand: dict[str, Any]) -> tuple[int, int, str]:
        novelty = sum(1 for item in cand["graph"].items() if item not in before_rules)
        return (cand["dag_cost"], -novelty, cand["candidate_hash"])

    ordered_cands = sorted(candidates, key=_rank_key)
    selected = 0
    for cand in ordered_cands:
        if selected >= max_m2_candidates:
            break
        new_rules = [
            (v, rule) for v, rule in cand["graph"].items() if rule not in pool[v]
        ]
        if selected > 0 and rule_count + len(new_rules) > max_pool_rules:
            continue
        if rule_count + len(new_rules) > max_pool_rules:
            # Cap additions if a single huge candidate exceeds max_pool_rules.
            allowed = max(0, max_pool_rules - rule_count)
            new_rules = new_rules[:allowed]
        for v, rule in new_rules:
            pool[v].add(rule)
        rule_count += len(new_rules)
        selected += 1
        if rule_count >= max_pool_rules:
            break

    return pool, selected


def integrate_candidates(
    puzzle: Puzzle,
    incumbent_program: list[list[Any]],
    candidate_dags: Iterable[Any],
    *,
    use_m2: bool = True,
    m2_seconds: float = 5.0,
    s4_seconds: float = 0.5,
    include_program: bool = False,
    max_pool_rules: int = 2500,
    max_m2_candidates: int = 12,
    max_compile_candidates: int = 3,
) -> dict[str, Any]:
    """Verify, selectively M2-recombine, physically compile, and validate candidate circuits.

    Strictly enforces non-regression: never returns a physically longer program than
    `incumbent_program`.
    """
    cpu_start = process_time()
    validate(puzzle, incumbent_program)

    before_raw = recipes(puzzle, incumbent_program)
    before_clean = clean_and_verify_dag(puzzle, before_raw)
    before_graph = before_clean["graph"]
    before_hash = before_clean["candidate_hash"]
    before_hubs = set(before_clean["shared_hub_values"])
    global_dag_before = before_clean["dag_cost"]
    physical_before = len(incumbent_program)

    # 1. Clean & verify all candidate DAGs without crashing on invalid ones.
    received_count = 0
    valid_by_hash: dict[str, dict[str, Any]] = {}
    invalid_reasons: list[str] = []

    for idx, raw_item in enumerate(candidate_dags):
        received_count += 1
        method, dag_obj = _unpack_candidate(raw_item, idx)
        try:
            cleaned = clean_and_verify_dag(puzzle, dag_obj)
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            invalid_reasons.append(f"{method}: {exc}")
            continue

        h = cleaned["candidate_hash"]
        if h not in valid_by_hash:
            valid_by_hash[h] = {**cleaned, "method": method}

    distinct_candidates = [
        cand for h, cand in valid_by_hash.items() if h != before_hash
    ]

    # 2. Selective M2 MILP Recombination.
    m2_invoked = False
    m2_status = "skipped_disabled" if not use_m2 else "skipped_no_distinct_candidates"
    m2_metrics: dict[str, Any] | None = None

    if use_m2 and m2_seconds > 0 and len(distinct_candidates) >= 1:
        _ensure_scipy_path()
        if str(G8_MILP_DIR) not in sys.path:
            sys.path.insert(0, str(G8_MILP_DIR))
        from engineered_milp import solve_formulation

        pool, _ = _build_m2_pool(
            before_graph, distinct_candidates, max_pool_rules, max_m2_candidates
        )
        best_ind_cost = min(c["dag_cost"] for c in distinct_candidates)
        cutoff = min(global_dag_before, best_ind_cost) - 1

        m2_invoked = True
        if cutoff < 0:
            m2_status = "skipped_zero_cost"
        else:
            recombined_raw, m2_metrics = solve_formulation(
                puzzle, pool, cutoff, m2_seconds, "M2"
            )
            m2_status = str((m2_metrics or {}).get("status", "UNKNOWN"))
            if recombined_raw is not None:
                try:
                    m2_clean = clean_and_verify_dag(puzzle, recombined_raw)
                    h = m2_clean["candidate_hash"]
                    if h != before_hash and h not in valid_by_hash:
                        entry = {**m2_clean, "method": "m2_recombined"}
                        valid_by_hash[h] = entry
                        distinct_candidates.append(entry)
                except (ValueError, TypeError, KeyError, IndexError) as exc:
                    invalid_reasons.append(f"m2_recombined: {exc}")
                    m2_status = "INVALID_WITNESS"

    # 3. Rank candidates for physical compilation.
    # Best structural DAG across incumbent + all valid candidates (including M2).
    incumbent_entry = {**before_clean, "method": "incumbent"}
    all_entries = [incumbent_entry, *distinct_candidates]
    best_structural = min(
        all_entries,
        key=lambda c: (
            c["dag_cost"],
            0 if c["method"] == "m2_recombined" else (2 if c["method"] == "incumbent" else 1),
            c["candidate_hash"],
        ),
    )

    # Compile top distinct candidates (prioritizing lowest dag_cost, especially < physical_before).
    compile_queue = sorted(
        distinct_candidates,
        key=lambda c: (
            c["dag_cost"],
            0 if c["method"] == "m2_recombined" else 1,
            c["candidate_hash"],
        ),
    )
    to_compile: list[dict[str, Any]] = []
    for cand in compile_queue:
        if len(to_compile) == 0:
            to_compile.append(cand)
        elif cand["dag_cost"] < physical_before and len(to_compile) < max_compile_candidates:
            to_compile.append(cand)

    best_program = incumbent_program
    best_physical = physical_before
    best_scheduler_winner = "original"
    best_scheduler_lengths: dict[str, int] = {"original": physical_before}
    best_physical_entry = incumbent_entry
    total_compile_cpu = 0.0

    for cand in to_compile:
        compiled = compile_and_validate(
            puzzle, incumbent_program, cand["graph"], s4_seconds=s4_seconds
        )
        total_compile_cpu += compiled["compile_cpu_s"]
        if compiled["physical_length"] < best_physical:
            best_physical = compiled["physical_length"]
            best_program = compiled["program"]
            best_scheduler_winner = compiled["scheduler_winner"]
            best_scheduler_lengths = compiled["scheduler_lengths"]
            best_physical_entry = cand

    # Final independent validation & strict non-regression check.
    validate(puzzle, best_program)
    if len(best_program) > physical_before:
        # Defensive guard; should never trigger because best_physical <= physical_before.
        best_program = incumbent_program
        best_physical = physical_before
        best_scheduler_winner = "original"
        best_physical_entry = incumbent_entry

    physical_saved = physical_before - best_physical
    global_dag_after = (
        best_physical_entry["dag_cost"]
        if physical_saved > 0
        else best_structural["dag_cost"]
    )
    structural_saved = global_dag_before - global_dag_after

    winner_entry = best_physical_entry if physical_saved > 0 else best_structural
    winner_hubs = set(winner_entry["shared_hub_values"])
    new_hubs_selected = len(winner_hubs - before_hubs)

    return {
        "puzzle_id": puzzle.id,
        "method": winner_entry["method"],
        "global_dag_before": global_dag_before,
        "global_dag_after": global_dag_after,
        "physical_before": physical_before,
        "physical_after": best_physical,
        "structural_saved": structural_saved,
        "physical_saved": physical_saved,
        "new_hubs_selected": new_hubs_selected,
        "m2_invoked": m2_invoked,
        "m2_status": m2_status,
        "scheduler_winner": best_scheduler_winner,
        "scheduler_lengths": best_scheduler_lengths,
        "candidate_hash": winner_entry["candidate_hash"],
        "validation_status": "valid",
        "cpu_seconds": process_time() - cpu_start,
        "compile_cpu_s": total_compile_cpu,
        "candidates_received": received_count,
        "candidates_valid": len(valid_by_hash),
        "candidates_invalid": len(invalid_reasons),
        "invalid_reasons": invalid_reasons,
        "m2_metrics": m2_metrics,
        "program": best_program if (physical_saved > 0 or include_program) else None,
    }
