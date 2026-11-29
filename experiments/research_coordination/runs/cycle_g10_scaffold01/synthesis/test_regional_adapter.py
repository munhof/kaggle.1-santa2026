"""Unit and P0 regression tests for G10 exact regional synthesis adapter."""

from __future__ import annotations

from dataclasses import dataclass
import unittest
from unittest.mock import patch

from experiments.research_coordination.runs.cycle_g10_scaffold01.synthesis.regional_adapter import (
    BUDGET_LADDER,
    solve_contract,
    solve_contract_progressive,
    verify_regional_path,
)


@dataclass(frozen=True)
class DummyPuzzle:
    id: str
    value_limit: int


class RegionalAdapterTests(unittest.TestCase):
    def test_sat_recovery_g8_and_g9(self) -> None:
        puzzle = DummyPuzzle(id="synth_sat", value_limit=100)
        # Region of size 3 with inputs [3, 12] and outputs [9, 4] can be done in 2 ops:
        # 12 - 3 = 9, 12 / 3 = 4.
        contract = {
            "region_id": "synth_sat_r0",
            "inputs": [3, 12],
            "outputs": [9, 4],
            "region_size": 3,
            "strategy": "S2",
        }
        for mode in ("g8", "g9"):
            with self.subTest(engine_mode=mode):
                res = solve_contract(puzzle, contract, budget_s=BUDGET_LADDER["R1"], engine_mode=mode)
                self.assertEqual(res["status"], "SAT")
                self.assertEqual(res["engine_mode"], mode)
                self.assertEqual(res["strategy"], "S2")
                self.assertEqual(res["regional_cost_before"], 3)
                self.assertEqual(res["regional_cost_after"], 2)
                self.assertEqual(res["regional_gain"], 1)
                self.assertEqual(res["lower_bound"], 2)
                self.assertEqual(res["slack"], 0)
                self.assertIsNotNone(res["path"])
                self.assertEqual(len(res["path"]), 2)
                verify_regional_path(
                    contract["inputs"],
                    contract["outputs"],
                    puzzle.value_limit,
                    res["path"],
                    max_steps=contract["region_size"] - 1,
                )

    def test_unsat_certification(self) -> None:
        puzzle = DummyPuzzle(id="synth_unsat", value_limit=20)
        # From [7], reaching [3] in <= 1 step is impossible (7/7=1, 7+7=14, 7*7=49>20).
        contract = {
            "region_id": "synth_unsat_r0",
            "inputs": [7],
            "outputs": [3],
            "region_size": 2,
            "strategy": "S0",
        }
        res = solve_contract(puzzle, contract, budget_s=BUDGET_LADDER["R1"], engine_mode="g8")
        self.assertEqual(res["status"], "UNSAT")
        self.assertIsNone(res["path"])
        self.assertIsNone(res["regional_cost_after"])
        self.assertEqual(res["regional_gain"], 0)
        self.assertEqual(res["lower_bound"], 2)
        self.assertEqual(res["regional_cost_before"], 2)
        self.assertEqual(res["engine_mode"], "g8")

    def test_time_limit_and_checkpoint_resumption(self) -> None:
        puzzle = DummyPuzzle(id="synth_timeout", value_limit=200)
        contract = {
            "region_id": "synth_timeout_r0",
            "inputs": [5, 11],
            "outputs": [82, 93, 188],
            "region_size": 10,
            "strategy": "S1",
        }
        # Zero budget forces an immediate TIME_LIMIT with a valid checkpoint.
        partial = solve_contract(puzzle, contract, budget_s=0.0, engine_mode="g8")
        self.assertEqual(partial["status"], "TIME_LIMIT")
        self.assertIsNone(partial["path"])
        self.assertIsNotNone(partial["checkpoint"])
        self.assertEqual(partial["checkpoint"]["min_steps"], 3)
        self.assertEqual(partial["lower_bound"], 3)

        # Resuming with the checkpoint must preserve/advance lower_bound.
        resumed = solve_contract(
            puzzle,
            contract,
            budget_s=0.01,
            engine_mode="g8",
            checkpoint=partial["checkpoint"],
        )
        self.assertIn(resumed["status"], {"TIME_LIMIT", "SAT", "UNSAT"})
        self.assertGreaterEqual(resumed["lower_bound"], partial["lower_bound"])

        # Mismatched contract with existing checkpoint must return ERROR.
        wrong_contract = dict(contract, outputs=[82])
        mismatch = solve_contract(
            puzzle,
            wrong_contract,
            budget_s=0.01,
            engine_mode="g8",
            checkpoint=partial["checkpoint"],
        )
        self.assertEqual(mismatch["status"], "ERROR")
        self.assertIsNone(mismatch["path"])

        # Progressive ladder helper resumes automatically across stages.
        prog = solve_contract_progressive(
            puzzle,
            contract,
            budgets=(0.0, 0.01),
            engine_mode="g8",
        )
        self.assertEqual(len(prog["stages"]), 2)
        self.assertEqual(prog["stages"][0]["status"], "TIME_LIMIT")
        self.assertIn(prog["status"], {"TIME_LIMIT", "SAT", "UNSAT"})
        self.assertGreaterEqual(prog["lower_bound"], 3)

    def test_rejects_invalid_arithmetic_and_free_constants(self) -> None:
        # 1. Free constant (operand 1 is not in inputs [7])
        with self.assertRaises(ValueError):
            verify_regional_path([7], [8], 100, [[8, "+", 7, 1]], max_steps=1)

        # 2. Inexact division (7 / 2 != 3)
        with self.assertRaises(ValueError):
            verify_regional_path([7, 2], [3], 100, [[3, "/", 7, 2]], max_steps=1)

        # 3. Non-positive subtraction (5 - 5 = 0, or 3 - 5 = -2)
        with self.assertRaises(ValueError):
            verify_regional_path([5], [0], 100, [[0, "-", 5, 5]], max_steps=1)
        with self.assertRaises(ValueError):
            verify_regional_path([3, 5], [2], 100, [[2, "-", 3, 5]], max_steps=1)

        # 4. Exceeds value_limit
        with self.assertRaises(ValueError):
            verify_regional_path([10], [100], 50, [[100, "*", 10, 10]], max_steps=1)

        # 5. Exceeds max_steps
        with self.assertRaises(ValueError):
            verify_regional_path([3], [9], 100, [[6, "+", 3, 3], [9, "+", 6, 3]], max_steps=1)

        # 6. Contract domain validation inside solve_contract
        puzzle = DummyPuzzle(id="domain_check", value_limit=20)
        bad_input = solve_contract(
            puzzle,
            {"inputs": [0], "outputs": [5], "region_size": 3},
            budget_s=0.1,
        )
        self.assertEqual(bad_input["status"], "ERROR")
        bad_output = solve_contract(
            puzzle,
            {"inputs": [5], "outputs": [21], "region_size": 3},
            budget_s=0.1,
        )
        self.assertEqual(bad_output["status"], "ERROR")
        bad_bool = solve_contract(
            puzzle,
            {"inputs": [True], "outputs": [2], "region_size": 3},
            budget_s=0.1,
        )
        self.assertEqual(bad_bool["status"], "ERROR")

        # 7. Forged SAT path from native solver with free constant is rejected -> ERROR
        forged_raw = {
            "status": "SAT",
            "reason": "native",
            "scope": "regional_value_dag",
            "path": [[8, "+", 7, 1]],  # 1 is a free constant!
            "lower_bound": 1,
            "cpu_seconds": 0.001,
            "states_explored": 1,
            "checkpoint": None,
        }
        with patch(
            "experiments.research_coordination.runs.cycle_g10_scaffold01.synthesis.regional_adapter._solve_g8",
            return_value=forged_raw,
        ):
            rejected = solve_contract(
                puzzle,
                {"inputs": [7], "outputs": [8], "region_size": 2},
                budget_s=0.1,
                engine_mode="g8",
            )
            self.assertEqual(rejected["status"], "ERROR")
            self.assertIsNone(rejected["path"])
            self.assertIn("path_verification_failed", rejected["reason"])

    def test_p0_controls_practice_0143_and_practice_0087_under_r1(self) -> None:
        """P0 control: recover strictly shorter replacements for practice_0143 (5->4)
        and practice_0087 (10->9) within R1 budget (0.25s)."""
        controls = [
            (
                DummyPuzzle(id="practice_0143", value_limit=17453938546836),
                {
                    "region_id": "d81502ff99fcf6bed21ec1b6ca39ee5030ba92415c9b2956d29364fa9fc7447f",
                    "inputs": [32, 1024],
                    "outputs": [64, 4096, 65536, 1048576],
                    "region_size": 5,
                    "strategy": "S0",
                },
                4,
            ),
            (
                DummyPuzzle(id="practice_0087", value_limit=910623171351959721),
                {
                    "region_id": "9da5e4ff033447a8e762365bedfe2f3b093082d4b517d87f723ef1affd53e4b1",
                    "inputs": [6],
                    "outputs": [1, 4, 5, 8, 32, 1024, 3328, 13312],
                    "region_size": 10,
                    "strategy": "S3",
                },
                9,
            ),
        ]

        for puzzle, contract, expected_after in controls:
            with self.subTest(puzzle_id=puzzle.id):
                res = solve_contract(
                    puzzle,
                    contract,
                    budget_s=BUDGET_LADDER["R1"],
                    engine_mode="g8",
                )
                self.assertEqual(res["status"], "SAT", msg=f"{puzzle.id} failed: {res}")
                self.assertEqual(res["regional_cost_before"], contract["region_size"])
                self.assertEqual(res["regional_cost_after"], expected_after)
                self.assertEqual(res["regional_gain"], 1)
                self.assertLess(res["cpu_seconds"], BUDGET_LADDER["R1"])
                self.assertIsNotNone(res["path"])
                verify_regional_path(
                    contract["inputs"],
                    contract["outputs"],
                    puzzle.value_limit,
                    res["path"],
                    max_steps=expected_after,
                )


if __name__ == "__main__":
    unittest.main()
