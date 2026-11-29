"""Physical scheduling controls for seed-only independently generated programs.

The input program is the constructor's own complete witness. No incumbent program
or incumbent recipe graph is accepted by this API.
"""
from time import process_time

from elf_calculator.constructors.elf_baselines import validate
from elf_calculator.optimizers.elf_partial import ordered, recipes
from scripts.dag_scheduling_experiment import plan


def optimize_independent(puzzle, generated_program, *, arms=("original", "S0", "S1", "S3", "S4"),
                         beam_width=8, beam_budget=0.05):
    """Schedule a constructor-produced complete program and return its best valid form.

    S4's budget is a heuristic search allowance, not a lower-bound guarantee.
    Ties preserve the constructor's original instruction stream.
    """
    validate(puzzle, generated_program)
    graph = recipes(puzzle, generated_program)
    live = ordered(set(puzzle.starting_values), puzzle.targets, graph)
    graph = {v: graph[v] for v in live}
    candidates = {"original": generated_program}
    telemetry, errors = {}, {}
    for arm in arms:
        if arm == "original":
            continue
        start = process_time()
        try:
            code, info = plan(arm, puzzle, graph, generated_program,
                              width=beam_width, budget=beam_budget)
            validate(puzzle, code)
            candidates[arm] = code
            telemetry[arm] = {"length": len(code), "cpu_seconds": process_time()-start,
                              "details": info}
        except (ValueError, TypeError, KeyError, IndexError, RecursionError) as exc:
            errors[arm] = str(exc)
    winner = min(candidates, key=lambda name: len(candidates[name]))
    return candidates[winner], {"winner": winner,
        "lengths": {name: len(code) for name, code in candidates.items()},
        "arms": telemetry, "errors": errors, "dag_producers": len(graph),
        "constructor_program_valid": True}
