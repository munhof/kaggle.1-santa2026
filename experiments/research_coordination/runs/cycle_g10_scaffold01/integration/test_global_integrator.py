"""Unit and P0 regression control tests for G10 global_integrator."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import unittest

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from experiments.research_coordination.runs.cycle_g10_scaffold01.integration.global_integrator import (
    integrate_replacement,
    selective_m2_recombine,
)

ROOT = Path(__file__).resolve().parents[5]
PRACTICE_PUZZLES_CSV = ROOT / "practice_puzzles.csv"
PRE_G9_PRACTICE_CSV = (
    ROOT
    / "experiments"
    / "research_coordination"
    / "runs"
    / "cycle_g8_exact01"
    / "portfolios"
    / "practice.csv"
)


def _load_practice_case(puzzle_id: str) -> tuple[Puzzle, list[list[object]]]:
    puzzle = None
    with PRACTICE_PUZZLES_CSV.open(newline="") as stream:
        for row in csv.DictReader(stream):
            if row["id"] == puzzle_id:
                puzzle = Puzzle(
                    id=row["id"],
                    starting_values=json.loads(row["starting_values"]),
                    targets=json.loads(row["targets"]),
                    value_limit=int(row["value_limit"]),
                    registers=int(row["registers"]),
                )
                break
    if puzzle is None:
        raise KeyError(f"puzzle not found: {puzzle_id}")

    program = None
    with PRE_G9_PRACTICE_CSV.open(newline="") as stream:
        for row in csv.DictReader(stream):
            if row["id"] == puzzle_id:
                program = json.loads(row["program"])
                break
    if program is None:
        raise KeyError(f"incumbent program not found: {puzzle_id}")

    return puzzle, program


class GlobalIntegratorUnitTests(unittest.TestCase):
    def setUp(self):
        # Starting values: [2, 3]; targets: [42, 23]
        # 0:2, 1:3
        # 2: 5 = 2+3, 3: 7 = 5+2, 4: 14 = 7*2, 5: 21 = 14+7, 6: 42 = 21*2, 7: 23 = 21+2
        self.puzzle = Puzzle("fixture", [2, 3], [42, 23], 100)
        self.incumbent = [
            ["+", 0, 1, 2],
            ["+", 2, 0, 3],
            ["*", 3, 0, 4],
            ["+", 4, 3, 5],
            ["*", 5, 0, 6],
            ["+", 5, 0, 7],
        ]

    def test_valid_graft_and_dead_producer_elimination(self):
        contract = {
            "nodes": [5, 7, 14, 21, 42],
            "inputs": [2, 3],
            "outputs": [21, 42],
        }
        # Include an extra dead producer (6 = 2*3) in path; ordered() must prune it.
        path = [
            [6, "*", 2, 3],
            [4, "+", 2, 2],
            [7, "+", 3, 4],
            [21, "*", 3, 7],
            [42, "+", 21, 21],
        ]
        res = integrate_replacement(
            self.puzzle, self.incumbent, contract, path, s4_seconds=0.0
        )
        self.assertEqual(res["global_dag_before"], 6)
        self.assertEqual(res["global_dag_after"], 5)
        self.assertEqual(res["structural_saved"], 1)
        self.assertEqual(res["physical_before"], 6)
        self.assertEqual(res["physical_after"], 5)
        self.assertEqual(res["physical_saved"], 1)
        self.assertEqual(res["validation_status"], "valid")
        self.assertFalse(res["topological_reordered"])
        self.assertIsNotNone(res["program"])
        validate(self.puzzle, res["program"])
        # Dead producer 6 must not appear in the final global DAG.
        final_values = {row[0] for row in res["graph"]}
        self.assertNotIn(6, final_values)
        self.assertIn(5, res["removed_producers"])
        self.assertIn(14, res["removed_producers"])
        self.assertIn(4, res["added_producers"])

    def test_cycle_rejection(self):
        # Non-convex region [5, 14]: boundary input 7 depends on removed producer 5 -> cycle.
        contract = {
            "nodes": [5, 14],
            "inputs": [2, 3, 7],
            "outputs": [5, 14],
        }
        path = [[5, "-", 7, 2], [14, "*", 7, 2]]
        with self.assertRaisesRegex(ValueError, "cycle"):
            integrate_replacement(
                self.puzzle, self.incumbent, contract, path, s4_seconds=0.0
            )

    def test_missing_output_rejection(self):
        # 21 is consumed externally by 23 = 21 + 2, so omitting 21 from outputs must fail.
        bad_contract = {
            "nodes": [5, 7, 14, 21, 42],
            "inputs": [2, 3],
            "outputs": [42],
        }
        path = [[6, "*", 2, 3], [7, "+", 2, 5], [42, "*", 6, 7]]
        with self.assertRaisesRegex(ValueError, "external consumers/targets"):
            integrate_replacement(
                self.puzzle, self.incumbent, bad_contract, path, s4_seconds=0.0
            )

        # Contract declares 21, but path fails to produce it.
        good_contract = {
            "nodes": [5, 7, 14, 21, 42],
            "inputs": [2, 3],
            "outputs": [21, 42],
        }
        incomplete_path = [[6, "*", 2, 3], [4, "+", 2, 2], [7, "+", 3, 4], [42, "*", 6, 7]]
        with self.assertRaisesRegex(ValueError, "missing required outputs"):
            integrate_replacement(
                self.puzzle, self.incumbent, good_contract, incomplete_path, s4_seconds=0.0
            )

        # Inexact division must be rejected.
        inexact_path = [[1, "/", 3, 2]]
        with self.assertRaises(ValueError):
            integrate_replacement(
                self.puzzle, self.incumbent, good_contract, inexact_path, s4_seconds=0.0
            )

    def test_topological_reordering_detection(self):
        # Incumbent: 1 = 6/6, 2 = 1+1, 4 = 2*2, 5 = 4+1, 9 = 4+5 (targets: [4, 5, 9])
        # Here 4 -> 5 in incumbent.
        puzzle = Puzzle("reorder", [6], [4, 5, 9], 100)
        incumbent = [
            ["/", 0, 0, 1],  # 1
            ["+", 1, 1, 2],  # 2
            ["*", 2, 2, 3],  # 4
            ["+", 3, 1, 4],  # 5
            ["+", 3, 4, 5],  # 9
        ]
        contract = {
            "nodes": [1, 2, 4, 5],
            "inputs": [6],
            "outputs": [4, 5],
        }
        # Replacement inverts 4 -> 5 into 5 -> 4: 1 = 6/6, 5 = 6-1, 4 = 5-1.
        path = [
            [1, "/", 6, 6],
            [5, "-", 6, 1],
            [4, "-", 5, 1],
        ]
        res = integrate_replacement(puzzle, incumbent, contract, path, s4_seconds=0.0)
        self.assertEqual(res["global_dag_before"], 5)
        self.assertEqual(res["global_dag_after"], 4)
        self.assertEqual(res["physical_saved"], 1)
        self.assertTrue(res["topological_reordered"])
        self.assertEqual(res["removed_producers"], [2])
        self.assertEqual(res["changed_recipes"], [4, 5])
        validate(puzzle, res["program"])

    def test_selective_m2_skips_when_fewer_than_two_candidates(self):
        res_empty = selective_m2_recombine(self.puzzle, self.incumbent, [], seconds=1.0)
        self.assertFalse(res_empty["invoked_m2"])
        self.assertEqual(res_empty["status"], "skipped_fewer_than_two_candidates")

        # Single distinct candidate should also skip M2.
        cand1 = [
            [4, "+", 2, 2],
            [7, "+", 3, 4],
            [21, "*", 3, 7],
            [42, "+", 21, 21],
            [23, "+", 21, 2],
        ]
        res_one = selective_m2_recombine(
            self.puzzle, self.incumbent, [cand1, cand1], seconds=1.0
        )
        self.assertFalse(res_one["invoked_m2"])
        self.assertEqual(res_one["distinct_candidates"], 1)

    def test_selective_m2_recombines_two_distinct_candidates(self):
        # Two distinct valid 5-node DAGs for the fixture puzzle -> M2 should run and validate.
        cand1 = [
            [4, "+", 2, 2],
            [7, "+", 3, 4],
            [21, "*", 3, 7],
            [42, "+", 21, 21],
            [23, "+", 21, 2],
        ]
        cand2 = [
            [5, "+", 2, 3],
            [7, "+", 5, 2],
            [21, "*", 7, 3],
            [42, "*", 21, 2],
            [23, "+", 21, 2],
        ]
        res = selective_m2_recombine(
            self.puzzle, self.incumbent, [cand1, cand2], seconds=2.0, s4_seconds=0.0
        )
        self.assertTrue(res["invoked_m2"])
        self.assertEqual(res["distinct_candidates"], 2)
        self.assertEqual(res["status"], "SAT")
        self.assertEqual(res["global_dag_after"], 5)
        self.assertEqual(res["physical_after"], 5)
        self.assertEqual(res["physical_saved"], 1)
        self.assertEqual(res["validation_status"], "valid")
        validate(self.puzzle, res["program"])


class P0RegressionControlTests(unittest.TestCase):
    def test_p0_practice_0143_136_to_135_s0(self):
        puzzle, incumbent = _load_practice_case("practice_0143")
        self.assertEqual(len(incumbent), 136)
        contract = {
            "nodes": [64, 256, 4096, 65536, 1048576],
            "inputs": [32, 1024],
            "outputs": [64, 4096, 65536, 1048576],
        }
        path = [
            [64, "+", 32, 32],
            [4096, "*", 64, 64],
            [65536, "*", 64, 1024],
            [1048576, "*", 1024, 1024],
        ]
        res = integrate_replacement(puzzle, incumbent, contract, path, s4_seconds=0.5)
        self.assertEqual(res["global_dag_before"], 136)
        self.assertEqual(res["global_dag_after"], 135)
        self.assertEqual(res["structural_saved"], 1)
        self.assertEqual(res["physical_before"], 136)
        self.assertEqual(res["physical_after"], 135)
        self.assertEqual(res["physical_saved"], 1)
        self.assertEqual(res["scheduler_winner"], "S0")
        self.assertEqual(res["validation_status"], "valid")
        self.assertFalse(res["topological_reordered"])
        self.assertEqual(res["removed_producers"], [256])
        self.assertIsNotNone(res["program"])
        validate(puzzle, res["program"])

    def test_p0_practice_0087_220_to_219_s3_topological_reordered(self):
        puzzle, incumbent = _load_practice_case("practice_0087")
        self.assertEqual(len(incumbent), 220)
        contract = {
            "nodes": [1, 2, 4, 5, 8, 13, 32, 1024, 3328, 13312],
            "inputs": [6],
            "outputs": [1, 4, 5, 8, 32, 1024, 3328, 13312],
        }
        path = [
            [1, "/", 6, 6],
            [5, "-", 6, 1],
            [4, "-", 5, 1],
            [8, "+", 4, 4],
            [32, "*", 4, 8],
            [1024, "*", 32, 32],
            [13, "+", 5, 8],
            [13312, "*", 13, 1024],
            [3328, "/", 13312, 4],
        ]
        res = integrate_replacement(puzzle, incumbent, contract, path, s4_seconds=0.5)
        self.assertEqual(res["global_dag_before"], 220)
        self.assertEqual(res["global_dag_after"], 219)
        self.assertEqual(res["structural_saved"], 1)
        self.assertEqual(res["physical_before"], 220)
        self.assertEqual(res["physical_after"], 219)
        self.assertEqual(res["physical_saved"], 1)
        self.assertEqual(res["scheduler_winner"], "S3")
        self.assertEqual(res["validation_status"], "valid")
        self.assertTrue(res["topological_reordered"])
        self.assertEqual(res["removed_producers"], [2])
        self.assertIsNotNone(res["program"])
        validate(puzzle, res["program"])


if __name__ == "__main__":
    unittest.main()
