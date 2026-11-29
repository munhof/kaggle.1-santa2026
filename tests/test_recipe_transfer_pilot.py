import unittest
from collections import Counter

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from scripts import recipe_transfer_pilot as pilot


class PilotTest(unittest.TestCase):
    def test_sample(self):
        families = {str(i): str(i % 5) for i in range(200)}
        ids = pilot.select(families)
        self.assertEqual(Counter(families[i] for i in ids), {str(i): 4 for i in range(5)})
        self.assertEqual(ids, pilot.select(dict(reversed(families.items()))))

    def test_three_generators_and_frozen_base(self):
        p = Puzzle('p', [2, 3, 5], [23], 100, 48)
        base = [['+', 1, 2, 3], ['+', 3, 2, 3], ['+', 3, 2, 3],
                ['+', 3, 0, 3], ['+', 3, 1, 3]]
        exact = {7: ('+', 2, 5), 21: ('*', 7, 3), 23: ('+', 21, 2)}
        shifted = {12: ('*', 3, 4), 14: ('+', 12, 2)}
        t = next(t for t in pilot.exp.templates(shifted, 14) if t.leaf == 4)
        for arm in pilot.ARMS:
            events = []
            code, row = pilot.run_arm(p, base, arm, [('d', exact)], [('d', t)],
                                      2, 0, events.append, 'test')
            self.assertLessEqual(validate(p, code)['steps'], 3)
            self.assertEqual(row['baseline_instructions'], 5)
            self.assertTrue(any(e['replay_valid'] for e in events))
            self.assertEqual(len(base), 5)

    def test_e2_reproduces_donor_shape_and_preserves_dependency_alternatives(self):
        found = set()
        pilot.synthesis([23], {2, 3, 5}, 100,
                        lambda root, patch: found.add(pilot.stable_patch(patch)),
                        Counter(), lambda: None)
        patch = {7: ('+', 2, 5), 21: ('*', 7, 3), 23: ('+', 21, 2)}
        self.assertIn(pilot.stable_patch(patch), found)

    def test_exclusive_contribution_and_gate(self):
        rows = [dict(puzzle_id=p, arm=a, saved=s, cpu=10, status='completed')
                for p in ('a', 'b') for a,s in zip(pilot.ARMS, (0, 2, 1))]
        s = pilot.summarize(rows)
        self.assertEqual(s['exclusive_E1'], 2)
        self.assertTrue(s['advance'])

    def test_equal_program_is_kept_and_preparation_consumes_budget(self):
        p = Puzzle('tiny', [2, 3], [5], 30, 48)
        base = [['+', 0, 1, 2]]
        events = []
        code, row = pilot.run_arm(p, base, 'E0', [], [], 1, 2, events.append, 'test')
        self.assertEqual(code, base)
        self.assertEqual(row['status'], 'budget_exhausted')
        self.assertIsNone(events[0]['replay_valid'])
        self.assertEqual(events[0]['rejection_reason'], 'budget_exhausted')

    def test_synthesis_keeps_two_producers_of_the_same_intermediate(self):
        patches = set()
        pilot.synthesis([14], {2, 3, 4, 5}, 30,
                        lambda root, patch: patches.add(pilot.stable_patch(patch)),
                        Counter(), lambda: None)
        for recipe in [('+', 3, 4), ('+', 2, 5)]:
            self.assertIn(pilot.stable_patch({7: recipe, 14: ('+', 7, 7)}), patches)
