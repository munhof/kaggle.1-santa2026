import json
import unittest
from unittest.mock import patch

import engine
from elf_calculator.constructors.elf_baselines import Puzzle


class ResumableLns(unittest.TestCase):
    def setUp(self):
        self.puzzle = Puzzle("demo", [2, 3], [9], 100)
        self.base = [["+", 0, 1, 2], ["+", 0, 0, 3], ["+", 2, 3, 4]]

    def test_json_roundtrip_keeps_best_and_resumes_from_discovery(self):
        first = [[9, "*", 3, 3]]
        alternative = [[6, "*", 2, 3], [9, "+", 6, 3]]
        observed = []

        def native(puzzle, graph, config):
            observed.append((graph, config.seed))
            rows = [{"recipes": first}, {"recipes": alternative}]
            return rows, {"states_visited": 3, "cpu_seconds": 0.045}, 0.045

        with patch.object(engine, "invoke", side_effect=native), patch.object(
            engine, "cpu_time", side_effect=[0, 0, .05, .05, 1, 1, 1.05, 1.05],
        ):
            before = engine.step(self.puzzle, self.base, 42, None, .05)
            state = json.loads(json.dumps(before["state"]))
            after = engine.step(self.puzzle, self.base, 42, state, .05)

        self.assertEqual(before["state"]["best"], first)
        self.assertEqual(before["state"]["working"], [[6, "*", 2, 3], [9, "+", 3, 6]])
        self.assertEqual(after["state"]["best"], first)
        self.assertEqual(after["dags"], [])
        self.assertEqual(observed[1][0], {6: ("*", 2, 3), 9: ("+", 3, 6)})
        self.assertNotEqual(observed[0][1], observed[1][1])
        self.assertEqual(after["states"], 2)
        self.assertEqual(after["state"]["restarts"], 2)

    def test_native_d4_emits_a_valid_shorter_dag(self):
        result = engine.step(self.puzzle, self.base, 42, None, .11)
        self.assertEqual(result["state"]["best"], [[9, "*", 3, 3]])
        self.assertTrue(any(len(dag) == 1 for dag in result["dags"]))
        self.assertGreater(result["metrics"]["child_cpu"], 0.0)
        for rows in result["dags"]:
            engine.checked_graph(self.puzzle, rows)

    def test_rejects_cycle_and_false_producer(self):
        with self.assertRaises(ValueError):
            engine.checked_graph(self.puzzle, [[9, "*", 2, 3]])
        with self.assertRaises(ValueError):
            engine.checked_graph(self.puzzle, [[1, "/", 3, 3], [9, "*", 9, 1]])

    def test_rejects_incompatible_checkpoint(self):
        state = engine.initialize(self.puzzle, self.base, 42)
        with self.assertRaisesRegex(ValueError, "incompatible"):
            engine.step(self.puzzle, self.base, 43, state, .05)


if __name__ == "__main__":
    unittest.main()
