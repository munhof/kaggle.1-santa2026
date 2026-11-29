import unittest

from elf_calculator.constructors.elf_baselines import Puzzle, incremental, validate
from elf_calculator.optimizers.elf_recipe_synthesis import (
    power_ladder_helpers,
    power_ladder_rewrite,
)


class PowerLadderTests(unittest.TestCase):
    def test_generates_exact_power_chain_within_value_limit(self):
        helpers = power_ladder_helpers({3}, {3}, 100, max_exponent=8)

        self.assertEqual(helpers[9], ('*', 3, 3))
        self.assertEqual(helpers[27], ('*', 9, 3))
        self.assertEqual(helpers[81], ('*', 27, 3))
        self.assertNotIn(243, helpers)

    def test_rewrite_uses_power_and_exact_residual(self):
        puzzle = Puzzle('power-residual', [2, 3], [80], 100)
        baseline = incremental(puzzle)

        candidate = power_ladder_rewrite(puzzle, baseline)

        self.assertLess(len(candidate), len(baseline))
        self.assertEqual(validate(puzzle, candidate)['covered'], 1)


if __name__ == '__main__':
    unittest.main()
