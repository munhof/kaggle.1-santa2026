"""Agent A4 — Global Integration, M2 Filtering & Recombination for Competitive Solver v2.

Grafts coupled regional replacement paths onto an incumbent live value DAG,
validates exact arithmetic / acyclicity / target coverage via G12's
`clean_and_verify_dag`, compiles to 48-register physical programs via
S0/S1/S3/S4 (`compile_dag_strict`), independently validates via
`validate_candidate`, filters novel candidates for M2, and recombines them
via G12's `recombine_and_compile` (G8 M2 MILP + S0/S1/S3/S4).
"""
from __future__ import annotations

from time import process_time
from typing import Any

from elf_calculator.optimizers.elf_partial import ordered, recipes
from experiments.competitive_solver.validator.validate_candidate import (
    validate_candidate,
)
from experiments.research_coordination.runs.cycle_g10_scaffold01.integration.global_integrator import (
    _ancestors,
    _consumers,
    _parse_path,
)
from experiments.research_coordination.runs.cycle_g12_gap01.recombination.targeted_recombiner import (
    _canonical_hash,
    _canonical_rule,
    clean_and_verify_dag,
    compile_dag_strict,
    recombine_and_compile,
)


def _extract_union_nodes(contract: dict[str, Any]) -> set[int]:
    if "union_nodes" in contract:
        raw = contract["union_nodes"]
    elif "nodes" in contract:
        raw = contract["nodes"]
    else:
        raise ValueError("contract must specify 'union_nodes' or 'nodes'")
    return set(raw)


def _canonical_graph_from_rows(
    rows: list[list[Any]] | dict[int, tuple[str, int, int]],
) -> dict[int, tuple[str, int, int]]:
    if isinstance(rows, dict):
        return {int(v): _canonical_rule(*rule) for v, rule in rows.items()}
    return {int(v): _canonical_rule(op, int(a), int(b)) for v, op, a, b in rows}


