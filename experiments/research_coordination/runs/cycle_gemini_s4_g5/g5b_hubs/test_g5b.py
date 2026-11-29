#!/usr/bin/env python3
"""Unit tests for G5-B (Independent Multi-Target Hub, Relational MST & Joint-Base Constructor)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

G5B_DIR = Path(__file__).resolve().parent
REPO_ROOT = G5B_DIR.parents[4]
for p in (str(REPO_ROOT), str(G5B_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import allocate, ordered
from run_g5b import (
    BLOCKED_IDS,
    DEFAULT_BIN,
    DEFAULT_SRC,
    assert_clean_provenance,
    jaccard_distance,
    run_g5b_on_puzzle,
    verify_dag_exact,
)


def invoke_cpp(
    puzzle: Puzzle,
    max_nodes: int = 400,
    seconds: float = 1.5,
    seed: int = 42,
    bin_path: Path = DEFAULT_BIN,
) -> list[dict]:
    stdin_payload = (
        f"{puzzle.value_limit} {max_nodes} {seconds:.4f} {seed}\n"
        f"{len(puzzle.starting_values)} " + " ".join(str(x) for x in puzzle.starting_values) + "\n"
        f"{len(puzzle.targets)} " + " ".join(str(x) for x in puzzle.targets) + "\n"
    )
    proc = subprocess.run(
        [str(bin_path)],
        input=stdin_payload,
        capture_output=True,
        text=True,
        check=True,
        timeout=30.0,
    )
    return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]


class TestG5B(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # Ensure compiled binary exists
        cls.compile_res = subprocess.run(
            [
                "g++", "-O3", "-std=c++20", "-Wall", "-Wextra",
                "-o", str(DEFAULT_BIN), str(DEFAULT_SRC),
            ],
            capture_output=True,
            text=True,
        )

    def test_a_cpp_compiles_cleanly_zero_warnings(self) -> None:
        self.assertEqual(self.compile_res.returncode, 0, msg=self.compile_res.stderr)
        self.assertEqual(self.compile_res.stderr.strip(), "", msg=f"Compiler warnings:\n{self.compile_res.stderr}")
        self.assertTrue(DEFAULT_BIN.exists())

    def test_b_joint_base_and_relational_mst_synthetic(self) -> None:
        # 1. Relational MST puzzle: targets linked by small diffs, exact multiples, quotients, GCDs
        p_rel = Puzzle(
            id="synth_rel",
            starting_values=[5, 7, 13],
            targets=[
                10000,
                10007,        # +7 diff
                20000,        # *2 exact multiple
                60013,        # *3 + 13
                120000,       # *6
                120005,       # +5 diff
                240000,       # *2
                360000,       # *3 (shared GCD = 120000)
            ],
            value_limit=10**9,
        )
        dags = invoke_cpp(p_rel, max_nodes=120, seconds=1.5, seed=101)
        self.assertGreaterEqual(len(dags), 3)
        for rec in dags:
            ok, live_graph, order = verify_dag_exact(p_rel, rec["dag_recipes"])
            self.assertTrue(ok, msg=f"Invalid DAG from {rec['strategy']}")
            self.assertEqual(len(live_graph), rec["dag_nodes"])
            self.assertLessEqual(len(live_graph), 120)
            # Also verify physical allocation + validate()
            prog = allocate(p_rel, live_graph, order)
            if prog is not None:
                validate(p_rel, prog)

        best_nodes = min(r["dag_nodes"] for r in dags)
        self.assertLessEqual(best_nodes, 30, msg=f"Expected compact relational DAG, got {best_nodes}")

        # 2. Joint-base puzzle: targets share base B = 10000 with shared quotients/remainders
        B = 10000
        p_base = Puzzle(
            id="synth_base",
            starting_values=[4, 5, 10],
            targets=[
                17 * B + 23,
                17 * B - 23,
                31 * B + 23,
                31 * B + 47,
                62 * B - 47,
                93 * B + 23,
            ],
            value_limit=10**9,
        )
        dags_b = invoke_cpp(p_base, max_nodes=120, seconds=1.5, seed=202)
        self.assertGreaterEqual(len(dags_b), 3)
        for rec in dags_b:
            ok, live_graph, _ = verify_dag_exact(p_base, rec["dag_recipes"])
            self.assertTrue(ok, msg=f"Invalid DAG from {rec['strategy']}")
            self.assertEqual(len(live_graph), rec["dag_nodes"])

    def test_b2_large_targets_1e16(self) -> None:
        # Large multi-target synthetic puzzle near ~1e16
        p_large = Puzzle(
            id="synth_1e16",
            starting_values=[11, 29, 101, 257],
            targets=[
                10_000_000_000_000_123,
                10_000_000_000_000_999,
                20_000_000_000_000_246,
                30_000_000_000_001_000,
                45_123_456_789_012_345,
                45_123_456_789_019_999,
                90_246_913_578_024_690,
            ],
            value_limit=200_000_000_000_000_000,
        )
        dags = invoke_cpp(p_large, max_nodes=350, seconds=1.5, seed=303)
        self.assertGreaterEqual(len(dags), 3)
        for rec in dags:
            ok, live_graph, order = verify_dag_exact(p_large, rec["dag_recipes"])
            self.assertTrue(ok, msg=f"Invalid 1e16 DAG from {rec['strategy']}")
            self.assertEqual(len(live_graph), rec["dag_nodes"])
            self.assertIsNotNone(order)

    def test_c_int128_overflow_safety(self) -> None:
        # Targets close to 9e17 where (t_i + t_j) > limit and (a * b) > INT64_MAX (9.22e18)
        limit = 900_000_000_000_000_000
        p_ovf = Puzzle(
            id="synth_int128",
            starting_values=[999_999_937, 1_000_000_007, 123456789],
            targets=[
                888_888_888_888_888_888,
                888_888_888_888_889_111,
                899_999_999_999_999_999,
                450_000_000_000_000_000,
                450_000_000_000_000_777,
            ],
            value_limit=limit,
        )
        dags = invoke_cpp(p_ovf, max_nodes=400, seconds=1.5, seed=404)
        self.assertGreaterEqual(len(dags), 3)
        for rec in dags:
            ok, live_graph, _ = verify_dag_exact(p_ovf, rec["dag_recipes"])
            self.assertTrue(ok, msg=f"Overflow or arithmetic failure in {rec['strategy']}")
            for v, (op, a, b) in live_graph.items():
                self.assertGreaterEqual(v, 1)
                self.assertLessEqual(v, limit)
                self.assertGreaterEqual(a, 1)
                self.assertLessEqual(a, limit)
                self.assertGreaterEqual(b, 1)
                self.assertLessEqual(b, limit)

    def test_d_structural_diversity_across_restarts(self) -> None:
        p_div = Puzzle(
            id="synth_div",
            starting_values=[17, 41, 89],
            targets=[
                123456789,
                123459999,
                246913578,
                370370367,
                555555555,
                555600000,
                777777777,
                987654321,
            ],
            value_limit=2_000_000_000,
        )
        dags = invoke_cpp(p_div, max_nodes=300, seconds=1.5, seed=505)
        self.assertGreaterEqual(len(dags), 8, msg=f"Expected >=8 unique DAGs, got {len(dags)}")

        # Check all 3 orthogonal families emitted valid DAGs
        families = set()
        for r in dags:
            s = r["strategy"]
            if s.startswith("joint_base"):
                families.add("joint_base")
            elif s.startswith("relational_mst"):
                families.add("relational_mst")
            elif s.startswith("multi_hub"):
                families.add("multi_hub")
        self.assertEqual(families, {"joint_base", "relational_mst", "multi_hub"})

        # Check non-trivial pairwise Jaccard distance between emitted DAGs
        val_sets = [{int(x[0]) for x in r["dag_recipes"]} for r in dags]
        max_jdist = max(
            jaccard_distance(val_sets[i], val_sets[j])
            for i in range(len(val_sets))
            for j in range(i + 1, len(val_sets))
        )
        self.assertGreater(max_jdist, 0.20, msg=f"Expected diverse DAGs, max Jaccard={max_jdist}")

    def test_e_provenance_guard_blocks_tainted_ids(self) -> None:
        for bad_id in ("scored_0223", "scored_0287", "scored_0369"):
            self.assertIn(bad_id, BLOCKED_IDS)
            with self.assertRaises(ValueError):
                assert_clean_provenance(["scored_0002", bad_id])

            p_bad = Puzzle(
                id=bad_id,
                starting_values=[2, 3],
                targets=[6],
                value_limit=100,
            )
            with self.assertRaises(ValueError):
                run_g5b_on_puzzle(p_bad, [["*", 0, 1, 2]], seconds=0.2, seed=42)

        # Clean IDs pass without error
        assert_clean_provenance(["practice_0005", "scored_0002", "scored_0014"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
