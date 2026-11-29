import unittest

from elf_calculator.constructors.elf_baselines import Puzzle
from validate_g9 import audit_contract, audit_replacement, exhaustive_smaller, audit_result, compare_holdout, allowed_run


class RegionalAuditTests(unittest.TestCase):
    def setUp(self):
        self.puzzle = Puzzle('synthetic', [2, 3], [12, 20], 40)
        # 4 -> 6 -> 12 while the surviving target 20 reads 4.
        self.incumbent = [['+', 0, 0, 2], ['+', 2, 0, 3],
                          ['+', 3, 3, 4], ['*', 2, 2, 5], ['+', 5, 2, 6]]
        self.region = dict(nodes=[4, 6, 12], inputs=[2], outputs=[4, 12],
                           external_consumers=[[4, 16], [4, 20]])

    def test_shared_consumer_requires_boundary_output(self):
        audit_contract(self.puzzle, self.incumbent, self.region)
        with self.assertRaisesRegex(ValueError, 'outputs'):
            audit_contract(self.puzzle, self.incumbent, self.region | {'outputs': [12]})

    def test_removed_value_cannot_be_granted_as_input(self):
        with self.assertRaisesRegex(ValueError, 'inputs'):
            audit_contract(self.puzzle, self.incumbent, self.region | {'inputs': [2, 6]})

    def test_exact_division_and_dependency_errors(self):
        with self.assertRaisesRegex(ValueError, 'arithmetic'):
            audit_replacement(self.puzzle, self.incumbent, self.region, [[4, '/', 2, 2]])
        with self.assertRaises(ValueError):
            audit_replacement(self.puzzle, self.incumbent, self.region,
                              [[4, '+', 2, 2], [12, '*', 4, 3]])

    def test_strict_bound_on_reference_search(self):
        self.assertFalse(exhaustive_smaller((2,), (4, 8), 12, 2)['found'])
        self.assertTrue(exhaustive_smaller((2,), (4, 8), 12, 3)['found'])

    def test_valid_graft_and_distinct_global_cost(self):
        p = Puzzle('graft', [2, 3], [12, 20], 40)
        old = self.incumbent
        # The operand 3 is available only when explicitly permitted by a
        # paid-boundary contract. Here it is included by the old producer 6.
        old = old[:1] + [['+', 1, 1, 3]] + old[2:]
        region = self.region | {'inputs': [2, 3]}
        res = audit_replacement(p, old, region, [[4, '+', 2, 2], [12, '*', 4, 3]])
        self.assertEqual((res['regional_before'], res['regional_after']), (3, 2))
        self.assertEqual((res['global_before'], res['global_after']), (5, 4))


    def test_input_whose_ancestry_touches_removed_node_rejected(self):
        # Inputs 2 and 6. The producer for 6 still depends on removed 4.
        bad = dict(nodes=[4,12], inputs=[2,6], outputs=[4,12],
                   external_consumers=[[4,6], [4,16], [4,20]])
        with self.assertRaisesRegex(ValueError, 'depends'):
            audit_contract(self.puzzle, self.incumbent, bad)

    def test_unsupported_winner_rejected(self):
        fabricated = dict(id=self.puzzle.id,puzzle_id=self.puzzle.id,split='holdout', method='G9',
                          baseline=5, final=4, saved=1, program=None, status='COMPLETED',cpu_seconds=0.1)
        with self.assertRaisesRegex(ValueError, 'physical'):
            audit_result(self.puzzle,self.incumbent,fabricated)

    def test_run_path_scope(self):
        from validate_g9 import CYCLE
        self.assertEqual(allowed_run(CYCLE/'benchmarks/practice_r1/results.jsonl'),'practice_r1')
        self.assertEqual(allowed_run(CYCLE/'integration/r2_set/practice/results.jsonl'),'r2_set/practice')
        self.assertEqual(allowed_run(CYCLE/'integration/r3_control/scored/results.jsonl'),'r3_control/scored')
        with self.assertRaises(ValueError):
            allowed_run(CYCLE/'validator/fabricated/results.jsonl')

    def test_pairing_and_promotion_excludes_dead_code_only(self):
        test = [{'id':'h', 'split':'holdout','class_name':'B','known':1}]
        tried = [
            dict(id='h',method='G9',saved=1,regional_global_saved=0,cpu_seconds=0.1,status='COMPLETED'),
            dict(id='h',method='G8-regional',saved=0,regional_global_saved=0,cpu_seconds=0.1,status='COMPLETED'),
        ]
        self.assertFalse(compare_holdout(test,tried)['promoted'])
        tried[0]['regional_global_saved']=1
        self.assertTrue(compare_holdout(test,tried)['promoted'])
        with self.assertRaisesRegex(ValueError,'coverage'):
            compare_holdout(test+[dict(test[0],id='other')],tried)


if __name__ == '__main__':
    unittest.main()
