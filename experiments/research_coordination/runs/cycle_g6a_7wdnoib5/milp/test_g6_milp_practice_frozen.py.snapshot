from types import SimpleNamespace
import unittest
from unittest.mock import patch

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from run_g6_milp import assess_arm, checked_graph, graph_key, solve_pool


class AnchoredMilpTests(unittest.TestCase):
    def setUp(self):
        self.puzzle = Puzzle("fixture", [2], [8], 100)
        self.pool = {4: (("+", 2, 2),), 8: (("*", 2, 4),)}

    def test_frontier_requires_paid_producer(self):
        graph, info = solve_pool(self.puzzle, self.pool, 1, 1.0)
        self.assertIsNone(graph)
        self.assertEqual(info["milp_status"], "INFEASIBLE")
        graph, info = solve_pool(self.puzzle, self.pool, 2, 1.0)
        self.assertEqual(graph, {4: ("+", 2, 2), 8: ("*", 2, 4)})
        self.assertEqual(info["milp_status"], "OPTIMAL")

    def test_timeout_keeps_valid_witness_but_is_not_a_certificate(self):
        with patch("run_g6_milp.milp", return_value=SimpleNamespace(
                status=1, message="Time limit reached", x=[1.0, 1.0])):
            graph, info = solve_pool(self.puzzle, self.pool, 2, 1.0)
        self.assertEqual(info["milp_status"], "TIME_LIMIT")
        self.assertEqual(len(graph), 2)

    def test_cyclic_arithmetic_valid_rules_are_rejected(self):
        puzzle = Puzzle("cycle", [2], [8], 100)
        cyclic = {4: (("/", 8, 2),), 8: (("*", 4, 2),)}
        graph, info = solve_pool(puzzle, cyclic, 2, 1.0)
        self.assertIsNone(graph)
        self.assertEqual(info["milp_status"], "INFEASIBLE")

    def test_anchor_cannot_be_implicitly_free_in_loaded_dag(self):
        with self.assertRaisesRegex(ValueError, "missing producer"):
            checked_graph(self.puzzle, [[8, "*", 2, 4]])

    def test_duplicate_producer_is_invalid(self):
        with self.assertRaisesRegex(ValueError, "duplicate producer"):
            checked_graph(self.puzzle, [[4, "+", 2, 2], [4, "*", 2, 2], [8, "*", 2, 4]])

    def test_fractional_timeout_point_is_not_accepted(self):
        with patch("run_g6_milp.milp", return_value=SimpleNamespace(
                status=1, message="Time limit reached", x=[0.75, 1.0])):
            graph, info = solve_pool(self.puzzle, self.pool, 2, 1.0)
        self.assertEqual(info["milp_status"], "TIME_LIMIT")
        self.assertIsNone(graph)
        self.assertFalse(info["valid_witness"])


    def test_joint_arm_is_the_only_one_that_can_share_the_paid_hub(self):
        puzzle = Puzzle("joint", [2, 3, 5, 7, 12], [22, 26], 1000)
        baseline = [["*", 1, 2, 5], ["+", 5, 3, 6], ["*", 1, 3, 7], ["+", 7, 2, 8]]
        base = checked_graph(puzzle, [[15, "*", 3, 5], [22, "+", 15, 7],
                                      [21, "*", 3, 7], [26, "+", 21, 5]])
        a = checked_graph(puzzle, [[24, "+", 12, 12], [22, "-", 24, 2],
                                   [21, "*", 3, 7], [26, "+", 21, 5]])
        b = checked_graph(puzzle, [[15, "*", 3, 5], [22, "+", 15, 7],
                                   [24, "+", 12, 12], [26, "+", 24, 2]])
        alternatives_a = {graph_key(a): (a, "G6-A", "RA")}
        alternatives_b = {graph_key(b): (b, "G6-B", "RB")}
        for additional in (alternatives_a, alternatives_b):
            code, row, _ = assess_arm(puzzle, baseline, base, set(graph_key(base)), {},
                                      additional, 1.0, 0.0, 1)
            self.assertEqual(len(code), 4)
            self.assertEqual(row["milp_status"], "INFEASIBLE")
        code, row, dags = assess_arm(puzzle, baseline, base, set(graph_key(base)), {},
                                    alternatives_a | alternatives_b, 1.0, 0.0, 1)
        validate(puzzle, code)
        self.assertEqual(len(code), 3)
        self.assertEqual(row["new_producers_milp"], 3)
        self.assertEqual(dags[0]["source"], "MILP")
        self.assertTrue(dags[0]["selected_for_export"])
        self.assertIn("program_sha256", dags[0])


if __name__ == "__main__":
    unittest.main()
