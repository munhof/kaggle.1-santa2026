import json
import unittest
from unittest.mock import patch

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from engine import branch, contract_pool, step, tiny_step


class ExactAdapterTests(unittest.TestCase):
    def test_tiny_advances_checkpoint_and_returns_witness(self):
        p = Puzzle("fixture", [2, 3], [9], 30)
        baseline = [["+", 0, 1, 2], ["+", 2, 0, 3], ["+", 3, 0, 4]]
        stopped = tiny_step(p, 2, None, lambda: True)
        self.assertEqual(stopped["status"], "ACTIVE")
        result = tiny_step(p, 2, json.loads(json.dumps(stopped["state"])), lambda: False)
        self.assertEqual(result["status"], "OPTIMAL")
        self.assertEqual(len(result["dags"][0]), 1)
        self.assertEqual(step(p, baseline, 42, None, .1)["programs"], result["programs"])
        self.assertEqual(validate(p, result["programs"][0])["steps"], 1)

    def test_tiny_strict_bound_certificate(self):
        p = Puzzle("fixture", [2, 3], [9, 10], 30)
        result = tiny_step(p, 1, None, lambda: False)
        self.assertEqual(result["status"], "INFEASIBLE")
        self.assertFalse(result["dags"])
        self.assertEqual(result["states"], 1)

    def test_partition_is_disjoint_complete_for_required_goal(self):
        pool = {7: [("+", 2, 5), ("+", 3, 4), ("-", 10, 3)], 4: [("+", 2, 2)]}
        left, right = branch(pool, {7}, [])
        self.assertEqual(left[0][0], 7)
        subset = lambda p: {tuple(r) for r in p[0][1]}
        self.assertFalse(subset(left) & subset(right))
        self.assertEqual(subset(left) | subset(right), set(pool[7]))
        self.assertIsNone(branch({4: pool[4]}, {4}, []))

    def test_pruning_removes_unsupported_cycles_not_seeded_dependencies(self):
        p = Puzzle("fixture", [2, 3], [7], 50)
        pool = {
            4: [("+", 2, 2), ("-", 7, 3)],
            7: [("+", 3, 4)],
            11: [("+", 2, 9)],
            9: [("-", 11, 2)],
        }
        result = contract_pool(p, pool, [])
        self.assertEqual(set(result), {4, 7})
        self.assertIn(("-", 7, 3), result[4])

    def test_checkpoint_rejects_changed_seed(self):
        p = Puzzle("fixture", [2, 3], [9], 30)
        base = [["*", 1, 1, 2]]
        saved = step(p, base, 42, None, .1)["state"]
        with self.assertRaisesRegex(ValueError, "incompatible"):
            step(p, base, 43, saved, .1)

    def test_timeout_splits_and_certifies_only_after_queue_finishes(self):
        p = Puzzle("fixture", [2, 3], [7], 50)
        base = [["+", 0, 0, 2], ["+", 2, 1, 3], ["+", 0, 0, 2],
                ["+", 0, 0, 2], ["+", 0, 0, 2]]
        pool = {4: [("+", 2, 2)], 5: [("+", 2, 3)], 7: [("+", 3, 4), ("+", 2, 5)]}
        statuses = ["TIME_LIMIT", "INFEASIBLE", "INFEASIBLE"]
        with patch("engine.input_pool", return_value=(pool, "frozen")), patch(
            "engine.solve", side_effect=[(None, {"milp_status": s}) for s in statuses]
        ) as solver:
            first = step(p, base, 42, None, .1)
            middle = step(p, base, 42, json.loads(json.dumps(first["state"])), .1)
            final = step(p, base, 42, middle["state"], .1)
        self.assertEqual(len(first["state"]["pending"]), 2)
        self.assertEqual(middle["status"], "ACTIVE")
        self.assertEqual(final["status"], "INFEASIBLE")
        self.assertNotEqual(solver.call_args_list[1].args[1], solver.call_args_list[2].args[1])
