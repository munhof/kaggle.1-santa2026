"""Independent unit tests for A4 validator (validate_gemini_cycle.py)."""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
for p in (str(HERE), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from elf_calculator.constructors.elf_baselines import MAX_BYTES, Puzzle  # noqa: E402
from validate_gemini_cycle import (  # noqa: E402
    DEFAULT_PRACTICE_BASELINE,
    DEFAULT_PRACTICE_PUZZLES,
    DEFAULT_SCORED_BASELINE,
    DEFAULT_SCORED_PUZZLES,
    TKM2261_EXCLUDED_IDS,
    ProvenanceError,
    audit_candidates,
    consolidate,
    load_excluded_ids,
    main,
    run_validation,
    sha256_file,
)


def write_csv(path: Path, header: tuple[str, ...], rows: list[tuple]) -> Path:
    with path.open('w', newline='', encoding='utf-8') as fp:
        writer = csv.writer(fp)
        writer.writerow(header)
        writer.writerows(rows)
    return path


def write_puzzles_csv(path: Path, puzzles: list[Puzzle]) -> Path:
    rows = [
        (p.id, json.dumps(p.starting_values), json.dumps(p.targets), p.value_limit)
        for p in puzzles
    ]
    return write_csv(path, ('id', 'starting_values', 'targets', 'value_limit'), rows)


class TestA4Validator(unittest.TestCase):
    def setUp(self):
        # Puzzle p1: start [3], target [9], value_limit 100
        # Baseline (2 steps): 3+3=6, 3+6=9
        # Shorter valid (1 step): 3*3=9
        self.p1 = Puzzle('practice_0001', [3], [9], 100)
        self.p2 = Puzzle('practice_0002', [2, 3], [12], 100)
        self.puzzles = {self.p1.id: self.p1, self.p2.id: self.p2}
        self.base_p1 = [['+', 0, 0, 1], ['+', 0, 1, 2]]
        self.base_p2 = [['+', 0, 0, 2], ['*', 2, 1, 3]]  # 2+2=4, 4*3=12
        self.baseline = {self.p1.id: self.base_p1, self.p2.id: self.base_p2}
        self.shorter_p1 = [['*', 0, 0, 1]]  # 3*3=9 (1 step)
        self.excluded = load_excluded_ids()

    # (a) Valid improvement acceptance & deterministic tie-breaking
    def test_valid_improvement_acceptance_and_tie_break(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cand_a = write_csv(
                tmp_path / 'a1.csv',
                ('id', 'program'),
                [(self.p1.id, json.dumps(self.shorter_p1))],
            )
            cand_b = write_csv(
                tmp_path / 'a2.csv',
                ('id', 'program'),
                [(self.p1.id, json.dumps([['*', 0, 0, 5]]))],  # also 1 step, valid
            )
            acc_a, ev_a = audit_candidates(cand_a, self.puzzles, self.baseline, self.excluded)
            acc_b, ev_b = audit_candidates(cand_b, self.puzzles, self.baseline, self.excluded)
            self.assertEqual(acc_a, {self.p1.id: self.shorter_p1})
            self.assertEqual(ev_a[0]['status'], 'accepted')
            self.assertEqual(ev_b[0]['status'], 'accepted')

            combined, details = consolidate(self.puzzles, self.baseline, {'a2': acc_b, 'a1': acc_a})
            self.assertEqual(combined[self.p1.id], self.shorter_p1)
            self.assertEqual(details[self.p1.id]['selected_agent'], 'a1')
            self.assertEqual(details[self.p1.id]['tied_agents'], ['a1', 'a2'])
            self.assertEqual(details[self.p1.id]['saved'], 1)
            self.assertEqual(details[self.p2.id]['selected_agent'], 'baseline')
            self.assertEqual(details[self.p2.id]['saved'], 0)

    # (b) Rejection of invalid arithmetic, cycles / uninitialized registers, and regressions
    def test_rejection_of_invalid_arithmetic_cycle_and_regression(self):
        cases = [
            # Non-exact division: 3 / 2
            (self.p2.id, json.dumps([['/', 1, 0, 2], ['*', 1, 1, 3]]), 'invalid_program'),
            # Non-positive subtraction: 3 - 3 = 0
            (self.p1.id, json.dumps([['-', 0, 0, 1]]), 'invalid_program'),
            # Value limit exceeded (> 100): 3*3=9, 9*9=81, 81+81=162
            (self.p1.id, json.dumps([['*', 0, 0, 1], ['*', 1, 1, 2], ['+', 2, 2, 3]]), 'invalid_program'),
            # Out-of-range register (>= 48)
            (self.p1.id, json.dumps([['*', 0, 0, 48]]), 'invalid_program'),
            # Cycle / self-referential uninitialized register (reading reg 1 before definition)
            (self.p1.id, json.dumps([['+', 1, 0, 1], ['*', 0, 0, 2]]), 'invalid_program'),
            # Forward-reference cycle (reg 2 used to compute reg 1, reg 1 used to compute reg 2)
            (self.p1.id, json.dumps([['+', 2, 0, 1], ['+', 1, 0, 2]]), 'invalid_program'),
            # Missing target coverage (computes 6, never reaches 9)
            (self.p1.id, json.dumps([['+', 0, 0, 1]]), 'invalid_program'),
            # Raw byte limit exceeded
            (self.p1.id, json.dumps(self.shorter_p1) + (' ' * MAX_BYTES), 'raw_oversize'),
            # Regression: valid program but strictly longer than baseline (3 steps > 2 steps)
            (self.p1.id, json.dumps([['+', 0, 0, 1], ['+', 0, 1, 2], ['+', 0, 0, 3]]), 'regressive_longer'),
            # Equal length: valid program with same length as baseline (2 steps == 2 steps)
            (self.p1.id, json.dumps([['+', 0, 0, 1], ['+', 1, 0, 2]]), 'equal_length'),
        ]
        for pid, raw_prog, expected_status in cases:
            with self.subTest(pid=pid, expected_status=expected_status):
                with tempfile.TemporaryDirectory() as tmp:
                    cand = write_csv(Path(tmp) / 'cand.csv', ('id', 'program'), [(pid, raw_prog)])
                    accepted, events = audit_candidates(cand, self.puzzles, self.baseline, self.excluded)
                    self.assertEqual(accepted, {})
                    self.assertEqual(events[0]['status'], expected_status)
                    self.assertTrue(events[0].get('reason'))

    def test_duplicate_ids_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            cand = write_csv(
                Path(tmp) / 'dup.csv',
                ('id', 'program'),
                [
                    (self.p1.id, json.dumps(self.shorter_p1)),
                    (self.p1.id, json.dumps(self.shorter_p1)),
                ],
            )
            accepted, events = audit_candidates(cand, self.puzzles, self.baseline, self.excluded)
            self.assertEqual(accepted, {})
            self.assertEqual([e['status'] for e in events], ['duplicate_id', 'duplicate_id'])

    # (c) Provenance rejection of tkm2261 IDs (including scored_0223, scored_0287, scored_0369)
    def test_provenance_rejection_of_tkm2261_ids(self):
        self.assertEqual(len(TKM2261_EXCLUDED_IDS), 36)
        for required_id in ('scored_0223', 'scored_0287', 'scored_0369'):
            self.assertIn(required_id, self.excluded)

        s_ok = Puzzle('scored_0001', [3], [9], 100)
        s_puzzles = {s_ok.id: s_ok}
        s_base = {s_ok.id: self.base_p1}

        for bad_id in ('scored_0223', 'scored_0287', 'scored_0369', 'scored_0033'):
            with self.subTest(bad_id=bad_id):
                with tempfile.TemporaryDirectory() as tmp:
                    cand = write_csv(
                        Path(tmp) / 'tainted_cand.csv',
                        ('id', 'program'),
                        [(bad_id, json.dumps(self.shorter_p1))],
                    )
                    with self.assertRaises(ProvenanceError):
                        audit_candidates(cand, s_puzzles, s_base, self.excluded, enforce_provenance=True)

        # Also verify full run_validation rejects a tainted scored puzzles file
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            p_puz = write_puzzles_csv(tmp_path / 'p.csv', [self.p1])
            p_base = write_csv(tmp_path / 'pb.csv', ('id', 'program'), [(self.p1.id, json.dumps(self.base_p1))])
            tainted_puz = write_puzzles_csv(
                tmp_path / 's.csv',
                [Puzzle('scored_0223', [3], [9], 100)],
            )
            tainted_base = write_csv(
                tmp_path / 'sb.csv',
                ('id', 'program'),
                [('scored_0223', json.dumps(self.base_p1))],
            )
            with self.assertRaises(ProvenanceError):
                run_validation(
                    practice_puzzles=p_puz,
                    practice_baseline=p_base,
                    scored_puzzles=tainted_puz,
                    scored_baseline=tainted_base,
                    practice_candidates=[],
                    scored_candidates=[],
                    out_dir=tmp_path / 'out',
                    expected_practice_count=1,
                    expected_scored_count=1,
                )

    # (d) Full consolidation, subprocess validate_submission.py, and SHA-256 manifest generation
    def test_full_consolidation_and_sha256_manifest_synthetic(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            s1 = Puzzle('scored_0001', [3], [9], 100)
            s2 = Puzzle('scored_0002', [2, 5], [10], 100)
            p_puz = write_puzzles_csv(tmp_path / 'practice_puzzles.csv', [self.p1, self.p2])
            p_base = write_csv(
                tmp_path / 'practice_base.csv',
                ('id', 'program'),
                [
                    (self.p1.id, json.dumps(self.base_p1)),
                    (self.p2.id, json.dumps(self.base_p2)),
                ],
            )
            s_puz = write_puzzles_csv(tmp_path / 'scored_puzzles.csv', [s1, s2])
            s_base = write_csv(
                tmp_path / 'scored_base.csv',
                ('id', 'program'),
                [
                    (s1.id, json.dumps(self.base_p1)),
                    (s2.id, json.dumps([['+', 1, 1, 2]])),  # 5+5=10 (1 step)
                ],
            )
            # Candidate with one valid improvement and one regression
            p_cand = write_csv(
                tmp_path / 'a1_practice.csv',
                ('id', 'program'),
                [
                    (self.p1.id, json.dumps(self.shorter_p1)),  # 2 -> 1 (accepted)
                    (self.p2.id, json.dumps([['+', 0, 0, 2], ['*', 2, 1, 3], ['+', 0, 0, 4]])),  # regressive
                ],
            )
            s_cand = write_csv(
                tmp_path / 'a2_scored.csv',
                ('id', 'program'),
                [
                    (s1.id, json.dumps(self.shorter_p1)),  # 2 -> 1 (accepted)
                    (s2.id, json.dumps([['/', 1, 0, 2]])),  # invalid arithmetic (5/2)
                ],
            )
            out_dir = tmp_path / 'out'
            rc = main([
                '--practice-puzzles', str(p_puz),
                '--practice-baseline', str(p_base),
                '--scored-puzzles', str(s_puz),
                '--scored-baseline', str(s_base),
                '--practice-candidates', f'a1={p_cand}',
                '--scored-candidates', f'a2={s_cand}',
                '--expected-practice-count', '2',
                '--expected-scored-count', '2',
                '--out-dir', str(out_dir),
            ])
            self.assertEqual(rc, 0)

            expected_files = [
                'combined_practice.csv',
                'combined_scored.csv',
                'savings_by_id.csv',
                'validation_summary.json',
                'manifest.json',
                'validation_report.md',
            ]
            for name in expected_files:
                self.assertTrue((out_dir / name).is_file(), f'Missing output: {name}')

            summary = json.loads((out_dir / 'validation_summary.json').read_text(encoding='utf-8'))
            self.assertEqual(summary['datasets']['practice']['baseline_steps'], 4)
            self.assertEqual(summary['datasets']['practice']['final_steps'], 3)
            self.assertEqual(summary['datasets']['practice']['saved'], 1)
            self.assertEqual(summary['datasets']['practice']['agents']['a1']['regressive_rows'], 1)
            self.assertEqual(summary['datasets']['practice']['validate_submission_subprocess']['returncode'], 0)

            self.assertEqual(summary['datasets']['scored']['baseline_steps'], 3)
            self.assertEqual(summary['datasets']['scored']['final_steps'], 2)
            self.assertEqual(summary['datasets']['scored']['saved'], 1)
            self.assertEqual(summary['datasets']['scored']['agents']['a2']['invalid_rows'], 1)
            self.assertEqual(summary['datasets']['scored']['validate_submission_subprocess']['returncode'], 0)

            manifest = json.loads((out_dir / 'manifest.json').read_text(encoding='utf-8'))
            for name in expected_files:
                if name == 'manifest.json':
                    continue
                self.assertEqual(manifest['outputs_sha256'][name], sha256_file(out_dir / name))
            self.assertIn(str(p_cand.resolve()), manifest['inputs_sha256'])
            self.assertIn(str(s_cand.resolve()), manifest['inputs_sha256'])

    def test_real_frozen_baselines_end_to_end(self):
        """Smoke test verifying 200/200 practice (31334) and 97/97 scored (12372) baselines."""
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / 'real_baseline_check'
            rc = main([
                '--practice-puzzles', str(DEFAULT_PRACTICE_PUZZLES),
                '--practice-baseline', str(DEFAULT_PRACTICE_BASELINE),
                '--scored-puzzles', str(DEFAULT_SCORED_PUZZLES),
                '--scored-baseline', str(DEFAULT_SCORED_BASELINE),
                '--out-dir', str(out_dir),
            ])
            self.assertEqual(rc, 0)
            summary = json.loads((out_dir / 'validation_summary.json').read_text(encoding='utf-8'))
            self.assertEqual(summary['datasets']['practice']['valid_ids'], 200)
            self.assertEqual(summary['datasets']['practice']['baseline_steps'], 31334)
            self.assertEqual(summary['datasets']['practice']['final_steps'], 31334)
            self.assertEqual(summary['datasets']['scored']['valid_ids'], 97)
            self.assertEqual(summary['datasets']['scored']['baseline_steps'], 12372)
            self.assertEqual(summary['datasets']['scored']['final_steps'], 12372)


if __name__ == '__main__':
    unittest.main()
