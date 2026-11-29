"""End-to-end integration tests for G6-B (A1 + A2 + A3 + A4)."""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CYCLE = HERE.parent
ROOT = CYCLE.parents[3]

sys.path[:0] = [
    str(ROOT),
    str(HERE),
    str(CYCLE / "frontier_selection"),
    str(CYCLE / "hub_synthesis"),
    str(CYCLE / "iterative_milp"),
    str(CYCLE / "validator"),
]

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import recipes
from flexible_frontier import select_flexible_contracts, validate_contract
from joint_milp import REQUIRED_RECORD_FIELDS, iterative_joint_optimize
from run_g6b_benchmark import make_arm_callbacks
from shared_hub_synth import synthesize_for_contract
from validate_g6b import (
    validate_dag_independently,
    validate_frontier_contract_independently,
    validate_program_independently,
    verify_provenance_and_baselines,
)


class G6BIntegrationTests(unittest.TestCase):
    def test_provenance_and_baseline_immutability(self):
        res = verify_provenance_and_baselines(CYCLE / "manifest.json")
        self.assertTrue(res["verified"])
        self.assertEqual(res["excluded_count"], 36)

    def test_end_to_end_real_practice_puzzle_all_arms(self):
        with (ROOT / "practice_puzzles.csv").open(newline="") as f:
            puzzles = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(f)}
        with (
            ROOT
            / "experiments/research_coordination/runs/cycle_g6a_7wdnoib5/validator/final/practice_best.csv"
        ).open(newline="") as f:
            programs = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(f)}

        pid = "practice_0005"
        puzzle = puzzles[pid]
        base_code = programs[pid]
        validate(puzzle, base_code)
        inc_graph = recipes(puzzle, base_code)

        # Verify A1 contracts pass A4 independent validation for F0-F3
        for strat in ("F0", "F1", "F2", "F3"):
            contracts = select_flexible_contracts(
                puzzle, inc_graph, strategy=strat, block_sizes=(2, 4), max_contracts=3
            )
            self.assertGreater(len(contracts), 0)
            for c in contracts:
                validate_contract(puzzle, inc_graph, c)
                validate_frontier_contract_independently(puzzle, inc_graph, c)

        # Verify A2 synthesis output passes A4 independent DAG validation
        c_f3 = select_flexible_contracts(
            puzzle, inc_graph, strategy="F3", block_sizes=(2, 4), max_contracts=1
        )[0]
        synth = synthesize_for_contract(puzzle, inc_graph, c_f3, mode="hubs", cpu_budget=0.2, seed=42)
        for d in synth["dags"]:
            validate_dag_independently(puzzle, d["graph"])

        # Verify A3 iterative_joint_optimize runs cleanly for B0 and B4 with all 25 metrics
        base_rules = [(v, *r) for v, r in inc_graph.items()]
        with tempfile.TemporaryDirectory() as tmp:
            for arm in ("B0", "B4"):
                cache = {}
                cfn, sfn = make_arm_callbacks(arm, (2, 4), cache)
                best_code, rec, _ = iterative_joint_optimize(
                    puzzle,
                    base_code,
                    inc_graph,
                    base_rules,
                    cfn,
                    sfn,
                    arm=arm,
                    total_cpu_budget=0.6,
                    max_iters=2 if arm == "B4" else 1,
                    s4_seconds=0.1,
                    seed=42,
                    checkpoint_path=Path(tmp) / f"{arm}.json",
                )
                self.assertEqual(set(REQUIRED_RECORD_FIELDS) - set(rec.keys()), set())
                validate_program_independently(puzzle, best_code)
                self.assertLessEqual(len(best_code), len(base_code))


if __name__ == "__main__":
    unittest.main()
