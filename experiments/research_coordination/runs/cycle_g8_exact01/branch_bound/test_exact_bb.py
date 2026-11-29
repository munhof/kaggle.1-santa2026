"""Unit and real-puzzle tests for C++20 Exact Branch-and-Bound Arithmetic Search."""

from __future__ import annotations

import csv
import json
import unittest
from pathlib import Path

from elf_calculator.constructors.elf_baselines import Puzzle, validate

from experiments.research_coordination.runs.cycle_g8_exact01.branch_bound.bb_runner import (
    ensure_compiled,
    solve_exact_bb,
)

REPO_ROOT = Path(__file__).resolve().parents[5]
SCORED_PUZZLES_CSV = (
    REPO_ROOT
    / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv"
)
SCORED_PORTFOLIO_CSV = (
    REPO_ROOT
    / "experiments/research_coordination/runs/cycle_g7_deep01/portfolios/recovery_final/scored.csv"
)


def _load_scored_puzzle(puzzle_id: str) -> tuple[Puzzle, int]:
    puzzle = None
    with SCORED_PUZZLES_CSV.open() as f:
        for row in csv.DictReader(f):
            if row["id"] == puzzle_id:
                puzzle = Puzzle.from_dict(row)
                break
    if puzzle is None:
        raise KeyError(f"Puzzle {puzzle_id} not found")

    baseline_len = None
    with SCORED_PORTFOLIO_CSV.open() as f:
        reader = csv.DictReader(f)
        sol_col = "program" if "program" in (reader.fieldnames or []) else "solution"
        for row in reader:
            if row["id"] == puzzle_id:
                baseline_len = len(json.loads(row[sol_col]))
                break
    if baseline_len is None:
        raise KeyError(f"Baseline for {puzzle_id} not found")
    return puzzle, baseline_len


