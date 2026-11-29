"""Unit tests for independent G6-B validation and portfolio consolidation."""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

VALIDATOR_DIR = Path(__file__).resolve().parent
CYCLE_DIR = VALIDATOR_DIR.parent
REPO_ROOT = VALIDATOR_DIR.parents[4]

for p in (str(REPO_ROOT), str(VALIDATOR_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from elf_calculator.constructors.elf_baselines import MAX_BYTES, MAX_STEPS, Puzzle  # noqa: E402
from validate_g6b import (  # noqa: E402
    consolidate_portfolios,
    sha256_file,
    validate_dag_independently,
    validate_frontier_contract_independently,
    validate_program_independently,
    verify_provenance_and_baselines,
)


class DagValidationTests(unittest.TestCase):
    def setUp(self):
        self.puzzle = Puzzle('dag_test', [2, 3], [5, 10], 100)

    def test_valid_dag_passes(self):
        dag = [[5, '+', 2, 3], [10, '+', 5, 5]]
        res = validate_dag_independently(self.puzzle, dag)
        self.assertTrue(res['valid'])
        self.assertEqual(res['nodes'], 2)
        self.assertEqual(res['covered_targets'], 2)

        # Also accepts dict representation
        res_dict = validate_dag_independently(self.puzzle, {5: ('+', 2, 3), 10: ('+', 5, 5)})
        self.assertTrue(res_dict['valid'])

    def test_rejects_cyclic_dag(self):
        puzzle = Puzzle('cyc', [2], [3], 100)
        cyclic = [[3, '/', 6, 2], [6, '*', 3, 2]]
        with self.assertRaisesRegex(ValueError, 'Cycle'):
            validate_dag_independently(puzzle, cyclic)

    def test_rejects_invalid_division_and_subtraction(self):
        # Non-exact division: 5 / 2
        with self.assertRaisesRegex(ValueError, 'Division'):
            validate_dag_independently(self.puzzle, [[2, '/', 5, 2]])
        # Non-positive subtraction: 2 - 3 or 3 - 3
        with self.assertRaisesRegex(ValueError, 'Subtraction'):
            validate_dag_independently(self.puzzle, [[1, '-', 2, 3]])
        with self.assertRaisesRegex(ValueError, 'Subtraction'):
            validate_dag_independently(self.puzzle, [[1, '-', 3, 3]])

    def test_rejects_out_of_limit_value(self):
        small_puzzle = Puzzle('lim', [2, 3], [5], 10)
        with self.assertRaisesRegex(ValueError, 'outside'):
            validate_dag_independently(small_puzzle, [[5, '+', 2, 3], [15, '*', 5, 3]])
        with self.assertRaisesRegex(ValueError, 'outside'):
            validate_dag_independently(small_puzzle, [[0, '-', 2, 2]])

    def test_rejects_missing_target(self):
        with self.assertRaisesRegex(ValueError, 'missing required target'):
            validate_dag_independently(self.puzzle, [[5, '+', 2, 3]])

    def test_rejects_seed_producer_and_duplicate_producer(self):
        with self.assertRaisesRegex(ValueError, 'Seed'):
            validate_dag_independently(self.puzzle, [[2, '-', 5, 3], [5, '+', 2, 3], [10, '+', 5, 5]])
        with self.assertRaisesRegex(ValueError, 'Duplicate producer'):
            validate_dag_independently(self.puzzle, [[5, '+', 2, 3], [5, '+', 3, 2], [10, '+', 5, 5]])


class FrontierContractTests(unittest.TestCase):
    def setUp(self):
        self.puzzle = Puzzle('fc_test', [2, 3], [8, 12, 25], 100)
        self.inc_graph = {
            5: ('+', 2, 3),
            8: ('+', 5, 3),
            10: ('+', 5, 5),
            12: ('+', 10, 2),
            25: ('*', 5, 5),
        }
        self.valid_contract = {
            'goals': [12, 25],
            'outputs': [12, 25],
            'survivor': [[5, '+', 2, 3], [8, '+', 5, 3]],
            'removed': [[10, '+', 5, 5], [12, '+', 10, 2], [25, '*', 5, 5]],
            'frontier_kept': [5, 8],
        }

    def test_valid_frontier_contract_passes(self):
        res = validate_frontier_contract_independently(self.puzzle, self.inc_graph, self.valid_contract)
        self.assertTrue(res['valid'])
        self.assertEqual(res['survivor_nodes'], 2)

    def test_rejects_dangling_external_dependency(self):
        # Remove external target 8 from survivor without adding 8 to outputs
        broken = dict(
            self.valid_contract,
            survivor=[[5, '+', 2, 3]],
            frontier_kept=[5],
            outputs=[12, 25],
        )
        with self.assertRaisesRegex(ValueError, 'Dangling external target'):
            validate_frontier_contract_independently(self.puzzle, self.inc_graph, broken)

        # If 8 IS added to outputs (F1 anchor removal), it should pass!
        fixed_f1 = dict(broken, outputs=[8, 12, 25])
        res = validate_frontier_contract_independently(self.puzzle, self.inc_graph, fixed_f1)
        self.assertTrue(res['valid'])

    def test_rejects_survivor_without_seed_closure(self):
        # 8 depends on 5, but 5 is missing from survivor
        broken = dict(
            self.valid_contract,
            survivor=[[8, '+', 5, 3]],
            frontier_kept=[8],
        )
        with self.assertRaisesRegex(ValueError, 'Missing dependency'):
            validate_frontier_contract_independently(self.puzzle, self.inc_graph, broken)

    def test_rejects_frontier_kept_not_subset_of_survivor_minus_seeds(self):
        # Seed in frontier_kept
        broken_seed = dict(self.valid_contract, frontier_kept=[2, 5])
        with self.assertRaisesRegex(ValueError, 'frontier_kept not subset'):
            validate_frontier_contract_independently(self.puzzle, self.inc_graph, broken_seed)

        # Removed node in frontier_kept
        broken_removed = dict(self.valid_contract, frontier_kept=[5, 10])
        with self.assertRaisesRegex(ValueError, 'frontier_kept not subset'):
            validate_frontier_contract_independently(self.puzzle, self.inc_graph, broken_removed)


class PhysicalProgramValidationTests(unittest.TestCase):
    def setUp(self):
        self.puzzle = Puzzle('prog_test', [2, 3], [5, 10], 100)

    def test_valid_program_passes(self):
        prog = [['+', 0, 1, 2], ['+', 2, 2, 3]]
        res = validate_program_independently(self.puzzle, prog)
        self.assertTrue(res['valid'])
        self.assertEqual(res['steps'], 2)

    def test_rejects_register_out_of_range(self):
        with self.assertRaisesRegex(ValueError, 'register'):
            validate_program_independently(self.puzzle, [['+', 0, 1, 48], ['+', 2, 2, 3]])
        with self.assertRaisesRegex(ValueError, 'register'):
            validate_program_independently(self.puzzle, [['+', -1, 1, 2]])

    def test_rejects_over_4096_steps(self):
        # 4097 instructions
        prog = [['+', 0, 1, 2]] * (MAX_STEPS + 1)
        with self.assertRaisesRegex(ValueError, 'MAX_STEPS'):
            validate_program_independently(self.puzzle, prog)

    def test_rejects_missing_target(self):
        with self.assertRaisesRegex(ValueError, 'missing target'):
            validate_program_independently(self.puzzle, [['+', 0, 1, 2]])

    def test_rejects_arithmetic_errors(self):
        # Non-exact division (3 / 2)
        with self.assertRaisesRegex(ValueError, 'Division'):
            validate_program_independently(self.puzzle, [['/', 1, 0, 2]])
        # Non-positive subtraction (2 - 3)
        with self.assertRaisesRegex(ValueError, 'Subtraction'):
            validate_program_independently(self.puzzle, [['-', 0, 1, 2]])
        # Out of value_limit
        small = Puzzle('small', [2, 3], [5], 6)
        with self.assertRaisesRegex(ValueError, 'outside'):
            validate_program_independently(small, [['+', 0, 1, 2], ['*', 2, 0, 3]])
        # Undefined source register
        with self.assertRaisesRegex(ValueError, 'undefined source'):
            validate_program_independently(self.puzzle, [['+', 0, 5, 2]])

    def test_passes_on_real_practice_best_programs(self):
        puzzles_path = REPO_ROOT / 'practice_puzzles.csv'
        practice_best_path = (
            REPO_ROOT / 'experiments/research_coordination/runs/cycle_g6a_7wdnoib5/validator/final/practice_best.csv'
        )
        with puzzles_path.open(newline='', encoding='utf-8') as fp:
            puzzles = {r['id']: Puzzle.from_dict(r) for r in csv.DictReader(fp)}
        with practice_best_path.open(newline='', encoding='utf-8') as fp:
            rows = list(csv.DictReader(fp))

        self.assertEqual(len(rows), 200)
        # Validate first 25 real programs from practice_best.csv
        for row in rows[:25]:
            prog = json.loads(row['program'])
            res = validate_program_independently(puzzles[row['id']], prog)
            self.assertTrue(res['valid'])
            self.assertEqual(res['steps'], len(prog))


class ConsolidationAndProvenanceTests(unittest.TestCase):
    def test_real_g6b_manifest_provenance_passes(self):
        manifest_path = CYCLE_DIR / 'manifest.json'
        report = verify_provenance_and_baselines(manifest_path, base_dir=REPO_ROOT)
        self.assertTrue(report['verified'])
        self.assertEqual(report['excluded_source'], 'tkm2261')
        self.assertEqual(report['excluded_count'], 36)
        self.assertEqual(report['excluded_ids_found_in_cohorts'], 0)
        self.assertEqual(report['cohorts']['practice']['puzzles_count'], 200)
        self.assertEqual(report['cohorts']['scored']['puzzles_count'], 97)

    def test_rejects_excluded_tkm2261_ids_in_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sources_csv = tmp_path / 'sources.csv'
            sources_csv.write_text('id,instructions,source\nscored_0223,10,tkm2261\nscored_0002,10,good\n', encoding='utf-8')

            puzzles_csv = tmp_path / 'puzzles.csv'
            puzzles_csv.write_text(
                'id,starting_values,targets,value_limit\n'
                'scored_0223,"[3]","[9]",100\n',
                encoding='utf-8',
            )
            baseline_csv = tmp_path / 'baseline.csv'
            baseline_csv.write_text(
                'id,program\n'
                'scored_0223,"[[""*"",0,0,1]]"\n',
                encoding='utf-8',
            )

            manifest = {
                'input_policy': {
                    'source_attributions': str(sources_csv),
                    'attribution_sha256': sha256_file(sources_csv),
                    'excluded_source': 'tkm2261',
                    'excluded_from_s1': ['scored_0223'],
                    'excluded_count': 1,
                },
                'datasets': {
                    'scored': {
                        'puzzles': str(puzzles_csv),
                        'baseline': str(baseline_csv),
                        'full_ids': 1,
                        'sha256': {
                            str(puzzles_csv): sha256_file(puzzles_csv),
                            str(baseline_csv): sha256_file(baseline_csv),
                        },
                    }
                },
            }
            manifest_path = tmp_path / 'manifest.json'
            manifest_path.write_text(json.dumps(manifest), encoding='utf-8')

            with self.assertRaisesRegex(ValueError, 'Excluded tkm2261 IDs'):
                verify_provenance_and_baselines(manifest_path, base_dir=tmp_path)

    def test_consolidation_rejects_regressions_and_preserves_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            puzzles_csv = tmp_path / 'puzzles.csv'
            with puzzles_csv.open('w', newline='', encoding='utf-8') as fp:
                w = csv.writer(fp)
                w.writerow(['id', 'starting_values', 'targets', 'value_limit'])
                w.writerow(['p1', '[3]', '[9]', '100'])
                w.writerow(['p2', '[2,3]', '[8]', '100'])

            # Baseline: p1 takes 2 steps (3+3=6, 6+3=9); p2 takes 2 steps (2*3=6, 6+2=8)
            base_p1 = [['+', 0, 0, 1], ['+', 1, 0, 2]]
            base_p2 = [['*', 0, 1, 2], ['+', 2, 0, 3]]
            baseline_csv = tmp_path / 'baseline.csv'
            with baseline_csv.open('w', newline='', encoding='utf-8') as fp:
                w = csv.writer(fp)
                w.writerow(['id', 'program'])
                w.writerow(['p1', json.dumps(base_p1, separators=(',', ':'))])
                w.writerow(['p2', json.dumps(base_p2, separators=(',', ':'))])

            baseline_sha_before = sha256_file(baseline_csv)

            # Arm B1: strict improvement on p1 (1 step: 3*3=9), equal length on p2 (rejected),
            # plus an excluded ID row (rejected)
            arm_b1 = tmp_path / 'B1.csv'
            with arm_b1.open('w', newline='', encoding='utf-8') as fp:
                w = csv.writer(fp)
                w.writerow(['id', 'program'])
                w.writerow(['p1', json.dumps([['*', 0, 0, 1]], separators=(',', ':'))])
                w.writerow(['p2', json.dumps([['+', 0, 1, 2], ['+', 2, 1, 3]], separators=(',', ':'))])
                w.writerow(['scored_0223', json.dumps([['*', 0, 0, 1]], separators=(',', ':'))])

            # Arm B2: longer regression on p1 (3 steps -> rejected), invalid program on p2 (rejected)
            arm_b2 = tmp_path / 'B2.csv'
            with arm_b2.open('w', newline='', encoding='utf-8') as fp:
                w = csv.writer(fp)
                w.writerow(['id', 'program'])
                w.writerow(['p1', json.dumps([['+', 0, 0, 1], ['+', 1, 0, 2], ['+', 0, 0, 3]], separators=(',', ':'))])
                w.writerow(['p2', json.dumps([['/', 1, 0, 2]], separators=(',', ':'))])

            out_dir = tmp_path / 'out'
            res = consolidate_portfolios(
                dataset='practice',
                puzzles_csv=puzzles_csv,
                baseline_csv=baseline_csv,
                arm_csvs_dict={'B1': arm_b1, 'B2': arm_b2},
                out_dir=out_dir,
                manifest_path=None,
                base_dir=REPO_ROOT,
                excluded_ids_override={'scored_0223'},
            )

            # Baseline file is strictly immutable
            self.assertEqual(sha256_file(baseline_csv), baseline_sha_before)

            # Totals: baseline = 4, best = 3 (1 saved on p1 from B1, p2 stays at baseline 2)
            self.assertEqual(res['baseline_total_instructions'], 4)
            self.assertEqual(res['best_total_instructions'], 3)
            self.assertEqual(res['total_saved'], 1)
            self.assertEqual(res['improved_count'], 1)

            # Arm B1 audit counts
            self.assertEqual(res['arms']['B1']['audit']['accepted'], 1)
            self.assertEqual(res['arms']['B1']['audit']['rejected_equal'], 1)
            self.assertEqual(res['arms']['B1']['audit']['rejected_excluded'], 1)

            # Arm B2 audit counts
            self.assertEqual(res['arms']['B2']['audit']['accepted'], 0)
            self.assertEqual(res['arms']['B2']['audit']['rejected_longer'], 1)
            self.assertEqual(res['arms']['B2']['audit']['rejected_invalid'], 1)

            # External replay via validate_submission.py succeeded
            self.assertEqual(res['best']['external_replay']['returncode'], 0)
            self.assertIn('2 programas válidos, 3 instrucciones', res['best']['external_replay']['stdout'])

            # Output files and verification.json exist with matching SHA-256
            for fname in ('practice_B1.csv', 'practice_B2.csv', 'practice_best.csv'):
                fpath = out_dir / fname
                self.assertTrue(fpath.is_file())
                self.assertEqual(res['output_sha256'][fname], sha256_file(fpath))
            self.assertTrue((out_dir / 'verification.json').is_file())


if __name__ == '__main__':
    unittest.main()
