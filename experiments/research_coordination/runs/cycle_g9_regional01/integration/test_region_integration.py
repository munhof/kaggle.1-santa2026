import unittest

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from region_integration import evaluate, make_region, select_regions


class RegionalIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.puzzle = Puzzle("fixture", [2, 3], [42, 23], 100)
        self.original = [
            ["+", 0, 1, 2], ["+", 2, 0, 3], ["*", 3, 0, 4],
            ["+", 4, 3, 5], ["*", 5, 0, 6], ["+", 5, 0, 7],
        ]

    def test_shared_external_value_survives_strictly_shorter_replacement(self):
        region = make_region(self.puzzle, self.original, [5, 7, 14, 21, 42])
        self.assertEqual(region["inputs"], [2, 3])
        self.assertEqual(region["outputs"], [21, 42])
        self.assertEqual(region["external_consumers"], [[21, 23]])
        result = evaluate(self.puzzle, self.original, region, [
            [5, "+", 2, 3], [7, "+", 5, 2], [21, "*", 7, 3], [42, "*", 21, 2],
        ], s4_seconds=0)
        self.assertEqual(result["global_dag_after"], 5)
        self.assertEqual(result["physical_after"], 5)
        validate(self.puzzle, result["program"])

    def test_missing_external_value_and_inexact_division_rejected(self):
        region = make_region(self.puzzle, self.original, [5, 7, 14, 21, 42])
        for path in ([[6, "*", 2, 3], [7, "+", 2, 5], [42, "*", 6, 7]],
                     [[1, "/", 3, 2]], [[42, "*", 21, 2]], [[42, "*", 7, 6]]):
            with self.subTest(path=path), self.assertRaises(ValueError):
                evaluate(self.puzzle, self.original, region, path, s4_seconds=0)

    def test_circular_boundary_rejected(self):
        with self.assertRaisesRegex(ValueError, "boundary"):
            make_region(self.puzzle, self.original, [5, 14])

    def test_selector_is_deterministic_and_respects_size_budget(self):
        regions = select_regions(self.puzzle, self.original, max_regions=2)
        self.assertEqual(regions, select_regions(self.puzzle, self.original, max_regions=2))
        self.assertEqual(len(regions), 2)
        self.assertTrue(all(5 <= len(r["nodes"]) <= 12 for r in regions))
        self.assertEqual({len(r["nodes"]) for r in regions}, {5, 6})
