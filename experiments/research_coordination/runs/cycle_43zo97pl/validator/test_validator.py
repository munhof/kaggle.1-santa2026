import csv
import json
import tempfile
import unittest
from pathlib import Path

from elf_calculator.constructors.elf_baselines import MAX_BYTES, Puzzle
from validate_cycle import audit_candidates, consolidate


class CandidateValidation(unittest.TestCase):
    def setUp(self):
        self.initial = [['+', 0, 0, 1], ['+', 0, 1, 2]]
        self.shorter = [['*', 0, 0, 1]]
        self.puzzles = {key: Puzzle(key, [3], [9], 100) for key in ('selected', 'outside')}
        self.baseline = {key: self.initial for key in self.puzzles}

    def audit(self, rows):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'candidates.csv'
            with path.open('x', newline='') as fp:
                writer = csv.writer(fp)
                writer.writerow(('id', 'program'))
                writer.writerows(rows)
            return audit_candidates(path, self.puzzles, self.baseline, {'selected'})

    def test_only_shorter_valid_selected_rows_are_accepted(self):
        accepted, events = self.audit([('outside', json.dumps(self.shorter)),
                                       ('selected', json.dumps(self.shorter)),
                                       ('unknown', '[]')])
        self.assertEqual(accepted, {'selected': self.shorter})
        self.assertEqual([x['status'] for x in events], ['outside_changed', 'accepted', 'unknown_id'])

    def test_invalid_register_and_exact_division_fail(self):
        for op in ('["*",0,0,48]', '["/",0,1,1]'):
            accepted, events = self.audit([('selected', '[' + op + ']')])
            self.assertEqual(accepted, {})
            self.assertEqual(events[0]['status'], 'invalid_program')
        puzzles = dict(self.puzzles, selected=Puzzle('selected', [3, 2], [9], 100))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'candidates.csv'
            with path.open('x', newline='') as fp:
                writer = csv.writer(fp)
                writer.writerow(('id', 'program'))
                writer.writerow(('selected', '[["/",0,1,1],["*",0,0,2]]'))
            self.assertEqual(audit_candidates(path, puzzles, self.baseline, {'selected'})[1][0]['status'],
                             'invalid_program')

    def test_duplicate_rows_are_quarantined(self):
        accepted, events = self.audit([('selected', json.dumps(self.shorter))] * 2)
        self.assertEqual(accepted, {})
        self.assertEqual([x['status'] for x in events], ['duplicate_id', 'duplicate_id'])

    def test_raw_byte_limit_and_unchanged_fallback(self):
        accepted, events = self.audit([('selected', json.dumps(self.shorter) + ' ' * MAX_BYTES),
                                       ('outside', json.dumps(self.initial, separators=(',', ':')))])
        self.assertEqual(accepted, {})
        self.assertEqual([x['status'] for x in events], ['raw_oversize', 'outside_unchanged'])

    def test_ties_are_traceable_and_deterministic(self):
        other = [['*', 0, 0, 2]]
        combined, details = consolidate(self.baseline, {'b': {'selected': other},
                                                        'a': {'selected': self.shorter}})
        self.assertEqual(combined, {'selected': self.shorter, 'outside': self.initial})
        self.assertEqual(details['selected']['tied_agents'], ['a', 'b'])
        self.assertEqual(details['selected']['selected_agent'], 'a')
        self.assertEqual(details['outside']['selected_agent'], 'baseline')


if __name__ == '__main__':
    unittest.main()
