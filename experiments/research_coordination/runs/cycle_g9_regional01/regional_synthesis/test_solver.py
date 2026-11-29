"""Compare the regional target-saturation search with independent enumeration."""

import itertools
import unittest

from experiments.research_coordination.runs.cycle_g9_regional01.regional_synthesis.solver import (
    solve,
    solve_g8,
)


def legal(a, b, limit):
    values = [a + b, a - b, a * b]
    if a % b == 0:
        values.append(a // b)
    return {v for v in values if 1 <= v <= limit}


def exhaustive(inputs, outputs, limit, cap):
    """Small forward enumeration independent of native pruning."""
    frontier = {frozenset(inputs)}
    for depth in range(cap + 1):
        if any(set(outputs) <= state for state in frontier):
            return depth
        frontier = {
            state | {new}
            for state in frontier
            for a in state
            for b in state
            for new in legal(a, b, limit) - state
        }
    return None


class RegionalSearchTests(unittest.TestCase):
    def test_does_not_treat_missing_values_as_free(self):
        res = solve([7], [3], 20, 1, .2)
        self.assertEqual(res["status"], "UNSAT")
        self.assertIsNone(res["path"])
        self.assertEqual(res["lower_bound"], 2)
        self.assertEqual(res["scope"], "regional_value_dag")

    def test_empty_plan_and_inclusive_cutoff(self):
        self.assertEqual(solve([3, 3], [3], 20, 0, .2)["path"], [])
        self.assertEqual(solve([3, 12], [9, 4], 20, 1, .2)["status"], "UNSAT")
        out = solve([3, 12], [9, 4], 20, 2, .2)
        self.assertEqual(out["status"], "SAT")
        self.assertEqual(len(out["path"]), 2)
        self.assertEqual({tuple(r) for r in out["path"]}, {(9, "-", 12, 3), (4, "/", 12, 3)})

    def test_target_can_be_a_shared_operand_before_auxiliary(self):
        inputs, targets, limit = [3], [1, 4, 16, 17], 20
        out = solve(inputs, targets, limit, 4, .2)
        self.assertEqual(exhaustive(inputs, targets, limit, 4), 4)
        self.assertEqual(out["status"], "SAT")
        self.assertEqual(out["lower_bound"], 4)
        self.assertGreaterEqual(out["forced_targets"], 4)

    def test_exhaustive_small_multioutput_and_shared_helper(self):
        for inputs, targets in itertools.product(
            ([2], [5, 7], [2, 9]), ([1, 5], [4, 13], [8], [11, 15]),
        ):
            with self.subTest(inputs=inputs, targets=targets):
                answer = exhaustive(inputs, targets, 17, 4)
                for solver in (solve, solve_g8):
                    outcome = solver(inputs, targets, 17, 4, .5)
                    if answer is None:
                        self.assertEqual(outcome["status"], "UNSAT")
                        self.assertGreater(outcome["lower_bound"], 4)
                    else:
                        self.assertEqual(outcome["status"], "SAT")
                        self.assertEqual(len(outcome["path"]), answer)
                        self.assertEqual(outcome["lower_bound"], answer)

    def test_arithmetic_and_native_scope_guards(self):
        self.assertEqual(solve([2, 3], [1], 3, 1, .2)["path"][0][0], 1)
        # The ABI supports a finite number of temporaries. No negative certificate beyond it.
        self.assertIn(solve(list(range(1, 48)), [49], 50, 2, .2)["status"], {"SAT", "UNKNOWN"})
        self.assertEqual(solve([2], [3], 2 ** 80, 1, .2)["status"], "UNKNOWN")
        for bad in (0, -7, True):
            with self.assertRaises(ValueError):
                solve([bad], [3], 20, 4, .2)

    def test_timeout_resume_and_contract_integrity(self):
        inp, out = [5, 11], [82, 93, 188]
        partial = solve(inp, out, 200, 9, 0)
        self.assertEqual(partial["status"], "TIME_LIMIT")
        self.assertEqual(partial["checkpoint"]["min_steps"], 3)
        with self.assertRaises(ValueError):
            solve(inp, [82], 200, 9, .005, checkpoint=partial["checkpoint"])
        recovered = solve(inp, out, 200, 9, .005, checkpoint=partial["checkpoint"])
        self.assertIn(recovered["status"], {"TIME_LIMIT", "SAT", "UNSAT"})
        self.assertGreaterEqual(recovered["lower_bound"], partial["lower_bound"])


if __name__ == "__main__":
    unittest.main()
