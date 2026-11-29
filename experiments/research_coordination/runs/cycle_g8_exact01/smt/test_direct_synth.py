"""Unit tests for A1 Direct Exact Arithmetic Program Synthesizer (`direct_synth.py`)."""

from __future__ import annotations

import csv
import unittest
from pathlib import Path

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from experiments.research_coordination.runs.cycle_g8_exact01.smt.direct_synth import (
    synthesize_exact,
)

REPO_ROOT = Path(__file__).resolve().parents[5]
REQUIRED_G8_KEYS = {
    "puzzle_id",
    "method",
    "model_type",
    "is_globally_complete",
    "incumbent_length",
    "target_length",
    "status",
    "best_found_length",
    "lower_bound",
    "gap",
    "variables",
    "constraints",
    "states_explored",
    "cpu_seconds",
    "wall_seconds",
    "peak_rss",
    "candidate_hash",
    "validation_status",
    "program",
    "certificate",
}


def _load_puzzle(csv_rel_path: str, puzzle_id: str) -> Puzzle:
    with (REPO_ROOT / csv_rel_path).open() as f:
        for row in csv.DictReader(f):
            if row["id"] == puzzle_id:
                return Puzzle.from_dict(row)
    raise KeyError(f"Puzzle {puzzle_id} not found in {csv_rel_path}")


