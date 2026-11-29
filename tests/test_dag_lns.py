"""Unit and synthetic tests (T1-T7) + Scored Experiment S1 safety & reproducibility tests."""
import csv
import json
from pathlib import Path
import tempfile
import unittest

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.dag_lns_driver import DagLnsConfig, ensure_binary, optimize_puzzle, sha256_file
from elf_calculator.optimizers.elf_partial import ordered, recipes
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from scripts.run_dag_lns import (
    assign_stratum,
    load_portfolio,
    load_puzzles,
    parse_args,
    run_experiment,
    select_scored_stratified_sample,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestDagLns(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bin_meta = ensure_binary(march_native=False)
        cls.bin_path = cls.bin_meta["binary_path"]

    def test_t1_direct_hub(self):
        """T1: Seeds {10, 3, 1}, targets {29, 31, 33} -> discovers 30=10*3 in 4 ops."""
        p = Puzzle(id="syn_t1", starting_values=[10, 3, 1], targets=[29, 31, 33], value_limit=1000)
        # Suboptimal 6-op program without sharing 30:
        # r0=10, r1=3, r2=1
        # r3 = 10 - 1 = 9
        # r4 = 10 + 9 = 19
        # r5 = 10 + 19 = 29
        # r6 = 29 + 3 = 32
        # r7 = 32 - 1 = 31
        # r8 = 32 + 1 = 33
        prog = [
            ["-", 0, 2, 3],
            ["+", 0, 3, 4],
            ["+", 0, 4, 5],
            ["+", 5, 1, 6],
            ["-", 6, 2, 7],
            ["+", 6, 2, 8],
        ]
        validate(p, prog)
        cfg = DagLnsConfig(seconds=1.5, seed=42, max_cluster_size=4, enable_hubs=True)
        best, rep = optimize_puzzle(p, prog, cfg, binary_path=self.bin_path)
        validate(p, best)
        self.assertEqual(len(best), 4, f"Expected 4 ops via hub 30, got {len(best)}: {rep}")
        self.assertGreaterEqual(rep["saved"], 2)

    def test_t2_nontrivial_hub(self):
        """T2: Hub requires >= 2 ops (35=7*5, 70=35+35) shared by targets {69, 71, 75}."""
        p = Puzzle(id="syn_t2", starting_values=[7, 5, 1], targets=[69, 71, 75], value_limit=10000)
        # Suboptimal 9-op program building redundant chains without 70:
        # r0=7, r1=5, r2=1
        # r3 = 7 * 7 = 49
        # r4 = 49 + 7 = 56
        # r5 = 56 + 7 = 63
        # r6 = 63 + 5 = 68
        # r7 = 68 + 1 = 69 (target)
        # r8 = 69 + 1 = 70? No, avoid 70 completely:
        # r8 = 63 + 7 = 70 -> instead: r8 = 68 + 5 = 73, r9 = 73 + 1 = 74, r10 = 74 + 1 = 75, r11 = 73 - 1 = 72, r12 = 72 - 1 = 71 (10 ops)
        prog = [
            ["*", 0, 0, 3],  # 49
            ["+", 3, 0, 4],  # 56
            ["+", 4, 0, 5],  # 63
            ["+", 5, 1, 6],  # 68
            ["+", 6, 2, 7],  # 69
            ["+", 6, 1, 8],  # 73
            ["+", 8, 2, 9],  # 74
            ["+", 9, 2, 10], # 75
            ["-", 8, 2, 11], # 72
            ["-", 11, 2, 12], # 71
        ]
        validate(p, prog)
        cfg = DagLnsConfig(seconds=2.0, seed=42, max_cluster_size=4, enable_hubs=True)
        best, rep = optimize_puzzle(p, prog, cfg, binary_path=self.bin_path)
        validate(p, best)
        self.assertLessEqual(len(best), 5, f"Expected <=5 ops via 2-op hub 70, got {len(best)}")

    def test_t3_exact_division(self):
        """T3: Exact division (34*39)/6 = 221 in 2 ops beats non-division construction."""
        p = Puzzle(id="syn_t3", starting_values=[6, 34, 39], targets=[221], value_limit=10000)
        # Initial 7-op program without division:
        # r0=6, r1=34, r2=39
        # r3 = 6 * 34 = 204
        # r4 = 204 + 6 = 210
        # r5 = 210 + 6 = 216
        # r6 = 216 + 6 = 222
        # r7 = 39 - 34 = 5
        # r8 = 6 - 5 = 1
        # r9 = 222 - 1 = 221
        prog = [
            ["*", 0, 1, 3],
            ["+", 3, 0, 4],
            ["+", 4, 0, 5],
            ["+", 5, 0, 6],
            ["-", 2, 1, 7],
            ["-", 0, 7, 8],
            ["-", 6, 8, 9],
        ]
        validate(p, prog)

        cfg_no_div = DagLnsConfig(seconds=1.0, seed=42, enable_division=False)
        best_no_div, _ = optimize_puzzle(p, prog, cfg_no_div, binary_path=self.bin_path)
        validate(p, best_no_div)

        cfg_div = DagLnsConfig(seconds=1.0, seed=42, enable_division=True)
        best_div, rep_div = optimize_puzzle(p, prog, cfg_div, binary_path=self.bin_path)
        validate(p, best_div)

        self.assertEqual(len(best_div), 2, f"Expected 2 ops via (34*39)/6, got {len(best_div)}")
        self.assertLess(len(best_div), len(best_no_div))
        self.assertTrue(any(instr[0] == "/" for instr in best_div))
        self.assertGreaterEqual(rep_div["cpp_summary"]["division_improvements"], 1)

    def test_t4_overflow_safety(self):
        """T4: Values near 1e18 must not overflow int64 or produce invalid programs."""
        limit = 999_999_999_999_999_999
        s1 = 400_000_000_000_000_000
        s2 = 300_000_000_000_000_000
        s3 = 3
        # Target = 700_000_000_000_000_003 (s1 + s2 + s3)
        t1 = s1 + s2 + s3
        p = Puzzle(id="syn_t4", starting_values=[s1, s2, s3], targets=[t1], value_limit=limit)
        # Suboptimal 4-op program with 4 distinct DAG nodes:
        # r3 = s1 + 3 = 4e17 + 3
        # r4 = r3 + 3 = 4e17 + 6
        # r5 = r4 + s2 = 7e17 + 6
        # r6 = r5 - 3 = 7e17 + 3
        prog = [
            ["+", 0, 2, 3],
            ["+", 3, 2, 4],
            ["+", 4, 1, 5],
            ["-", 5, 2, 6],
        ]
        validate(p, prog)
        cfg = DagLnsConfig(seconds=1.0, seed=42, enable_division=True, enable_hubs=True)
        best, _ = optimize_puzzle(p, prog, cfg, binary_path=self.bin_path)
        validate(p, best)
        self.assertLessEqual(len(best), 2)

    def test_t5_shared_dependencies_preserved(self):
        """T5: Auxiliary shared outside destroyed cluster must never be dropped."""
        # Seeds {2, 11}, aux h=13=2+11 used by both t1=26 (13*2) and t2=28 (13+13+2 -> redundant)
        p = Puzzle(id="syn_t5", starting_values=[2, 11], targets=[26, 28], value_limit=1000)
        # r0=2, r1=11
        # r2 = 2 + 11 = 13 (shared!)
        # r3 = 13 + 13 = 26 (t1)
        # r4 = 13 + 2 = 15
        # r5 = 15 + 13 = 28 (t2) -> suboptimal: 28 = 26 + 2 saves 1 op while keeping 13 for 26!
        prog = [
            ["+", 0, 1, 2],
            ["+", 2, 2, 3],
            ["+", 2, 0, 4],
            ["+", 4, 2, 5],
        ]
        validate(p, prog)
        cfg = DagLnsConfig(seconds=1.0, seed=42, enable_d1=True, enable_d2=False, enable_d3=False)
        best, _ = optimize_puzzle(p, prog, cfg, binary_path=self.bin_path)
        validate(p, best)
        self.assertEqual(len(best), 3)

    def test_t6_scheduling_s1_s3_rescues_s0_spill(self):
        """T6: Alternative DAG that spills under S0 (288 ops) compiles in 199 ops under S1/S3."""
        dag_file = REPO_ROOT / "reports" / "dag_schedule_0005_ldz7bzjb" / "23994e8b" / "dag.json"
        base_csv = REPO_ROOT / "reports" / "practice_multi_schedule_5l2e52fb" / "portfolio_combined.csv"
        puzzles_csv = REPO_ROOT / "practice_puzzles.csv"
        if not (dag_file.exists() and base_csv.exists() and puzzles_csv.exists()):
            self.skipTest("Local practice_0005 scheduling artifact not present")

        with puzzles_csv.open() as f:
            p0005 = next(Puzzle.from_dict(r) for r in csv.DictReader(f) if r["id"] == "practice_0005")
        with base_csv.open() as f:
            prog0005 = next(json.loads(r["program"]) for r in csv.DictReader(f) if r["id"] == "practice_0005")
        dag_data = json.loads(dag_file.read_text())
        raw_recs = dag_data["recipes"] if "recipes" in dag_data else dag_data
        alt_graph = {int(k): (v[0], int(v[1]), int(v[2])) for k, v in raw_recs.items()}

        compiled, stats = select_schedule(p0005, prog0005, alt_graph, enabled=True)
        validate(p0005, compiled)
        self.assertGreater(stats["candidates"]["S0"], 199)
        self.assertEqual(len(compiled), 199)
        self.assertIn(stats["winner"], ("S1", "S3", "original"))

    def test_t7_non_regression_practice_sample(self):
        """T7: Running on real practice puzzles never worsens the strong baseline."""
        base_csv = REPO_ROOT / "reports" / "practice_multi_schedule_5l2e52fb" / "portfolio_combined.csv"
        puzzles_csv = REPO_ROOT / "practice_puzzles.csv"
        if not (base_csv.exists() and puzzles_csv.exists()):
            self.skipTest("Practice baseline files not present")

        sample_ids = {"practice_0005", "practice_0016", "practice_0030"}
        with puzzles_csv.open() as f:
            puzzles = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(f) if r["id"] in sample_ids}
        with base_csv.open() as f:
            progs = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(f) if r["id"] in sample_ids}

        cfg = DagLnsConfig(seconds=0.8, seed=42, max_cluster_size=3)
        for pid in sorted(sample_ids):
            best, rep = optimize_puzzle(puzzles[pid], progs[pid], cfg, binary_path=self.bin_path)
            validate(puzzles[pid], best)
            self.assertLessEqual(len(best), len(progs[pid]))
            self.assertEqual(rep["final_len"], len(best))


