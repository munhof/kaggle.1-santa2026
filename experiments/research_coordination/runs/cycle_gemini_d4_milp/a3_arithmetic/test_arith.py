"""Unit tests for A3 multi-target arithmetic synthesis and CLI runner."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[5]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from scripts.global_region_pilot import puzzles
from scripts.validate_submission import verify

from multi_target_synth import (
    apply_exact,
    canonical_signature,
    synthesize_multi_target,
    verify_dag,
)
from run_arith import run_dataset


def _make_puzzle(pid: str, starts: list[int], targets: list[int], limit: int) -> Puzzle:
    return Puzzle(id=pid, starting_values=tuple(starts), targets=tuple(targets), value_limit=limit)


class TestMultiTargetSynth(unittest.TestCase):
    def test_2op_shared_hub_discovery(self):
        """(a) Discover a 2-op shared hub h = (5*7) + 2 = 37 reaching 3 targets."""
        # Starting values: r0=2, r1=3, r2=5, r3=7, r4=11
        # Targets: 34 (=37-3), 42 (=37+5), 48 (=37+11)
        # Incumbent builds each target independently in 8 instructions without using 37:
        #   r5 = 3*11 = 33; r6 = 33+2 = 35? No, let's build 34, 42, 48 cleanly:
        #   r5 = 11+11 = 22
        #   r6 = 22+5 = 27
        #   r7 = 27+7 = 34 (target 34)
        #   r8 = 2*3 = 6
        #   r9 = 6*7 = 42 (target 42)
        #   r10 = 11+5 = 16
        #   r11 = 16*3 = 48 (target 48)
        # Total = 7 ops. With 2-op hub h = 5*7 + 2 = 37 (2 ops) + 3 targets = 5 ops!
        p = _make_puzzle('synth_2op_hub', [2, 3, 5, 7, 11], [34, 42, 48], 1000)
        incumbent = [
            ['+', 4, 4, 5],   # 22
            ['+', 5, 2, 6],   # 27
            ['+', 6, 3, 7],   # 34 (target)
            ['*', 0, 1, 8],   # 6
            ['*', 8, 3, 9],   # 42 (target)
            ['+', 4, 2, 10],  # 16
            ['*', 10, 1, 11], # 48 (target)
        ]
        validate(p, incumbent)

        best, bank, diag = synthesize_multi_target(p, incumbent, seconds=2.0, delta=2)
        validate(p, best)

        self.assertLess(len(best), len(incumbent), f'Expected improvement, got diag={diag}')
        self.assertLessEqual(len(best), 5)
        self.assertGreater(len(bank), 0)
        # Confirm at least one bank candidate uses the 2-op hub 37 and has 5 nodes
        has_hub_37 = any(
            entry['dag_nodes'] <= 5 and any(r[0] == 37 for r in entry['dag_recipes'])
            for entry in bank
        )
        self.assertTrue(has_hub_37, 'Expected a <=5-node DAG candidate with 2-op hub 37')

        for entry in bank:
            graph = {v: (op, a, b) for v, op, a, b in entry['dag_recipes']}
            verified = verify_dag(p, graph)
            self.assertIsNotNone(verified)
            self.assertEqual(len(verified), entry['dag_nodes'])

    def test_exact_division_multi_target_synthesis(self):
        """(b) Discover exact division shared dividend h = 12*10 = 120 -> 60, 40, 24."""
        # Starting values: r0=2, r1=3, r2=5, r3=10, r4=12
        # Targets: 60 (=120/2), 40 (=120/3), 24 (=120/5)
        # Incumbent builds each target without division in 6 instructions:
        #   r5 = 12*2 = 24 (target)
        #   r6 = 10+10 = 20
        #   r7 = 20*2 = 40 (target)
        #   r8 = 12*5 = 60 (target)
        # Wait: that's 4 ops! Let's make an incumbent with 6 ops so division (4 ops) strictly wins:
        #   r5 = 10+2 = 12? (12 is seed) -> let's use seeds [2, 3, 5, 11, 12] and targets [66, 44, 26]?
        # Better: seeds [2, 3, 5, 7, 13], targets [210/2=105, 210/3=70, 210/5=42]
        # Wait: 210 = 7 * 30 = 2 ops (5*6 or 15*14). Even better:
        # seeds [2, 3, 5, 14, 15], h = 14 * 15 = 210 (1 op!) -> 105=210/2, 70=210/3, 42=210/5 (4 ops total!)
        # Incumbent without division:
        #   r5 = 14*3 = 42 (target)
        #   r6 = 14*5 = 70 (target)
        #   r7 = 15*2 = 30
        #   r8 = 30+30 = 60
        #   r9 = 60+42 = 102
        #   r10 = 102+3 = 105 (target)
        # Total incumbent = 6 ops; division hub 210 = 14*15 gives 4 ops!
        p = _make_puzzle('synth_exact_div', [2, 3, 5, 14, 15], [42, 70, 105], 1000)
        incumbent = [
            ['*', 3, 1, 5],   # 42 (target)
            ['*', 3, 2, 6],   # 70 (target)
            ['*', 4, 0, 7],   # 30
            ['+', 7, 7, 8],   # 60
            ['+', 8, 5, 9],   # 102
            ['+', 9, 1, 10],  # 105 (target)
        ]
        validate(p, incumbent)

        best, bank, diag = synthesize_multi_target(p, incumbent, seconds=2.0, delta=2)
        validate(p, best)

        self.assertLess(len(best), len(incumbent), f'Expected improvement, got diag={diag}')
        self.assertLessEqual(len(best), 4)
        has_div_210 = any(
            any(op == '/' and a == 210 for _, op, a, _ in entry['dag_recipes'])
            for entry in bank
        )
        self.assertTrue(has_div_210, 'Expected exact division hub 210 in emitted bank')

    def test_cycle_overflow_and_value_limit_safety(self):
        """(c) Strictly reject cycles, non-positive subtraction, inexact div, and > value_limit."""
        self.assertIsNone(apply_exact('-', 5, 5, 100))
        self.assertIsNone(apply_exact('-', 3, 5, 100))
        self.assertIsNone(apply_exact('/', 7, 2, 100))
        self.assertIsNone(apply_exact('*', 20, 10, 100))
        self.assertIsNone(apply_exact('+', 60, 50, 100))
        self.assertEqual(apply_exact('/', 12, 3, 100), 4)

        p = _make_puzzle('safety_tight', [2, 3, 5], [14, 19, 25], 25)
        # Cyclic graph must be rejected
        cyclic_graph = {
            14: ('-', 19, 5),
            19: ('+', 14, 5),
            25: ('*', 5, 5),
        }
        self.assertIsNone(verify_dag(p, cyclic_graph))

        # Overflow graph (30 > value_limit=25) must be rejected
        overflow_graph = {
            30: ('*', 5, 6),
            6: ('*', 2, 3),
            14: ('+', 11, 3),
            11: ('+', 6, 5),
            19: ('+', 14, 5),
            25: ('-', 30, 5),
        }
        self.assertIsNone(verify_dag(p, overflow_graph))

        # Run synthesizer with tight value_limit=25
        incumbent = [
            ['*', 2, 2, 3],  # 25 (target)
            ['+', 2, 2, 4],  # 10
            ['+', 4, 0, 5],  # 12
            ['+', 5, 0, 6],  # 14 (target)
            ['+', 6, 2, 7],  # 19 (target)
        ]
        validate(p, incumbent)
        best, bank, _ = synthesize_multi_target(p, incumbent, seconds=1.0, delta=2)
        validate(p, best)
        for entry in bank:
            graph = {v: (op, a, b) for v, op, a, b in entry['dag_recipes']}
            verified = verify_dag(p, graph)
            self.assertIsNotNone(verified)
            for v, op, a, b in verified:
                self.assertGreaterEqual(v, 1)
                self.assertLessEqual(v, p.value_limit)
                self.assertEqual(apply_exact(op, a, b, p.value_limit), v)

    def test_milp_bank_emission_and_cli_schema(self):
        """(d) Emit equal-cost/+1/+2 acyclic bank recipes and verify CLI JSONL/CSV/summary."""
        # Compact puzzle where incumbent is already optimal (3 ops), yet alternative
        # equal-cost / +1 / +2 acyclic DAGs exist for MILP bank recombination.
        p = _make_puzzle('bank_diversity', [2, 3, 5, 7], [10, 12, 15], 100)
        incumbent = [
            ['*', 0, 2, 4],  # 10
            ['+', 4, 0, 5],  # 12
            ['*', 1, 2, 6],  # 15
        ]
        validate(p, incumbent)
        best, bank, _ = synthesize_multi_target(p, incumbent, seconds=1.0, delta=2)
        validate(p, best)
        self.assertGreater(len(bank), 0, 'Expected non-empty MILP bank on compact puzzle')
        inc_sig = canonical_signature({10: ('*', 2, 5), 12: ('+', 10, 2), 15: ('*', 3, 5)})
        for entry in bank:
            self.assertLessEqual(entry['dag_nodes'], len(incumbent) + 2)
            graph = {v: (op, a, b) for v, op, a, b in entry['dag_recipes']}
            self.assertIsNotNone(verify_dag(p, graph))
            self.assertNotEqual(canonical_signature(graph), inc_sig)

        # End-to-end CLI smoke test on 1 practice puzzle (fast, <1s)
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            summary = run_dataset(
                'practice',
                out_dir,
                seconds=0.5,
                delta=2,
                override_ids=['practice_0005'],
            )
            bank_path = out_dir / 'practice_arith_bank.jsonl'
            csv_path = out_dir / 'practice_arith_improved.csv'
            summary_path = out_dir / 'practice_arith_summary.json'
            self.assertTrue(bank_path.exists())
            self.assertTrue(csv_path.exists())
            self.assertTrue(summary_path.exists())

            ps = puzzles(REPO_ROOT / 'practice_puzzles.csv')
            lines = [json.loads(line) for line in bank_path.read_text().splitlines() if line.strip()]
            self.assertGreater(len(lines), 0)
            for rec in lines:
                self.assertEqual(
                    set(rec.keys()),
                    {'puzzle_id', 'candidate_id', 'source', 'dag_nodes', 'dag_recipes'},
                )
                self.assertEqual(rec['puzzle_id'], 'practice_0005')
                self.assertEqual(rec['source'], 'arith_synth')
                graph = {v: (op, a, b) for v, op, a, b in rec['dag_recipes']}
                verified = verify_dag(ps['practice_0005'], graph)
                self.assertIsNotNone(verified)
                self.assertEqual(len(verified), rec['dag_nodes'])

            valid_count, total_instr = verify(REPO_ROOT / 'practice_puzzles.csv', csv_path)
            self.assertEqual(valid_count, 200)
            self.assertEqual(total_instr, summary['full_final_instructions'])


if __name__ == '__main__':
    unittest.main()
