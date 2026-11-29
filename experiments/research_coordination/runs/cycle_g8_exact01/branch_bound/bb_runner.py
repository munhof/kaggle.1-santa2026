"""Python wrapper for the C++20 Exact Branch-and-Bound Arithmetic Search engine."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from elf_calculator.constructors.elf_baselines import Puzzle, validate

DIR = Path(__file__).resolve().parent
SRC_PATH = DIR / "exact_bb.cpp"
BIN_PATH = DIR / "exact_bb"


def ensure_compiled(force: bool = False) -> Path:
    """Compile exact_bb.cpp with g++ -O3 -std=c++20 if binary is missing or outdated."""
    needs_build = force or (not BIN_PATH.exists())
    if not needs_build and SRC_PATH.exists():
        needs_build = SRC_PATH.stat().st_mtime > BIN_PATH.stat().st_mtime
    if needs_build:
        cmd = [
            "g++",
            "-O3",
            "-std=c++20",
            "-Wall",
            "-Wextra",
            str(SRC_PATH),
            "-o",
            str(BIN_PATH),
        ]
        subprocess.run(cmd, check=True)
    return BIN_PATH


def solve_exact_bb(
    puzzle: Puzzle | dict[str, Any],
    max_steps: int,
    time_limit: float = 5.0,
    mode: str = "exact",
    baseline_length: int | None = None,
    min_steps: int = 0,
) -> dict[str, Any]:
    """Run C++20 exact branch-and-bound on a Santa 2026 puzzle and validate any solution."""
    p = puzzle if isinstance(puzzle, Puzzle) else Puzzle.from_dict(puzzle)
    binary = ensure_compiled()

    seeds_csv = ",".join(str(x) for x in p.starting_values)
    targets_csv = ",".join(str(x) for x in p.targets)

    cmd = [
        str(binary),
        "--limit",
        str(p.value_limit),
        "--max-steps",
        str(max_steps),
        "--min-steps",
        str(min_steps),
        "--time-limit",
        f"{time_limit:.6f}",
        "--seeds",
        seeds_csv,
        "--targets",
        targets_csv,
        "--mode",
        mode,
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=True,
    )
    raw = json.loads(proc.stdout.strip())

    program = raw.get("program")
    validated = False
    if raw["status"] == "SAT" and program is not None:
        val_info = validate(p, program)
        if not val_info.get("valid"):
            raise RuntimeError(f"Validation failed for {p.id}: {val_info}")
        if val_info["steps"] != raw["best_found_length"]:
            raise RuntimeError(
                f"Step mismatch for {p.id}: validator={val_info['steps']} vs solver={raw['best_found_length']}"
            )
        validated = True

    is_globally_complete = bool(
        raw.get("is_globally_complete", False)
        and (len(p.starting_values) + max_steps <= p.registers)
        and (mode == "exact")
    )
    best_len = raw.get("best_found_length")
    lower_bound = int(raw["lower_bound"])
    gap = (best_len - lower_bound) if best_len is not None else None

    certified_optimal = False
    if is_globally_complete:
        if raw["status"] == "SAT" and best_len is not None and best_len == lower_bound:
            certified_optimal = True
        elif raw["status"] == "UNSAT" and baseline_length is not None and max_steps >= baseline_length - 1:
            certified_optimal = True

    improved = bool(
        best_len is not None
        and baseline_length is not None
        and best_len < baseline_length
    )

    return {
        "puzzle_id": p.id,
        "solver": "exact_bb_cpp",
        "mode": mode,
        "status": raw["status"],
        "is_globally_complete": is_globally_complete,
        "baseline_length": baseline_length,
        "max_steps": max_steps,
        "best_found_length": best_len,
        "lower_bound": lower_bound,
        "gap": gap,
        "certified_optimal": certified_optimal,
        "improved": improved,
        "validated": validated,
        "states_explored": int(raw["states_explored"]),
        "tt_hits": int(raw["tt_hits"]),
        "tt_entries": int(raw["tt_entries"]),
        "cpu_seconds": float(raw["cpu_seconds"]),
        "wall_seconds": float(raw["wall_seconds"]),
        "program": program,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Run exact_bb on a single puzzle.")
    parser.add_argument("--id", default="cli_puzzle")
    parser.add_argument("--limit", type=int, required=True)
    parser.add_argument("--max-steps", type=int, required=True)
    parser.add_argument("--time-limit", type=float, default=5.0)
    parser.add_argument("--seeds", required=True)
    parser.add_argument("--targets", required=True)
    parser.add_argument("--mode", default="exact")
    parser.add_argument("--baseline-length", type=int, default=None)
    args = parser.parse_args()

    puzzle = Puzzle(
        id=args.id,
        starting_values=[int(x) for x in args.seeds.split(",") if x],
        targets=[int(x) for x in args.targets.split(",") if x],
        value_limit=args.limit,
    )
    res = solve_exact_bb(
        puzzle,
        max_steps=args.max_steps,
        time_limit=args.time_limit,
        mode=args.mode,
        baseline_length=args.baseline_length,
    )
    print(json.dumps(res, indent=2))
