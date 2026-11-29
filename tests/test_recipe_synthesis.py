import unittest

from elf_calculator.constructors.elf_baselines import Puzzle
from elf_calculator.optimizers.elf_recipe_synthesis import _candidate_graph, synthesize


class RecipeSynthesisTest(unittest.TestCase):
    def test_generates_recipes_that_rebuild_targets_from_helpers(self):
        p = Puzzle('chain', [2, 5], [14, 35], 100, 48)
        base = [['*',0,1,2], ['+',0,0,3], ['+',2,3,4],
                ['*',1,1,5], ['+',5,2,6]]
        options, helpers = _candidate_graph(p, base, helper_depth=2, anchor_count=10)
        self.assertGreater(helpers, 0)
        self.assertTrue(all(target in options for target in p.targets))

    def test_missing_optional_solver_keeps_valid_input(self):
        p = Puzzle('tiny', [2], [4], 100, 48)
        base = [['*',0,0,1]]
        code, status, _ = synthesize(p, base)
        self.assertEqual(code, base)
        self.assertIn(status, ('OPTIMAL', 'FEASIBLE', 'ortools_unavailable'))

    def test_selected_helper_keeps_its_dependencies(self):
        p = Puzzle('chain', [2, 5], [54], 100, 48)
        base = [['*',1,1,2], ['*',2,0,3], ['+',0,0,4], ['+',3,4,5]]
        options, _ = _candidate_graph(p, base, helper_depth=2, anchor_count=0)
        self.assertIn(('+', 5, 49), options[54])
        self.assertIn(7, options)
        for alternatives in options.values():
            for _, a, b in alternatives:
                self.assertTrue({a, b} <= options.keys() | {2, 5})
