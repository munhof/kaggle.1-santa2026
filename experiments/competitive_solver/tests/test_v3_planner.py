import unittest
from elf_calculator.constructors.elf_baselines import Puzzle, validate
from experiments.competitive_solver.v3_planner import construct, STRATEGIES


class SeedPlannerTests(unittest.TestCase):
    def test_shared_hub_and_historical_targets(self):
        p = Puzzle('synthetic', [2, 3], [6, 12, 18], 100)
        code = construct(p)
        validate(p, code)
        self.assertEqual(len(code), 3)

    def test_both_memory_models(self):
        p = Puzzle('synthetic', [7], [1, 3, 31, 63, 130], 150)
        for strategy in STRATEGIES:
            for physical in (False, True):
                validate(p, construct(p, strategy, 341, physical))
