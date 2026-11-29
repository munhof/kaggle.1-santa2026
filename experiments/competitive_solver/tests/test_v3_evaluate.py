import unittest
from experiments.competitive_solver.v3_evaluate import prefer_candidate

class TestAcceptance(unittest.TestCase):
    def test_strict_shorter_only(self):
        base = [['+',0,0,2]]
        tie = [['*',0,0,2]]
        self.assertIs(prefer_candidate(base, tie), base)
        self.assertEqual(prefer_candidate(base, []), [])

    def test_construction_needs_no_external_data(self):
        from unittest.mock import patch
        from elf_calculator.constructors.elf_baselines import Puzzle
        from experiments.competitive_solver.v3_planner import construct
        from experiments.competitive_solver.validator.validate_candidate import validate_candidate
        puzzle = Puzzle('synthetic_unseen_id', [3, 7], [9, 21, 47], 1000, 48)
        with patch('builtins.open', side_effect=AssertionError('unexpected file read')), patch('io.open', side_effect=AssertionError('unexpected file read')):
            program = construct(puzzle, strategy='hybrid', seed=42, physical=True)
        self.assertTrue(validate_candidate(puzzle, program)['valid'])