class TestExactBB(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_compiled()

    def test_already_covered_zero_steps(self) -> None:
        p = Puzzle(id="syn_zero", starting_values=[3, 7], targets=[3, 7], value_limit=10)
        res = solve_exact_bb(p, max_steps=5, time_limit=2.0)
        self.assertEqual(res["status"], "SAT")
        self.assertEqual(res["best_found_length"], 0)
        self.assertEqual(res["lower_bound"], 0)
        self.assertTrue(res["validated"])
        self.assertTrue(res["certified_optimal"])
        self.assertEqual(res["program"], [])

    def test_self_division_a_div_a_equals_one(self) -> None:
        # From seed [7], target [1] is reachable in 1 step via 7 / 7 = 1
        p = Puzzle(id="syn_div_self", starting_values=[7], targets=[1], value_limit=10)
        res = solve_exact_bb(p, max_steps=2, time_limit=2.0)
        self.assertEqual(res["status"], "SAT")
        self.assertEqual(res["best_found_length"], 1)
        self.assertTrue(res["validated"])
        self.assertEqual(res["program"], [["/", 0, 0, 1]])

        # UNSAT at 0 steps
        res0 = solve_exact_bb(p, max_steps=0, time_limit=2.0)
        self.assertEqual(res0["status"], "UNSAT")
        self.assertEqual(res0["lower_bound"], 1)

    def test_non_commutativity_sub_and_div(self) -> None:
        # Seeds [3, 12], targets [9, 4]: 12-3=9, 12/3=4 -> L* = 2
        p = Puzzle(id="syn_noncomm", starting_values=[3, 12], targets=[9, 4], value_limit=20)
        res = solve_exact_bb(p, max_steps=3, time_limit=2.0)
        self.assertEqual(res["status"], "SAT")
        self.assertEqual(res["best_found_length"], 2)
        self.assertTrue(res["validated"])
        self.assertTrue(res["certified_optimal"])
        validate(p, res["program"])

        res_unsat = solve_exact_bb(p, max_steps=1, time_limit=2.0)
        self.assertEqual(res_unsat["status"], "UNSAT")
        self.assertGreaterEqual(res_unsat["lower_bound"], 2)

    def test_exact_multi_step_and_unsat_at_opt_minus_1(self) -> None:
        # Seed [2], target [15]:
        # Step 1: 2*2=4 (or 2+2=4)
        # Step 2: 4*4=16
        # Step 3: 2/2=1
        # Step 4: 16-1=15 -> L* = 4? Wait: can we do 3?
        # 2 -> 4 (1), 4 -> 8 (2) or 16 (2), from {2,4,8} can't make 15 in 1 step; from {2,4,16} can't make 15 in 1 step!
        # Let's check exact L* = 4 and UNSAT at 3!
        p = Puzzle(id="syn_15", starting_values=[2], targets=[15], value_limit=20)
        res_unsat = solve_exact_bb(p, max_steps=3, time_limit=2.0)
        self.assertEqual(res_unsat["status"], "UNSAT")
        self.assertEqual(res_unsat["lower_bound"], 4)

        res_sat = solve_exact_bb(p, max_steps=4, time_limit=2.0)
        self.assertEqual(res_sat["status"], "SAT")
        self.assertEqual(res_sat["best_found_length"], 4)
        self.assertEqual(res_sat["lower_bound"], 4)
        self.assertTrue(res_sat["validated"])
        self.assertTrue(res_sat["certified_optimal"])

    def test_large_limit_overflow_safety(self) -> None:
        # value_limit = 10^15; seed = 10^9 -> 10^9 * 10^9 = 10^18 > limit (must not overflow int64!)
        # Target = 2 * 10^9 = 2000000000 in 1 step (10^9 + 10^9), and 4 * 10^9 in 2 steps
        limit = 10**15
        seed = 10**9
        p = Puzzle(
            id="syn_overflow",
            starting_values=[seed],
            targets=[2 * seed, 4 * seed],
            value_limit=limit,
        )
        res = solve_exact_bb(p, max_steps=3, time_limit=2.0)
        self.assertEqual(res["status"], "SAT")
        self.assertEqual(res["best_found_length"], 2)
        self.assertTrue(res["validated"])
        self.assertTrue(res["certified_optimal"])

        # Also test that 10^9 * 10^9 = 10^18 is NOT produced because it exceeds limit=10^15
        p2 = Puzzle(
            id="syn_overflow_reach",
            starting_values=[seed],
            targets=[10**15],
            value_limit=limit,
        )
        res2 = solve_exact_bb(p2, max_steps=1, time_limit=2.0)
        self.assertEqual(res2["status"], "UNSAT")

    def test_real_scored_0798(self) -> None:
        p, base_len = _load_scored_puzzle("scored_0798")
        self.assertEqual(base_len, 2)
        res_prev = solve_exact_bb(p, max_steps=base_len - 1, time_limit=5.0, baseline_length=base_len)
        self.assertEqual(res_prev["status"], "UNSAT")
        self.assertTrue(res_prev["certified_optimal"])

        res_opt = solve_exact_bb(p, max_steps=base_len, time_limit=5.0, baseline_length=base_len)
        self.assertEqual(res_opt["status"], "SAT")
        self.assertEqual(res_opt["best_found_length"], 2)
        self.assertTrue(res_opt["validated"])
        self.assertTrue(res_opt["certified_optimal"])
        print(
            f"\n[scored_0798] L={base_len} -> SAT={res_opt['best_found_length']} "
            f"lb={res_opt['lower_bound']} states={res_opt['states_explored']} "
            f"wall={res_opt['wall_seconds']:.6f}s"
        )

    def test_real_scored_0887(self) -> None:
        p, base_len = _load_scored_puzzle("scored_0887")
        self.assertEqual(base_len, 3)
        res_prev = solve_exact_bb(p, max_steps=base_len - 1, time_limit=5.0, baseline_length=base_len)
        self.assertEqual(res_prev["status"], "UNSAT")
        self.assertTrue(res_prev["certified_optimal"])

        res_opt = solve_exact_bb(p, max_steps=base_len, time_limit=5.0, baseline_length=base_len)
        self.assertEqual(res_opt["status"], "SAT")
        self.assertEqual(res_opt["best_found_length"], 3)
        self.assertTrue(res_opt["validated"])
        self.assertTrue(res_opt["certified_optimal"])
        print(
            f"\n[scored_0887] L={base_len} -> SAT={res_opt['best_found_length']} "
            f"lb={res_opt['lower_bound']} states={res_opt['states_explored']} "
            f"wall={res_opt['wall_seconds']:.6f}s"
        )

    def test_real_scored_0883(self) -> None:
        p, base_len = _load_scored_puzzle("scored_0883")
        self.assertEqual(base_len, 7)
        res = solve_exact_bb(p, max_steps=base_len, time_limit=10.0, baseline_length=base_len)
        self.assertEqual(res["status"], "SAT")
        self.assertLessEqual(res["best_found_length"], base_len)
        self.assertTrue(res["validated"])
        self.assertTrue(res["certified_optimal"])
        print(
            f"\n[scored_0883] L={base_len} -> SAT={res['best_found_length']} "
            f"lb={res['lower_bound']} improved={res['improved']} "
            f"states={res['states_explored']} tt_hits={res['tt_hits']} "
            f"wall={res['wall_seconds']:.6f}s"
        )


if __name__ == "__main__":
    unittest.main()
