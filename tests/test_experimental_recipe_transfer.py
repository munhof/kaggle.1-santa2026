import unittest
from copy import deepcopy
from unittest.mock import patch

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from scripts import experimental_recipe_transfer as exp
from scripts.cross_puzzle_segments import recombine_segments


class RecipeTransferTest(unittest.TestCase):
    def setUp(self):
        self.p = Puzzle('receiver', [2, 3, 5], [23], 100, 48)
        self.base = [['+', 1, 2, 3], ['+', 3, 2, 3], ['+', 3, 2, 3],
                     ['+', 3, 0, 3], ['+', 3, 1, 3]]
        self.graph = {12: ('*', 4, 3), 14: ('+', 12, 2)}

    def template(self):
        return next(t for t in exp.templates(self.graph, 14) if t.leaf == 4)

    def test_reconstruction_and_transfer(self):
        t = self.template()
        self.assertEqual(t.evaluate(4, 100), (14, self.graph))
        self.assertEqual(t.required_input(23, 100), 7)
        saved = deepcopy(self.base)
        code, events = exp.try_template(self.p, self.base, 'donor', t, 23, [2, 3, 5])
        self.assertEqual(validate(self.p, code)['steps'], 3)
        self.assertEqual(self.base, saved)
        win = next(e for e in events if e['reason'] == 'accepted')
        self.assertEqual((win['binding'], win['adapter_cost'], win['net_savings']), (7, 1, 2))

    def test_repeated_leaf_exactness_and_intermediate_limit(self):
        graph = {12: ('+', 7, 5), 6: ('-', 7, 1), 2: ('/', 12, 6)}
        t = next(t for t in exp.templates(graph, 2) if t.leaf == 7 and len(t.nodes) == 3)
        self.assertEqual(t.evaluate(4, 20)[0], 3)
        for x, limit, reason in [(5, 20, 'inexact_division'), (1, 20, 'out_of_range'),
                                 (7, 10, 'out_of_range')]:
            with self.assertRaisesRegex(ValueError, reason):
                t.evaluate(x, limit)

    def test_adapter_layers(self):
        for cost, target in enumerate((3, 6, 12)):
            options = list(exp.adapters([3], 30, cost, target))
            self.assertTrue(any(len(path) == cost for _, path in options))
            if cost:
                self.assertFalse(list(exp.adapters([3], 30, cost-1, target)))

    def test_rejections_and_budget(self):
        for anchors, cap, reason in [([2, 5], None, 'incompatible_input'),
                                     ([2, 3], None, 'no_adapter'),
                                     ([2, 3, 5], 0, 'budget_exhausted')]:
            code, events = exp.try_template(self.p, self.base, 'D', self.template(), 23,
                                            anchors, depth=1, max_attempts=cap)
            self.assertEqual(code, self.base)
            self.assertEqual(events[-1]['reason'], reason)

    def test_adapter_consumes_structural_gain(self):
        base = [['+', 0, 2, 3], ['*', 3, 1, 3], ['+', 3, 0, 3]]
        code, events = exp.try_template(self.p, base, 'D', self.template(), 23,
                                        [2, 3, 5], depth=1)
        self.assertEqual(code, base)
        self.assertTrue(all(e['reason'] == 'adapter_too_costly' for e in events))

    def test_budget_counts_rejected_bindings(self):
        graph = {16: ('*', 4, 4), 18: ('+', 16, 2)}
        t = next(t for t in exp.templates(graph, 18) if t.leaf == 4)
        code, events = exp.try_template(self.p, self.base, 'D', t, 23, [2, 3, 5],
                                        max_attempts=1)
        self.assertEqual(code, self.base)
        self.assertEqual([e['reason'] for e in events], ['wrong_output', 'budget_exhausted'])

    def test_patch_cycle_and_physical_cost(self):
        code, ev = exp.evaluate_patch(self.p, self.base, {23: ('+', 23, 2)})
        self.assertIsNone(code)
        self.assertEqual(ev['reason'], 'cycle')
        with patch.object(exp, '_allocate_candidate', return_value=self.base):
            _, ev = exp.evaluate_patch(self.p, self.base, {7: ('+', 2, 5), 21: ('*', 7, 3),
                                                          23: ('+', 21, 2)})
        self.assertEqual(ev['reason'], 'no_instruction_reduction')

    def test_missing_dependency_and_allocation_failure(self):
        _, event = exp.evaluate_patch(self.p, self.base, {23: ('+', 21, 2)})
        self.assertEqual(event['reason'], 'missing_dependency')
        self.assertIsNone(event['allocation_valid'])
        with patch.object(exp, '_allocate_candidate', return_value=None):
            _, event = exp.evaluate_patch(self.p, self.base, {
                23: ('+', 21, 2), 21: ('*', 3, 7), 7: ('+', 5, 2)})
        self.assertEqual(event['reason'], 'register_allocation')
        self.assertFalse(event['allocation_valid'])
        self.assertIsNone(event['program_valid'])

    def test_keeps_external_target(self):
        p = Puzzle('other', [2, 3, 5], [8, 23], 100, 48)
        code, _ = exp.try_template(p, self.base, 'D', self.template(), 23, [2, 3, 5])
        self.assertEqual(validate(p, code)['steps'], 4)

    def test_observer_parity_and_cutoff(self):
        targets = list(range(1200, 1370, 10))
        seeds = [1, 3, 200] + [v-200 for v in targets] + [v-4 for v in targets]
        p = Puzzle('P', seeds, targets, 2000, 48)
        base = [['+', 3+i, 2, 40] for i in range(17)]
        donor = {2: ('-', 3, 1), 4: ('+', 2, 2)}
        donor.update({v: ('+', v-4, 4) for v in targets})
        for cap in (16, 32):
            stats = {}
            expected, _ = recombine_segments(p, base, [('D', donor)], max_roots=cap, stats=stats)
            roots = []
            code, observed = exp.observe_exact(p, base, [('D', donor)], max_roots=cap,
                                               on_root=roots.append)
            self.assertEqual(roots[-1], ('D', targets[-1], 17, cap == 32))
            self.assertEqual(code, expected)
            self.assertEqual({k: observed[k] for k in stats}, stats)
            self.assertEqual(observed['truncated_roots'], int(cap == 16))
            self.assertEqual(observed['shared_groups'], 120 if cap == 16 else 136)
