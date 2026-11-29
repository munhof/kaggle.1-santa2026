"""Unit tests for G6-B flexible frontier selection and contract validation."""

import copy
import csv
import json
from pathlib import Path
import unittest

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import recipes

from experiments.research_coordination.runs.cycle_g6b_a7c4e2b9.frontier_selection.flexible_frontier import (
    analyze_region_dependencies,
    build_contract,
    canonical_rule,
    select_flexible_contracts,
    validate_contract,
)


REPO_ROOT = Path(__file__).resolve().parents[5]


def make_synthetic_puzzle():
    """Synthetic puzzle with an expensive external anchor (24) and shared base (2)."""
    puzzle = Puzzle(
        id="synthetic_0001",
        starting_values=[1],
        targets=[24, 25, 26, 30, 31, 32],
        value_limit=1000,
    )
    # 24 has exclusive ancestors {3, 6, 12} (besides shared 2).
    # 30 has exclusive ancestors {4, 8, 10, 20} (besides shared 2).
    # Block [25, 26] uses 24; 31 and 32 use 30.
    inc_graph = {
        2: ("+", 1, 1),
        3: ("+", 2, 1),
        4: ("+", 2, 2),
        6: ("+", 3, 3),
        8: ("+", 4, 4),
        10: ("+", 8, 2),
        12: ("+", 6, 6),
        20: ("+", 10, 10),
        24: ("+", 12, 12),
        25: ("+", 24, 1),
        26: ("+", 24, 2),
        30: ("+", 20, 10),
        31: ("+", 30, 1),
        32: ("+", 30, 2),
    }
    return puzzle, inc_graph


