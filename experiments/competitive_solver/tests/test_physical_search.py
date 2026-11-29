import unittest

from elf_calculator.constructors.elf_baselines import Puzzle
from experiments.competitive_solver.physical_search import optimize_independent


class PhysicalSearchTests(unittest.TestCase):
    def test_scheduling_uses_only_complete_generated_program(self):
        p = Puzzle("toy", [2, 3], [5], 20, 48)
        program = [["+", 0, 1, 2]]
        code, stats = optimize_independent(p, program, arms=("original", "S0"))
        self.assertEqual(len(code), 1)
        self.assertTrue(stats["constructor_program_valid"])
        self.assertEqual(stats["dag_producers"], 1)

    def test_rejects_invalid_constructor_output(self):
        p = Puzzle("toy", [2, 3], [5], 20, 48)
        with self.assertRaises(ValueError):
            optimize_independent(p, [], arms=("original",))


if __name__ == "__main__":
    unittest.main()
