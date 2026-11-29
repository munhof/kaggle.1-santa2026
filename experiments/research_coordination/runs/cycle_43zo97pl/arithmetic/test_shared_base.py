import unittest

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from shared_base import inverse_rules, optimize_shared


class SharedBaseTests(unittest.TestCase):
    def test_exact_arithmetic_inverse(self):
        rules = dict(inverse_rules(21, 7, 100))
        self.assertEqual(rules[3], ('*', 3, 7))
        self.assertEqual(rules[14], ('+', 14, 7))
        self.assertEqual(rules[28], ('-', 28, 7))
        self.assertTrue(all(1 <= v <= 100 for v in rules))
        self.assertNotIn(3, dict(inverse_rules(20, 7, 100)))

    def test_joint_checkpoint_and_strict_replay(self):
        p = Puzzle('shared', [2, 3, 5, 7], [13, 18], 100)
        incumbent = [['*', 2, 0, 4], ['+', 4, 1, 5], ['+', 3, 0, 6], ['*', 6, 0, 7]]
        best, stats = optimize_shared(p, incumbent)
        self.assertEqual(validate(p, best)['steps'], 3)
        self.assertTrue(stats['candidates'])
        self.assertLess(len(best), len(incumbent))

    def test_keeps_incumbent_for_single_operation(self):
        p = Puzzle('fallback', [3, 5], [8], 100)
        incumbent = [['+', 0, 1, 0]]
        self.assertEqual(optimize_shared(p, incumbent)[0], incumbent)

    def test_descendant_anchors_are_detected(self):
        graph = {15:('*',3,5), 13:('-',15,2), 18:('+',13,5), 25:('+',18,7)}
        from shared_base import descendants
        self.assertEqual(descendants(graph,{13,18}), {13:{18,25},18:{25}})
