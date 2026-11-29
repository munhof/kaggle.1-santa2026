"""Unit tests for experiments.competitive_solver.coupled_integrator."""
from __future__ import annotations

import unittest

from elf_calculator.constructors.elf_baselines import Puzzle
from experiments.competitive_solver.coupled_integrator import (
    filter_candidates_for_m2,
    integrate_coupled_replacement,
    recombine_coupled_candidates,
)
from experiments.competitive_solver.validator.validate_candidate import (
    validate_candidate,
)


def _make_puzzle(
    puzzle_id: str,
    starting_values: list[int],
    targets: list[int],
    value_limit: int = 1000,
) -> Puzzle:
    return Puzzle(
        id=puzzle_id,
        registers=48,
        starting_values=tuple(starting_values),
        targets=tuple(targets),
        value_limit=value_limit,
    )


class CoupledIntegratorTest(unittest.TestCase):
    def test_successful_coupled_graft_reduces_dag_and_physical(self) -> None:
        puzzle = _make_puzzle("test_graft", [1, 2, 3], [12, 15])
        # r0=1, r1=2, r2=3
        # r3=5 (2+3), r4=7 (5+2), r5=12 (7+5), r6=13 (12+1), r7=15 (13+2) -> 5 steps
        incumbent = [
            ["+", 1, 2, 3],
            ["+", 3, 1, 4],
            ["+", 4, 3, 5],
            ["+", 5, 0, 6],
            ["+", 6, 1, 7],
        ]
        contract = {
            "union_nodes": [7, 12, 13, 15],
            "inputs": [2, 3, 5],
            "outputs": [12, 15],
            "original_union_cost": 4,
        }
        path = [
            [6, "*", 2, 3],
            [12, "*", 6, 2],
            [15, "*", 5, 3],
        ]

        res = integrate_coupled_replacement(
            puzzle, incumbent, contract, path, s4_seconds=0.1, include_program=True
        )

        self.assertEqual(res["original_union_cost"], 4)
        self.assertEqual(res["candidate_union_cost"], 3)
        self.assertEqual(res["global_dag_before"], 5)
        self.assertEqual(res["global_dag_after"], 4)
        self.assertEqual(res["physical_before"], 5)
        self.assertEqual(res["physical_after"], 4)
        self.assertTrue(res["improved_physical"])
        self.assertEqual(res["validation_status"], "valid")
        self.assertEqual(res["removed_producers"], [7, 13])
        self.assertEqual(res["new_producers"], [6, 12, 15])
        self.assertIsNotNone(res["program"])
        self.assertEqual(len(res["graph_rows"]), 4)
        validate_candidate(puzzle, res["program"])

    def test_dead_producer_elimination_on_local_cost_tie(self) -> None:
        puzzle = _make_puzzle("test_dead_prune", [1, 2, 3], [12])
        # r0=1, r1=2, r2=3
        # r3=5 (2+3), r4=8 (5+3), r5=10 (8+2), r6=12 (10+2) -> 4 steps
        incumbent = [
            ["+", 1, 2, 3],
            ["+", 3, 2, 4],
            ["+", 4, 1, 5],
            ["+", 5, 1, 6],
        ]
        contract = {
            "union_nodes": [10, 12],
            "inputs": [2, 3, 8],
            "outputs": [12],
            "original_union_cost": 2,
        }
        # Local cost == 2 == original_union_cost, but drops dependency on 8 (and thus 5).
        path = [
            [6, "*", 2, 3],
            [12, "+", 6, 6],
        ]

        res = integrate_coupled_replacement(
            puzzle, incumbent, contract, path, s4_seconds=0.1, include_program=True
        )

        self.assertEqual(res["original_union_cost"], 2)
        self.assertEqual(res["candidate_union_cost"], 2)
        self.assertEqual(res["global_dag_before"], 4)
        self.assertEqual(res["global_dag_after"], 2)
        self.assertEqual(res["removed_producers"], [5, 8, 10])
        self.assertEqual(res["new_producers"], [6, 12])
        self.assertEqual(res["physical_before"], 4)
        self.assertEqual(res["physical_after"], 2)
        self.assertTrue(res["improved_physical"])
        validate_candidate(puzzle, res["program"])

    def test_collision_cycle_and_invalid_path_rejected(self) -> None:
        puzzle = _make_puzzle("test_cycle", [1, 2, 3], [6])
        # r0=1, r1=2, r2=3
        # r3=5 (2+3), r4=6 (5+1) -> surviving={6: ('+', 1, 5)}
        incumbent = [
            ["+", 1, 2, 3],
            ["+", 3, 0, 4],
        ]
        validate_candidate(puzzle, incumbent)

        contract = {
            "union_nodes": [5],
            "inputs": [1, 2, 3],
            "outputs": [5],
            "original_union_cost": 1,
        }
        # Path produces 6=2*3 then 5=6-1. Surviving 6=1+5 is preserved on collision -> cycle 5 <-> 6!
        cyclic_collision_path = [
            [6, "*", 2, 3],
            [5, "-", 6, 1],
        ]
        with self.assertRaisesRegex(ValueError, "cycle"):
            integrate_coupled_replacement(
                puzzle, incumbent, contract, cyclic_collision_path, s4_seconds=0.1
            )

        # Free constant not in inputs (99 not in inputs)
        free_const_path = [[5, "-", 99, 94]]
        with self.assertRaisesRegex(ValueError, "invalid or unanchored"):
            integrate_coupled_replacement(
                puzzle, incumbent, contract, free_const_path, s4_seconds=0.1
            )

        # Non-exact division / arithmetic mismatch
        bad_arith_path = [[5, "/", 3, 2]]
        with self.assertRaisesRegex(ValueError, "inexact_division"):
            integrate_coupled_replacement(
                puzzle, incumbent, contract, bad_arith_path, s4_seconds=0.1
            )

        # Boundary input depending on removed union node (6 depends on 5)
        bad_contract = {
            "union_nodes": [5],
            "inputs": [1, 2, 3, 6],
            "outputs": [5],
            "original_union_cost": 1,
        }
        with self.assertRaisesRegex(ValueError, "cycle"):
            integrate_coupled_replacement(
                puzzle, incumbent, bad_contract, [[5, "-", 6, 1]], s4_seconds=0.1
            )

    def test_filter_candidates_for_m2_deduplicates_and_prioritizes(self) -> None:
        incumbent_graph = {
            5: ("+", 2, 3),
            7: ("+", 2, 5),
            12: ("+", 5, 7),
        }
        # 1) Exact tie duplicate with 0 novel recipes -> MUST be dropped
        tie_no_novel = {
            "candidate_hash": "h_inc",
            "global_dag_before": 3,
            "global_dag_after": 3,
            "physical_before": 3,
            "physical_after": None,
            "new_producers": [],
            "new_hubs": [],
            "graph_rows": [[5, "+", 2, 3], [7, "+", 2, 5], [12, "+", 5, 7]],
        }
        # 2) Novel-producer tie with a new hub -> MUST be kept (lower priority than strict savings)
        novel_tie = {
            "candidate_hash": "h_novel_tie",
            "global_dag_before": 3,
            "global_dag_after": 3,
            "physical_before": 3,
            "physical_after": None,
            "new_producers": [6, 12],
            "new_hubs": [6],
            "graph_rows": [[6, "*", 2, 3], [9, "+", 3, 6], [12, "+", 6, 6]],
        }
        # 3) Duplicate of novel_tie -> MUST be deduplicated
        novel_tie_dup = dict(novel_tie)
        # 4) Strict structural saving, no physical saving
        struct_only = {
            "candidate_hash": "h_struct_only",
            "global_dag_before": 3,
            "global_dag_after": 2,
            "physical_before": 3,
            "physical_after": 3,
            "new_producers": [6, 12],
            "new_hubs": [],
            "graph_rows": [[6, "*", 2, 3], [12, "+", 6, 6]],
        }
        # 5) Strict structural AND physical saving -> MUST be ranked first
        struct_and_phys = {
            "candidate_hash": "h_both",
            "global_dag_before": 3,
            "global_dag_after": 2,
            "physical_before": 3,
            "physical_after": 2,
            "new_producers": [4, 12],
            "new_hubs": [],
            "graph_rows": [[4, "+", 2, 2], [12, "*", 3, 4]],
        }

        filtered = filter_candidates_for_m2(
            incumbent_graph,
            [tie_no_novel, novel_tie, novel_tie_dup, struct_only, struct_and_phys],
            max_keep=16,
        )

        hashes = [c["candidate_hash"] for c in filtered]
        self.assertEqual(hashes, ["h_both", "h_struct_only", "h_novel_tie"])

        # Respects max_keep
        capped = filter_candidates_for_m2(
            incumbent_graph,
            [tie_no_novel, novel_tie, struct_only, struct_and_phys],
            max_keep=2,
        )
        self.assertEqual([c["candidate_hash"] for c in capped], ["h_both", "h_struct_only"])

    def test_m2_recombination_combines_two_separate_coupled_improvements(self) -> None:
        puzzle = _make_puzzle("test_m2_combine", [1, 2, 3, 5, 7], [12, 35])
        # r0=1, r1=2, r2=3, r3=5, r4=7
        # Region 1 (target 12, 3 steps): r5=4 (2+2), r6=8 (4+4), r7=12 (8+4)
        # Region 2 (target 35, 3 steps): r8=14 (7+7), r9=28 (14+14), r10=35 (28+7)
        incumbent = [
            ["+", 1, 1, 5],
            ["+", 5, 5, 6],
            ["+", 6, 5, 7],
            ["+", 4, 4, 8],
            ["+", 8, 8, 9],
            ["+", 9, 4, 10],
        ]

        # Candidate A improves Region 1 only: 3 steps -> 2 steps (global 6 -> 5)
        contract_a = {
            "union_nodes": [4, 8, 12],
            "inputs": [2, 3],
            "outputs": [12],
            "original_union_cost": 3,
        }
        cand_a = integrate_coupled_replacement(
            puzzle,
            incumbent,
            contract_a,
            [[6, "*", 2, 3], [12, "+", 6, 6]],
            s4_seconds=0.1,
        )
        self.assertEqual(cand_a["global_dag_after"], 5)
        self.assertEqual(cand_a["physical_after"], 5)

        # Candidate B improves Region 2 only: 3 steps -> 1 step (global 6 -> 4)
        contract_b = {
            "union_nodes": [14, 28, 35],
            "inputs": [5, 7],
            "outputs": [35],
            "original_union_cost": 3,
        }
        cand_b = integrate_coupled_replacement(
            puzzle,
            incumbent,
            contract_b,
            [[35, "*", 5, 7]],
            s4_seconds=0.1,
        )
        self.assertEqual(cand_b["global_dag_after"], 4)
        self.assertEqual(cand_b["physical_after"], 4)

        # M2 recombination combines BOTH improvements: 2 + 1 = 3 steps (saves 3 total!)
        recombined = recombine_coupled_candidates(
            puzzle,
            incumbent,
            [cand_a, cand_b],
            m2_seconds=2.0,
            s4_seconds=0.1,
        )

        self.assertEqual(recombined["physical_before"], 6)
        self.assertEqual(recombined["m2_dag_cost"], 3)
        self.assertEqual(recombined["physical_after"], 3)
        self.assertEqual(recombined["saved"], 3)
        self.assertEqual(recombined["validation_status"], "valid")
        validate_candidate(puzzle, recombined["program"])


if __name__ == "__main__":
    unittest.main()
