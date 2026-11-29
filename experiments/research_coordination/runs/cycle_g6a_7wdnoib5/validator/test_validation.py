import csv
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from elf_calculator.constructors.elf_baselines import Puzzle
from validate_g6 import audit_bank_record, audit_dag, audit_region, replay_arm


class ContractTests(TestCase):
    def setUp(self):
        self.puzzle = Puzzle('local', [2, 3], [8, 12, 25], 100)
        self.survivor = [[5, '+', 2, 3], [8, '+', 5, 3]]
        self.removed = [[10, '+', 5, 5], [12, '+', 10, 2], [25, '*', 5, 5]]
        self.incumbent = {v: (op, a, b) for v, op, a, b in self.survivor + self.removed}
        self.region = {
            'puzzle_id': 'local', 'region_id': 'r', 'goals': [12, 25],
            'outputs': [12, 25], 'survivor': self.survivor, 'removed': self.removed,
            'frontier': [5, 8], 'incoming': [2, 5],
            'incoming_edges': [[2, 12], [5, 10], [5, 25]], 'outgoing_edges': [],
        }
        regional = [[4, '+', 2, 2], [12, '+', 8, 4], [25, '*', 5, 5]]
        self.bank = {
            'puzzle_id': 'local', 'region_id': 'r', 'constructor': 'A',
            'anchored': True, 'used_frontier': [5, 8], 'regional_recipes': regional,
            'dag_recipes': self.survivor + regional,
        }

    def test_region_preserves_external_targets_and_ancestry(self):
        audit_region(self.puzzle, self.incumbent, self.region)
        broken = deepcopy(self.region)
        broken['survivor'].remove(broken['survivor'][-1])
        with self.assertRaisesRegex(ValueError, 'partition|survivor|missing dependency'):
            audit_region(self.puzzle, self.incumbent, broken)

    def test_frontier_requires_a_real_survivor(self):
        broken = dict(self.region, frontier=[10])
        with self.assertRaisesRegex(ValueError, 'frontier'):
            audit_region(self.puzzle, self.incumbent, broken)

    def test_exact_arithmetic_and_cycle(self):
        with self.assertRaisesRegex(ValueError, 'arithmetic'):
            audit_dag([2, 3], [2], [[1, '/', 3, 2]], 100)
        with self.assertRaisesRegex(ValueError, 'cycle'):
            audit_dag([2], [3], [[3, '/', 6, 2], [6, '*', 3, 2]], 100)
        with self.assertRaisesRegex(ValueError, 'missing dependency'):
            audit_dag([2], [3], [[3, '-', 5, 2]], 100)

    def test_anchor_paid_in_complete_graft(self):
        audit_bank_record(self.puzzle, self.region, self.bank)
        broken = dict(self.bank, dag_recipes=self.bank['regional_recipes'])
        with self.assertRaisesRegex(ValueError, 'missing dependency'):
            audit_bank_record(self.puzzle, self.region, broken)

    def test_ablated_bank_cannot_reuse_anchor(self):
        broken = dict(self.bank, anchored=False)
        with self.assertRaisesRegex(ValueError, 'missing dependency|frontier'):
            audit_bank_record(self.puzzle, self.region, broken)

    def test_incumbent_rules_cannot_be_replaced_in_graft(self):
        broken = deepcopy(self.bank)
        broken['dag_recipes'][1] = [8, '*', 2, 4]
        with self.assertRaisesRegex(ValueError, 'graft'):
            audit_bank_record(self.puzzle, self.region, broken)


class PortfolioTests(TestCase):
    def test_strict_shortening_and_provenance(self):
        puzzle = Puzzle('local', [2, 3], [8], 100)
        outside = Puzzle('outside', [2, 3], [8], 100)
        original = [['*', 0, 1, 2], ['+', 2, 0, 2], ['+', 0, 1, 3]]
        improvement = '[["*",0,1,2],["+",2,0,2]]'
        with TemporaryDirectory() as path:
            candidate = Path(path) / 'C3.csv'
            with candidate.open('w', newline='') as stream:
                writer = csv.writer(stream)
                writer.writerow(['id', 'program'])
                writer.writerows([['local', improvement], ['outside', improvement],
                                  ['excluded', improvement]])
            accepted, events = replay_arm(candidate, {'local': puzzle, 'outside': outside},
                                          {'local': original, 'outside': original}, {'local'})
        self.assertEqual(set(accepted), {'local'})
        self.assertEqual([event['status'] for event in events],
                         ['accepted', 'outside_changed', 'unknown_id'])


class ReproducibilityTests(TestCase):
    def test_changed_frozen_input_is_rejected_before_parse(self):
        from validate_g6 import frozen_inputs
        with TemporaryDirectory() as directory:
            wrong = Path(directory) / 'mutated.csv'
            wrong.write_text('not the snapshot')
            broken = {'puzzles': str(wrong), 'baseline': str(wrong), 'sha256': {str(wrong): '0'*64}}
            with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                frozen_inputs(broken, 'scored', set())

    def test_timeout_reporting_cannot_masquerade_as_infeasible(self):
        from validate_g6 import audit_solver_result
        row = {'puzzle_id': 'local', 'baseline_len': 3, 'final_len': 3, 'saved': 0,
               'milp_status': 'INFEASIBLE', 'solver_status': 1, 'cutoff': 2}
        with self.assertRaisesRegex(ValueError, 'termination mismatch'):
            audit_solver_result(row, {'local'}, {'local': [1, 2, 3]}, {})

    def test_corrupt_arm_artifact_falls_back(self):
        from validate_g6 import replay_solver_arm
        with TemporaryDirectory() as directory:
            absent = Path(directory)
            accepted, events, statistics = replay_solver_arm(
                absent, 'C3', {}, {}, set(), None, 'output hash mismatch')
        self.assertEqual(accepted, {})
        self.assertEqual([event['status'] for event in events], ['unverified_artifacts'])
        self.assertEqual(statistics, {})

    def test_replay_must_execute_the_exported_dag_rules(self):
        from validate_g6 import program_realizes_graph
        puzzle = Puzzle('local', [2,3], [8], 100)
        graph = {6:('*',2,3), 8:('+',2,6)}
        matching = [['*',1,0,2],['+',2,0,2]]
        alternate = [['+',0,1,2],['+',1,2,2]]
        self.assertTrue(program_realizes_graph(puzzle,matching,graph))
        self.assertFalse(program_realizes_graph(puzzle,alternate,graph))

    def test_certified_bank_only_contains_valid_complete_dags(self):
        from io import StringIO
        from validate_g6 import HERE, checked_solver_dags
        puzzle = Puzzle('local', [2,3], [8], 100)
        with TemporaryDirectory(dir=HERE) as directory:
            source = Path(directory) / 'test.jsonl'
            source.write_text(
                '{"puzzle_id":"local","dag_recipes":[[6,"*",2,3],[8,"+",6,2]]}\n'
                '{"puzzle_id":"local","dag_recipes":[[8,"+",6,2]]}\n')
            certified = StringIO()
            _, counts = checked_solver_dags(source, {'local': puzzle}, {'local'},
                                            StringIO(), certified, 'C3')
            self.assertEqual(counts, {'valid': 1, 'invalid': 1})
            self.assertEqual(len(certified.getvalue().splitlines()), 1)
            self.assertIn('"arm":"C3"', certified.getvalue())
