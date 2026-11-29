"""Unit tests for independent coupled validator and benchmark auditor."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import tempfile
import unittest

from elf_calculator.constructors.elf_baselines import Puzzle
from experiments.competitive_solver.validator.validate_coupled import (
    audit_benchmark_case,
    audit_coupled_contract,
    audit_coupled_replacement,
    audit_provenance_and_portfolio,
)


def _write_puzzles_csv(path: Path, puzzles: list[Puzzle]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.writer(fp)
        writer.writerow(["id", "starting_values", "targets", "value_limit", "registers"])
        for p in puzzles:
            writer.writerow(
                [
                    p.id,
                    json.dumps(list(p.starting_values)),
                    json.dumps(list(p.targets)),
                    str(p.value_limit),
                    str(p.registers),
                ]
            )


def _write_portfolio_csv(path: Path, rows: list[tuple[str, list[list]]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.writer(fp)
        writer.writerow(["id", "program"])
        for pid, prog in rows:
            writer.writerow([pid, json.dumps(prog, separators=(",", ":"))])


class CoupledValidatorTests(unittest.TestCase):
    def setUp(self) -> None:
        # Synthetic puzzle where coupled synthesis yields a genuine structural saving:
        # Seeds: r0=2, r1=3. Targets: [12, 18].
        # Incumbent (4 steps, 4 live DAG nodes, 0 dead, 0 duplicates):
        #   r2 = 2 + 2 = 4
        #   r3 = 4 * 3 = 12   (target)
        #   r4 = 3 * 3 = 9
        #   r5 = 9 * 2 = 18   (target)
        # Witness (3 steps, 3 live DAG nodes):
        #   r2 = 2 * 3 = 6
        #   r3 = 6 * 2 = 12   (target)
        #   r4 = 6 * 3 = 18   (target)
        self.puzzle = Puzzle("synthetic_coupled", [2, 3], [12, 18], 100)
        self.incumbent = [
            ["+", 0, 0, 2],  # 4
            ["*", 2, 1, 3],  # 12
            ["*", 1, 1, 4],  # 9
            ["*", 4, 0, 5],  # 18
        ]
        self.witness = [
            ["*", 0, 1, 2],  # 6
            ["*", 2, 0, 3],  # 12
            ["*", 2, 1, 4],  # 18
        ]
        self.valid_contract = {
            "region_a": [4, 12],
            "region_b": [9, 18],
            "union_nodes": [4, 9, 12, 18],
            "original_union_cost": 4,
            "inputs": [2, 3],
            "outputs": [12, 18],
        }
        self.valid_path = [
            (6, "*", 2, 3),
            (12, "*", 6, 2),
            (18, "*", 6, 3),
        ]

    # --- 1. audit_coupled_contract ---

    def test_contract_valid(self) -> None:
        res = audit_coupled_contract(self.puzzle, self.incumbent, self.valid_contract)
        self.assertTrue(res["valid"])
        self.assertTrue(res["convex"])
        self.assertEqual(res["union_size"], 4)
        self.assertEqual(res["original_union_cost"], 4)
        self.assertEqual(res["required_outputs"], [12, 18])

    def test_contract_flexible_boundary_valid(self) -> None:
        # Flexible contract with pulled node 9 absorbed into union.
        contract = {
            "region_a": [4, 12],
            "region_b": [18],
            "pulled_nodes": [9],
            "union_nodes": [4, 9, 12, 18],
            "original_union_cost": 4,
            "inputs": [2, 3],
            "outputs": [12, 18],
        }
        res = audit_coupled_contract(self.puzzle, self.incumbent, contract)
        self.assertTrue(res["valid"])
        self.assertTrue(res["flexible"])
        self.assertEqual(res["union_size"], 4)

    def test_contract_rejects_double_counted_union_cost(self) -> None:
        # Overlapping regions: region_a=[4, 12], region_b=[12, 9, 18] -> union size is 4, NOT 5.
        bad_contract = {
            "region_a": [4, 12],
            "region_b": [12, 9, 18],
            "union_nodes": [4, 9, 12, 18],
            "original_union_cost": 5,  # double-counted!
            "inputs": [2, 3],
            "outputs": [12, 18],
        }
        with self.assertRaisesRegex(ValueError, "original_union_cost"):
            audit_coupled_contract(self.puzzle, self.incumbent, bad_contract)

    def test_contract_rejects_duplicate_union_nodes(self) -> None:
        bad_contract = dict(self.valid_contract)
        bad_contract["union_nodes"] = [4, 9, 12, 12, 18]
        bad_contract["original_union_cost"] = 5
        with self.assertRaisesRegex(ValueError, "duplicate"):
            audit_coupled_contract(self.puzzle, self.incumbent, bad_contract)

    def test_contract_rejects_non_convex_chain(self) -> None:
        # Chain: 2 -> 4 -> 8 -> 16 (target=16).
        # Union = {4, 16} omits middle node 8, so input 8 has ancestor 4 in union -> non-convex!
        p = Puzzle("chain", [2], [16], 100)
        prog = [
            ["+", 0, 0, 1],  # 4
            ["+", 1, 1, 2],  # 8
            ["+", 2, 2, 3],  # 16
        ]
        bad_contract = {
            "region_a": [4],
            "region_b": [16],
            "union_nodes": [4, 16],
            "original_union_cost": 2,
            "inputs": [2, 8],
            "outputs": [4, 16],
        }
        with self.assertRaisesRegex(ValueError, "Convexity"):
            audit_coupled_contract(p, prog, bad_contract)

    def test_contract_rejects_missing_output(self) -> None:
        bad_contract = dict(self.valid_contract)
        bad_contract["outputs"] = [12]  # missing target 18
        with self.assertRaisesRegex(ValueError, "Output completeness"):
            audit_coupled_contract(self.puzzle, self.incumbent, bad_contract)

    # --- 2. audit_coupled_replacement ---

    def test_replacement_valid_with_candidate(self) -> None:
        res = audit_coupled_replacement(
            self.puzzle,
            self.incumbent,
            self.valid_contract,
            self.valid_path,
            candidate_program=self.witness,
        )
        self.assertTrue(res["valid"])
        self.assertEqual(res["global_dag_before"], 4)
        self.assertEqual(res["global_dag_after"], 3)
        self.assertEqual(res["global_dag_saved"], 1)
        self.assertEqual(res["physical_before"], 4)
        self.assertEqual(res["physical_after"], 3)
        self.assertEqual(res["physical_saved"], 1)

    def test_replacement_rejects_cycle_in_dict_path(self) -> None:
        # 6 = 12 / 2, 12 = 6 * 2 -> cycle!
        cyclic_path = {
            6: ("/", 12, 2),
            12: ("*", 6, 2),
            18: ("*", 6, 3),
        }
        with self.assertRaisesRegex(ValueError, "Cycle"):
            audit_coupled_replacement(
                self.puzzle, self.incumbent, self.valid_contract, cyclic_path
            )

    def test_replacement_rejects_free_constant(self) -> None:
        # Uses free constant 6 without producing it first.
        bad_path = [
            (12, "*", 6, 2),
            (18, "*", 6, 3),
        ]
        with self.assertRaisesRegex(ValueError, "free/unavailable"):
            audit_coupled_replacement(
                self.puzzle, self.incumbent, self.valid_contract, bad_path
            )

    def test_replacement_rejects_non_exact_division(self) -> None:
        bad_path = [
            (1, "/", 3, 2),  # 3 % 2 != 0
            (6, "*", 2, 3),
            (12, "*", 6, 2),
            (18, "*", 6, 3),
        ]
        with self.assertRaisesRegex(ValueError, "non-exact division"):
            audit_coupled_replacement(
                self.puzzle, self.incumbent, self.valid_contract, bad_path
            )

    def test_replacement_rejects_non_positive_subtraction(self) -> None:
        bad_path = [
            (0, "-", 2, 2),
            (6, "*", 2, 3),
            (12, "*", 6, 2),
            (18, "*", 6, 3),
        ]
        with self.assertRaisesRegex(ValueError, "out of bounds|non-positive"):
            audit_coupled_replacement(
                self.puzzle, self.incumbent, self.valid_contract, bad_path
            )

    def test_replacement_rejects_physical_regression(self) -> None:
        # Valid 5-step program (> 4-step incumbent).
        regressed = self.witness + [["+", 0, 1, 5], ["+", 5, 0, 6]]
        with self.assertRaisesRegex(ValueError, "Physical regression"):
            audit_coupled_replacement(
                self.puzzle,
                self.incumbent,
                self.valid_contract,
                self.valid_path,
                candidate_program=regressed,
            )

    # --- 3. audit_benchmark_case ---

    def test_benchmark_case_valid(self) -> None:
        case = {
            "puzzle": self.puzzle,
            "incumbent_program": self.incumbent,
            "witness_program": self.witness,
            "region_a": [4, 12],
            "region_b": [9, 18],
            "split": "dev",
        }
        res = audit_benchmark_case(case)
        self.assertTrue(res["valid"])
        self.assertEqual(res["physical_diff"], 1)
        self.assertEqual(res["structural_diff"], 1)
        self.assertEqual(res["incumbent_dead_instructions"], 0)
        self.assertEqual(res["incumbent_duplicate_producers"], 0)

    def test_benchmark_case_rejects_dead_instruction_in_incumbent(self) -> None:
        incumbent_with_dead = self.incumbent + [["+", 0, 1, 6]]  # 5 is dead!
        case = {
            "puzzle": self.puzzle,
            "incumbent_program": incumbent_with_dead,
            "witness_program": self.witness,
            "region_a": [4, 12],
            "region_b": [9, 18],
            "split": "dev",
        }
        with self.assertRaisesRegex(ValueError, "dead instructions"):
            audit_benchmark_case(case)

    def test_benchmark_case_rejects_duplicate_producer_in_incumbent(self) -> None:
        incumbent_with_dup = self.incumbent + [["+", 0, 0, 6]]  # duplicates 4!
        case = {
            "puzzle": self.puzzle,
            "incumbent_program": incumbent_with_dup,
            "witness_program": self.witness,
            "region_a": [4, 12],
            "region_b": [9, 18],
            "split": "dev",
        }
        with self.assertRaisesRegex(ValueError, "duplicate producer"):
            audit_benchmark_case(case)

    def test_benchmark_case_rejects_pure_scheduling_degradation(self) -> None:
        # Same live DAG (size 3), incumbent just has a duplicate instruction -> no structural diff.
        inc_dup = self.witness + [["*", 0, 1, 5]]  # recomputes 6
        case = {
            "puzzle": self.puzzle,
            "incumbent_program": inc_dup,
            "witness_program": self.witness,
            "region_a": [6],
            "region_b": [12, 18],
            "split": "holdout",
        }
        with self.assertRaisesRegex(ValueError, "structural DAG improvement"):
            audit_benchmark_case(case)

    # --- 4. audit_provenance_and_portfolio ---

    def test_provenance_and_portfolio_valid_improvement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            p_csv = tmp_dir / "puzzles.csv"
            b_csv = tmp_dir / "baseline.csv"
            c_csv = tmp_dir / "candidate.csv"
            _write_puzzles_csv(p_csv, [self.puzzle])
            _write_portfolio_csv(b_csv, [(self.puzzle.id, self.incumbent)])
            _write_portfolio_csv(c_csv, [(self.puzzle.id, self.witness)])

            res = audit_provenance_and_portfolio(p_csv, b_csv, c_csv)
            self.assertTrue(res["valid"])
            self.assertTrue(res["provenance_clean"])
            self.assertEqual(res["baseline_steps"], 4)
            self.assertEqual(res["candidate_steps"], 3)
            self.assertEqual(res["net_saved"], 1)
            self.assertEqual(res["regression_count"], 0)

    def test_provenance_rejects_tkm2261_id(self) -> None:
        tkm_puzzle = Puzzle("scored_0223", [2, 3], [12, 18], 100)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            p_csv = tmp_dir / "puzzles.csv"
            b_csv = tmp_dir / "baseline.csv"
            c_csv = tmp_dir / "candidate.csv"
            _write_puzzles_csv(p_csv, [tkm_puzzle])
            _write_portfolio_csv(b_csv, [("scored_0223", self.incumbent)])
            _write_portfolio_csv(c_csv, [("scored_0223", self.witness)])

            with self.assertRaisesRegex(ValueError, "Provenance violation"):
                audit_provenance_and_portfolio(p_csv, b_csv, c_csv)

    def test_portfolio_rejects_regression(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            p_csv = tmp_dir / "puzzles.csv"
            b_csv = tmp_dir / "baseline.csv"
            c_csv = tmp_dir / "candidate.csv"
            _write_puzzles_csv(p_csv, [self.puzzle])
            _write_portfolio_csv(b_csv, [(self.puzzle.id, self.witness)])  # 3 steps
            _write_portfolio_csv(c_csv, [(self.puzzle.id, self.incumbent)])  # 4 steps -> regression

            with self.assertRaisesRegex(ValueError, "Regression detected"):
                audit_provenance_and_portfolio(p_csv, b_csv, c_csv)


if __name__ == "__main__":
    unittest.main()