class TestFlexibleFrontier(unittest.TestCase):
    def test_canonical_rule(self):
        self.assertEqual(canonical_rule("+", 10, 3), ("+", 3, 10))
        self.assertEqual(canonical_rule("*", 7, 2), ("*", 2, 7))
        self.assertEqual(canonical_rule("-", 10, 3), ("-", 10, 3))
        self.assertEqual(canonical_rule("/", 10, 2), ("/", 10, 2))
        with self.assertRaises(ValueError):
            canonical_rule("^", 2, 3)

    def test_analyze_region_dependencies_synthetic(self):
        puzzle, inc_graph = make_synthetic_puzzle()
        analysis = analyze_region_dependencies(puzzle, inc_graph, [25, 26])

        self.assertEqual(analysis["outputs"], [25, 26])
        self.assertEqual(analysis["removed"], [25, 26])
        self.assertEqual(analysis["outgoing_edges"], [])
        self.assertIn(24, analysis["survivor"])
        self.assertIn(24, analysis["external_required_values"])

        info_24 = analysis["frontier_candidates"][24]
        self.assertEqual(info_24["external_consumers"], [24])
        self.assertEqual(info_24["external_consumer_count"], 1)
        self.assertEqual(info_24["exclusive_ancestors"], [3, 6, 12])
        self.assertEqual(info_24["exclusive_closure_cost"], 4)
        self.assertEqual(info_24["full_closure_cost"], 5)  # {2, 3, 6, 12, 24}

        # Shared base 2 is needed by all external targets -> no exclusive ancestors.
        info_2 = analysis["frontier_candidates"][2]
        self.assertEqual(info_2["exclusive_ancestors"], [])
        self.assertGreater(info_2["external_consumer_count"], 1)

        metrics = analysis["closure_metrics"]
        self.assertEqual(metrics["survivor_nodes"], len(analysis["survivor"]))
        self.assertGreaterEqual(metrics["frontier_closure_ratio"], 0.0)
        self.assertLessEqual(metrics["frontier_closure_ratio"], 1.0)

    def test_strategy_f0_control(self):
        puzzle, inc_graph = make_synthetic_puzzle()
        c0 = build_contract(puzzle, inc_graph, [25, 26], strategy="F0")
        self.assertIsNotNone(c0)
        self.assertTrue(validate_contract(puzzle, inc_graph, c0))
        self.assertEqual(c0["strategy"], "F0")
        self.assertEqual(c0["frontier_kept"], c0["frontier_initial"])
        self.assertEqual(c0["frontier_removed"], [])
        self.assertEqual(c0["frontier_replaced"], [])
        self.assertEqual(c0["rebuilt_dependencies"], [])
        self.assertEqual(c0["outputs"], [25, 26])
        # Verify canonicalized commutative rules in survivor and removed.
        for row in c0["survivor"] + c0["removed"]:
            _, op, left, right = row
            if op in ("+", "*"):
                self.assertLessEqual(left, right)

    def test_strategy_f1_removes_costly_anchor_and_rebuilds_dependency(self):
        puzzle, inc_graph = make_synthetic_puzzle()
        c1 = build_contract(
            puzzle, inc_graph, [25, 26], strategy="F1", remove_anchors=(24,)
        )
        self.assertIsNotNone(c1)
        self.assertTrue(validate_contract(puzzle, inc_graph, c1))
        self.assertIn(24, c1["frontier_removed"])
        self.assertNotIn(24, c1["frontier_kept"])
        # 24 and its exclusive ancestors {3, 6, 12} must be removed from survivor.
        survivor_keys = {row[0] for row in c1["survivor"]}
        for node in (3, 6, 12, 24):
            self.assertNotIn(node, survivor_keys)
        # Shared base 2 must remain in survivor for external targets 30, 31, 32.
        self.assertIn(2, survivor_keys)
        # 24 must be in rebuilt_dependencies and unioned into outputs.
        self.assertIn(24, c1["rebuilt_dependencies"])
        self.assertEqual(c1["outputs"], [24, 25, 26])

    def test_strategy_f1_shared_anchor_without_exclusive_ancestors(self):
        puzzle, inc_graph = make_synthetic_puzzle()
        # Anchor 2 has no exclusive ancestors; F1 must exclude it from frontier_kept
        # while keeping survivor intact.
        c0 = build_contract(puzzle, inc_graph, [25, 26], strategy="F0")
        c1 = build_contract(
            puzzle, inc_graph, [25, 26], strategy="F1", remove_anchors=(2,)
        )
        self.assertTrue(validate_contract(puzzle, inc_graph, c1))
        self.assertIn(2, c1["frontier_removed"])
        self.assertNotIn(2, c1["frontier_kept"])
        self.assertEqual(c1["rebuilt_dependencies"], [])
        self.assertEqual(len(c1["survivor"]), len(c0["survivor"]))

    def test_strategy_f2_anchor_replacement(self):
        puzzle, inc_graph = make_synthetic_puzzle()
        c2 = build_contract(
            puzzle, inc_graph, [25, 26], strategy="F2", replace_anchors=(24,)
        )
        self.assertTrue(validate_contract(puzzle, inc_graph, c2))
        self.assertEqual(c2["strategy"], "F2")
        self.assertIn(24, c2["frontier_replaced"])
        self.assertNotIn(24, c2["frontier_kept"])
        self.assertIn(24, c2["rebuilt_dependencies"])
        self.assertIn(24, c2["outputs"])

    def test_strategy_f3_joint_flexible_frontier(self):
        puzzle, inc_graph = make_synthetic_puzzle()
        c3 = build_contract(
            puzzle,
            inc_graph,
            [25, 26],
            strategy="F3",
            remove_anchors=(2,),
            replace_anchors=(24,),
        )
        self.assertTrue(validate_contract(puzzle, inc_graph, c3))
        self.assertEqual(c3["strategy"], "F3")
        self.assertIn(2, c3["frontier_removed"])
        self.assertIn(24, c3["frontier_replaced"])
        self.assertNotIn(2, c3["frontier_kept"])
        self.assertNotIn(24, c3["frontier_kept"])
        self.assertIn(24, c3["rebuilt_dependencies"])

        # Auto F3 selection without explicit anchors must also produce a valid contract.
        c3_auto = build_contract(puzzle, inc_graph, [25, 26], strategy="F3")
        self.assertTrue(validate_contract(puzzle, inc_graph, c3_auto))

    def test_validate_contract_rejects_cycles(self):
        puzzle, inc_graph = make_synthetic_puzzle()
        contract = build_contract(puzzle, inc_graph, [25, 26], strategy="F0")
        bad = copy.deepcopy(contract)
        # Inject a cycle into survivor: 2 = 4 - 2 (arithmetic valid, cyclic with 4 = 2 + 2).
        for row in bad["survivor"]:
            if row[0] == 2:
                row[1], row[2], row[3] = "-", 4, 2
        with self.assertRaises(ValueError):
            validate_contract(puzzle, inc_graph, bad)

    def test_validate_contract_rejects_bad_arithmetic(self):
        puzzle, inc_graph = make_synthetic_puzzle()
        contract = build_contract(puzzle, inc_graph, [25, 26], strategy="F0")
        bad = copy.deepcopy(contract)
        bad["removed"][0] = [25, "+", 24, 2]  # 24 + 2 != 25
        with self.assertRaises(ValueError):
            validate_contract(puzzle, inc_graph, bad)

    def test_validate_contract_rejects_dangling_external_dependency(self):
        puzzle, inc_graph = make_synthetic_puzzle()
        contract = build_contract(
            puzzle, inc_graph, [25, 26], strategy="F1", remove_anchors=(24,)
        )
        bad = copy.deepcopy(contract)
        bad["rebuilt_dependencies"] = []
        bad["outputs"] = [25, 26]
        with self.assertRaises(ValueError):
            validate_contract(puzzle, inc_graph, bad)

    def test_validate_contract_rejects_frontier_seed_overlap(self):
        puzzle, inc_graph = make_synthetic_puzzle()
        contract = build_contract(puzzle, inc_graph, [25, 26], strategy="F0")
        bad = copy.deepcopy(contract)
        bad["frontier_kept"] = sorted(set(bad["frontier_kept"]) | {1})
        with self.assertRaises(ValueError):
            validate_contract(puzzle, inc_graph, bad)

    def test_real_practice_puzzle_all_strategies(self):
        puzzles_path = REPO_ROOT / "practice_puzzles.csv"
        best_path = (
            REPO_ROOT
            / "experiments/research_coordination/runs/cycle_g6a_7wdnoib5/validator/final/practice_best.csv"
        )
        with puzzles_path.open(newline="") as handle:
            puzzle = Puzzle.from_dict(next(csv.DictReader(handle)))
        program = None
        with best_path.open(newline="") as handle:
            for row in csv.DictReader(handle):
                if row["id"] == puzzle.id:
                    program = json.loads(row["program"])
                    break
        self.assertIsNotNone(program)
        validate(puzzle, program)
        inc_graph = recipes(puzzle, program)

        for strategy in ("F0", "F1", "F2", "F3"):
            contracts = select_flexible_contracts(
                puzzle,
                inc_graph,
                strategy=strategy,
                block_sizes=(2, 4, 6, 8),
                max_contracts=10,
            )
            self.assertGreater(len(contracts), 0)
            self.assertLessEqual(len(contracts), 10)
            sizes = [len(c["goals"]) for c in contracts]
            self.assertTrue(any(4 <= s <= 8 for s in sizes))
            self.assertTrue(any(s == 2 for s in sizes))
            for contract in contracts:
                self.assertTrue(validate_contract(puzzle, inc_graph, contract))
                # Ensure JSON-serializability.
                serialized = json.dumps(contract)
                self.assertIsInstance(serialized, str)


if __name__ == "__main__":
    unittest.main()
