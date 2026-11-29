"""Unit tests for experiments.competitive_solver.coupled_miner."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import unittest

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from experiments.competitive_solver.coupled_miner import (
    COUPLING_CLASSES,
    make_coupled_contract,
    mine_coupled_contracts,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
REQUIRED_CONTRACT_FIELDS = {
    "puzzle_id",
    "contract_id",
    "region_a",
    "region_b",
    "union_nodes",
    "union_size",
    "inputs",
    "outputs",
    "input_count",
    "output_count",
    "external_consumers",
    "affected_targets",
    "shared_producers",
    "private_producers",
    "dependencies",
    "coupling_type",
    "boundary_type",
    "original_union_cost",
    "priority_score",
}


def _make_synthetic_puzzle_and_program() -> tuple[Puzzle, list[list[object]]]:
    """Build a valid multi-target DAG with hubs, products, shared preds, and related outputs.

    Seeds: r0=2, r1=3, r2=5
    Live producers:
      r3 = 2 + 3 = 5? (avoid seed collision: use distinct values)
      r3 = 2 + 5 = 7       (hub: used by 14, 21, 10)
      r4 = 7 * 2 = 14      (private mult when coupled with 28)
      r5 = 14 * 2 = 28     (target 1)
      r6 = 7 * 3 = 21      (private mult when coupled with 26)
      r7 = 21 + 5 = 26     (target 2, |28 - 26| = 2 -> related_outputs)
      r8 = 7 + 3 = 10      (used by 30)
      r9 = 10 * 3 = 30     (target 3, |30 - 28| = 2, gcd(30, 26)=2, gcd(21, 30)=3)
      r10 = 14 + 21 = 35   (target 4, consumes from both 14 and 21)
    """
    puzzle = Puzzle(
        id="synthetic_coupled_01",
        starting_values=[2, 3, 5],
        targets=[28, 26, 30, 35],
        value_limit=1000,
    )
    program = [
        ["+", 0, 2, 3],   # r3 = 7
        ["*", 3, 0, 4],   # r4 = 14
        ["*", 4, 0, 5],   # r5 = 28 (target)
        ["*", 3, 1, 6],   # r6 = 21
        ["+", 6, 2, 7],   # r7 = 26 (target)
        ["+", 3, 1, 8],   # r8 = 10
        ["*", 8, 1, 9],   # r9 = 30 (target)
        ["+", 4, 6, 10],  # r10 = 35 (target)
    ]
    validate(puzzle, program)
    return puzzle, program


class CoupledMinerTest(unittest.TestCase):
    def test_make_coupled_contract_disjoint_and_fields(self) -> None:
        puzzle, program = _make_synthetic_puzzle_and_program()
        # region_a = {7, 14}, region_b = {28, 21} -> union = {7, 14, 21, 28}
        # inputs: 2, 3, 5 (all seeds -> convex)
        # outputs: 7 (consumed by 10), 14 (consumed by 35), 21 (consumed by 26, 35), 28 (target)
        contract = make_coupled_contract(
            puzzle, program, [14, 7], [28, 21], coupling_type="hub_connected"
        )
        self.assertEqual(set(contract.keys()), REQUIRED_CONTRACT_FIELDS)
        self.assertEqual(contract["puzzle_id"], puzzle.id)
        self.assertEqual(len(contract["contract_id"]), 64)
        self.assertEqual(contract["region_a"], [7, 14])
        self.assertEqual(contract["region_b"], [21, 28])
        self.assertEqual(contract["union_nodes"], [7, 14, 21, 28])
        self.assertEqual(contract["union_size"], 4)
        self.assertEqual(contract["original_union_cost"], 4)
        self.assertEqual(contract["inputs"], [2, 3, 5])
        self.assertEqual(contract["input_count"], 3)
        self.assertEqual(contract["outputs"], [7, 14, 21, 28])
        self.assertEqual(contract["output_count"], 4)
        self.assertEqual(contract["external_consumers"], [[7, 10], [14, 35], [21, 26], [21, 35]])
        self.assertEqual(contract["affected_targets"], [26, 28, 30, 35])
        # 7 is consumed by 14 (in A) and 21 (in B) -> shared_producers includes 7
        self.assertIn(7, contract["shared_producers"])
        self.assertEqual(contract["private_producers"], [])
        # Direct edges between A={7,14} and B={21,28}: 7->21, 14->28
        self.assertEqual(contract["dependencies"], [[7, 21], [14, 28]])
        self.assertEqual(contract["coupling_type"], "hub_connected")
        self.assertEqual(contract["boundary_type"], "fixed")
        self.assertIsInstance(contract["priority_score"], float)

        # Determinism check
        contract2 = make_coupled_contract(
            puzzle, program, [7, 14], [21, 28], coupling_type="hub_connected"
        )
        self.assertEqual(contract["contract_id"], contract2["contract_id"])

    def test_make_coupled_contract_overlapping_cost_and_private_producers(self) -> None:
        puzzle, program = _make_synthetic_puzzle_and_program()
        # region_a = {14, 28, 35}, region_b = {14, 21, 26, 35}
        # Overlap = {14, 35}, union = {14, 21, 26, 28, 35} (size 5, NOT 3+4=7)
        # 14 is only consumed by 28 and 35 (both in union) -> 14 is a private producer!
        # 21 is only consumed by 26 and 35 (both in union) -> 21 is a private producer!
        contract = make_coupled_contract(
            puzzle, program, [14, 28, 35], [14, 21, 26, 35], coupling_type="shared_hub"
        )
        self.assertEqual(contract["union_nodes"], [14, 21, 26, 28, 35])
        self.assertEqual(contract["union_size"], 5)
        self.assertEqual(contract["original_union_cost"], 5)
        self.assertEqual(contract["inputs"], [2, 3, 5, 7])
        self.assertEqual(contract["outputs"], [26, 28, 35])
        self.assertEqual(contract["external_consumers"], [])
        self.assertEqual(contract["private_producers"], [14, 21])
        self.assertEqual(contract["affected_targets"], [26, 28, 35])
        # 14 and 35 are in overlap; 21 is consumed by 26 (B) and 35 (A&B)
        self.assertEqual(contract["shared_producers"], [14, 21, 35])

    def test_make_coupled_contract_rejects_non_convex(self) -> None:
        puzzle, program = _make_synthetic_puzzle_and_program()
        # 7 -> 14 -> 28. Picking {7} and {28} omits 14, which depends on 7 -> non-convex!
        with self.assertRaises(ValueError):
            make_coupled_contract(puzzle, program, [7], [28])

    def test_make_coupled_contract_rejects_empty_or_non_live(self) -> None:
        puzzle, program = _make_synthetic_puzzle_and_program()
        with self.assertRaises(ValueError):
            make_coupled_contract(puzzle, program, [], [7])
        with self.assertRaises(ValueError):
            make_coupled_contract(puzzle, program, [7], [])
        # Seed value 2 is not a live producer
        with self.assertRaises(ValueError):
            make_coupled_contract(puzzle, program, [2, 7], [14])
        # Non-existent value 999
        with self.assertRaises(ValueError):
            make_coupled_contract(puzzle, program, [7], [999])

    def test_mine_coupled_contracts_dedup_ranking_and_stats(self) -> None:
        puzzle, program = _make_synthetic_puzzle_and_program()
        contracts, stats = mine_coupled_contracts(
            puzzle,
            program,
            max_contracts=16,
            min_region_size=2,
            max_region_size=4,
            max_union_size=7,
            max_inputs=6,
        )
        self.assertGreater(len(contracts), 0)
        self.assertLessEqual(len(contracts), 16)
        self.assertEqual(stats["puzzle_id"], puzzle.id)
        self.assertGreaterEqual(stats["total_enumerated"], stats["unique_unions"])
        self.assertEqual(stats["contracts_returned"], len(contracts))
        self.assertEqual(set(stats["by_coupling_type"].keys()), set(COUPLING_CLASSES))
        self.assertGreaterEqual(stats["cpu_seconds"], 0.0)
        self.assertEqual(sum(stats["by_coupling_type"].values()), stats["unique_unions"])

        # Deduplication by union_nodes and invariant checks
        seen_unions: set[frozenset[int]] = set()
        scores: list[float] = []
        for c in contracts:
            self.assertEqual(set(c.keys()), REQUIRED_CONTRACT_FIELDS)
            u = frozenset(c["union_nodes"])
            self.assertNotIn(u, seen_unions)
            seen_unions.add(u)
            self.assertLessEqual(c["union_size"], 7)
            self.assertLessEqual(c["input_count"], 6)
            self.assertEqual(c["original_union_cost"], c["union_size"])
            self.assertEqual(c["boundary_type"], "fixed")
            self.assertIn(c["coupling_type"], COUPLING_CLASSES)
            scores.append(c["priority_score"])
            # Round-trip validation through make_coupled_contract
            rebuilt = make_coupled_contract(
                puzzle,
                program,
                c["region_a"],
                c["region_b"],
                coupling_type=c["coupling_type"],
            )
            self.assertEqual(c, rebuilt)

        self.assertEqual(scores, sorted(scores, reverse=True))

        # Determinism check
        contracts2, _ = mine_coupled_contracts(
            puzzle,
            program,
            max_contracts=16,
            min_region_size=2,
            max_region_size=4,
            max_union_size=7,
            max_inputs=6,
        )
        self.assertEqual(contracts, contracts2)

    def test_mine_coupled_contracts_on_real_practice_puzzle(self) -> None:
        puzzles_csv = REPO_ROOT / "practice_puzzles.csv"
        portfolio_csv = (
            REPO_ROOT
            / "experiments/research_coordination/runs/cycle_43zo97pl/validator/expanded/combined_practice.csv"
        )
        if not puzzles_csv.exists() or not portfolio_csv.exists():
            self.skipTest("practice data not available")

        with puzzles_csv.open("r", encoding="utf-8", newline="") as f:
            puzzle = Puzzle.from_dict(next(csv.DictReader(f)))
        with portfolio_csv.open("r", encoding="utf-8", newline="") as f:
            programs = {row["id"]: json.loads(row["program"]) for row in csv.DictReader(f)}
        program = programs[puzzle.id]

        contracts, stats = mine_coupled_contracts(puzzle, program, max_contracts=24)
        self.assertGreater(len(contracts), 0)
        self.assertLessEqual(len(contracts), 24)
        self.assertGreater(stats["unique_unions"], 0)
        self.assertLess(stats["cpu_seconds"], 5.0)

        seen_unions: set[frozenset[int]] = set()
        for c in contracts:
            u = frozenset(c["union_nodes"])
            self.assertNotIn(u, seen_unions)
            seen_unions.add(u)
            self.assertEqual(c["original_union_cost"], c["union_size"])
            self.assertLessEqual(c["union_size"], 12)
            self.assertLessEqual(c["input_count"], 10)
            rebuilt = make_coupled_contract(
                puzzle,
                program,
                c["region_a"],
                c["region_b"],
                coupling_type=c["coupling_type"],
            )
            self.assertEqual(c["contract_id"], rebuilt["contract_id"])


if __name__ == "__main__":
    unittest.main()
