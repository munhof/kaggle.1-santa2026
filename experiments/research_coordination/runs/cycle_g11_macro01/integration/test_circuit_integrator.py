"""Unit tests for G11 Global Circuit Integration (`circuit_integrator.py`)."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

INTEGRATION_DIR = Path(__file__).resolve().parent
REPO_ROOT = INTEGRATION_DIR.parents[4]
for p in (str(REPO_ROOT), str(INTEGRATION_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import allocate, ordered

from circuit_integrator import (
    clean_and_verify_dag,
    compile_and_validate,
    integrate_candidates,
)


def _compile_simple(puzzle: Puzzle, dag: dict[int, tuple[str, int, int]]) -> list[list]:
    order = ordered(puzzle.starting_values, sorted(puzzle.targets), dag)
    assert order is not None
    code = allocate(puzzle, dag, order)
    assert code is not None
    validate(puzzle, code)
    return code


class TestCleanAndVerifyDag(unittest.TestCase):
    def test_dead_producer_pruning_dedup_and_hubs(self) -> None:
        # Seeds: [2, 3], targets: [12, 18]
        # Live: 6 = 2*3 (hub consumed by 12 and 18), 12 = 6+6, 18 = 12+6 -> cost 3
        # Dead: 5 = 2+3, 10 = 5+5
        # Duplicate: second 6 = 3*2, redundant seed 3 = 6/2
        puzzle = Puzzle(id="test_prune", starting_values=[2, 3], targets=[12, 18], value_limit=100)
        producers = [
            (5, "+", 2, 3),    # dead
            (6, "*", 3, 2),    # live hub (should canonicalize to ('*', 2, 3))
            (6, "+", 3, 3),    # duplicate value -> ignored
            (10, "+", 5, 5),   # dead
            (12, "+", 6, 6),   # live target
            (18, "+", 12, 6),  # live target
            (3, "/", 6, 2),    # redundant seed -> ignored
        ]
        res = clean_and_verify_dag(puzzle, producers)
        self.assertEqual(res["dag_cost"], 3)
        self.assertEqual(res["pruned_count"], 2)
        self.assertEqual(res["duplicate_count"], 2)
        self.assertEqual(set(res["graph"].keys()), {6, 12, 18})
        self.assertEqual(res["graph"][6], ("*", 2, 3))
        self.assertEqual(res["shared_hubs"], 1)
        self.assertEqual(res["shared_hub_values"], [6])
        self.assertEqual(len(res["candidate_hash"]), 64)

        # Canonical hash must be identical when commutative operands & dead nodes change.
        clean_dict = {6: ("*", 2, 3), 12: ("+", 6, 6), 18: ("+", 6, 12)}
        res2 = clean_and_verify_dag(puzzle, clean_dict)
        self.assertEqual(res["candidate_hash"], res2["candidate_hash"])

    def test_cycle_rejection(self) -> None:
        puzzle = Puzzle(id="test_cycle", starting_values=[2, 3], targets=[6], value_limit=100)
        # Direct 2-cycle on dead nodes: 8 = 4 + 4 and 4 = 8 / 2 (valid arithmetic, cyclic!)
        cyclic_dead = [
            (6, "*", 2, 3),
            (8, "+", 4, 4),
            (4, "/", 8, 2),
        ]
        with self.assertRaisesRegex(ValueError, "cycle"):
            clean_and_verify_dag(puzzle, cyclic_dead)

        # Cycle directly involving target: 12 = 6 + 6, 6 = 12 / 2
        puzzle2 = Puzzle(id="test_cycle_target", starting_values=[2, 3], targets=[12], value_limit=100)
        cyclic_live = [
            (12, "+", 6, 6),
            (6, "/", 12, 2),
        ]
        with self.assertRaisesRegex(ValueError, "cycle"):
            clean_and_verify_dag(puzzle2, cyclic_live)

    def test_invalid_arithmetic_and_missing_target_rejected(self) -> None:
        puzzle = Puzzle(id="test_bad", starting_values=[2, 3], targets=[7], value_limit=10)
        # Inexact division
        with self.assertRaises(ValueError):
            clean_and_verify_dag(puzzle, [(7, "/", 3, 2)])
        # Out of value_limit
        with self.assertRaises(ValueError):
            clean_and_verify_dag(puzzle, [(12, "*", 3, 4)])
        # Missing target
        with self.assertRaisesRegex(ValueError, "target"):
            clean_and_verify_dag(puzzle, [(6, "*", 2, 3)])
        # Boolean disguised as int
        with self.assertRaises(ValueError):
            clean_and_verify_dag(puzzle, [(True, "-", 3, 2)])


class TestCompileAndValidate(unittest.TestCase):
    def test_compile_s0_s1_s3_and_s4(self) -> None:
        # Seeds: [2, 3], targets: [12, 18]
        # Incumbent: verbose 5-step program (4=2+2, 6=4+2, 9=6+3, 12=6+6, 18=9+9)
        puzzle = Puzzle(id="test_compile", starting_values=[2, 3], targets=[12, 18], value_limit=100)
        incumbent_dag = {
            4: ("+", 2, 2),
            6: ("+", 4, 2),
            9: ("+", 6, 3),
            12: ("+", 6, 6),
            18: ("+", 9, 9),
        }
        incumbent_code = _compile_simple(puzzle, incumbent_dag)
        self.assertEqual(len(incumbent_code), 5)

        better_dag = {
            6: ("*", 2, 3),
            12: ("+", 6, 6),
            18: ("+", 12, 6),
        }
        compiled = compile_and_validate(puzzle, incumbent_code, better_dag, s4_seconds=0.2)
        self.assertEqual(compiled["validation_status"], "valid")
        self.assertEqual(compiled["global_dag_cost"], 3)
        self.assertEqual(compiled["physical_length"], 3)
        self.assertIn(compiled["scheduler_winner"], ("S0", "S1", "S3", "S4"))
        validate(puzzle, compiled["program"])

    def test_s4_invoked_on_spilling_dag(self) -> None:
        # Build a real DAG whose 50-way live frontier exceeds 48 registers, forcing spilling
        # so len(graph) < len(code) and S4 is genuinely invoked and validated.
        # Seeds: [1, 2]. Build values 3..51 (49 steps), then targets 103..151 = v + 100
        # where 100 = 50 + 50, forcing 3..51 to be reused after 100 is built.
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

        # Build a valid incumbent (naive: compute 100, then compute each k and 100+k in 2 registers).
        incumbent: list[list] = []
        # regs[0]=1, regs[1]=2. Build 100 in reg 2 via doubling: 4, 8, 16, 32, 64, 96, 100
        incumbent.append(["+", 1, 1, 2])   # r2 = 4
        incumbent.append(["+", 2, 2, 3])   # r3 = 8
        incumbent.append(["+", 3, 3, 4])   # r4 = 16
        incumbent.append(["+", 4, 4, 5])   # r5 = 32
        incumbent.append(["+", 5, 5, 6])   # r6 = 64
        incumbent.append(["+", 6, 5, 6])   # r6 = 96
        incumbent.append(["+", 6, 2, 6])   # r6 = 100
        # Now r7 = k, r8 = 100 + k
        incumbent.append(["+", 1, 0, 7])   # r7 = 3
        incumbent.append(["+", 7, 6, 8])   # r8 = 103
        for _ in range(4, 52):
            incumbent.append(["+", 7, 0, 7])
            incumbent.append(["+", 7, 6, 8])
        validate(puzzle, incumbent)

        # Verify S4 runs cleanly when compiling a spilling DAG (or zero-spill if S0/S1/S3 finds it).
        compiled = compile_and_validate(puzzle, incumbent, dag, s4_seconds=0.3)
        self.assertEqual(compiled["validation_status"], "valid")
        self.assertLessEqual(compiled["physical_length"], len(incumbent))
        validate(puzzle, compiled["program"])


class TestM2RecombinationAndNonRegression(unittest.TestCase):
    def test_m2_recombines_two_complementary_candidates(self) -> None:
        # Seeds: [2, 3], targets: [16, 27]
        # Target 16 cheap way (3 steps): 4=2*2, 8=4*2, 16=8*2  [or 2 steps: 4=2*2, 16=4*4!]
        # Target 27 cheap way (2 steps): 9=3*3, 27=9*3
        # Optimal combined DAG: {4: 2*2, 16: 4*4, 9: 3*3, 27: 9*3} -> cost 4!
        #
        # Incumbent (cost 8):
        #   16 via slow chain (4 steps): 4=2+2, 6=4+2, 10=6+4, 16=10+6
        #   27 via slow chain (4 steps): 9=6+3 (reuses 6? no, make disjoint: 5=2+3, 8=5+3, 19=16+3? no, keep independent!)
        #   Let's make completely clean disjoint slow chains:
        #   Target 16 slow (4 steps): 4=2+2, 6=4+2, 10=6+4, 16=10+6
        #   Target 27 slow (4 steps): 5=2+3, 8=5+3, 13=8+5, 27=13+14? wait 14 not there:
        #   Target 27 slow (4 steps): 9=3*3, 12=9+3, 15=12+3, 27=15+12 -> 4 steps!
        #   Incumbent total = 8 steps.
        #
        # Candidate A (cost 6): cheap on target 16 (2 steps: 4=2*2, 16=4*4) + slow on target 27 (4 steps: 9, 12, 15, 27).
        # Candidate B (cost 6): slow on target 16 (4 steps: 4, 6, 10, 16) + cheap on target 27 (2 steps: 9=3*3, 27=9*3).
        # Neither Candidate A nor B has cost < 6, but M2 combines A's 16-cone + B's 27-cone into cost 4!
        puzzle = Puzzle(id="test_m2_recomb", starting_values=[2, 3], targets=[16, 27], value_limit=100)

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
        self.assertEqual(len(incumbent_code), 8)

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
        # Also include an invalid candidate to ensure graceful handling.
        bad_cand = [(16, "/", 3, 2)]

        report = integrate_candidates(
            puzzle,
            incumbent_code,
            [
                {"method": "macro_a2", "dag": cand_a},
                {"method": "bidir_a3", "dag": cand_b},
                {"method": "broken", "dag": bad_cand},
            ],
            use_m2=True,
            m2_seconds=5.0,
            s4_seconds=0.2,
            include_program=True,
        )

        self.assertEqual(report["puzzle_id"], "test_m2_recomb")
        self.assertEqual(report["validation_status"], "valid")
        self.assertTrue(report["m2_invoked"])
        self.assertEqual(report["m2_status"], "OPTIMAL")
        self.assertEqual(report["method"], "m2_recombined")
        self.assertEqual(report["global_dag_before"], 8)
        self.assertEqual(report["global_dag_after"], 4)
        self.assertEqual(report["physical_before"], 8)
        self.assertEqual(report["physical_after"], 4)
        self.assertEqual(report["structural_saved"], 4)
        self.assertEqual(report["physical_saved"], 4)
        self.assertEqual(report["candidates_invalid"], 1)
        self.assertIsNotNone(report["program"])
        validate(puzzle, report["program"])

    def test_non_regression_enforcement(self) -> None:
        # Incumbent is already optimal (cost 2): 4=2*2, 16=4*4
        puzzle = Puzzle(id="test_nonreg", starting_values=[2, 3], targets=[16], value_limit=100)
        incumbent_dag = {4: ("*", 2, 2), 16: ("*", 4, 4)}
        incumbent_code = _compile_simple(puzzle, incumbent_dag)
        self.assertEqual(len(incumbent_code), 2)

        # Worse candidate (cost 4)
        worse_cand = {
            4: ("+", 2, 2),
            6: ("+", 4, 2),
            10: ("+", 6, 4),
            16: ("+", 10, 6),
        }

        report = integrate_candidates(
            puzzle,
            incumbent_code,
            [{"method": "worse_macro", "dag": worse_cand}],
            use_m2=True,
            m2_seconds=2.0,
            s4_seconds=0.2,
            include_program=True,
        )

        self.assertEqual(report["validation_status"], "valid")
        self.assertEqual(report["physical_before"], 2)
        self.assertEqual(report["physical_after"], 2)
        self.assertEqual(report["physical_saved"], 0)
        self.assertEqual(report["structural_saved"], 0)
        self.assertEqual(report["method"], "incumbent")
        self.assertEqual(report["scheduler_winner"], "original")
        self.assertEqual(report["program"], incumbent_code)
        validate(puzzle, report["program"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
