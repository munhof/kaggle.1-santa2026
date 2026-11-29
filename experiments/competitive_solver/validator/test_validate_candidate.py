import unittest
from elf_calculator.constructors.elf_baselines import Puzzle
from experiments.competitive_solver.validator.validate_candidate import validate_candidate

class ValidatorTests(unittest.TestCase):
    def setUp(self):
        self.p = Puzzle('synthetic', [2, 3], [5, 10], 100)
    def test_historical_coverage(self):
        self.assertEqual(validate_candidate(self.p, [['+',0,1,2], ['*',2,0,2]])['steps'], 2)
    def test_missing_target(self):
        with self.assertRaises(ValueError):
            validate_candidate(self.p, [['+',0,1,2]])
    def test_bad_register(self):
        with self.assertRaises(ValueError):
            validate_candidate(self.p, [['+',0,1,48]])
    def test_inexact_division(self):
        with self.assertRaises(ValueError):
            validate_candidate(self.p, [['/',1,0,2]])
    def test_raw_bytes_limit(self):
        with self.assertRaises(ValueError):
            validate_candidate(self.p, ' ' * 131073 + '[]')

if __name__ == '__main__':
    unittest.main()
