"""Seed-only multi-target construction controls.

The planner selects among existing independent constructors. It receives only
the Puzzle (seeds, targets, limit, registers); no incumbent program or recipes
are accepted by this API.
"""
from dataclasses import replace

from elf_calculator.constructors.elf_baselines import (
    Puzzle, incremental, rings, bisection, ConstructionError,
)
from elf_calculator.constructors.elf_multirings import multirings
from elf_calculator.constructors.elf_bisection_reuse import bisection_reuse
from elf_calculator.constructors.elf_multirings_reuse import multirings_reuse


CONSTRUCTORS = {
    "incremental": incremental,
    "rings": rings,
    "bisection": bisection,
    "multirings": multirings,
    "bisection_reuse": bisection_reuse,
    "multirings_reuse": multirings_reuse,
}


def target_orders(puzzle: Puzzle):
    """Deterministic multi-target order candidates derived only from puzzle data."""
    pending = sorted(set(puzzle.targets) - set(puzzle.starting_values))
    orders = [pending, sorted(pending, key=lambda x: (x % max(puzzle.starting_values), x)),
              sorted(pending, key=lambda x: (-x % max(puzzle.starting_values), x)),
              sorted(pending, reverse=True)]
    seen = set()
    return [tuple(o) for o in orders if not (tuple(o) in seen or seen.add(tuple(o)))]


def construct_candidates(puzzle: Puzzle, names=None):
    """Return successful complete constructions with provenance metadata.

    Target order variants are intentionally passed as input data. Constructors
    that internally sort targets may collapse variants; the recorded order makes
    that behavior auditable.
    """
    names = tuple(names or CONSTRUCTORS)
    unknown = set(names) - set(CONSTRUCTORS)
    if unknown:
        raise ValueError(f"unknown constructors: {sorted(unknown)}")
    rows = []
    for name in names:
        for order_id, order in enumerate(target_orders(puzzle)):
            trial = replace(puzzle, targets=list(order))
            try:
                code = CONSTRUCTORS[name](trial)
            except (ConstructionError, ValueError, IndexError, ZeroDivisionError) as exc:
                rows.append({"constructor": name, "order_id": order_id,
                             "target_order": order, "error": str(exc)})
                continue
            rows.append({"constructor": name, "order_id": order_id,
                         "target_order": order, "program": code,
                         "physical_length": len(code)})
    return rows


def best_candidate(puzzle: Puzzle, names=None):
    """Choose the shortest successful seed-only program; stable tie breaking."""
    rows = construct_candidates(puzzle, names)
    valid = [r for r in rows if "program" in r]
    if not valid:
        return None, rows
    return min(valid, key=lambda r: (r["physical_length"], r["constructor"],
                                    r["order_id"])), rows
