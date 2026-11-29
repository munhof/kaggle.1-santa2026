import unittest
from unittest.mock import patch

from elf_calculator.constructors.elf_baselines import Puzzle
from scripts.cross_puzzle_segments import recombine_segments


class CrossPuzzleSegmentsTest(unittest.TestCase):
    def test_joint_transfer_shares_a_helper_when_single_transfers_tie(self):
        puzzle = Puzzle('practice_0001', [2, 3], [7, 8], 100, 48)
        base = [['+', 0, 0, 2], ['+', 2, 1, 3], ['*', 0, 1, 4], ['+', 4, 0, 5]]
        donor = ('scored_0001', {5: ('+', 2, 3), 7: ('+', 5, 2), 8: ('+', 5, 3)})
        stats = {}

        code, moves = recombine_segments(puzzle, base, [donor], stats=stats)

        self.assertEqual(len(code), 3)
        self.assertEqual(moves[0]['values'], [7, 8])
        self.assertEqual(moves[0]['shared_imports'], [5])
        self.assertGreater(stats['shared_groups'], 0)

    def test_retries_shorter_graphs_with_register_aware_scheduling(self):
        puzzle = Puzzle('practice_0001', [2, 3], [7, 8], 100, 48)
        base = [['+', 0, 0, 2], ['+', 2, 1, 3], ['*', 0, 1, 4], ['+', 4, 0, 5]]
        donor = ('scored_0001', {5: ('+', 2, 3), 7: ('+', 5, 2), 8: ('+', 5, 3)})

        with patch('scripts.cross_puzzle_segments.allocate', return_value=None):
            code, moves = recombine_segments(puzzle, base, [donor])

        self.assertEqual(len(code), 3)
        self.assertTrue(moves)

    def test_rejects_register_fallbacks_that_do_not_shorten_the_program(self):
        puzzle = Puzzle('practice_0001', [2, 3], [7, 8], 100, 48)
        base = [['+', 0, 0, 2], ['+', 2, 1, 3], ['*', 0, 1, 4], ['+', 4, 0, 5]]
        donor = ('scored_0001', {5: ('+', 2, 3), 7: ('+', 5, 2), 8: ('+', 5, 3)})

        with patch('scripts.cross_puzzle_segments.allocate', return_value=None), \
             patch('scripts.cross_puzzle_segments._allocate_candidate', return_value=base):
            code, moves = recombine_segments(puzzle, base, [donor])

        self.assertEqual(code, base)
        self.assertEqual(moves, [])


if __name__ == '__main__':
    unittest.main()
