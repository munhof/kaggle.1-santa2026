"""Unit & integration tests for the C++20 Bidirectional Arithmetic Synthesis engine."""

from __future__ import annotations

import csv
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[4]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from bidirectional_engine import (
    parse_puzzle_row,
    synthesize_bidirectional,
    synthesize_puzzle_row,
    verify_dag_python,
)


def load_practice_by_id() -> dict[str, dict[str, str]]:
    csv_path = REPO_ROOT / "practice_puzzles.csv"
    with open(csv_path, newline="", encoding="utf-8") as f:
        return {row["id"]: row for row in csv.DictReader(f)}


class TestBidirectionalEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.practice = load_practice_by_id()

    def test_verifier_rejects_invalid_dags(self) -> None:
        # 1. Free backward value (using 10 when only [3, 5] are known)
        ok, _ = verify_dag_python([3, 5], [15], 100, [[15, "+", 10, 5]])
        self.assertFalse(ok)

        # 2. Cycle / reverse topological order (producing 8 from 10 before 10 is produced)
        ok, _ = verify_dag_python(
            [3, 5], [8], 100, [[8, "-", 10, 2], [10, "+", 5, 5], [2, "-", 5, 3]]
        )
        self.assertFalse(ok)

        # 3. Non-exact division
        ok, _ = verify_dag_python([3, 5], [1], 100, [[1, "/", 5, 3]])
        self.assertFalse(ok)

        # 4. Non-positive subtraction (0 or negative)
        ok, _ = verify_dag_python([5], [0], 100, [[0, "-", 5, 5]])
        self.assertFalse(ok)

        # 5. Exceeds value_limit
        ok, _ = verify_dag_python([6, 7], [42], 40, [[42, "*", 6, 7]])
        self.assertFalse(ok)

        # 6. Valid forward DAG passes
        ok, msg = verify_dag_python([3, 5], [15, 18], 100, [[15, "*", 3, 5], [18, "+", 15, 3]])
        self.assertTrue(ok, msg)

    def test_exact_tiny_puzzles(self) -> None:
        tiny_ids = [
            "practice_0039",  # [6] -> [7, 9, 12, 13], limit=16, lb=4
            "practice_0047",  # [5, 6] -> [1, 5, 7], limit=8, lb=2
            "practice_0050",  # [4, 12, 13] -> [8, 14], limit=15, lb=2
            "practice_0051",  # [6] -> [2, 5, 7, 9], limit=10, lb=4
            "practice_0056",  # [2, 6, 9] -> [3, 5, 7, 10], limit=10, lb=4
            "practice_0072",  # [2, 10] -> [4, 6, 12, 15], limit=15, lb=4
            "practice_0098",  # [4, 5, 7] -> [2], limit=7, lb=1
        ]
        for pid in tiny_ids:
            row = self.practice[pid]
            parsed = parse_puzzle_row(row)
            res = synthesize_puzzle_row(row, budget_ms=300, max_candidates=3)
            self.assertEqual(res["status"], "ok", f"{pid} failed")
            self.assertGreaterEqual(len(res["candidates"]), 1)
            best = res["candidates"][0]
            ok, msg = verify_dag_python(
                parsed["starting_values"],
                parsed["targets"],
                parsed["value_limit"],
                best["producers"],
            )
            self.assertTrue(ok, f"{pid} invalid DAG: {msg}")
            # Near-optimal check: within lb + 2 for tiny puzzles
            lb = parsed["lower_bound"]
            self.assertLessEqual(
                best["global_dag_cost"],
                lb + 2,
                f"{pid}: dag_cost={best['global_dag_cost']} too far from lb={lb}",
            )

    def test_medium_and_hard_practice_across_families(self) -> None:
        sample_ids = [
            "practice_0006",  # shared medium
            "practice_0024",  # shared medium
            "practice_0038",  # independent medium
            "practice_0004",  # shared hard
            "practice_0007",  # multiplicative hard
            "practice_0001",  # multiplicative hard
            "practice_0005",  # independent hard
            "practice_0002",  # mixed hard (60-bit limit!)
            "practice_0025",  # mixed hard
        ]
        for pid in sample_ids:
            row = self.practice[pid]
            parsed = parse_puzzle_row(row)
            res = synthesize_puzzle_row(row, budget_ms=400, max_candidates=3)
            self.assertEqual(res["status"], "ok", f"{pid} ({parsed['family']}) failed")
            self.assertGreaterEqual(len(res["candidates"]), 1)
            for cand in res["candidates"]:
                # Check standardized G11 schema fields
                for key in (
                    "puzzle_id",
                    "method",
                    "family",
                    "producers",
                    "target_count",
                    "shared_hubs",
                    "global_dag_cost",
                    "candidate_hash",
                    "cpu_seconds",
                    "status",
                    "mitm_hits",
                ):
                    self.assertIn(key, cand)
                self.assertEqual(cand["puzzle_id"], pid)
                self.assertEqual(cand["global_dag_cost"], len(cand["producers"]))
                ok, msg = verify_dag_python(
                    parsed["starting_values"],
                    parsed["targets"],
                    parsed["value_limit"],
                    cand["producers"],
                )
                self.assertTrue(ok, f"{pid} invalid candidate: {msg}")

    def test_overflow_safety_60bit(self) -> None:
        # 60-bit value_limit where naive 64-bit multiplication overflows
        limit = (1 << 60) - 1  # 1,152,921,504,606,846,975
        starts = [1000000007, 1000000009, 3, 7]
        # Note: 1000000007 * 1000000009 = 1,000,000,016,000,000,063 (~10^18 < limit)
        # while (1<<31) * (1<<35) would overflow signed 64-bit if not using __int128!
        t1 = 1000000007 * 1000000009
        t2 = limit - 5
        t3 = limit
        t4 = (1 << 59) + 123456789
        res = synthesize_bidirectional(
            starts,
            [t1, t2, t3, t4],
            limit,
            puzzle_id="synthetic_60bit_overflow",
            family="mixed",
            budget_ms=400,
            max_candidates=3,
        )
        self.assertEqual(res["status"], "ok")
        self.assertGreaterEqual(len(res["candidates"]), 1)
        best = res["candidates"][0]
        ok, msg = verify_dag_python(starts, [t1, t2, t3, t4], limit, best["producers"])
        self.assertTrue(ok, f"60-bit overflow test invalid: {msg}")

    def test_shared_hub_discovery(self) -> None:
        # Synthetic shared-hub puzzle: 1000003 is a shared hub used by 5 targets
        starts = [3, 5, 11]
        hub = 11**5  # 161051
        targets = [hub + 3, hub + 5, hub - 3, hub * 3, hub * 5 + 3]
        limit = hub * 10
        res = synthesize_bidirectional(
            starts,
            targets,
            limit,
            puzzle_id="synthetic_shared_hub",
            family="shared",
            budget_ms=300,
            max_candidates=3,
        )
        self.assertEqual(res["status"], "ok")
        best = res["candidates"][0]
        ok, msg = verify_dag_python(starts, targets, limit, best["producers"])
        self.assertTrue(ok, msg)
        # Hub should be built cheaply and reused (total cost << 5 * independent cost)
        self.assertLessEqual(best["global_dag_cost"], 12)
        self.assertGreaterEqual(len(best["shared_hubs"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
