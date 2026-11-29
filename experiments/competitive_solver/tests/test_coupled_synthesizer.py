import unittest

from experiments.competitive_solver.coupled_synthesizer import (
    synthesize_coupled,
    validate_path,
)


class CoupledSynthesizerTest(unittest.TestCase):
    def _assert_valid_sat(self, res, inputs, outputs, value_limit, max_ops):
        self.assertEqual(res["status"], "SAT", f"Expected SAT, got {res}")
        self.assertIsNotNone(res["path"])
        self.assertEqual(res["candidate_cost"], len(res["path"]))
        self.assertLessEqual(res["candidate_cost"], max_ops)
        self.assertTrue(
            validate_path(inputs, outputs, value_limit, max_ops, res["path"]),
            f"Invalid path returned: {res['path']}",
        )
        self.assertGreaterEqual(len(res["all_paths"]), 1)
        for p in res["all_paths"]:
            self.assertTrue(validate_path(inputs, outputs, value_limit, max_ops, p))

    def test_trivial_outputs_already_in_inputs(self):
        res = synthesize_coupled([3, 5, 7], [3, 7], 100, 5, budget_s=0.5)
        self._assert_valid_sat(res, [3, 5, 7], [3, 7], 100, 5)
        self.assertEqual(res["path"], [])
        self.assertEqual(res["candidate_cost"], 0)
        self.assertEqual(res["lower_bound"], 0)
        self.assertEqual(res["new_hubs"], [])

    def test_shared_hub_1step_add_sub(self):
        # 77 = 7 * 11; 90 = 77 + 13; 64 = 77 - 13 -> 3 ops with shared hub 77
        inputs = [7, 11, 13]
        outputs = [90, 64]
        for mode in ("mitm", "beam", "hybrid", "exact"):
            with self.subTest(mode=mode):
                res = synthesize_coupled(inputs, outputs, 1000, 3, budget_s=0.5, mode=mode)
                self._assert_valid_sat(res, inputs, outputs, 1000, 3)
                self.assertEqual(res["candidate_cost"], 3)
                self.assertEqual(res["new_hubs"], [77])

    def test_shared_hub_1step_add_mul(self):
        # 77 = 7 * 11; 90 = 77 + 13; 1463 = 77 * 19 -> 3 ops with shared hub 77
        inputs = [7, 11, 13, 19]
        outputs = [90, 1463]
        res = synthesize_coupled(inputs, outputs, 5000, 3, budget_s=0.5, mode="hybrid")
        self._assert_valid_sat(res, inputs, outputs, 5000, 3)
        self.assertEqual(res["candidate_cost"], 3)
        self.assertEqual(res["new_hubs"], [77])

    def test_shared_hub_2step_outputs_31_41(self):
        # 12 = 5 + 7; 36 = 12 * 3; 31 = 36 - 5; 41 = 36 + 5 -> 4 ops with shared hub 36
        inputs = [3, 5, 7]
        outputs = [31, 41]
        for mode in ("mitm", "beam", "hybrid"):
            with self.subTest(mode=mode):
                res = synthesize_coupled(inputs, outputs, 1000, 4, budget_s=0.5, mode=mode)
                self._assert_valid_sat(res, inputs, outputs, 1000, 4)
                self.assertEqual(res["candidate_cost"], 4)
                self.assertIn(36, res["new_hubs"])

    def test_output_to_output_chain_with_hub(self):
        # 12 = 5 + 7; 36 = 12 * 3; 41 = 36 + 5 -> 3 ops (36 is output, feeds 41)
        inputs = [3, 5, 7]
        outputs = [36, 41]
        res = synthesize_coupled(inputs, outputs, 1000, 3, budget_s=0.5, mode="mitm")
        self._assert_valid_sat(res, inputs, outputs, 1000, 3)
        self.assertEqual(res["candidate_cost"], 3)

    def test_subtraction_and_exact_division_transforms(self):
        # 18 = 29 - 11; 3 = 18 / 6; 9 = 3 + 6 (or 18 / 2 etc.)
        inputs = [6, 11, 29]
        outputs = [3, 9]
        res = synthesize_coupled(inputs, outputs, 1000, 3, budget_s=0.5, mode="hybrid")
        self._assert_valid_sat(res, inputs, outputs, 1000, 3)
        self.assertEqual(res["candidate_cost"], 3)
        ops_used = {step[1] for step in res["path"]}
        self.assertTrue("/" in ops_used or "-" in ops_used)

        # Direct exact division required: 27 = 17 + 10; 9 = 27 / 3
        inputs2 = [3, 10, 17]
        outputs2 = [9, 27]
        res2 = synthesize_coupled(inputs2, outputs2, 1000, 2, budget_s=0.5, mode="mitm")
        self._assert_valid_sat(res2, inputs2, outputs2, 1000, 2)
        self.assertEqual(res2["candidate_cost"], 2)
        self.assertEqual(res2["lower_bound"], 2)

    def test_large_input_set_12_inputs_fast(self):
        # 12 inputs (> G9 guardrail of 10): 1073 = 37 * 29; 1075 = 1073 + 2; 1071 = 1073 - 2
        inputs = [2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37]
        outputs = [1075, 1071]
        for mode in ("mitm", "beam", "hybrid"):
            with self.subTest(mode=mode):
                res = synthesize_coupled(inputs, outputs, 5000, 4, budget_s=0.5, mode=mode)
                self._assert_valid_sat(res, inputs, outputs, 5000, 4)
                self.assertEqual(res["candidate_cost"], 3)
                self.assertEqual(res["new_hubs"], [1073])
                self.assertLess(res["cpu_seconds"], 0.1)

    def test_illegal_ops_rejected_by_validator(self):
        # Zero subtraction
        self.assertFalse(validate_path([5], [0], 100, 2, [[0, "-", 5, 5]]))
        # Negative subtraction
        self.assertFalse(validate_path([3, 5], [2], 100, 2, [[-2, "-", 3, 5]]))
        # Non-exact division
        self.assertFalse(validate_path([2, 5], [2], 100, 2, [[2, "/", 5, 2]]))
        # Exceeds value_limit
        self.assertFalse(validate_path([10], [100], 50, 2, [[100, "*", 10, 10]]))
        # Free constant not in inputs (using 1 without producing it)
        self.assertFalse(validate_path([5], [6], 100, 2, [[6, "+", 5, 1]]))
        # Re-producing an existing input value
        self.assertFalse(validate_path([2, 3, 5], [5], 100, 2, [[5, "+", 2, 3]]))

    def test_illegal_domain_and_value_limit_enforcement(self):
        with self.assertRaises(ValueError):
            synthesize_coupled([0, 3], [6], 100, 2)
        with self.assertRaises(ValueError):
            synthesize_coupled([3, 5], [101], 100, 2)
        with self.assertRaises(ValueError):
            synthesize_coupled([3, 5], [8], 100, 2, mode="invalid_mode")
        with self.assertRaises(ValueError):
            synthesize_coupled([3, 5], [8], 100, 2, budget_s=-0.1)

        # With value_limit=10 and inputs=[5, 7], 5+7=12 is illegal, so 6 cannot be made in 2 ops
        # (1-step values from {5, 7} <= 10 are only {1, 2, 10}; from those, 6 is not reachable in 1 more op:
        # 5+1=6 IS reachable! Wait: 5/5=1, 5+1=6! That's legal in 2 ops!
        # Let's verify 5/5=1, 5+1=6 works and respects value_limit=10!)
        res_legal = synthesize_coupled([5, 7], [6], 10, 2, budget_s=0.5, mode="exact")
        self._assert_valid_sat(res_legal, [5, 7], [6], 10, 2)
        self.assertEqual(res_legal["candidate_cost"], 2)

        # Now pick a value truly impossible under value_limit=10 in 2 ops: inputs=[3, 7], outputs=[8]
        # 1-step <= 10: {1, 4, 6, 9, 10}. 2nd step to 8: 7+1=8! Also legal!
        # Truly impossible in 1 op: inputs=[5, 7], outputs=[6], max_ops=1 -> UNSAT
        res_unsat = synthesize_coupled([5, 7], [6], 10, 1, budget_s=0.5, mode="exact")
        self.assertEqual(res_unsat["status"], "UNSAT")
        self.assertIsNone(res_unsat["path"])

    def test_budget_enforcement_and_time_limit_vs_unsat(self):
        # Zero budget must return TIME_LIMIT, never UNSAT
        res_zero = synthesize_coupled([3, 5, 7], [31, 41], 1000, 4, budget_s=0.0)
        self.assertEqual(res_zero["status"], "TIME_LIMIT")
        self.assertIsNone(res_zero["path"])

        # Mathematical bound UNSAT: len(missing) > max_ops
        res_bound = synthesize_coupled([3, 5], [10, 20, 30], 1000, 2, budget_s=0.5)
        self.assertEqual(res_bound["status"], "UNSAT")
        self.assertEqual(res_bound["lower_bound"], 3)

        # Slack == 0 closure UNSAT: outputs=[31, 41] cannot be reached in 2 ops from [3, 5, 7]
        res_slack0 = synthesize_coupled([3, 5, 7], [31, 41], 1000, 2, budget_s=0.5, mode="mitm")
        self.assertEqual(res_slack0["status"], "UNSAT")
        self.assertGreaterEqual(res_slack0["lower_bound"], 3)

        # Exact UNSAT on small problem with slack > 0 (101 is prime, unreachable in 2 ops from {3, 5})
        res_exact_unsat = synthesize_coupled([3, 5], [101], 200, 2, budget_s=0.5, mode="exact")
        self.assertEqual(res_exact_unsat["status"], "UNSAT")
        self.assertGreaterEqual(res_exact_unsat["lower_bound"], 3)

        # Heuristic mode (beam) on unsolvable/hard instance with slack > 0 must NEVER claim UNSAT
        res_beam_no_unsat = synthesize_coupled(
            [2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37],
            [999983, 999979, 999961],
            1_000_000,
            6,
            budget_s=0.05,
            mode="beam",
        )
        self.assertIn(res_beam_no_unsat["status"], ("TIME_LIMIT", "UNKNOWN"))
        self.assertNotEqual(res_beam_no_unsat["status"], "UNSAT")
        self.assertLess(res_beam_no_unsat["cpu_seconds"], 0.25)

    def test_exact_mode_guardrail_for_large_inputs(self):
        inputs = [2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31]  # 11 inputs > 10
        res = synthesize_coupled(inputs, [100], 1000, 3, budget_s=0.2, mode="exact")
        self.assertEqual(res["status"], "UNKNOWN")
        self.assertIsNone(res["path"])

    def test_return_schema_and_multiple_paths(self):
        inputs = [3, 5, 7]
        outputs = [22, 8]
        res = synthesize_coupled(inputs, outputs, 1000, 4, budget_s=0.5, mode="hybrid")
        expected_keys = {
            "status",
            "path",
            "candidate_cost",
            "lower_bound",
            "cpu_seconds",
            "states_explored",
            "new_hubs",
            "method_used",
            "checkpoint",
            "all_paths",
        }
        self.assertEqual(set(res.keys()), expected_keys)
        self._assert_valid_sat(res, inputs, outputs, 1000, 4)


if __name__ == "__main__":
    unittest.main()
