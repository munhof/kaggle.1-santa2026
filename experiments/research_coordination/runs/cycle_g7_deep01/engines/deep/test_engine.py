import json
import unittest
from unittest.mock import patch

from elf_calculator.constructors.elf_baselines import Puzzle
from elf_calculator.optimizers.elf_partial import ordered
from scripts.experimental_recipe_transfer import checked

import engine


class DeepSearchTests(unittest.TestCase):
    def setUp(self):
        self.puzzle = Puzzle("synthetic", [2, 3, 7], [5, 12], 100)
        self.incumbent = [["+", 0, 1, 3], ["+", 1, 1, 4], ["+", 4, 4, 5]]

    def test_protects_descendants(self):
        puzzle = Puzzle("synthetic", [2, 3, 7], [5, 17], 100)
        program = self.incumbent + [["+", 5, 3, 6]]
        graph = engine.incumbent_graph(puzzle, program)
        _, _, anchors = engine.root_context(puzzle, graph, 5)
        self.assertNotIn(5, anchors)
        self.assertNotIn(17, anchors)

    def test_strict_full_dag_improvement(self):
        outcome = engine.step(self.puzzle, self.incumbent, 42, None, 0.2)
        self.assertTrue(any(len(dag) == 2 for dag in outcome["dags"]))
        for dag in outcome["dags"]:
            graph = {v: (op, a, b) for v, op, a, b in dag}
            self.assertEqual(len(ordered(self.puzzle.starting_values, self.puzzle.targets, graph)), len(graph))
            for value, (op, a, b) in graph.items():
                self.assertEqual(checked(op, a, b, 100), value)

    def test_resume_matches_uninterrupted_expansion(self):
        with patch.object(engine, 'MAX_EXPANSIONS_PER_CALL', 1):
            a = engine.step(self.puzzle, self.incumbent, 42, None, 1.0)
            restored = json.loads(json.dumps(a["state"]))
            b = engine.step(self.puzzle, self.incumbent, 42, restored, 1.0)
        with patch.object(engine, 'MAX_EXPANSIONS_PER_CALL', 2):
            continuous = engine.step(self.puzzle, self.incumbent, 42, None, 1.0)
        self.assertEqual(b["state"], continuous["state"])
        self.assertEqual(a["states"] + b["states"], continuous["states"])
        self.assertEqual(a["dags"] + b["dags"], continuous["dags"])

    def test_incompatible_resume_rejected(self):
        fresh = engine.step(self.puzzle, self.incumbent, 42, None, 0)
        with self.assertRaisesRegex(ValueError, "checkpoint"):
            engine.step(self.puzzle, self.incumbent, 43, fresh["state"], 0)

    def test_six_producer_backward_branch(self):
        puzzle = Puzzle("synthetic", [2, 3], [46], 100)
        program = [["+", 0, 0, 2], ["+", 2, 0, 3], ["+", 3, 3, 4],
                   ["+", 4, 4, 5], ["+", 5, 5, 6], ["-", 6, 0, 7]]
        constrained = {46:(23, ("*", 23, 2)), 23:(20, ("+", 20, 3)),
                       20:(10, ("*", 10, 2)), 10:(8, ("+", 8, 2)),
                       8:(5, ("+", 5, 3)), 5:(3, ("+", 3, 2))}
        def inverse_only(value, anchors, limit):
            if value in constrained:
                yield constrained[value]
        with patch.object(engine, "_outgoing", inverse_only), patch.object(engine, "_forward", return_value={}):
            outcome = engine.step(puzzle, program, 42, None, 1)
        self.assertGreater(outcome["metrics"]["depth_histogram"].get(5, 0), 0)
        self.assertIn(sorted(constrained), [sorted(row[0] for row in dag) for dag in outcome["dags"]])
