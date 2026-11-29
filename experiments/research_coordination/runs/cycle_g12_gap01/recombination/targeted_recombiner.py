"""Subagent A4 — Targeted Recombination & Physical Compilation (Santa 2026 G12).

Implements frontier-gap guided M2 MILP recombination and strict S0/S1/S3/S4
physical compilation for G12:

1. `clean_and_verify_dag(puzzle, producers)`:
   Exact arithmetic verification, operand/type/range checks, cycle rejection,
   target coverage verification, dead-producer pruning via `ordered()`,
   canonicalization, SHA-256 hashing, and shared-hub detection.
2. `select_pool_for_m2(puzzle, incumbent_live_graph, candidate_dags, ...)`:
   Computes per-candidate `structural_gap` (Delta_D), `useful_overlap`, and
   `shared_hubs`, then constructs a bounded (`<= max_rules`) high-signal union
   producer pool combining:
     - 100% of incumbent live DAG rules
     - All rules from top-K lowest-Delta_D near-frontier candidates (Delta_D <= +10)
     - High-overlap / high-hub candidates
     - Low-cost complementary target/hub rules extracted from longer candidates
       (Delta_D > +10) anchored in incumbent or near-frontier values.
3. `compile_dag_strict(puzzle, incumbent_program, graph, s4_seconds=0.5)`:
   Compiles a specific candidate DAG via S0/S1/S3 (`select_schedule`) and
   optional S4 (`s4_compile`) when spilling exists or S0/S1/S3 fail. Strictly
   separates logical DAG cost from physical length: if compilation fails across
   all strategies, records `physical_length: None` and
   `validation_status: "compile_failed"` (never estimates).
4. `recombine_and_compile(puzzle, incumbent_program, candidate_dags, ...)`:
   Runs `select_pool_for_m2`, invokes G8's M2 MILP (`solve_formulation`),
   records full MILP & exclusive-new-producer telemetry, evaluates S0/S1/S3/S4
   physical compilation on the best structural DAGs (direct vs M2 vs incumbent),
   strictly enforces non-regression (`physical_after <= physical_before`),
   independently validates via `validate(puzzle, program)`, and returns the
   full Section 18 metrics dict.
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
    """Verify, deduplicate, prune dead producers, canonicalize, and hash a value DAG."""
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

    _verify_acyclic_full(seeds, graph)

    uncovered = set(puzzle.targets) - (seeds | graph.keys())
    if uncovered:
        raise ValueError(f"DAG does not cover all targets: {sorted(uncovered)[:10]}")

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


def _unpack_candidate(item: Any, index: int) -> tuple[str, Any, dict[str, Any]]:
    """Extract (method, producers_obj, extra_meta) from a candidate entry."""
    if isinstance(item, dict):
        if "producers" in item:
            dag_obj = item["producers"]
        elif "graph" in item:
            dag_obj = item["graph"]
        elif "dag" in item:
            dag_obj = item["dag"]
        else:
            # Treat as a raw {value: (op, a, b)} mapping.
            return f"candidate_{index}", item, {}
        method = str(item.get("method") or item.get("source") or f"candidate_{index}")
        meta = {k: v for k, v in item.items() if k not in ("producers", "graph", "dag")}
        return method, dag_obj, meta
    if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str):
        return item[0], item[1], {}
    return f"candidate_{index}", item, {}


def _extract_relative_cone(
    target_val: int,
    cand_graph: dict[int, tuple[str, int, int]],
    anchor_values: set[int],
    max_cone_size: int,
) -> list[tuple[int, tuple[str, int, int]]] | None:
    """Extract the dependency cone of `target_val` in `cand_graph` outside `anchor_values`.

    Returns a list of `(v, rule)` pairs (including `target_val`) if the cone has
    size `<= max_cone_size`, or `None` if it exceeds the cap or is incomplete.
    """
    if target_val not in cand_graph:
        return None

    cone: dict[int, tuple[str, int, int]] = {}
    stack = [target_val]
    while stack:
        u = stack.pop()
        if u in cone:
            continue
        rule = cand_graph.get(u)
        if rule is None:
            return None
        cone[u] = rule
        if len(cone) > max_cone_size:
            return None
        _, a, b = rule
        if a not in anchor_values and a not in cone:
            stack.append(a)
        if b not in anchor_values and b not in cone:
            stack.append(b)

    return sorted(cone.items(), key=lambda kv: kv[0])


def select_pool_for_m2(
    puzzle: Puzzle,
    incumbent_live_graph: dict[int, tuple[str, int, int]],
    candidate_dags: Iterable[Any],
    *,
    max_rules: int = 2500,
    near_frontier_gap: int = 10,
    top_k_near: int = 8,
    top_k_overlap: int = 4,
    min_high_overlap: float = 0.35,
    max_complementary_cone_size: int = 3,
) -> dict[str, Any]:
    """Select a bounded, high-signal union producer pool for G8's M2 MILP.

    Combines:
      1. 100% of incumbent live DAG rules.
      2. All rules from top-K lowest-Delta_D near-frontier candidates (Delta_D <= +10).
      3. High-overlap / high-hub candidates.
      4. Low-cost complementary rules producing incumbent targets or incumbent hubs
         (anchored in incumbent or near-frontier values) extracted from longer
         candidates (Delta_D > +10) and any remaining candidates not fully included.
    """
    seeds = set(puzzle.starting_values)
    inc_clean = clean_and_verify_dag(puzzle, incumbent_live_graph)
    inc_graph: dict[int, tuple[str, int, int]] = inc_clean["graph"]
    inc_hash: str = inc_clean["candidate_hash"]
    inc_cost: int = inc_clean["dag_cost"]
    inc_values: set[int] = set(inc_graph.keys())
    inc_hubs: set[int] = set(inc_clean["shared_hub_values"])
    required_targets: set[int] = set(puzzle.targets) - seeds
    priority_targets: set[int] = required_targets | inc_hubs

    # Clean, verify, deduplicate, and compute frontier-gap features for every candidate.
    valid_by_hash: dict[str, dict[str, Any]] = {}
    invalid_reasons: list[str] = []
    received_count = 0

    for idx, raw_item in enumerate(candidate_dags):
        received_count += 1
        method, dag_obj, meta = _unpack_candidate(raw_item, idx)
        try:
            cleaned = clean_and_verify_dag(puzzle, dag_obj)
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            invalid_reasons.append(f"{method}: {exc}")
            continue

        h = cleaned["candidate_hash"]
        if h == inc_hash or h in valid_by_hash:
            continue

        cand_graph = cleaned["graph"]
        cand_values = set(cand_graph.keys())
        structural_gap = cleaned["dag_cost"] - inc_cost
        useful_overlap = (
            len(cand_values & inc_values) / len(inc_values) if inc_values else 1.0
        )
        shared_hubs = cleaned["shared_hubs"]
        shared_incumbent_hubs = len(cand_values & inc_hubs)

        valid_by_hash[h] = {
            **cleaned,
            "method": method,
            "meta": meta,
            "structural_gap": structural_gap,
            "useful_overlap": useful_overlap,
            "shared_hubs": shared_hubs,
            "shared_incumbent_hubs": shared_incumbent_hubs,
        }

    verified_candidates = list(valid_by_hash.values())

    # Stage 1: Always include 100% of incumbent live DAG rules.
    pool_sets: dict[int, set[tuple[str, int, int]]] = defaultdict(set)
    for v, rule in inc_graph.items():
        pool_sets[v].add(rule)
    incumbent_rules_count = sum(len(rs) for rs in pool_sets.values())
    rule_count = incumbent_rules_count

    included_full: set[str] = set()
    included_mode: dict[str, str] = {}
    complementary_added_by_hash: dict[str, int] = defaultdict(int)
    near_frontier_included = 0
    high_overlap_included = 0
    complementary_candidates_mined = 0
    complementary_rules_list: list[tuple[int, str, int, int]] = []
    complementary_rules_set: set[tuple[int, tuple[str, int, int]]] = set()

    def _try_add_full_candidate(cand: dict[str, Any], mode: str) -> bool:
        nonlocal rule_count
        new_rules = [
            (v, rule) for v, rule in cand["graph"].items() if rule not in pool_sets[v]
        ]
        if rule_count + len(new_rules) > max_rules:
            return False
        for v, rule in new_rules:
            pool_sets[v].add(rule)
        rule_count += len(new_rules)
        h = cand["candidate_hash"]
        included_full.add(h)
        included_mode[h] = mode
        return True

    # Stage 2: Top-K lowest-Delta_D near-frontier candidates (Delta_D <= near_frontier_gap).
    near_candidates = sorted(
        (c for c in verified_candidates if c["structural_gap"] <= near_frontier_gap),
        key=lambda c: (
            c["structural_gap"],
            -c["useful_overlap"],
            -c["shared_incumbent_hubs"],
            -c["shared_hubs"],
            c["candidate_hash"],
        ),
    )
    for cand in near_candidates:
        if near_frontier_included >= top_k_near:
            break
        if _try_add_full_candidate(cand, "near_frontier_full"):
            near_frontier_included += 1

    # Stage 3: High-overlap / high-hub candidates (still bounded by near_frontier_gap * 2
    # or strong overlap so bloated gap > 10 candidates are mined selectively in Stage 4).
    remaining_for_overlap = [
        c
        for c in verified_candidates
        if c["candidate_hash"] not in included_full
        and c["structural_gap"] <= near_frontier_gap
        and (c["useful_overlap"] >= min_high_overlap or c["shared_incumbent_hubs"] > 0)
    ]
    remaining_for_overlap.sort(
        key=lambda c: (
            -c["useful_overlap"],
            -c["shared_incumbent_hubs"],
            -c["shared_hubs"],
            c["structural_gap"],
            c["candidate_hash"],
        )
    )
    for cand in remaining_for_overlap:
        if high_overlap_included >= top_k_overlap:
            break
        if _try_add_full_candidate(cand, "high_overlap_full"):
            high_overlap_included += 1

    # Stage 4: Complementary producer extraction from longer candidates (Delta_D > +10)
    # and any remaining candidates not fully included.
    anchor_values = seeds | set(pool_sets.keys())
    remaining_cands = sorted(
        (c for c in verified_candidates if c["candidate_hash"] not in included_full),
        key=lambda c: (
            c["structural_gap"],
            -c["useful_overlap"],
            -c["shared_incumbent_hubs"],
            c["candidate_hash"],
        ),
    )

    for cand in remaining_cands:
        h = cand["candidate_hash"]
        cand_graph: dict[int, tuple[str, int, int]] = cand["graph"]

        # Collect candidate complementary cones for targets, incumbent hubs, and
        # 1-step direct alternatives for other incumbent live values.
        extracted_cones: list[tuple[int, int, int, list[tuple[int, tuple[str, int, int]]]]] = []
        target_nodes = sorted(set(cand_graph.keys()) & (priority_targets | inc_values))

        for v in target_nodes:
            is_target = v in required_targets
            is_inc_hub = v in inc_hubs
            cone_cap = max_complementary_cone_size if (is_target or is_inc_hub) else 1
            cone = _extract_relative_cone(v, cand_graph, anchor_values, cone_cap)
            if cone is None:
                continue
            novel = [(u, r) for u, r in cone if r not in pool_sets[u]]
            if not novel:
                continue
            priority_rank = 0 if is_target else (1 if is_inc_hub else 2)
            extracted_cones.append((len(cone), priority_rank, v, cone))

        extracted_cones.sort(key=lambda item: (item[0], item[1], item[2]))

        added_for_cand = 0
        for _, _, _, cone in extracted_cones:
            novel = [(u, r) for u, r in cone if r not in pool_sets[u]]
            if not novel:
                continue
            if rule_count + len(novel) > max_rules:
                continue
            for u, r in novel:
                pool_sets[u].add(r)
                complementary_rules_set.add((u, r))
                complementary_rules_list.append((u, r[0], r[1], r[2]))
            rule_count += len(novel)
            added_for_cand += len(novel)

        if added_for_cand > 0:
            complementary_candidates_mined += 1
            complementary_added_by_hash[h] = added_for_cand
            included_mode[h] = "complementary_mined"
        else:
            included_mode[h] = "excluded"

    pool: dict[int, list[tuple[str, int, int]]] = {
        v: sorted(rs) for v, rs in sorted(pool_sets.items())
    }

    candidate_stats: list[dict[str, Any]] = []
    for cand in sorted(
        verified_candidates,
        key=lambda c: (c["structural_gap"], -c["useful_overlap"], c["candidate_hash"]),
    ):
        h = cand["candidate_hash"]
        candidate_stats.append(
            {
                "method": cand["method"],
                "candidate_hash": h,
                "dag_cost": cand["dag_cost"],
                "structural_gap": cand["structural_gap"],
                "useful_overlap": round(cand["useful_overlap"], 6),
                "shared_hubs": cand["shared_hubs"],
                "shared_incumbent_hubs": cand["shared_incumbent_hubs"],
                "included_mode": included_mode.get(h, "excluded"),
                "complementary_rules_added": complementary_added_by_hash.get(h, 0),
            }
        )

    return {
        "pool": pool,
        "pool_rules_count": rule_count,
        "pool_values_count": len(pool),
        "incumbent_rules_count": incumbent_rules_count,
        "full_candidates_included": len(included_full),
        "near_frontier_candidates_included": near_frontier_included,
        "high_overlap_candidates_included": high_overlap_included,
        "complementary_candidates_mined": complementary_candidates_mined,
        "complementary_rules_extracted": len(complementary_rules_list),
        "complementary_rules_list": complementary_rules_list,
        "complementary_rules_set": complementary_rules_set,
        "candidate_stats": candidate_stats,
        "verified_candidates": verified_candidates,
        "candidates_received": received_count,
        "candidates_invalid": len(invalid_reasons),
        "invalid_reasons": invalid_reasons,
    }


def compile_dag_strict(
    puzzle: Puzzle,
    incumbent_program: list[list[Any]],
    graph: dict[int, tuple[str, int, int]],
    *,
    s4_seconds: float = 0.5,
) -> dict[str, Any]:
    """Compile a fixed value DAG via S0/S1/S3 (`select_schedule`) + optional S4.

    STRICT RULE: Never conflates structural cost with physical length.
    If compilation fails across all strategies (S0, S1, S3, and S4 if enabled),
    returns `physical_length: None`, `program: None`, and
    `validation_status: "compile_failed"`.
    """
    start = process_time()
    validate(puzzle, incumbent_program)

    if len(graph) == 0 and set(puzzle.targets) <= set(puzzle.starting_values):
        code: list[list[Any]] = []
        validate(puzzle, code)
        return {
            "program": code,
            "global_dag_cost": 0,
            "physical_length": 0,
            "scheduler_winner": "trivial",
            "scheduler_lengths": {"trivial": 0},
            "scheduler_errors": {},
            "compile_cpu_s": process_time() - start,
            "validation_status": "valid",
        }

    code, metadata = select_schedule(puzzle, incumbent_program, graph)
    all_candidates = dict(metadata.get("candidates", {}))
    errors = dict(metadata.get("errors", {}))
    select_winner = str(metadata.get("winner", "original"))

    dag_lengths: dict[str, int] = {
        k: v for k, v in all_candidates.items() if k in ("S0", "S1", "S3")
    }
    best_dag_len: int | None = min(dag_lengths.values()) if dag_lengths else None
    best_dag_winner: str | None = (
        min(dag_lengths, key=lambda k: dag_lengths[k]) if dag_lengths else None
    )
    compiled_program: list[list[Any]] | None = (
        code if select_winner in ("S0", "S1", "S3") else None
    )

    # Invoke S4 when spilling exists (len(graph) < best_dag_len) or when S0/S1/S3 all failed.
    need_s4 = s4_seconds > 0 and (best_dag_len is None or len(graph) < best_dag_len)
    if need_s4:
        if str(S4_DIR) not in sys.path:
            sys.path.insert(0, str(S4_DIR))
        from s4_beam_compiler import s4_compile

        try:
            alternative, _ = s4_compile(
                puzzle, graph, incumbent_program, cpu_budget=s4_seconds
            )
            validate(puzzle, alternative)
            dag_lengths["S4"] = len(alternative)
            if best_dag_len is None or len(alternative) < best_dag_len:
                best_dag_len = len(alternative)
                best_dag_winner = "S4"
                compiled_program = alternative
        except (ValueError, RuntimeError, TypeError, KeyError, IndexError, RecursionError) as exc:
            errors["S4"] = str(exc)

    if best_dag_len is None or best_dag_winner is None:
        return {
            "program": None,
            "global_dag_cost": len(graph),
            "physical_length": None,
            "scheduler_winner": None,
            "scheduler_lengths": {},
            "scheduler_errors": errors,
            "compile_cpu_s": process_time() - start,
            "validation_status": "compile_failed",
        }

    if compiled_program is not None:
        validate(puzzle, compiled_program)

    return {
        "program": compiled_program,
        "global_dag_cost": len(graph),
        "physical_length": best_dag_len,
        "scheduler_winner": best_dag_winner,
        "scheduler_lengths": dag_lengths,
        "scheduler_errors": errors,
        "compile_cpu_s": process_time() - start,
        "validation_status": "valid",
    }


def recombine_and_compile(
    puzzle: Puzzle,
    incumbent_program: list[list[Any]],
    candidate_dags: Iterable[Any],
    *,
    incumbent_live_graph: dict[int, tuple[str, int, int]] | None = None,
    use_m2: bool = True,
    m2_seconds: float = 5.0,
    s4_seconds: float = 0.5,
    max_rules: int = 2500,
    near_frontier_gap: int = 10,
    top_k_near: int = 8,
    top_k_overlap: int = 4,
    min_high_overlap: float = 0.35,
    max_complementary_cone_size: int = 3,
    max_compile_candidates: int = 3,
    include_program: bool = False,
) -> dict[str, Any]:
    """Run frontier-gap guided M2 recombination + S0/S1/S3/S4 physical compilation.

    Strictly enforces non-regression (`physical_after <= physical_before`) and
    independently validates the winning program via `validate(puzzle, program)`.
    """
    cpu_start = process_time()
    validate(puzzle, incumbent_program)

    if incumbent_live_graph is None:
        incumbent_raw = recipes(puzzle, incumbent_program)
    else:
        incumbent_raw = incumbent_live_graph

    before_clean = clean_and_verify_dag(puzzle, incumbent_raw)
    before_graph: dict[int, tuple[str, int, int]] = before_clean["graph"]
    before_hash: str = before_clean["candidate_hash"]
    before_hubs: set[int] = set(before_clean["shared_hub_values"])
    global_dag_before: int = before_clean["dag_cost"]
    physical_before: int = len(incumbent_program)

    # 1. Smart Candidate & Producer Selection.
    selection = select_pool_for_m2(
        puzzle,
        before_graph,
        candidate_dags,
        max_rules=max_rules,
        near_frontier_gap=near_frontier_gap,
        top_k_near=top_k_near,
        top_k_overlap=top_k_overlap,
        min_high_overlap=min_high_overlap,
        max_complementary_cone_size=max_complementary_cone_size,
    )
    verified_candidates: list[dict[str, Any]] = list(selection["verified_candidates"])
    invalid_reasons: list[str] = list(selection["invalid_reasons"])
    valid_by_hash: dict[str, dict[str, Any]] = {
        c["candidate_hash"]: c for c in verified_candidates
    }
    complementary_rules_set: set[tuple[int, tuple[str, int, int]]] = selection[
        "complementary_rules_set"
    ]

    best_direct_dag = (
        min(c["dag_cost"] for c in verified_candidates)
        if verified_candidates
        else global_dag_before
    )

    # 2. M2 MILP Recombination with Full Telemetry.
    m2_invoked = False
    m2_cutoff: int | None = None
    m2_dag_cost: int | None = None
    m2_metrics: dict[str, Any] | None = None
    milp_rules = 0
    milp_pool_rules_before = selection["pool_rules_count"]
    milp_variables = 0
    milp_constraints = 0
    milp_status = "skipped_disabled" if not use_m2 else "skipped_no_distinct_candidates"
    milp_best_bound: float | None = None
    milp_gap: float | None = None
    milp_cpu_s = 0.0
    exclusive_new_producers_selected = 0
    exclusive_new_values_selected = 0
    exclusive_complementary_producers_selected = 0
    m2_entry: dict[str, Any] | None = None

    if use_m2 and m2_seconds > 0 and len(verified_candidates) >= 1:
        _ensure_scipy_path()
        if str(G8_MILP_DIR) not in sys.path:
            sys.path.insert(0, str(G8_MILP_DIR))
        from engineered_milp import solve_formulation

        m2_cutoff = min(best_direct_dag, global_dag_before) - 1
        m2_invoked = True

        if m2_cutoff < 0:
            milp_status = "skipped_zero_cost"
        else:
            recombined_raw, m2_metrics = solve_formulation(
                puzzle, selection["pool"], m2_cutoff, m2_seconds, "M2"
            )
            m2_metrics = m2_metrics or {}
            milp_pool_rules_before = int(
                m2_metrics.get("pool_rules_before", selection["pool_rules_count"])
            )
            milp_rules = int(m2_metrics.get("pool_rules_after", 0))
            milp_variables = int(m2_metrics.get("variables", 0))
            milp_constraints = int(m2_metrics.get("constraints", 0))
            milp_status = str(m2_metrics.get("status", "UNKNOWN"))
            milp_best_bound = m2_metrics.get("lower_bound")
            milp_gap = m2_metrics.get("gap")
            milp_cpu_s = float(m2_metrics.get("cpu_seconds", 0.0))

            if recombined_raw is not None:
                try:
                    m2_clean = clean_and_verify_dag(puzzle, recombined_raw)
                    m2_graph: dict[int, tuple[str, int, int]] = m2_clean["graph"]
                    m2_dag_cost = m2_clean["dag_cost"]
                    exclusive_new_producers_selected = sum(
                        1 for v, r in m2_graph.items() if before_graph.get(v) != r
                    )
                    exclusive_new_values_selected = len(
                        set(m2_graph.keys()) - set(before_graph.keys())
                    )
                    exclusive_complementary_producers_selected = sum(
                        1
                        for v, r in m2_graph.items()
                        if (v, r) in complementary_rules_set
                    )
                    h = m2_clean["candidate_hash"]
                    m2_entry = {**m2_clean, "method": "m2_recombined"}
                    if h != before_hash and h not in valid_by_hash:
                        valid_by_hash[h] = m2_entry
                        verified_candidates.append(m2_entry)
                except (ValueError, TypeError, KeyError, IndexError) as exc:
                    invalid_reasons.append(f"m2_recombined: {exc}")
                    milp_status = "INVALID_WITNESS"

    # 3. Select Best Structural DAGs for Physical Compilation (direct vs M2 vs incumbent).
    incumbent_entry = {**before_clean, "method": "incumbent"}
    all_entries = [incumbent_entry, *verified_candidates]
    best_structural = min(
        all_entries,
        key=lambda c: (
            c["dag_cost"],
            0 if c["method"] == "m2_recombined" else (2 if c["method"] == "incumbent" else 1),
            c["candidate_hash"],
        ),
    )

    compile_queue = sorted(
        verified_candidates,
        key=lambda c: (
            c["dag_cost"],
            0 if c["method"] == "m2_recombined" else 1,
            c["candidate_hash"],
        ),
    )

    to_compile: list[dict[str, Any]] = []
    seen_compile_hashes: set[str] = set()
    # Always prioritize M2 solution (if found) and best direct candidate.
    for cand in compile_queue:
        h = cand["candidate_hash"]
        if h in seen_compile_hashes:
            continue
        if len(to_compile) == 0:
            to_compile.append(cand)
            seen_compile_hashes.add(h)
        elif cand["dag_cost"] < physical_before and len(to_compile) < max_compile_candidates:
            to_compile.append(cand)
            seen_compile_hashes.add(h)

    best_program = incumbent_program
    best_physical = physical_before
    best_scheduler_winner = "original"
    best_scheduler_lengths: dict[str, int] = {"original": physical_before}
    best_physical_entry = incumbent_entry
    total_compile_cpu = 0.0
    candidate_compile_results: list[dict[str, Any]] = []
    best_structural_compile_status = (
        "incumbent_retained" if best_structural["candidate_hash"] == before_hash else "not_compiled"
    )
    best_structural_physical_length: int | None = (
        physical_before if best_structural["candidate_hash"] == before_hash else None
    )

    for cand in to_compile:
        compiled = compile_dag_strict(
            puzzle, incumbent_program, cand["graph"], s4_seconds=s4_seconds
        )
        total_compile_cpu += compiled["compile_cpu_s"]
        cand_compile_record = {
            "method": cand["method"],
            "candidate_hash": cand["candidate_hash"],
            "dag_cost": cand["dag_cost"],
            "physical_length": compiled["physical_length"],
            "scheduler_winner": compiled["scheduler_winner"],
            "scheduler_lengths": compiled["scheduler_lengths"],
            "scheduler_errors": compiled["scheduler_errors"],
            "compile_cpu_s": compiled["compile_cpu_s"],
            "validation_status": compiled["validation_status"],
        }
        candidate_compile_results.append(cand_compile_record)

        if cand["candidate_hash"] == best_structural["candidate_hash"]:
            best_structural_compile_status = compiled["validation_status"]
            best_structural_physical_length = compiled["physical_length"]

        if (
            compiled["validation_status"] == "valid"
            and compiled["physical_length"] is not None
            and compiled["program"] is not None
            and compiled["physical_length"] < best_physical
        ):
            best_physical = compiled["physical_length"]
            best_program = compiled["program"]
            best_scheduler_winner = str(compiled["scheduler_winner"])
            best_scheduler_lengths = {
                "original": physical_before,
                **compiled["scheduler_lengths"],
            }
            best_physical_entry = cand

    # 4. Final Independent Validation & Strict Non-Regression Enforcement.
    validate(puzzle, best_program)
    if len(best_program) > physical_before:
        best_program = incumbent_program
        best_physical = physical_before
        best_scheduler_winner = "original"
        best_scheduler_lengths = {"original": physical_before}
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
        "candidate_hash": winner_entry["candidate_hash"],
        # Structural vs physical metrics (strictly separated)
        "global_dag_before": global_dag_before,
        "global_dag_after": global_dag_after,
        "best_direct_dag": best_direct_dag,
        "best_structural_gap": best_direct_dag - global_dag_before,
        "structural_saved": structural_saved,
        "physical_before": physical_before,
        "physical_after": best_physical,
        "physical_saved": physical_saved,
        "spill_before": physical_before - global_dag_before,
        "spill_after": best_physical - global_dag_after,
        "new_hubs_selected": new_hubs_selected,
        # Pool & candidate selection telemetry
        "candidates_received": selection["candidates_received"],
        "candidates_valid": len(valid_by_hash),
        "candidates_invalid": len(invalid_reasons),
        "invalid_reasons": invalid_reasons,
        "pool_rules_count": selection["pool_rules_count"],
        "pool_values_count": selection["pool_values_count"],
        "full_candidates_included": selection["full_candidates_included"],
        "near_frontier_candidates_included": selection["near_frontier_candidates_included"],
        "high_overlap_candidates_included": selection["high_overlap_candidates_included"],
        "complementary_candidates_mined": selection["complementary_candidates_mined"],
        "complementary_rules_extracted": selection["complementary_rules_extracted"],
        "candidate_stats": selection["candidate_stats"],
        # M2 MILP telemetry
        "m2_invoked": m2_invoked,
        "m2_cutoff": m2_cutoff,
        "m2_dag_cost": m2_dag_cost,
        "milp_rules": milp_rules,
        "milp_pool_rules_before": milp_pool_rules_before,
        "milp_variables": milp_variables,
        "milp_constraints": milp_constraints,
        "milp_status": milp_status,
        "milp_best_bound": milp_best_bound,
        "milp_gap": milp_gap,
        "milp_cpu_s": milp_cpu_s,
        "exclusive_new_producers_selected": exclusive_new_producers_selected,
        "exclusive_new_values_selected": exclusive_new_values_selected,
        "exclusive_complementary_producers_selected": exclusive_complementary_producers_selected,
        "m2_metrics": m2_metrics,
        # Physical compilation & validation telemetry
        "scheduler_winner": best_scheduler_winner,
        "scheduler_lengths": best_scheduler_lengths,
        "best_structural_compile_status": best_structural_compile_status,
        "best_structural_physical_length": best_structural_physical_length,
        "candidate_compile_results": candidate_compile_results,
        "validation_status": "valid",
        "compile_cpu_s": total_compile_cpu,
        "cpu_seconds": process_time() - cpu_start,
        "program": best_program if (physical_saved > 0 or include_program) else None,
    }
