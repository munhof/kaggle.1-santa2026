"""Unit tests for A2 guided MILP recombination (`run_guided_milp.py`)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
RECOMB_DIR = ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/recombination"
for p in (str(HERE), str(ROOT), str(RECOMB_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_schedule_select import select_schedule

import exact
import milp_backend
import run_guided_milp as rgm


class GuidedMilpTests(unittest.TestCase):
    def setUp(self):
        # Starting values: r0=2, r1=3, r2=5, r3=7, r4=12. Targets: [22, 26].
        # Baseline (4 ops): 15=3*5, 22=15+7, 21=3*7, 26=21+5
        self.puzzle = Puzzle(
            id="synthetic_recomb",
            starting_values=[2, 3, 5, 7, 12],
            targets=[22, 26],
            value_limit=1000,
        )
        self.baseline_program = [
            ["*", 1, 2, 5],  # r5 = 15
            ["+", 5, 3, 6],  # r6 = 22
            ["*", 1, 3, 7],  # r7 = 21
            ["+", 7, 2, 8],  # r8 = 26
        ]
        validate(self.puzzle, self.baseline_program)

        # Donor A (4 ops): uses hub 24 for target 22, disjoint for 26.
        # Alone with baseline, minimum DAG is still 4.
        self.donor_a = {
            24: ("+", 12, 12),
            22: ("-", 24, 2),
            21: ("*", 3, 7),
            26: ("+", 21, 5),
        }
        # Donor B (4 ops): uses hub 24 for target 26, disjoint for 22.
        # Alone with baseline, minimum DAG is still 4.
        self.donor_b = {
            15: ("*", 3, 5),
            22: ("+", 15, 7),
            24: ("+", 12, 12),
            26: ("+", 24, 2),
        }

    def test_a_recombination_beats_both_partial_banks(self):
        """(a) MILP recombination finds strict improvement when combining two partial banks that neither improves alone."""
        # Arm with Donor A only: cannot improve below 4
        code_a, graph_a, m_a = rgm.recombine_puzzle(
            self.puzzle, self.baseline_program, [], [("d4:a", self.donor_a)], seconds=1.0
        )
        self.assertEqual(len(code_a), 4)
        self.assertEqual(m_a["saved"], 0)
        self.assertEqual(m_a["structural_improvement"], 0)
        self.assertIsNone(graph_a)
        # Restricted-bank infeasibility (status 2) certifies no <4 DAG exists in baseline+A
        self.assertEqual(m_a["milp_status"], 2)
        self.assertTrue(m_a["infeasible_restricted_bank"])

        # Arm with Donor B only: cannot improve below 4
        code_b, graph_b, m_b = rgm.recombine_puzzle(
            self.puzzle, self.baseline_program, [], [("arith:b", self.donor_b)], seconds=1.0
        )
        self.assertEqual(len(code_b), 4)
        self.assertEqual(m_b["saved"], 0)
        self.assertEqual(m_b["structural_improvement"], 0)
        self.assertIsNone(graph_b)
        self.assertEqual(m_b["milp_status"], 2)
        self.assertTrue(m_b["infeasible_restricted_bank"])

        # Combined (Donor A + Donor B): shares hub 24 -> 3 ops!
        code_c, graph_c, m_c = rgm.recombine_puzzle(
            self.puzzle,
            self.baseline_program,
            [],
            [("d4:a", self.donor_a), ("arith:b", self.donor_b)],
            seconds=1.0,
        )
        self.assertEqual(len(code_c), 3)
        self.assertEqual(m_c["saved"], 1)
        self.assertEqual(m_c["structural_improvement"], 1)
        self.assertEqual(m_c["physical_improvement"], 1)
        self.assertIsNotNone(graph_c)
        self.assertEqual(
            graph_c,
            {24: ("+", 12, 12), 22: ("-", 24, 2), 26: ("+", 2, 24)},
        )
        validate(self.puzzle, code_c)

    def test_b_cycle_prevention_in_scc(self):
        """(b) HiGHS MILP SCC order constraints reject cyclic producer choices."""
        initial = {2, 3, 4}
        incumbent = {9: ("*", 3, 3), 6: ("-", 9, 3), 8: ("+", 6, 2)}
        # Adding 6 = 8 - 2 creates a 2-node SCC {6, 8} that would appear to have cost 2 if cycles were allowed.
        cyclic_pool = exact.pool_of([incumbent, {6: ("-", 8, 2)}])
        chosen, stats = milp_backend.choose(initial, [6, 8], cyclic_pool, incumbent, seconds=1.0)
        self.assertEqual(chosen, incumbent)
        self.assertEqual(stats["milp_status"], 2)

        # 3-node SCC cycle check: 6 -> 8 -> 10 -> 6
        incumbent3 = {
            9: ("*", 3, 3),
            6: ("-", 9, 3),
            8: ("+", 6, 2),
            10: ("+", 8, 2),
        }
        cyclic_pool3 = exact.pool_of([incumbent3, {6: ("-", 10, 4)}])
        chosen3, stats3 = milp_backend.choose(initial, [6, 8, 10], cyclic_pool3, incumbent3, seconds=1.0)
        self.assertEqual(chosen3, incumbent3)
        self.assertEqual(stats3["milp_status"], 2)

    def test_c_s0_s1_s3_compilation_and_validate(self):
        """(c) select_schedule (S0/S1/S3) compiles improved DAG and passes independent validate()."""
        improved_dag = {24: ("+", 12, 12), 22: ("-", 24, 2), 26: ("+", 24, 2)}
        program, outcome = select_schedule(self.puzzle, self.baseline_program, improved_dag)
        self.assertLess(len(program), len(self.baseline_program))
        self.assertEqual(len(program), 3)
        self.assertIn(outcome["winner"], ("S0", "S1", "S3"))
        validate(self.puzzle, program)

    def test_d_strict_exclusion_of_tkm2261_ids(self):
        """(d) scored_0223, scored_0287, scored_0369 are strictly excluded from IDs and banks."""
        blocked = rgm.load_blocked_ids()
        for forbidden in ("scored_0223", "scored_0287", "scored_0369"):
            self.assertIn(forbidden, blocked)
            with self.assertRaises(ValueError):
                rgm.validate_eligible_ids(["scored_0002", forbidden], blocked)

        # Also verify load_jsonl_bank drops blocked records even if somehow in eligible_ids
        with tempfile.TemporaryDirectory() as tmp:
            bank_path = Path(tmp) / "mixed_bank.jsonl"
            records = [
                {"puzzle_id": "scored_0223", "candidate_id": "bad1", "dag_recipes": [[4, "+", 2, 2]]},
                {"puzzle_id": "scored_0287", "candidate_id": "bad2", "dag_recipes": [[4, "+", 2, 2]]},
                {"puzzle_id": "scored_0369", "candidate_id": "bad3", "dag_recipes": [[4, "+", 2, 2]]},
                {"puzzle_id": "scored_0002", "candidate_id": "good1", "dag_recipes": [[4, "+", 2, 2]]},
            ]
            bank_path.write_text("\n".join(json.dumps(r) for r in records) + "\n")
            loaded, skipped = rgm.load_jsonl_bank(
                bank_path,
                eligible_ids={"scored_0002", "scored_0223", "scored_0287", "scored_0369"},
                blocked=blocked,
                tag="test",
            )
            self.assertEqual(skipped, 3)
            self.assertEqual(list(loaded.keys()), ["scored_0002"])
            for forbidden in ("scored_0223", "scored_0287", "scored_0369"):
                self.assertNotIn(forbidden, loaded)


if __name__ == "__main__":
    unittest.main()