class TestDirectSynth(unittest.TestCase):
    def _assert_schema(self, res: dict) -> None:
        self.assertTrue(REQUIRED_G8_KEYS.issubset(res.keys()))
        self.assertEqual(res["method"], "A1_direct_milp")
        self.assertEqual(res["model_type"], "direct_step_milp_full_domain")
        self.assertTrue(res["is_globally_complete"])
        self.assertIn(res["status"], {"SAT", "UNSAT", "TIME_LIMIT", "UNKNOWN"})
        self.assertGreaterEqual(res["cpu_seconds"], 0.0)
        self.assertGreaterEqual(res["wall_seconds"], 0.0)
        self.assertGreater(res["peak_rss"], 0)
        self.assertIsInstance(res["certificate"], dict)

    def _assert_exact_optimum(self, puzzle: Puzzle, l_star: int, time_limit: float = 5.0) -> dict:
        # At K = L*: must be SAT with exact length L* and pass independent validate()
        res_sat = synthesize_exact(puzzle, max_steps=l_star, time_limit=time_limit)
        self._assert_schema(res_sat)
        self.assertEqual(res_sat["status"], "SAT", f"Expected SAT at K={l_star} for {puzzle.id}: {res_sat}")
        self.assertEqual(res_sat["best_found_length"], l_star)
        self.assertEqual(res_sat["lower_bound"], l_star)
        self.assertEqual(res_sat["gap"], 0.0)
        self.assertEqual(res_sat["validation_status"], "VALID")
        self.assertIsNotNone(res_sat["candidate_hash"])
        self.assertEqual(len(res_sat["candidate_hash"]), 64)
        v = validate(puzzle, res_sat["program"])
        self.assertTrue(v["valid"])
        self.assertEqual(v["steps"], l_star)

        # At K = L* - 1 (when L* >= 1): must be UNSAT proving global optimality
        if l_star >= 1:
            res_unsat = synthesize_exact(puzzle, max_steps=l_star - 1, time_limit=time_limit)
            self._assert_schema(res_unsat)
            self.assertEqual(
                res_unsat["status"],
                "UNSAT",
                f"Expected UNSAT at K={l_star - 1} for {puzzle.id}: {res_unsat}",
            )
            self.assertIsNone(res_unsat["best_found_length"])
            self.assertIsNone(res_unsat["program"])
            self.assertIsNone(res_unsat["candidate_hash"])
            self.assertEqual(res_unsat["validation_status"], "NOT_APPLICABLE")
            self.assertGreaterEqual(res_unsat["lower_bound"], l_star)

        return res_sat

    def test_synthetic_l0_already_covered(self) -> None:
        p = Puzzle(id="syn_l0", starting_values=[3, 7], targets=[3], value_limit=10)
        self._assert_exact_optimum(p, l_star=0)

    def test_synthetic_l1_self_addition(self) -> None:
        # 5 + 5 = 10 (tests a == b for +)
        p = Puzzle(id="syn_l1_add", starting_values=[5], targets=[10], value_limit=12)
        self._assert_exact_optimum(p, l_star=1)

    def test_synthetic_l1_self_division(self) -> None:
        # 7 / 7 = 1 (tests a == b for /)
        p = Puzzle(id="syn_l1_div", starting_values=[7], targets=[1], value_limit=10)
        self._assert_exact_optimum(p, l_star=1)

    def test_synthetic_l2_non_commutative_sub_and_div(self) -> None:
        # 6 / 6 = 1, 6 - 1 = 5 (tests / then non-commutative -)
        p = Puzzle(id="syn_l2_sub_div", starting_values=[6], targets=[5], value_limit=12)
        self._assert_exact_optimum(p, l_star=2)

    def test_synthetic_l2_value_limit_boundary(self) -> None:
        # With value_limit=12: 6+6=12, 12/4=3 (2 steps).
        # With value_limit=9: 4+4=8 (not div by 6), 6-4=2, 6/2=3 (also 2 steps).
        # Use [5] -> [25] with value_limit=25 (L*=1: 5*5=25) vs [4, 7] -> [2]:
        # Better: [3, 5] -> [10] with value_limit=10 (L*=1: 5+5=10)
        # And [7] -> [14] with value_limit=14 (L*=1) vs value_limit=13 (target > value_limit -> UNSAT)
        p_ok = Puzzle(id="syn_vlim_ok", starting_values=[7], targets=[14], value_limit=14)
        self._assert_exact_optimum(p_ok, l_star=1)

        p_bad = Puzzle(id="syn_vlim_bad", starting_values=[7], targets=[14], value_limit=13)
        res = synthesize_exact(p_bad, max_steps=3, time_limit=5.0)
        self._assert_schema(res)
        self.assertEqual(res["status"], "UNSAT")
        self.assertEqual(res["certificate"]["reason"], "TARGET_OUT_OF_DOMAIN")

    def test_synthetic_l2_value_limit_blocks_shortcut(self) -> None:
        # Starting [5], target [3]:
        # With value_limit=15: 5+5=10, 10+5=15, 15/5=3 -> L*=3.
        # Starting [4], target [2]:
        # With value_limit=8: 4+4=8, 8/4=2 (2 steps) or 4/4=1, 1+1=2 (2 steps).
        # Starting [3, 4], target [6]:
        # With value_limit=12: 3*4=12, 12/2? no, 3+3=6 (1 step!).
        # Starting [3], target [5]:
        # With value_limit=9: 3/3=1, 3+3=6, 6-1=5 -> L*=3.
        # With value_limit=5: 3/3=1, 1+1=2, 3+2=5 -> L*=3.
        # Starting [2], target [5]:
        # With value_limit=5: 2+2=4, 2/2=1, 4+1=5 -> L*=3.
        p = Puzzle(id="syn_l3_vlim", starting_values=[2], targets=[5], value_limit=5)
        self._assert_exact_optimum(p, l_star=3)

    def test_synthetic_l3_multi_target_coverage(self) -> None:
        # 5-4=1, 4+5=9, 5+5=10 -> 3 uncovered targets => L*=3
        p = Puzzle(id="syn_l3_multi", starting_values=[4, 5], targets=[1, 9, 10], value_limit=12)
        self._assert_exact_optimum(p, l_star=3)

    def test_synthetic_l4_exact_optimum(self) -> None:
        # From [5] with value_limit=13, target [13]:
        # 5/5=1, 5+1=6, 6+6=12, 12+1=13 -> L*=4 (3 steps provably impossible)
        p = Puzzle(id="syn_l4", starting_values=[5], targets=[13], value_limit=13)
        self._assert_exact_optimum(p, l_star=4, time_limit=10.0)

    def test_slack_max_steps_finds_shortest(self) -> None:
        # When K > L*, objective minimizes total steps and still returns L*
        p = Puzzle(id="syn_slack", starting_values=[6], targets=[5], value_limit=12)
        res = synthesize_exact(p, max_steps=4, time_limit=5.0)
        self._assert_schema(res)
        self.assertEqual(res["status"], "SAT")
        self.assertEqual(res["best_found_length"], 2)
        self.assertEqual(res["lower_bound"], 2)
        validate(p, res["program"])

    def test_domain_and_register_guards(self) -> None:
        p_big = Puzzle(id="syn_big_dom", starting_values=[2], targets=[65], value_limit=65)
        res_big = synthesize_exact(p_big, max_steps=3, max_domain=64)
        self._assert_schema(res_big)
        self.assertEqual(res_big["status"], "UNKNOWN")
        self.assertTrue(res_big["is_globally_complete"])
        self.assertEqual(res_big["certificate"]["reason"], "DOMAIN_TOO_LARGE")

        p_reg = Puzzle(id="syn_reg_lim", starting_values=[1] * 46, targets=[4], value_limit=10, registers=48)
        res_reg = synthesize_exact(p_reg, max_steps=3, max_domain=64)
        self._assert_schema(res_reg)
        self.assertEqual(res_reg["status"], "UNKNOWN")
        self.assertTrue(res_reg["is_globally_complete"])
        self.assertEqual(res_reg["certificate"]["reason"], "REGISTER_LIMIT_EXCEEDED")

    def test_real_practice_0098(self) -> None:
        # practice_0098: start=[4, 5, 7], targets=[2], value_limit=7 -> 7-5=2 (L*=1)
        p = _load_puzzle("practice_puzzles.csv", "practice_0098")
        self._assert_exact_optimum(p, l_star=1)

    def test_real_scored_0798(self) -> None:
        # scored_0798: start=[11, 15], targets=[4, 8, 15], value_limit=16 -> 15-11=4, 4+4=8 (L*=2)
        p = _load_puzzle("experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv", "scored_0798")
        self._assert_exact_optimum(p, l_star=2)

    def test_real_scored_0887(self) -> None:
        # scored_0887: start=[5], targets=[8], value_limit=10 -> 5/5=1, 5-1=4, 4+4=8 (L*=3)
        p = _load_puzzle("experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv", "scored_0887")
        self._assert_exact_optimum(p, l_star=3)


if __name__ == "__main__":
    unittest.main()
