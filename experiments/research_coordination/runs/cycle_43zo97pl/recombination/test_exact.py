import unittest

from exact import optimize, pool_of


class RecombinationTests(unittest.TestCase):
    def setUp(self):
        self.left = {6: ('+', 3, 3), 10: ('+', 6, 4), 8: ('-', 10, 2)}
        self.right = {8: ('+', 4, 4), 9: ('*', 3, 3), 6: ('-', 9, 3)}
        self.initial = {2, 3, 4}

    def test_mixes_two_dags_to_beat_both(self):
        domain = pool_of([self.left, self.right])
        best, stats = optimize(self.initial, [6, 8], domain, self.left)
        self.assertEqual(best, {6: ('+', 3, 3), 8: ('+', 4, 4)})
        self.assertTrue(stats['proven'])

    def test_cycle_is_not_legal_even_if_it_would_be_cheaper(self):
        base = {9: ('*', 3, 3), 6: ('-', 9, 3), 8: ('+', 6, 2)}
        domain = pool_of([base, {6: ('-', 8, 2)}])
        best, stats = optimize(self.initial, [6, 8], domain, base)
        self.assertEqual(best, base)
        self.assertTrue(stats['proven'])

    def test_truncated_search_keeps_incumbent(self):
        domain = pool_of([self.left, self.right])
        best, stats = optimize(self.initial, [6, 8], domain, self.left, state_cap=0)
        self.assertEqual(best, self.left)
        self.assertFalse(stats['proven'])

    def test_required_operands_are_not_double_counted(self):
        initial = {2}
        domain = pool_of([{4: ('+', 2, 2), 8: ('+', 4, 4)}])
        best, stats = optimize(initial, [8], domain, {4: ('+', 2, 2), 8: ('+', 4, 4)})
        self.assertEqual(len(best), 2)
        self.assertTrue(stats['proven'])


class MilpTests(unittest.TestCase):
    setUp = RecombinationTests.setUp
    def test_milp_selected_graph_matches_exhaustive(self):
        from milp_backend import choose
        domain = pool_of([self.left,self.right,{6:('-',8,2),8:('+',6,2)}])
        graph, stats = choose(self.initial,[6,8],domain,self.left,1)
        self.assertEqual(graph, {6: ('+', 3, 3), 8: ('+', 4, 4)})
        self.assertEqual(stats['milp_status'],0)

    def test_milp_strict_cutoff_certifies_cycle_cannot_improve(self):
        from milp_backend import choose
        base = {9: ('*', 3, 3), 6: ('-', 9, 3), 8: ('+', 6, 2)}
        graph, stats = choose(self.initial,[6,8],pool_of([base,{6:('-',8,2)}]),base,1)
        self.assertEqual(graph,base)
        self.assertEqual(stats['milp_status'],2)


if __name__ == '__main__':
    unittest.main()
