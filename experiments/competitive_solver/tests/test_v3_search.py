import unittest
from experiments.competitive_solver.v3_search import attempt_seed, choose_arm

class ControllerTest(unittest.TestCase):
    def test_seeds_reproducible_and_distinct(self):
        self.assertEqual(attempt_seed('a', 1), attempt_seed('a', 1))
        self.assertNotEqual(attempt_seed('a', 1), attempt_seed('a', 2))

    def test_exploration_covers_every_arm(self):
        arms = {choose_arm(i, {}, {}, 1) for i in range(6)}
        self.assertEqual(len(arms), 6)
