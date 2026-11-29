import unittest

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import allocate, ordered

from anchored import compose, graft, regional_plan


class AnchoredSynthesisTest(unittest.TestCase):
    def setUp(self):
        self.puzzle = Puzzle("demo", [2, 3], [14, 15, 18], 1000)
        self.region = {
            "region_id": "region_0",
            "goals": [15, 18],
            "outputs": [15, 18],
            "frontier": [6, 12],
            "survivor": [[6, "*", 2, 3], [12, "*", 2, 6], [14, "+", 2, 12]],
            "removed": [[9, "*", 3, 3], [15, "+", 6, 9], [18, "+", 9, 9]],
        }

    def test_frontier_producers_are_charged_and_scheduler_replays(self):
        graph, local, used = graft(
            self.puzzle, self.region, {15: ("+", 3, 12), 18: ("+", 6, 12)}, {6, 12}
        )
        self.assertEqual(set(local), {15, 18})
        self.assertEqual(used, {6, 12})
        self.assertEqual(len(graph), 5)
        order = ordered(self.puzzle.starting_values, self.puzzle.targets, graph)
        self.assertTrue(validate(self.puzzle, allocate(self.puzzle, graph, order))["valid"])

    def test_anchor_requires_surviving_producer(self):
        false_frontier = dict(self.region, frontier=[9, 12])
        with self.assertRaises(ValueError):
            graft(self.puzzle, false_frontier, {15: ("+", 3, 12), 18: ("+", 9, 9)}, {9, 12})

    def test_ablated_graph_cannot_read_frontier_as_a_free_leaf(self):
        with self.assertRaises(ValueError):
            graft(self.puzzle, self.region, {15: ("+", 3, 12), 18: ("+", 6, 12)}, set())

    def test_arithmetic_and_cycles_are_checked(self):
        bad_exactness = {15: ("/", 18, 2), 18: ("+", 6, 12)}
        bad_cycle = {15: ("-", 18, 3), 18: ("+", 3, 15)}
        for graph in (bad_exactness, bad_cycle):
            with self.assertRaises(ValueError):
                graft(self.puzzle, self.region, graph, {6, 12})

    def test_shared_hub_plan_terminal_arithmetic(self):
        # 51 and 53 both use 50, which requires only a single synthesized helper.
        goals = [51, 53]
        helpers, plan = regional_plan("B", [1, 3], goals, 1000)
        self.assertEqual(helpers, {50})
        self.assertEqual(set(plan), set(goals))
        self.assertEqual(set(compose({50: ("+", 25, 25)}, plan)), {50, *goals})

    def test_radix_plan_preserves_multiple_outputs(self):
        # Prefer sharing the checked product 10*8 across both outputs.
        helpers, rules = regional_plan("A", [3, 10], [83, 87], 1000)
        self.assertIn(83, rules)
        self.assertIn(87, rules)
        self.assertEqual(helpers, {7, 8})


if __name__ == "__main__":
    unittest.main()
