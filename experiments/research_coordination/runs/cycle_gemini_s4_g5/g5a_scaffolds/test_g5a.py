#!/usr/bin/env python3
"""Unit tests for G5-A Independent C++20 Scaffold Constructor."""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import allocate
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from run_g5a import (
    CPP_BIN,
    CPP_SRC,
    assert_clean_provenance,
    canonical_recipe_set,
    jaccard_distance,
    run_constructor_on_puzzle,
    verify_dag,
)


class TestG5AConstructor(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cmd = [
            "g++", "-O3", "-std=c++20", "-Wall", "-Wextra",
            "-o", str(CPP_BIN), str(CPP_SRC),
        ]
        cls.compile_res = subprocess.run(cmd, capture_output=True, text=True)

    def test_a_clean_compile_zero_warnings(self) -> None:
        self.assertEqual(
            self.compile_res.returncode,
            0,
            f"Compilation failed:\n{self.compile_res.stderr}",
        )
        self.assertEqual(
            self.compile_res.stderr.strip(),
            "",
            f"Expected 0 compiler warnings, got:\n{self.compile_res.stderr}",
        )
        self.assertTrue(CPP_BIN.exists())

    def test_b_small_synthetic_puzzle(self) -> None:
        p = Puzzle(
            id="synth_small",
            starting_values=[3, 7, 11],
            targets=[123, 4567, 89101, 234567],
            value_limit=500000,
        )
        cands = run_constructor_on_puzzle(p, max_nodes=200, seconds=1.0, seed=101, binary=CPP_BIN)
        self.assertGreater(len(cands), 0, "Expected at least 1 valid candidate on small puzzle")

        compiled_ok = False
        for c in cands:
            live_graph, order = verify_dag(p, c["recipes"])
            self.assertEqual(len(live_graph), c["dag_nodes"])
            self.assertLessEqual(len(live_graph), 200)
            prog = allocate(p, live_graph, order)
            if prog is not None:
                validate(p, prog)
                sched_prog, _ = select_schedule(p, prog, live_graph, enabled=True)
                validate(p, sched_prog)
                compiled_ok = True
        self.assertTrue(compiled_ok, "Expected at least one DAG to compile & validate")

    def test_b_large_1e16_synthetic_puzzle(self) -> None:
        p = Puzzle(
            id="synth_1e16",
            starting_values=[5, 13, 29, 41],
            targets=[
                9_876_543_210_123,
                123_456_789_012_345,
                4_567_890_123_456_789,
                9_123_456_789_012_345,
            ],
            value_limit=10_000_000_000_000_000,
        )
        cands = run_constructor_on_puzzle(p, max_nodes=400, seconds=1.5, seed=202, binary=CPP_BIN)
        self.assertGreater(len(cands), 0, "Expected valid candidates on 1e16 synthetic puzzle")
        for c in cands:
            live_graph, order = verify_dag(p, c["recipes"])
            self.assertEqual(len(live_graph), c["dag_nodes"])
            self.assertEqual(len(order), c["dag_nodes"])

    def test_c_int128_overflow_safety(self) -> None:
        # Values near int64 max (~9e18) and large seeds whose products exceed 2^63 - 1
        p = Puzzle(
            id="synth_overflow_128",
            starting_values=[3_000_000_007, 4_000_000_009, 17],
            targets=[
                8_900_000_000_000_000_123,
                8_999_999_999_999_999_777,
                6_543_210_987_654_321_098,
            ],
            value_limit=9_000_000_000_000_000_000,
        )
        cands = run_constructor_on_puzzle(p, max_nodes=500, seconds=1.5, seed=303, binary=CPP_BIN)
        self.assertGreater(len(cands), 0, "Expected valid candidates near 9e18 without overflow")
        for c in cands:
            live_graph, _ = verify_dag(p, c["recipes"])
            self.assertEqual(len(live_graph), c["dag_nodes"])
            for v in live_graph:
                self.assertGreaterEqual(v, 1)
                self.assertLessEqual(v, p.value_limit)

    def test_d_structural_diversity_across_restarts(self) -> None:
        p = Puzzle(
            id="synth_diversity",
            starting_values=[3, 5, 12, 19],
            targets=[
                879_299,
                5_243_979,
                42_828_032,
                358_356_190,
                2_435_461_626,
            ],
            value_limit=10_000_000_000,
        )
        cands = run_constructor_on_puzzle(p, max_nodes=300, seconds=2.0, seed=404, binary=CPP_BIN)
        self.assertGreaterEqual(len(cands), 5, f"Expected >= 5 distinct DAGs, got {len(cands)}")

        val_sets = []
        rec_sets = []
        strategies = set()
        for c in cands:
            live_graph, _ = verify_dag(p, c["recipes"])
            val_sets.append(set(live_graph.keys()))
            rec_sets.append(canonical_recipe_set(live_graph))
            strategies.add(c["strategy"])

        self.assertGreaterEqual(len(strategies), 5, "Expected diverse strategies across restarts")

        pairwise_rec_dists = []
        for i in range(len(rec_sets)):
            for j in range(i + 1, len(rec_sets)):
                pairwise_rec_dists.append(jaccard_distance(rec_sets[i], rec_sets[j]))
        max_dist = max(pairwise_rec_dists)
        mean_dist = sum(pairwise_rec_dists) / len(pairwise_rec_dists)
        self.assertGreater(max_dist, 0.3, f"Expected high structural diversity, max_dist={max_dist}")
        self.assertGreater(mean_dist, 0.15, f"Expected meaningful mean diversity, mean_dist={mean_dist}")

    def test_e_provenance_guard_rejects_tkm2261(self) -> None:
        for bad_id in ("scored_0223", "scored_0287", "scored_0369"):
            with self.assertRaises(ValueError):
                assert_clean_provenance([bad_id])
            with self.assertRaises(ValueError):
                assert_clean_provenance(["scored_0002", bad_id, "scored_0014"])

        # Clean IDs must pass without error
        assert_clean_provenance(["scored_0002", "scored_0014", "practice_0005"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
