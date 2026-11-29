import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from experiments.competitive_solver.portfolio import Portfolio
class PortfolioTest(unittest.TestCase):
    def test_non_regression_and_immutable_versions(self):
        with TemporaryDirectory() as d:
            p=Portfolio(Path(d), {'x':[[1],[2]]}, lambda *a: None)
            self.assertFalse(p.accept('x', [[3],[4]], 'tie'))
            self.assertTrue(p.accept('x', [[3]], 'shorter'))
            self.assertFalse(p.accept('x', [[4],[5]], 'longer'))
            self.assertEqual(len(list(Path(d).glob('*.json'))),1)

class SchedulerTest(unittest.TestCase):
    def test_observed_physical_reward_controls_exploitation(self):
        from experiments.competitive_solver.scheduler import choose
        history=[dict(strategy='G9',saved=2,cpu_seconds=1)]
        self.assertEqual(choose('x',{},'T3',1,history),'G9')