def integrate_coupled_replacement(
    puzzle: Any,
    incumbent_program: list[list[Any]],
    contract: dict[str, Any],
    path: list[list[Any]],
    *,
    s4_seconds: float = 0.2,
    include_program: bool = True,
    compile_on_tie: bool = False,
) -> dict[str, Any]:
    """Validate and graft a coupled replacement path onto the incumbent DAG, then compile."""
    cpu_start = process_time()
    validate_candidate(puzzle, incumbent_program)

    before_clean = clean_and_verify_dag(puzzle, recipes(puzzle, incumbent_program))
    before_graph: dict[int, tuple[str, int, int]] = before_clean["graph"]
    union_nodes = _extract_union_nodes(contract)
    if not union_nodes or not union_nodes <= before_graph.keys():
        raise ValueError(
            "contract union_nodes must be a non-empty subset of the incumbent live DAG"
        )

    seeds = set(puzzle.starting_values)
    surviving = {v: rule for v, rule in before_graph.items() if v not in union_nodes}
    consumers = _consumers(before_graph)
    ancestors = _ancestors(before_graph)

    # Verify all external consumers and in-region targets are covered by contract["outputs"].
    external_deps = {v for v in union_nodes if consumers[v] - union_nodes}
    target_deps = set(puzzle.targets) & union_nodes
    required_outputs = external_deps | target_deps
    if "outputs" not in contract:
        raise ValueError("contract must specify 'outputs'")
    contract_outputs = set(contract["outputs"])
    missing_outputs = required_outputs - contract_outputs
    if missing_outputs:
        raise ValueError(
            f"contract outputs do not cover all external consumers/targets: {sorted(missing_outputs)}"
        )

    # Verify contract["inputs"] are available outside union_nodes and acyclic w.r.t. union_nodes.
    if "inputs" not in contract:
        raise ValueError("contract must specify 'inputs'")
    allowed_inputs = set(contract["inputs"])
    available_outside = seeds | surviving.keys()
    if not allowed_inputs <= available_outside:
        unavailable = sorted(allowed_inputs - available_outside)
        raise ValueError(f"contract inputs not available outside union region: {unavailable}")
    if any(union_nodes & ancestors.get(inp, set()) for inp in allowed_inputs):
        raise ValueError("boundary input depends on a removed union producer (cycle)")

    # Validate replacement path (exact arithmetic, positivity, exact division, acyclicity,
    # no free constants, full coverage of contract["outputs"]).
    local_path = _parse_path(puzzle, allowed_inputs, contract_outputs, path)

    # Graft path onto surviving live DAG: preserve surviving producers on value collision
    # and never overwrite puzzle.starting_values.
    joined: dict[int, tuple[str, int, int]] = {
        **{v: rule for v, rule in local_path.items() if v not in seeds},
        **surviving,
    }

    # Clean, verify acyclicity & target coverage, prune dead producers, canonicalize, and hash.
    after_clean = clean_and_verify_dag(puzzle, joined)
    after_graph: dict[int, tuple[str, int, int]] = after_clean["graph"]
    after_hubs = set(after_clean["shared_hub_values"])

    original_union_cost = int(contract.get("original_union_cost", len(union_nodes)))
    candidate_union_cost = len(local_path)
    global_dag_before = len(before_graph)
    global_dag_after = len(after_graph)
    structural_saved = global_dag_before - global_dag_after
    physical_before = len(incumbent_program)

    removed_producers = sorted(before_graph.keys() - after_graph.keys())
    new_producers = sorted(
        v
        for v, rule in after_graph.items()
        if v not in before_graph or before_graph[v] != rule
    )
    new_hubs = sorted(v for v in new_producers if v in after_hubs)

    should_compile = (global_dag_after < global_dag_before) or (
        compile_on_tie and global_dag_after == global_dag_before
    )

    physical_after: int | None = None
    compiled_program: list[list[Any]] | None = None
    scheduler_winner: str | None = None
    scheduler_lengths: dict[str, int] = {}
    scheduler_errors: dict[str, str] = {}
    compile_cpu_s = 0.0
    validation_status = "not_compiled"

    if should_compile:
        compiled = compile_dag_strict(
            puzzle, incumbent_program, after_graph, s4_seconds=s4_seconds
        )
        compile_cpu_s = float(compiled["compile_cpu_s"])
        scheduler_winner = compiled["scheduler_winner"]
        scheduler_lengths = dict(compiled["scheduler_lengths"])
        scheduler_errors = dict(compiled["scheduler_errors"])
        physical_after = compiled["physical_length"]
        validation_status = str(compiled["validation_status"])

        if compiled["program"] is not None:
            try:
                validate_candidate(puzzle, compiled["program"])
                compiled_program = compiled["program"]
                physical_after = len(compiled_program)
                validation_status = "valid"
            except ValueError as exc:
                scheduler_errors["validate_candidate"] = str(exc)
                compiled_program = None
                physical_after = None
                validation_status = "invalid"

    improved_physical = (
        physical_after is not None
        and physical_after < physical_before
        and compiled_program is not None
        and validation_status == "valid"
    )
    physical_saved = (
        physical_before - physical_after
        if physical_after is not None and physical_after < physical_before
        else 0
    )

    return {
        "original_union_cost": original_union_cost,
        "candidate_union_cost": candidate_union_cost,
        "global_dag_before": global_dag_before,
        "global_dag_after": global_dag_after,
        "structural_saved": structural_saved,
        "physical_before": physical_before,
        "physical_after": physical_after,
        "physical_saved": physical_saved,
        "improved_physical": improved_physical,
        "removed_producers": removed_producers,
        "new_producers": new_producers,
        "new_hubs": new_hubs,
        "candidate_hash": after_clean["candidate_hash"],
        "graph_rows": after_clean["rows"],
        "program": compiled_program if (improved_physical and include_program) else None,
        "scheduler_winner": scheduler_winner,
        "scheduler_lengths": scheduler_lengths,
        "scheduler_errors": scheduler_errors,
        "compile_cpu_s": compile_cpu_s,
        "validation_status": validation_status,
        "cpu_seconds": process_time() - cpu_start,
    }


