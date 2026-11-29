import unittest

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from scripts.branch_block import optimize


class BranchBlockTest(unittest.TestCase):
    def test_one_helper_can_replace_two_branches_together(self):
        puzzle = Puzzle('shared', [2, 5], [14, 35], 100, 48)
        base = [['*',0,1,2], ['+',0,0,3], ['+',2,3,4],
                ['*',1,1,5], ['+',5,2,6]]
        single, block, _ = optimize(puzzle, base)
        self.assertEqual(validate(puzzle, block)['steps'], 3)
        self.assertLess(len(block), len(single))
