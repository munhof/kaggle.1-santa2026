import unittest

from scripts.practice_plateau import search


class PlateauTest(unittest.TestCase):
    def test_neutral_parent_unlocks_gain(self):
        edges = {'abc': 'xyz', 'xyz': 'xy', 'xy': 'xy'}
        for exploratory, expected in [(False, 'abc'), (True, 'xy')]:
            best, path, _, _ = search('abc', lambda code: edges[code], str,
                                      exploratory, 8, 1)
            self.assertEqual(best, expected)
            if exploratory:
                self.assertEqual(path, (3, 3, 2))

    def test_batch_preserves_paired_restart_order_and_budget(self):
        from unittest.mock import patch
        from scripts.practice_plateau import restarts
        with patch('scripts.practice_plateau.run', return_value=('id', [])) as runner:
            results = list(restarts(('puzzle', 'base', (11, 23), 0.75)))
        self.assertEqual(results, [(11, 'id', []), (23, 'id', [])])
        self.assertEqual([c.args for c in runner.call_args_list],
                         [(('puzzle', 'base'), 11, 0.375),
                          (('puzzle', 'base'), 23, 0.375)])

    def test_second_use_shortens_an_outside_branch_with_exact_division(self):
        from scripts.practice_plateau import Puzzle, second_use, validate
        p = Puzzle('demo', [2, 3, 30], [7, 6], 100, 48)
        # The first rewrite introduced 5 for target 7. Reuse 30 / 5 for 6.
        code = [['+',0,1,3], ['+',3,0,4], ['+',0,0,5], ['+',5,0,6]]
        winner, move = second_use(p, code, {5}, {7})
        self.assertEqual(validate(p, winner)['steps'], 3)
        self.assertEqual(move[:2], (5, 6))

    def test_observer_distinguishes_no_shared_hub(self):
        import random
        from scripts.practice_plateau import Puzzle, rewrite
        events = []
        p = Puzzle('small', [2], [4], 100, 48)
        self.assertIsNone(rewrite(p, [['+',0,0,1]], random.Random(1),
                                  observe=lambda event, *args: events.append(event)))
        self.assertEqual(events, ['no_hub'])
