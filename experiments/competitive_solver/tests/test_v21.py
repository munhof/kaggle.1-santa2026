"""Unit tests for Competitive Solver v2.1 (A1–A5)."""
from __future__ import annotations

import unittest
from pathlib import Path

from experiments.competitive_solver.v21_contracts import (
    classify_v2_proof_scope,
    compute_stable_contract_id,
)
from experiments.competitive_solver.v21_controller import (
    BUDGET_TIERS,
    classify_live_proof_scope,
)
from experiments.competitive_solver.v21_ranking import (
    R4_FEATURES,
    _stratified_order_by_score,
    score_r1_structural,
    score_r2_algebraic,
    score_r3_private_cost,
)


class TestV21Contracts(unittest.TestCase):
    def test_contract_identity_distinguishes_boundaries_and_semantics(self) -> None:
        live = [[10, "+", 4, 6], [16, "+", 10, 6]]
        ext = [[16, 20]]
        cid_fixed = compute_stable_contract_id(
            "scored_0001", live, [4, 6], ext, [16], "fixed", {"boundary_type": "fixed", "added_anchors": []}
        )
        cid_anchor = compute_stable_contract_id(
            "scored_0001", live, [4, 6, 8], ext, [16], "flex_anchors", {"boundary_type": "flex_anchors", "added_anchors": [8]}
        )
        cid_diff_sem = compute_stable_contract_id(
            "scored_0001", live, [4, 6], ext, [16], "flex_anchors", {"boundary_type": "flex_anchors", "added_anchors": []}
        )
        self.assertNotEqual(cid_fixed, cid_anchor)
        self.assertNotEqual(cid_fixed, cid_diff_sem)
        self.assertNotEqual(cid_anchor, cid_diff_sem)

    def test_unsat_proof_scope_strict_epistemology(self) -> None:
        # Exact bound (slack < 0)
        st, scope = classify_v2_proof_scope(
            {"solver_status": "UNSAT", "original_union_cost": 4, "output_count": 4, "input_count": 3}
        )
        self.assertEqual((st, scope), ("UNSAT", "regional_exact_bound"))

        # Exact forced closure (slack == 0)
        st, scope = classify_v2_proof_scope(
            {"solver_status": "UNSAT", "original_union_cost": 5, "output_count": 4, "input_count": 12}
        )
        self.assertEqual((st, scope), ("UNSAT", "regional_exact_forced_closure"))

        # Exact G9 guardrails
        st, scope = classify_v2_proof_scope(
            {"solver_status": "UNSAT", "original_union_cost": 7, "output_count": 4, "input_count": 8}
        )
        self.assertEqual((st, scope), ("UNSAT", "regional_exact_g9"))

        # Unverified UNSAT outside exact guardrails MUST be reclassified as UNKNOWN
        st, scope = classify_v2_proof_scope(
            {"solver_status": "UNSAT", "original_union_cost": 12, "output_count": 4, "input_count": 12}
        )
        self.assertEqual((st, scope), ("UNKNOWN", "reclassified_unverified_unsat"))

    def test_live_proof_scope_reclassifies_heuristic_unsat(self) -> None:
        st, scope = classify_live_proof_scope("UNSAT", "beam", max_ops=8, min_lb=4)
        self.assertEqual((st, scope), ("UNKNOWN", "reclassified_unverified_unsat"))
        st2, scope2 = classify_live_proof_scope("UNSAT", "mitm+exact", max_ops=8, min_lb=6)
        self.assertEqual((st2, scope2), ("UNSAT", "regional_exact_g9"))


class TestV21Rankings(unittest.TestCase):
    def _sample_features(self) -> dict[str, float]:
        return {
            "union_size": 8.0,
            "input_count": 5.0,
            "output_count": 3.0,
            "slack": 4.0,
            "shared_producers": 3.0,
            "private_producers": 5.0,
            "private_ratio": 0.625,
            "shared_ratio": 0.375,
            "input_output_ratio": 1.6667,
            "cross_edges": 2.0,
            "common_consumers": 1.0,
            "internal_fanout_sum": 6.0,
            "hub_nodes_in_union": 2.0,
            "targets_in_union": 1.0,
            "alg_sum_diff_hits": 1.0,
            "alg_exact_div_pairs": 2.0,
            "alg_gcd_pairs": 2.0,
            "alg_small_diff_pairs": 1.0,
            "alg_power_mod_pairs": 0.0,
            "alg_pair_density": 1.0,
            "out_in_div_hits": 3.0,
            "out_in_1step_hits": 1.0,
            "out_in_1step_ratio": 0.3333,
            "mult_private_cnt": 2.0,
            "add_private_cnt": 3.0,
            "mult_private_ratio": 0.25,
            "private_chain_edges": 3.0,
            "reused_input_cnt": 2.0,
            "duplicated_dep_score": 3.0,
            "is_fixed": 0.0,
            "is_flex_anchors": 1.0,
            "is_flex_backward": 0.0,
            "is_flex_forward": 0.0,
            "is_flex_combined": 0.0,
            "added_anchors_cnt": 2.0,
            "pulled_inputs_cnt": 0.0,
            "absorbed_consumers_cnt": 0.0,
            "unfrozen_hubs_cnt": 0.0,
            "g9_eligible": 0.0,
            "v2_priority_score": 10.0,
        }

    def test_ranking_scores_finite_and_sensitive(self) -> None:
        f = self._sample_features()
        for key in R4_FEATURES:
            self.assertIn(key, f)
        s1 = score_r1_structural(f)
        s2 = score_r2_algebraic(f)
        s3 = score_r3_private_cost(f)
        self.assertTrue(isinstance(s1, float) and isinstance(s2, float) and isinstance(s3, float))

        # Increasing algebraic divisibility strictly increases R2
        f_alg = dict(f, alg_exact_div_pairs=5.0)
        self.assertGreater(score_r2_algebraic(f_alg), s2)

        # Increasing private multiplicative producers strictly increases R3
        f_priv = dict(f, mult_private_cnt=5.0)
        self.assertGreater(score_r3_private_cost(f_priv), s3)

    def test_stratified_order_covers_all_puzzles_before_repeating(self) -> None:
        contracts = [
            {"contract_id": "c1", "puzzle_id": "p1", "predicted_family": "shared"},
            {"contract_id": "c2", "puzzle_id": "p1", "predicted_family": "shared"},
            {"contract_id": "c3", "puzzle_id": "p2", "predicted_family": "mixed"},
            {"contract_id": "c4", "puzzle_id": "p2", "predicted_family": "mixed"},
            {"contract_id": "c5", "puzzle_id": "p3", "predicted_family": "multiplicative"},
        ]
        scores = {"c1": 10.0, "c2": 1.0, "c3": 9.0, "c4": 2.0, "c5": 8.0}
        order = _stratified_order_by_score(contracts, scores, seed=42)
        self.assertEqual(len(order), 5)
        # First 3 picks MUST cover all 3 distinct puzzles (top score in each puzzle)
        self.assertEqual(set(order[:3]), {"c1", "c3", "c5"})

    def test_budget_tiers_strictly_increasing(self) -> None:
        self.assertEqual(BUDGET_TIERS, {"T0": 0.25, "T1": 1.0, "T2": 5.0, "T3": 20.0})


if __name__ == "__main__":
    unittest.main()
