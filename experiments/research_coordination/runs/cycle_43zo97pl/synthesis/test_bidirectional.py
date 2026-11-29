import unittest

from bidirectional import inverse, witnesses, optimize
from elf_calculator.constructors.elf_baselines import Puzzle, validate
from scripts.experimental_recipe_transfer import _operations


class SynthesisTests(unittest.TestCase):
    def test_inverse_matches_independent_forward_table(self):
        limit = 25
        for anchor in range(1, limit + 1):
            forward = {}
            for unknown in range(1, limit + 1):
                for value, rule in _operations(unknown, anchor, limit):
                    forward.setdefault(value, set()).add((unknown, rule))
            for goal in range(1, limit + 1):
                got = {(unknown, (op, min(a, b), max(a, b)) if op in '+*' else (op, a, b))
                       for unknown, (op, a, b) in inverse(goal, anchor, limit)}
                self.assertEqual(got, forward.get(goal, set()))

    def test_join_exact_division_and_two_branches(self):
        patch = next(witnesses(8, (3, 16), 100, 3, set()))
        self.assertLessEqual(len(patch), 3)
        self.assertEqual(patch[8][0], '/')
        frozen = {value for value, _ in inverse(8, 3, 100)}
        for answer in witnesses(8, (3, 16), 100, 3, frozen):
            self.assertTrue(frozen.isdisjoint(answer))

    def test_sharing_and_strict_fallback(self):
        puzzle = Puzzle('fixture', [3, 4, 5], [19, 12], 100)
        slow = [['*', 0, 1, 3], ['+', 0, 1, 4], ['+', 3, 4, 5]]
        # 3*5+4 is an alternate, but costs 2 and must preserve the target 12.
        result, _ = optimize(puzzle, slow, seconds=1)
        self.assertEqual(result, slow)

    def test_integrated_savings(self):
        puzzle = Puzzle('fixture', [3, 4, 5], [19], 100)
        slow = [['*', 0, 1, 3], ['+', 0, 1, 4], ['+', 3, 4, 5]]
        result, log = optimize(puzzle, slow, seconds=1)
        self.assertEqual(validate(puzzle, result)['steps'], 2)
        self.assertEqual(log['saved'], 1)
