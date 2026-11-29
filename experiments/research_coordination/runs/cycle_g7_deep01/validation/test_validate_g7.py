import copy
import json
import tempfile
from pathlib import Path
import unittest

from elf_calculator.constructors.elf_baselines import Puzzle
from validate_g7 import audit_attribution, audit_checkpoint, audit_dag, audit_merge, signature


class CheckpointValidationTests(unittest.TestCase):
    def setUp(self):
        self.puzzle = Puzzle('scored_fixture', [2, 3], [5], 31)
        self.base = [['+', 0, 1, 2], ['+', 0, 1, 2]]
        self.best = self.base[:1]
        rows = [[5, '+', 3, 2]]
        graph_hash = signature([(5, ('+', 2, 3))])
        program_hash = signature(self.best)
        self.key = (self.puzzle.id, 'deep')
        events = []
        def append(kind, candidate_hash=None, validation_status=None):
            events.append(dict(timestamp='2026-11-27T00:00:00+00:00', puzzle_id=self.key[0],
                engine=self.key[1], seed=42, cpu_seconds=0 if not events else 4.0, event_type=kind,
                dag_nodes=1, physical_length=2 if len(events)<3 else 1, candidate_hash=candidate_hash,
                validation_status=validation_status, event_id=f'{self.key[0]}/{self.key[1]}/{len(events)}'))
        append('initialize')
        append('new_dag', graph_hash, 'structural')
        append('new_candidate', program_hash, 'valid')
        events[-1]['physical_length'] = 1
        append('physical_improvement', program_hash, 'valid')
        append('checkpoint')
        self.record = dict(binding='expected', puzzle_id=self.key[0], engine=self.key[1], seed=42,
            baseline_hash=signature(self.base), best_program=self.best, best_dag=1, states=10,
            cpu_seconds=4., overhead_cpu=.02, status='exhausted', graphs={graph_hash:rows},
            programs=[program_hash], state={'next': 1}, events=events,
            trace=[dict(cpu=4., states=10, unique=1, physical_valid=1,
                        best_dag=1, best_physical=1, status='exhausted', rss_kib=9)])

    def audit(self, record):
        return audit_checkpoint(record, self.key, self.puzzle, self.base, 42, 'expected')

    def test_strict_candidate_with_replay(self):
        self.assertEqual(self.audit(self.record)['saved'], 1)

    def test_stale_hash_and_duplicate_events_rejected(self):
        for key, value in [('binding', 'stale'), ('baseline_hash', 'stale'),
                           ('events', self.record['events'] + self.record['events'][-1:])]:
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    self.audit(self.record | {key:value})

    def test_invalid_or_untracked_best_rejected(self):
        invalid = copy.deepcopy(self.record)
        invalid['best_program'][0] = ['+', 47, 1, 2]
        with self.assertRaises(ValueError):
            self.audit(invalid)
        untracked = dict(self.record, programs=[])
        with self.assertRaises(ValueError):
            self.audit(untracked)

    def test_reject_cycle_inexact_and_unreachable(self):
        cycle = Puzzle('cycle', [1], [3], 12)
        with self.assertRaisesRegex(ValueError, 'cycle'):
            audit_dag(cycle.starting_values, cycle.targets, [[2, '-', 3, 1], [3, '+', 2, 1]], cycle.value_limit)
        with self.assertRaisesRegex(ValueError, 'inexact'):
            audit_dag(self.puzzle.starting_values, self.puzzle.targets, [[1, '/', 3, 2], [5, '+', 2, 3]], self.puzzle.value_limit)
        with self.assertRaisesRegex(ValueError, 'unreachable'):
            audit_dag(self.puzzle.starting_values, self.puzzle.targets, [[4, '+', 2, 2], [5, '+', 2, 3]], self.puzzle.value_limit)

    def test_mismatched_trace_is_rejected(self):
        corrupt = copy.deepcopy(self.record)
        corrupt['trace'][0]['unique'] = 2
        with self.assertRaisesRegex(ValueError, 'trace'):
            self.audit(corrupt)

    def test_merge_requires_paid_witness_and_strict_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            pid = self.puzzle.id
            (folder/'metrics.jsonl').write_text(json.dumps(dict(puzzle_id=pid, saved=1,
                                                         dag=[[5, '+', 2, 3]]))+'\n')
            import csv
            with (folder/'scored.csv').open('w', newline='') as fp:
                w = csv.writer(fp)
                w.writerow(('id', 'program'))
                w.writerow((pid, json.dumps(self.best)))
            winners, counts = audit_merge(folder, {pid:self.puzzle}, {pid:self.base}, {pid}, {})
            self.assertEqual(winners, {pid:self.best})
            self.assertEqual(counts['witnesses_replayed'], 1)
            with self.assertRaises(ValueError):
                audit_merge(folder, {pid:self.puzzle}, {pid:self.base}, {pid}, {'deep':{pid:self.best}})

    def test_reference_totals_use_attribution_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'sources.csv'
            path.write_text('id,instructions,source\np,1,clean\nq,2,tkm2261\n')
            self.assertEqual(audit_attribution(path, 3, 2), {'q'})
            with self.assertRaises(ValueError):
                audit_attribution(path, 2, 2)
            path.write_text('id,instructions,source\np,1,clean\np,2,tkm2261\n')
            with self.assertRaises(ValueError):
                audit_attribution(path, 3, 2)


if __name__ == '__main__':
    unittest.main()
