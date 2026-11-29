import unittest

from elf_calculator.constructors.elf_baselines import Puzzle
from scripts.cross_puzzle_recombine import recombine


class CrossPuzzleRecombineTest(unittest.TestCase):
    def setUp(self):
        self.puzzle = Puzzle('practice_0001', [2], [8], 100, 48)
        self.base = [['+', 0, 0, 1], ['+', 0, 1, 2], ['+', 0, 2, 3]]

    def test_imports_a_donor_recipe_when_its_operands_are_available(self):
        donor = ('scored_0001', {8: ('*', 4, 2)})
        code, moves = recombine(self.puzzle, self.base, [donor])
        self.assertEqual(len(code), 2)
        self.assertEqual(moves[0]['value'], 8)

    def test_skips_a_donor_segment_with_unavailable_leaves(self):
        donor = ('scored_0001', {8: ('+', 5, 3)})
        code, moves = recombine(self.puzzle, self.base, [donor])
        self.assertEqual(code, self.base)
        self.assertEqual(moves, [])


if __name__ == '__main__':
    unittest.main()