def filter_candidates_for_m2(
    incumbent_graph: dict[int, tuple[str, int, int]],
    integrated_candidates: list[dict[str, Any]],
    *,
    max_keep: int = 16,
) -> list[dict[str, Any]]:
    """Prioritize and deduplicate integrated candidates for M2 recombination.

    Priority order:
      1. Strict global structural savings (`global_dag_after < global_dag_before`)
      2. Strict physical savings (`physical_after < physical_before`)
      3. Novel useful producers / new hubs

    Drops exact duplicates (by `candidate_hash`) and candidates with 0 novel
    recipes that only tie (or worsen) the incumbent.
    """
    if max_keep <= 0:
        return []

    inc_canon = _canonical_graph_from_rows(incumbent_graph)
    inc_dag_cost = len(inc_canon)

    scored: list[tuple[tuple[Any, ...], str, dict[str, Any]]] = []
    for cand in integrated_candidates:
        rows = cand.get("graph_rows")
        if rows is None:
            rows = cand.get("graph")
        if rows is None:
            continue

        cand_hash = cand.get("candidate_hash")
        if not cand_hash:
            cand_hash = _canonical_hash(rows)

        dag_before = int(cand.get("global_dag_before", inc_dag_cost))
        dag_after = int(cand.get("global_dag_after", len(rows)))
        structural_saved = dag_before - dag_after

        phys_before = cand.get("physical_before")
        phys_after = cand.get("physical_after")
        physical_saved = (
            int(phys_before) - int(phys_after)
            if (phys_before is not None and phys_after is not None and phys_after < phys_before)
            else 0
        )

        if "new_producers" in cand and cand["new_producers"] is not None:
            novel_count = len(cand["new_producers"])
        else:
            cand_canon = _canonical_graph_from_rows(rows)
            novel_count = sum(
                1 for v, r in cand_canon.items() if inc_canon.get(v) != r
            )

        new_hubs_count = len(cand.get("new_hubs") or ())

        # Drop candidates with 0 novel recipes that do not strictly improve on the incumbent.
        if novel_count == 0 and structural_saved <= 0 and physical_saved <= 0:
            continue

        key = (
            0 if structural_saved > 0 else 1,
            -structural_saved,
            0 if physical_saved > 0 else 1,
            -physical_saved,
            -new_hubs_count,
            -novel_count,
            dag_after,
            str(cand_hash),
        )
        scored.append((key, str(cand_hash), cand))

    scored.sort(key=lambda item: item[0])

    kept: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()
    for _, cand_hash, cand in scored:
        if cand_hash in seen_hashes:
            continue
        seen_hashes.add(cand_hash)
        kept.append(cand)
        if len(kept) >= max_keep:
            break

    return kept


def recombine_coupled_candidates(
    puzzle: Any,
    incumbent_program: list[list[Any]],
    integrated_candidates: list[dict[str, Any]],
    *,
    m2_seconds: float = 0.5,
    s4_seconds: float = 0.2,
    max_keep: int = 16,
) -> dict[str, Any]:
    """Filter coupled candidates, run G12 M2 recombination + compilation, and validate."""
    cpu_start = process_time()
    validate_candidate(puzzle, incumbent_program)

    before_clean = clean_and_verify_dag(puzzle, recipes(puzzle, incumbent_program))
    before_graph: dict[int, tuple[str, int, int]] = before_clean["graph"]
    physical_before = len(incumbent_program)

    filtered = filter_candidates_for_m2(
        before_graph, integrated_candidates, max_keep=max_keep
    )
    candidate_dags = [
        {
            "method": str(cand.get("method") or f"coupled_{idx}"),
            "graph": cand.get("graph_rows") if cand.get("graph_rows") is not None else cand["graph"],
        }
        for idx, cand in enumerate(filtered)
    ]

    result = recombine_and_compile(
        puzzle,
        incumbent_program,
        candidate_dags,
        incumbent_live_graph=before_graph,
        use_m2=True,
        m2_seconds=m2_seconds,
        s4_seconds=s4_seconds,
        include_program=True,
    )

    program = result.get("program")
    if program is None or len(program) > physical_before:
        program = incumbent_program

    validate_candidate(puzzle, program)
    physical_after = len(program)
    saved = physical_before - physical_after

    return {
        "program": program,
        "physical_before": physical_before,
        "physical_after": physical_after,
        "saved": saved,
        "global_dag_before": result["global_dag_before"],
        "global_dag_after": result["global_dag_after"],
        "m2_dag_cost": result["m2_dag_cost"],
        "m2_status": result["milp_status"],
        "filtered_count": len(filtered),
        "scheduler_winner": result["scheduler_winner"],
        "cpu_seconds": process_time() - cpu_start,
        "validation_status": "valid",
    }
