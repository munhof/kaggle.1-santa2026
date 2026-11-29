import unittest

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from scripts import dag_scheduling_experiment as sched


class SchedulingTest(unittest.TestCase):
    def test_all_strategies_preserve_shared_dag_and_target_witnesses(self):
        p = Puzzle('tiny', [2, 3], [5, 7, 10], 30, 48)
        graph = {5: ('+', 2, 3), 7: ('+', 5, 2), 10: ('*', 5, 2)}
        original = [['+', 0, 1, 2], ['+', 2, 0, 1], ['*', 2, 0, 2]]
        for arm in sched.ARMS:
            with self.subTest(arm=arm):
                code, _ = sched.plan(arm, p, graph, original, width=3, budget=2)
                self.assertEqual(validate(p, code)['steps'], 3)
                self.assertEqual({r['dag_node'] for r in sched.trace(p, graph, code)}, set(graph))

    def test_recomputation_links_to_exact_overwrite(self):
        p = Puzzle('trace', [2, 3], [5, 7, 10], 30, 48)
        graph = {5: ('+', 2, 3), 7: ('+', 5, 2), 10: ('*', 5, 2)}
        code = [['+', 0, 1, 2], ['+', 2, 0, 2], ['+', 0, 1, 2], ['*', 2, 0, 2]]
        rows = sched.trace(p, graph, code)
        self.assertEqual([r['recomputation'] for r in rows], [False, False, True, False])
        self.assertEqual(rows[2]['last_eviction'], 2)

    def test_rejects_numerically_equivalent_foreign_producer(self):
        p = Puzzle('other', [2, 3, 4], [6], 30, 48)
        with self.assertRaises(ValueError):
            sched.trace(p, {6: ('*', 2, 3)}, [['+', 0, 2, 4]])
