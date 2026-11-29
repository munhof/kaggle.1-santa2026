"""Unit tests for G12 Targeted Recombination & Physical Compilation (`targeted_recombiner.py`)."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

RECOMB_DIR = Path(__file__).resolve().parent
REPO_ROOT = RECOMB_DIR.parents[4]
for p in (str(REPO_ROOT), str(RECOMB_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import allocate, ordered

from targeted_recombiner import (
    clean_and_verify_dag,
    compile_dag_strict,
    recombine_and_compile,
    select_pool_for_m2,
)


def _compile_simple(puzzle: Puzzle, dag: dict[int, tuple[str, int, int]]) -> list[list]:
    order = ordered(puzzle.starting_values, sorted(puzzle.targets), dag)
    assert order is not None
    code = allocate(puzzle, dag, order)
    assert code is not None
    validate(puzzle, code)
    return code


class TestComplementaryExtractionAndM2(unittest.TestCase):
    def test_complementary_producer_from_longer_candidate_beats_incumbent(self) -> None:
        """A candidate with structural_gap > 10 is NOT discarded; its complementary
        target rule is extracted and enables M2 to strictly beat the incumbent!"""
        # Seeds: [2, 3], targets: [16, 48, 81]
        # Incumbent (cost 8):
        #   4 = 2+2, 6 = 4+2, 10 = 6+4, 16 = 10+6   (4 steps for 16)
        #   9 = 3*3, 27 = 9*3, 81 = 27*3            (3 steps for 81)
        #   48 = 16*3                               (1 step for 48, reuses 16)
        #   Total incumbent live DAG cost = 8.
        #
        # Longer candidate (cost 21 -> structural_gap = +13 > 10!):
        #   Uses the super-cheap rule 16 = 4*4 (reusing incumbent's 4 = 2+2!),
        #   AND computes 48 = 16*3,
        #   BUT builds 81 via an absurdly long 19-step chain (5, 7, 11, ..., 81)
        #   so its total cost is 21 (Delta_D = +13 > 10)!
        #
        # When select_pool_for_m2 extracts the low-cost complementary rule
        # `16 = 4 * 4` (anchored in incumbent value `4`), M2 drops `6` and `10`
        # and builds:
        #   4 = 2+2, 16 = 4*4, 48 = 16*3, 9 = 3*3, 27 = 9*3, 81 = 27*3 -> cost 6!
        # That strictly beats incumbent (8 -> 6, saving 2 instructions)!
        puzzle = Puzzle(
            id="test_comp_long_gap",
            starting_values=[2, 3],
            targets=[16, 48, 81],
            value_limit=500,
        )
        incumbent_dag = {
            4: ("+", 2, 2),
            6: ("+", 4, 2),
            10: ("+", 6, 4),
            16: ("+", 10, 6),
            9: ("*", 3, 3),
            27: ("*", 9, 3),
            81: ("*", 27, 3),
            48: ("*", 16, 3),
        }
        incumbent_code = _compile_simple(puzzle, incumbent_dag)
        self.assertEqual(len(incumbent_code), 8)

        # Build a bloated candidate with Delta_D > 10 (total cost = 22, gap = +14).
        # Target 16: 4=2*2, 16=4*4 (complementary rule!)
        # Target 48: 48=16*3
        # Target 81: long additive chain 5, 8, 11, 14, 17, 20, 23, 26, 29, 32, 35, 38,
        #            41, 44, 47, 50, 53, 56, 81 (=56+25? simpler: step by 3 from 5 to 62?
        #            5 + 3*k: 5, 8, 11, 14, 17, 20, 23, 26, 29, 32, 35, 38, 41, 44, 47, 50, 53, 56, 59, 62?
        #            To hit 81 cleanly with +3 steps: start from 3+3=6? No, avoid incumbent values:
        #            start from 2+3=5 -> 5+2=7 -> 7+2=9? avoid 9: 5+3=8, 8+3=11, 11+3=14, ...
        #            Wait: 81 = 3 * 27, or 81 = 78 + 3!
        #            Let's do: 5=2+3, 7=5+2, 12=7+5, 15=12+3, 18=15+3, ..., 81=78+3?
        #            Wait: 12 + 3*23 = 81 (23 steps). Let's do 18 steps:
        #            5=2+3, 7=5+2, 12=7+5, 24=12+12, 30=24+6? no 6. 24+3=27 (incumbent),
        #            24+5=29, 31=29+2, 33=31+2, ..., 81=79+2 (many steps!).
        long_cand: dict[int, tuple[str, int, int]] = {
            4: ("*", 2, 2),
            16: ("*", 4, 4),
            48: ("*", 16, 3),
            5: ("+", 2, 3),
            7: ("+", 5, 2),
            12: ("+", 7, 5),
            24: ("+", 12, 12),
            29: ("+", 24, 5),
        }
        curr = 29
        # Step by +3 until 77, then +2 -> 79, +2 -> 81.
        # 29 -> 32 -> 35 -> 38 -> 41 -> 44 -> 47 -> 50 -> 53 -> 56 -> 59 -> 62 -> 65 -> 68 -> 71 -> 74 -> 77 -> 79 -> 81
        for nxt in range(32, 78, 3):
            long_cand[nxt] = ("+", curr, 3)
            curr = nxt
        long_cand[79] = ("+", 77, 2)
        long_cand[81] = ("+", 79, 2)

        cleaned_long = clean_and_verify_dag(puzzle, long_cand)
        self.assertGreater(cleaned_long["dag_cost"] - len(incumbent_dag), 10)

        # 1. Verify select_pool_for_m2 mines complementary rules instead of discarding or bloating!
        sel = select_pool_for_m2(
            puzzle,
            incumbent_dag,
            [{"method": "long_guided", "producers": long_cand}],
            max_rules=2500,
        )
        self.assertEqual(sel["full_candidates_included"], 0)
        self.assertEqual(sel["complementary_candidates_mined"], 1)
        self.assertGreaterEqual(sel["complementary_rules_extracted"], 1)
        self.assertIn(("*", 4, 4), sel["pool"][16])
        # Verify the junk chain (e.g. 59, 62, 77, 79) was NOT dumped into the pool!
        self.assertNotIn(79, sel["pool"])
        self.assertNotIn(77, sel["pool"])
        self.assertEqual(sel["candidate_stats"][0]["included_mode"], "complementary_mined")
        self.assertGreater(sel["candidate_stats"][0]["structural_gap"], 10)

        # 2. Verify recombine_and_compile invokes M2, beats incumbent (8 -> 6),
        #    and logs all required MILP & exclusive-new-producer telemetry!
        report = recombine_and_compile(
            puzzle,
            incumbent_code,
            [{"method": "long_guided", "producers": long_cand}],
            use_m2=True,
            m2_seconds=5.0,
            s4_seconds=0.2,
            include_program=True,
        )

        self.assertEqual(report["validation_status"], "valid")
        self.assertTrue(report["m2_invoked"])
        self.assertEqual(report["milp_status"], "OPTIMAL")
        self.assertEqual(report["method"], "m2_recombined")
        self.assertEqual(report["global_dag_before"], 8)
        self.assertEqual(report["global_dag_after"], 6)
        self.assertEqual(report["physical_before"], 8)
        self.assertEqual(report["physical_after"], 6)
        self.assertEqual(report["structural_saved"], 2)
        self.assertEqual(report["physical_saved"], 2)

        # Verify full MILP telemetry fields
        self.assertGreater(report["milp_rules"], 0)
        self.assertGreater(report["milp_variables"], 0)
        self.assertGreater(report["milp_constraints"], 0)
        self.assertIsNotNone(report["milp_best_bound"])
        self.assertEqual(report["milp_gap"], 0.0)
        self.assertGreaterEqual(report["milp_cpu_s"], 0.0)
        self.assertGreaterEqual(report["exclusive_new_producers_selected"], 1)
        self.assertGreaterEqual(report["exclusive_complementary_producers_selected"], 1)

        self.assertIsNotNone(report["program"])
        validate(puzzle, report["program"])

    def test_m2_recombines_near_frontier_candidates_with_full_telemetry(self) -> None:
        """Two near-frontier candidates each optimize a different target; M2 combines them."""
        puzzle = Puzzle(
            id="test_near_recomb",
            starting_values=[2, 3],
            targets=[16, 27],
            value_limit=100,
        )
        incumbent_dag = {
            4: ("+", 2, 2),
            6: ("+", 4, 2),
            10: ("+", 6, 4),
            16: ("+", 10, 6),
            9: ("*", 3, 3),
            12: ("+", 9, 3),
            15: ("+", 12, 3),
            27: ("+", 15, 12),
        }
        incumbent_code = _compile_simple(puzzle, incumbent_dag)

        cand_a = {
            4: ("*", 2, 2),
            16: ("*", 4, 4),
            9: ("*", 3, 3),
            12: ("+", 9, 3),
            15: ("+", 12, 3),
            27: ("+", 15, 12),
        }
        cand_b = {
            4: ("+", 2, 2),
            6: ("+", 4, 2),
            10: ("+", 6, 4),
            16: ("+", 10, 6),
            9: ("*", 3, 3),
            27: ("*", 9, 3),
        }

        report = recombine_and_compile(
            puzzle,
            incumbent_code,
            [
                {"method": "guided_a", "producers": cand_a},
                {"method": "guided_b", "producers": cand_b},
                {"method": "broken", "producers": [(16, "/", 3, 2)]},
            ],
            use_m2=True,
            m2_seconds=5.0,
            s4_seconds=0.2,
            include_program=True,
        )

        self.assertEqual(report["validation_status"], "valid")
        self.assertEqual(report["milp_status"], "OPTIMAL")
        self.assertEqual(report["method"], "m2_recombined")
        self.assertEqual(report["global_dag_before"], 8)
        self.assertEqual(report["global_dag_after"], 4)
        self.assertEqual(report["physical_after"], 4)
        self.assertEqual(report["physical_saved"], 4)
        self.assertEqual(report["candidates_invalid"], 1)
        self.assertEqual(report["near_frontier_candidates_included"], 2)
        self.assertGreaterEqual(report["exclusive_new_producers_selected"], 2)
        validate(puzzle, report["program"])


class TestPhysicalCompilationAndNonRegression(unittest.TestCase):
    def test_s4_invoked_on_spilling_dag_and_non_regression(self) -> None:
        """Spilling DAG invokes S4 compiler cleanly and enforces non-regression."""
        puzzle = Puzzle(
            id="test_s4_spill",
            starting_values=[1, 2],
            targets=[100 + k for k in range(3, 52)],
            value_limit=500,
        )
        dag: dict[int, tuple[str, int, int]] = {}
        for k in range(3, 52):
            dag[k] = ("+", k - 1, 1)
        dag[100] = ("+", 50, 50)
        for k in range(3, 52):
            dag[100 + k] = ("+", k, 100)

        incumbent: list[list] = [
            ["+", 1, 1, 2],  # 4
            ["+", 2, 2, 3],  # 8
            ["+", 3, 3, 4],  # 16
            ["+", 4, 4, 5],  # 32
            ["+", 5, 5, 6],  # 64
            ["+", 6, 5, 6],  # 96
            ["+", 6, 2, 6],  # 100
            ["+", 1, 0, 7],  # 3
            ["+", 7, 6, 8],  # 103
        ]
        for _ in range(4, 52):
            incumbent.append(["+", 7, 0, 7])
            incumbent.append(["+", 7, 6, 8])
        validate(puzzle, incumbent)

        compiled = compile_dag_strict(puzzle, incumbent, dag, s4_seconds=0.3)
        self.assertEqual(compiled["validation_status"], "valid")
        self.assertIsNotNone(compiled["physical_length"])
        self.assertLessEqual(compiled["physical_length"], len(incumbent))
        self.assertIn(compiled["scheduler_winner"], ("S0", "S1", "S3", "S4"))

        # Also test non-regression when candidate is strictly worse than incumbent.
        small_p = Puzzle(id="test_nonreg", starting_values=[2, 3], targets=[16], value_limit=100)
        opt_dag = {4: ("*", 2, 2), 16: ("*", 4, 4)}
        opt_code = _compile_simple(small_p, opt_dag)
        worse_dag = {4: ("+", 2, 2), 6: ("+", 4, 2), 10: ("+", 6, 4), 16: ("+", 10, 6)}

        report = recombine_and_compile(
            small_p,
            opt_code,
            [{"method": "worse_cand", "producers": worse_dag}],
            use_m2=True,
            m2_seconds=2.0,
            s4_seconds=0.2,
            include_program=True,
        )
        self.assertEqual(report["validation_status"], "valid")
        self.assertEqual(report["physical_before"], 2)
        self.assertEqual(report["physical_after"], 2)
        self.assertEqual(report["physical_saved"], 0)
        self.assertEqual(report["scheduler_winner"], "original")
        self.assertEqual(report["program"], opt_code)
        validate(small_p, report["program"])

    def test_compile_failure_never_estimates_physical_length(self) -> None:
        """If S0/S1/S3 (and S4) all fail, record physical_length=None and compile_failed."""
        puzzle = Puzzle(id="test_fail", starting_values=[2, 3], targets=[16], value_limit=100)
        inc_dag = {4: ("+", 2, 2), 6: ("+", 4, 2), 10: ("+", 6, 4), 16: ("+", 10, 6)}
        inc_code = _compile_simple(puzzle, inc_dag)
        cand_dag = {4: ("*", 2, 2), 16: ("*", 4, 4)}

        fake_fail_meta = {
            "winner": "original",
            "candidates": {"original": len(inc_code)},
            "errors": {"S0": "oom", "S1": "oom", "S3": "oom"},
        }
        with patch("targeted_recombiner.select_schedule", return_value=(inc_code, fake_fail_meta)):
            compiled = compile_dag_strict(puzzle, inc_code, cand_dag, s4_seconds=0.0)
            self.assertIsNone(compiled["physical_length"])
            self.assertIsNone(compiled["program"])
            self.assertEqual(compiled["validation_status"], "compile_failed")

            # In recombine_and_compile, non-regression keeps incumbent while recording
            # best_structural_compile_status == "compile_failed" and physical_length == None!
            report = recombine_and_compile(
                puzzle,
                inc_code,
                [{"method": "cand_fail", "producers": cand_dag}],
                use_m2=False,
                s4_seconds=0.0,
                include_program=True,
            )
            self.assertEqual(report["best_structural_compile_status"], "compile_failed")
            self.assertIsNone(report["best_structural_physical_length"])
            self.assertEqual(report["physical_after"], len(inc_code))
            self.assertEqual(report["physical_saved"], 0)
            self.assertEqual(report["program"], inc_code)
            validate(puzzle, report["program"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
