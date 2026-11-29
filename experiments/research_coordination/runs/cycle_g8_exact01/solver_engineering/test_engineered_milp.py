"""Unit and smoke tests for engineered MILP formulations M0, M1, and M2."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
G7_EXACT = ROOT / "experiments/research_coordination/runs/cycle_g7_deep01/engines/exact"
for _p in (str(HERE), str(ROOT), str(G7_EXACT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from elf_calculator.constructors.elf_baselines import Puzzle
from engineered_milp import (
    IS_GLOBALLY_COMPLETE,
    MODEL_TYPE,
    WARM_START_SUPPORTED,
    presolve_pool,
    solve_formulation,
    verify_dag_witness,
)


FORMULATIONS = ("M0", "M1", "M2")


def _make_puzzle(starting_values, targets, value_limit=10_000, pid="synthetic"):
    return Puzzle(
        id=pid,
        starting_values=list(starting_values),
        targets=list(targets),
        value_limit=int(value_limit),
        registers=48,
    )


class TestEngineeredMilpSynthetic(unittest.TestCase):
    """Verify 100% agreement between M0, M1, and M2 on synthetic producer banks."""

    def _assert_all_agree(self, puzzle, pool, cutoff, expected_status, expected_len=None):
        results = {}
        for form in FORMULATIONS:
            graph, metrics = solve_formulation(puzzle, pool, cutoff, seconds=10.0, formulation=form)
            results[form] = (graph, metrics)
            self.assertEqual(metrics["status"], expected_status, f"{form} status mismatch: {metrics}")
            self.assertEqual(metrics["model_type"], MODEL_TYPE)
            self.assertFalse(metrics["is_globally_complete"])
            self.assertEqual(metrics["warm_start_supported"], WARM_START_SUPPORTED)
            for key in (
                "formulation",
                "presolve_cpu_s",
                "solve_cpu_s",
                "cpu_seconds",
                "wall_seconds",
                "variables",
                "constraints",
                "pool_rules_before",
                "pool_rules_after",
                "scc_max_size",
                "status",
                "best_found_length",
                "lower_bound",
                "gap",
                "peak_rss",
                "valid_witness",
                "solver_message",
            ):
                self.assertIn(key, metrics)
            if expected_status == "OPTIMAL":
                self.assertIsNotNone(graph, f"{form} returned None graph on OPTIMAL")
                self.assertTrue(metrics["valid_witness"], f"{form} invalid witness")
                ok, err = verify_dag_witness(puzzle, graph, cutoff)
                self.assertTrue(ok, f"{form} witness verification failed: {err}")
                if expected_len is not None:
                    self.assertEqual(len(graph), expected_len, f"{form} len mismatch")
                    self.assertEqual(metrics["best_found_length"], expected_len)
            elif expected_status == "INFEASIBLE":
                self.assertIsNone(graph, f"{form} returned graph on INFEASIBLE")
                self.assertFalse(metrics["valid_witness"])

        if expected_status == "OPTIMAL":
            lengths = {len(results[f][0]) for f in FORMULATIONS}
            self.assertEqual(len(lengths), 1, f"Optimal lengths disagreed: {lengths}")
        return results

    def test_cyclic_pool_with_2cycles_and_3cycles(self):
        """Pool containing reciprocal 2-cycles and a 3-cycle with a valid acyclic bypass."""
        # Seeds: {1, 2}, Target: {12}
        # 2-cycle between 4 and 6: 6 = 4 + 2, 4 = 6 - 2 (also 4 = 2 + 2 seed-only!)
        # 3-cycle among 8, 10, 14: 8 = 10 - 2, 10 = 14 - 4, 14 = 8 + 6
        # Acyclic optimal path: 4 = 2 + 2, 6 = 4 + 2, 12 = 6 + 6 (length 3)
        # Or 3 = 1 + 2, 6 = 3 * 2, 12 = 6 * 2 (length 3)
        puzzle = _make_puzzle([1, 2], [12])
        pool = {
            3: [("+", 1, 2), ("-", 4, 1), ("-", 5, 2)],
            4: [("+", 2, 2), ("-", 6, 2), ("+", 3, 1)],
            5: [("+", 3, 2), ("-", 6, 1)],
            6: [("+", 4, 2), ("*", 3, 2), ("-", 8, 2), ("+", 5, 1)],
            8: [("+", 6, 2), ("-", 10, 2)],
            10: [("+", 8, 2), ("-", 14, 4)],
            14: [("+", 8, 6), ("+", 10, 4)],
            12: [("+", 6, 6), ("*", 6, 2), ("+", 8, 4), ("-", 14, 2)],
        }
        res = self._assert_all_agree(puzzle, pool, cutoff=5, expected_status="OPTIMAL", expected_len=3)
        # M2 should eliminate dominated rules for 3 and 4 (both have seed-only rules)
        self.assertGreater(res["M2"][1]["dominated_rules_removed"], 0)
        # Cutoff 2 must be infeasible across all formulations
        self._assert_all_agree(puzzle, pool, cutoff=2, expected_status="INFEASIBLE")

    def test_pure_2cycle_without_seed_entry_is_infeasible(self):
        """Dead 2-cycle (10 <-> 12) with no seed-grounded entry must be infeasible."""
        puzzle = _make_puzzle([1, 2], [12])
        pool = {
            10: [("-", 12, 2)],
            12: [("+", 10, 2)],
        }
        res = self._assert_all_agree(puzzle, pool, cutoff=10, expected_status="INFEASIBLE")
        # M1 and M2 should detect infeasibility in presolve with 0 solver variables
        self.assertEqual(res["M1"][1]["variables"], 0)
        self.assertEqual(res["M2"][1]["variables"], 0)

    def test_dead_branches_and_unreachable_noise(self):
        """Pool with dead branches, unreachable cycles, and unused high-cost detours."""
        # Seeds: {2, 3}, Targets: {15, 18}
        # Optimal: 5 = 2 + 3, 15 = 5 * 3, 18 = 15 + 3 (length 3)
        # Alternative: 6 = 2 * 3, 18 = 6 * 3, 15 = 18 - 3 (length 3)
        puzzle = _make_puzzle([2, 3], [15, 18])
        pool = {
            5: [("+", 2, 3), ("-", 8, 3)],
            6: [("*", 2, 3), ("-", 9, 3)],
            8: [("+", 5, 3), ("+", 6, 2)],  # can't reach targets if not used, or dead branch
            9: [("+", 6, 3)],
            15: [("*", 5, 3), ("-", 18, 3)],
            18: [("+", 15, 3), ("*", 6, 3)],
            # Dead forward-reachable branch (never used by any target)
            7: [("+", 5, 2)],
            21: [("*", 7, 3)],
            # Dead unreachable cycle
            100: [("+", 98, 2)],
            98: [("-", 100, 2)],
        }
        res = self._assert_all_agree(puzzle, pool, cutoff=6, expected_status="OPTIMAL", expected_len=3)
        # Presolve in M1/M2 must drop 7, 21, 98, 100
        self.assertLess(res["M1"][1]["pool_rules_after"], res["M0"][1]["pool_rules_before"])
        # M2 adds 2-cycle cut on (15, 18) and eliminates dominated rules for 5 and 6
        self.assertGreaterEqual(res["M2"][1]["two_cycle_cuts"], 1)
        self.assertGreaterEqual(res["M2"][1]["dominated_rules_removed"], 2)
        self._assert_all_agree(puzzle, pool, cutoff=2, expected_status="INFEASIBLE")

    def test_seed_only_dominated_rule_preserves_multi_target_sharing(self):
        """Dominated seed-only rule elimination must never hurt sharing across targets."""
        # Seeds: {2, 5}, Targets: {10, 20, 30}
        # 10 has seed-only (2 * 5) AND non-seed (20 / 2).
        # 20 has (10 + 10) and (30 - 10).
        # 30 has (20 + 10).
        # Keeping only 10 = 2 * 5 still allows optimal DAG of length 3: {10, 20, 30}.
        puzzle = _make_puzzle([2, 5], [10, 20, 30])
        pool = {
            10: [("*", 2, 5), ("/", 20, 2)],
            20: [("+", 10, 10), ("-", 30, 10)],
            30: [("+", 20, 10)],
        }
        res = self._assert_all_agree(puzzle, pool, cutoff=4, expected_status="OPTIMAL", expected_len=3)
        self.assertEqual(res["M2"][1]["dominated_rules_removed"], 1)
        # After dropping 10 = 20 / 2, the 2-cycle (10 <-> 20) disappears completely in M2!
        self.assertLess(res["M2"][1]["scc_max_size"], res["M0"][1]["scc_max_size"])

    def test_2cycle_between_non_seed_nodes_inside_larger_scc(self):
        """A larger cyclic SCC with reciprocal arcs exercises M2 2-cycle + active-consumer cuts."""
        # Seeds: {1, 3}, Targets: {11, 14}
        # 4 = 1 + 3 (seed-only)
        # 7 = 4 + 3, 7 = 10 - 3
        # 10 = 7 + 3, 10 = 11 - 1, 10 = 13 - 3
        # 11 = 10 + 1, 11 = 14 - 3
        # 13 = 10 + 3, 13 = 14 - 1
        # 14 = 11 + 3, 14 = 13 + 1, 14 = 7 + 7
        # Optimal: 4 = 1+3, 7 = 4+3, 10 = 7+3, 11 = 10+1, 14 = 11+3 (length 5)
        # Or: 4 = 1+3, 7 = 4+3, 14 = 7+7, 11 = 14-3 (length 4!)
        puzzle = _make_puzzle([1, 3], [11, 14])
        pool = {
            4: [("+", 1, 3), ("-", 7, 3)],
            7: [("+", 4, 3), ("-", 10, 3)],
            10: [("+", 7, 3), ("-", 11, 1), ("-", 13, 3)],
            11: [("+", 10, 1), ("-", 14, 3)],
            13: [("+", 10, 3), ("-", 14, 1)],
            14: [("+", 11, 3), ("+", 13, 1), ("+", 7, 7)],
        }
        res = self._assert_all_agree(puzzle, pool, cutoff=6, expected_status="OPTIMAL", expected_len=4)
        self.assertGreater(res["M2"][1]["two_cycle_cuts"], 0)
        self.assertGreater(res["M2"][1]["active_consumer_cuts"], 0)
        self._assert_all_agree(puzzle, pool, cutoff=3, expected_status="INFEASIBLE")

    def test_all_targets_already_seeds(self):
        puzzle = _make_puzzle([2, 3], [2, 3])
        self._assert_all_agree(puzzle, {}, cutoff=0, expected_status="OPTIMAL", expected_len=0)


class TestEngineeredMilpRealSmoke(unittest.TestCase):
    """Smoke test comparing M0 vs M1 vs M2 on a real eligible puzzle pool (scored_0630)."""

    def test_real_puzzle_scored_0630_agreement(self):
        manifest_path = ROOT / "experiments/research_coordination/runs/cycle_g7_deep01/manifest.json"
        if not manifest_path.exists():
            self.skipTest("G7 manifest not present")
        from engine import input_pool  # imported from G7_EXACT

        manifest = json.loads(manifest_path.read_text())
        pid = "scored_0630"
        with (ROOT / manifest["puzzles"]).open(newline="") as stream:
            puzzle = next(Puzzle.from_dict(r) for r in csv.DictReader(stream) if r["id"] == pid)
        with (ROOT / manifest["baseline"]).open(newline="") as stream:
            program = next(json.loads(r["program"]) for r in csv.DictReader(stream) if r["id"] == pid)

        pool, _ = input_pool(puzzle, program)
        cutoff = len(program) - 1

        outputs = {}
        for form in FORMULATIONS:
            graph, metrics = solve_formulation(puzzle, pool, cutoff, seconds=10.0, formulation=form)
            outputs[form] = (graph, metrics)
            self.assertIn(metrics["status"], ("OPTIMAL", "INFEASIBLE", "FEASIBLE_NOT_PROVEN", "TIME_LIMIT"))
            if graph is not None:
                ok, err = verify_dag_witness(puzzle, graph, cutoff)
                self.assertTrue(ok, f"{form} invalid witness on {pid}: {err}")

        # If all three finished with proven status, they must agree 100%!
        statuses = {outputs[f][1]["status"] for f in FORMULATIONS}
        if statuses <= {"OPTIMAL", "INFEASIBLE"}:
            self.assertEqual(len(statuses), 1, f"Formulations disagreed on {pid}: {statuses}")
            if "OPTIMAL" in statuses:
                lens = {outputs[f][1]["best_found_length"] for f in FORMULATIONS}
                self.assertEqual(len(lens), 1, f"Optimal lengths disagreed on {pid}: {lens}")


if __name__ == "__main__":
    unittest.main()