class TestScoredExperimentGuards(unittest.TestCase):
    SCORED_PUZZLES = REPO_ROOT / "puzzles.csv"
    SCORED_BASELINE = REPO_ROOT / "reports" / "public_frontier_128182" / "submission.csv"

    def setUp(self):
        if not (self.SCORED_PUZZLES.exists() and self.SCORED_BASELINE.exists()):
            self.skipTest("Scored puzzles or frozen frontier not present")

    def test_s1_default_blocks_scored_puzzles(self):
        """1. Running on puzzles.csv without --allow-scored-experiment must be blocked."""
        args = parse_args([
            "--puzzles", str(self.SCORED_PUZZLES),
            "--baseline", str(self.SCORED_BASELINE),
            "--subset", "scored_0005",
            "--seconds", "0.2",
        ])
        with self.assertRaises(SystemExit):
            run_experiment(args)

    def test_s2_blocks_subset_all_even_when_authorized(self):
        """3. Running --subset all on puzzles.csv must be blocked even with --allow-scored-experiment."""
        args = parse_args([
            "--puzzles", str(self.SCORED_PUZZLES),
            "--baseline", str(self.SCORED_BASELINE),
            "--subset", "all",
            "--allow-scored-experiment",
        ])
        with self.assertRaises(SystemExit):
            run_experiment(args)

    def test_s3_blocks_over_100_ids(self):
        """4. Running > 100 IDs on puzzles.csv must be blocked."""
        ids_101 = ",".join(f"scored_{i:04d}" for i in range(1, 102))
        args = parse_args([
            "--puzzles", str(self.SCORED_PUZZLES),
            "--baseline", str(self.SCORED_BASELINE),
            "--subset", ids_101,
            "--allow-scored-experiment",
        ])
        with self.assertRaises(SystemExit):
            run_experiment(args)

    def test_s4_deterministic_stratified_sample_100(self):
        """5. Stratified 100-puzzle selection is gapless, proportional, and deterministic."""
        # Verify gapless boundaries
        self.assertEqual(assign_stratum(10**7), "G1")
        self.assertEqual(assign_stratum(10**8 - 1), "G1")
        self.assertEqual(assign_stratum(10**8), "G2")
        self.assertEqual(assign_stratum(10**12 - 1), "G2")
        self.assertEqual(assign_stratum(10**12), "G3")
        self.assertEqual(assign_stratum(10**15), "G4")
        self.assertEqual(assign_stratum(10**17), "G5")

        rows, _ = load_puzzles(self.SCORED_PUZZLES)
        baseline = load_portfolio(self.SCORED_BASELINE)
        ids_a, _, meta_a = select_scored_stratified_sample(rows, baseline, sample_size=100, seed=42)
        ids_b, _, meta_b = select_scored_stratified_sample(rows, baseline, sample_size=100, seed=42)
        self.assertEqual(ids_a, ids_b)
        self.assertEqual(meta_a, meta_b)
        self.assertEqual(len(ids_a), 100)
        self.assertEqual(len(set(ids_a)), 100)
        self.assertEqual(sum(v["selected"] for v in meta_a["strata"].values()), 100)

    def test_s5_authorized_micro_run_invariants_and_immutability(self):
        """2,6,7,8,9,10. Authorized 2-ID scored run preserves 998 IDs, validates 1000, no regression, inputs immutable."""
        sha_puz_before = sha256_file(self.SCORED_PUZZLES)
        sha_base_before = sha256_file(self.SCORED_BASELINE)
        baseline = load_portfolio(self.SCORED_BASELINE)

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "scored_micro_test"
            args = parse_args([
                "--puzzles", str(self.SCORED_PUZZLES),
                "--baseline", str(self.SCORED_BASELINE),
                "--subset", "scored_0005,scored_0009",
                "--seconds", "0.3",
                "--workers", "2",
                "--seed", "42",
                "--out-dir", str(out_dir),
                "--allow-scored-experiment",
            ])
            res_dir = run_experiment(args)
            self.assertEqual(res_dir, out_dir.resolve())

            summary = json.loads((out_dir / "summary.json").read_text())
            self.assertTrue(summary["validation_ok"])
            self.assertTrue((out_dir / "validation.log").exists())
            self.assertTrue((out_dir / "selected_ids.json").exists())

            exported = load_portfolio(out_dir / "portfolio_experimental.csv")
            self.assertEqual(len(exported), 1000)
            sample = {"scored_0005", "scored_0009"}
            for pid, orig_prog in baseline.items():
                if pid not in sample:
                    self.assertEqual(exported[pid], orig_prog)
                else:
                    self.assertLessEqual(len(exported[pid]), len(orig_prog))

        self.assertEqual(sha256_file(self.SCORED_PUZZLES), sha_puz_before)
        self.assertEqual(sha256_file(self.SCORED_BASELINE), sha_base_before)


if __name__ == "__main__":
    unittest.main()
