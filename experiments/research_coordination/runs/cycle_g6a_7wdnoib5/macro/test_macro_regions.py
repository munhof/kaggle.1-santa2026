import unittest

from elf_calculator.constructors.elf_baselines import Puzzle
from macro_regions import extract_region, regions_for_puzzle


class MacroRegionsTest(unittest.TestCase):
    def setUp(self):
        self.puzzle = Puzzle('practice_test', [2, 3], [10, 15, 21], 100)
        self.graph = {
            5: ('+', 2, 3), 10: ('*', 5, 2), 15: ('*', 5, 3),
            20: ('*', 10, 2), 1: ('-', 3, 2), 21: ('+', 20, 1),
        }

    def test_selected_goal_may_survive_as_external_dependency(self):
        region = extract_region(self.puzzle, self.graph, [10, 15])
        self.assertEqual(region['outputs'], [15])
        self.assertEqual([row[0] for row in region['removed']], [15])
        self.assertEqual({row[0] for row in region['survivor']}, {1, 5, 10, 20, 21})
        self.assertEqual(region['incoming'], [3, 5])
        self.assertEqual(region['incoming_edges'], [[3, 15], [5, 15]])
        self.assertEqual(region['outgoing_edges'], [])
        self.assertIn(5, region['frontier'])
        self.assertFalse(set(region['frontier']) & {2, 3, 15})

    def test_all_goals_can_be_selected_without_freeing_removed_operands(self):
        region = extract_region(self.puzzle, self.graph, [10, 15, 21])
        self.assertEqual(region['outputs'], [10, 15, 21])
        self.assertEqual(region['survivor'], [])
        self.assertEqual(region['frontier'], [])
        self.assertEqual(region['incoming'], [2, 3])

    def test_one_constructed_goal_has_no_valid_macro_region(self):
        puzzle = Puzzle('practice_small', [2, 3], [2, 5], 100)
        self.assertEqual(regions_for_puzzle(puzzle, self.graph), [])

    def test_invalid_blocks_are_rejected(self):
        for goals in ([10], [10, 10], [10, 30]):
            with self.subTest(goals=goals), self.assertRaises(ValueError):
                extract_region(self.puzzle, self.graph, goals)

    def test_sizes_are_capped_and_contracts_are_reproducible(self):
        first = regions_for_puzzle(self.puzzle, self.graph)
        second = regions_for_puzzle(self.puzzle, dict(reversed(list(self.graph.items()))))
        self.assertEqual(first, second)
        self.assertEqual({len(r['goals']) for r in first}, {2, 3})
        self.assertEqual(len({r['region_id'] for r in first}), len(first))
        self.assertEqual([len(r['goals']) for r in first[:2]], [2, 3])
