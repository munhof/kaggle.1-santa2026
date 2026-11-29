import unittest

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from experiments.competitive_solver.independent_planner import (
    target_orders, construct_candidates, best_candidate,
)


class IndependentPlannerTests(unittest.TestCase):
    def setUp(self):
        self.p = Puzzle('synthetic', [3], [1, 2, 5, 8], 20, 48)

    def test_orders_are_seed_only_and_deduplicated(self):
        orders = target_orders(self.p)
        self.assertTrue(all(set(o) == {1, 2, 5, 8} for o in orders))
        self.assertEqual(len(orders), len(set(orders)))

    def test_candidate_is_complete_valid_program(self):
        best, rows = best_candidate(self.p, ['rings', 'bisection'])
        self.assertIsNotNone(best)
        self.assertTrue(any('program' in row for row in rows))
        validate(self.p, best['program'])
        self.assertEqual(best['physical_length'], len(best['program']))

    def test_unknown_constructor_rejected(self):
        with self.assertRaises(ValueError):
            construct_candidates(self.p, ['incumbent_dag'])


if __name__ == '__main__':
    unittest.main()
