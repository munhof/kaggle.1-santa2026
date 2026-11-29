import unittest
from unittest.mock import patch
from elf_calculator.constructors.elf_baselines import Puzzle
from scripts import practice_dag_scheduling as batch


class BatchTest(unittest.TestCase):
    def test_repeat_of_same_producer_is_pure(self):
        p = Puzzle('repeat', [2, 3], [5, 7, 10], 30, 48)
        code = [['+',0,1,2], ['+',2,0,2], ['+',1,0,2], ['*',2,0,2]]
        g, audit = batch.audit(p, code)
        best, row = batch.compare(p, g, code, code)
        self.assertTrue(audit['pure'])
        self.assertEqual(audit['repeated_values'], 1)
        self.assertEqual(row['saved_instructions'], 1)
        self.assertEqual(len(best), 3)

    def test_multiple_recipes_and_dead_values_are_separate(self):
        p = Puzzle('alternative', [2, 3, 4], [6, 12], 30, 48)
        code = [['+',0,2,3], ['*',0,1,3], ['+',0,1,4], ['+',3,3,3]]
        _, a = batch.audit(p, code)
        self.assertFalse(a['pure'])
        self.assertEqual((a['different_producer'], a['dead_emissions']), (1, 1))

    def test_invalid_or_failed_strategies_keep_reference(self):
        p = Puzzle('fallback', [2, 3], [5], 30, 48)
        code = [['+',0,1,2]]
        with patch.object(batch, 'plan', side_effect=[ValueError('failed'), ([], {}), (code, {})]):
            best, row = batch.compare(p, {5:('+',2,3)}, code, code)
        self.assertEqual(best, code)
        self.assertEqual(row['best_strategy'], 'original')
        self.assertIsNone(row['s0_instructions'])
        self.assertIsNone(row['s1_instructions'])

    def test_strict_portfolio_excludes_normalization_and_errors(self):
        rows = [dict(puzzle_id='a',pure=True), dict(puzzle_id='b',pure=False),
                dict(puzzle_id='c',validation_status='error/fallback')]
        base = {k:[1,2] for k in 'abc'}
        new = {k:[1] for k in 'abc'}
        self.assertEqual(batch.pure_portfolio(rows,base,new),
                         dict(a=[1],b=[1,2],c=[1,2]))

    def test_prior_archive_excludes_outputs_of_this_experiment(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for dirname in ('older_practice', 'practice_multi_schedule_older'):
                (root/dirname).mkdir()
                (root/dirname/'portfolio.csv').touch()
            self.assertEqual(batch.prior_paths(root), [root/'older_practice/portfolio.csv'])
