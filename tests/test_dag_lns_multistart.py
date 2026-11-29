"""Phase 2.1 tests: C3 regression, penalization, plateaus, perturbations, diversity bank, and safety."""
import csv
import json
from pathlib import Path
import tempfile
import unittest

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.dag_lns_driver import (
    DagLnsConfig,
    canonical_dag_hash,
    canonical_recipes,
    ensure_binary,
    optimize_puzzle,
    run_multistart_puzzle,
    select_diversity_bank,
    structural_distance,
)
from scripts.run_dag_lns_multistart import parse_args, run_multistart_experiment

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestPhase21Multistart(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bin_path = ensure_binary(march_native=False)["binary_path"]

    def test_canonicalization_and_distance(self):
        """4 & 5. Commutative ops canonicalize; non-commutative preserve order; Jaccard distance works."""
        g1 = {10: ("+", 3, 7), 21: ("*", 7, 3), 4: ("-", 7, 3), 2: ("/", 10, 5)}
        g2 = {10: ("+", 7, 3), 21: ("*", 3, 7), 4: ("-", 7, 3), 2: ("/", 10, 5)}
        g3 = {10: ("+", 7, 3), 21: ("*", 3, 7), 4: ("-", 10, 6), 2: ("/", 10, 5)}
        r1, r2, r3 = canonical_recipes(g1), canonical_recipes(g2), canonical_recipes(g3)
        self.assertEqual(r1, r2)
        self.assertEqual(canonical_dag_hash(g1), canonical_dag_hash(g2))
        self.assertEqual(structural_distance(r1, r2), 0.0)
        self.assertGreater(structural_distance(r1, r3), 0.0)
        self.assertLessEqual(structural_distance(r1, r3), 1.0)
        # Non-commutative subtraction must not swap operands
        self.assertIn((4, "-", 7, 3), r1)

    def test_diversity_bank_selection(self):
        """6. Diversity bank deduplicates near-identical DAGs and enforces max_bank_size."""
        r_inc = {(10, "+", 3, 7), (20, "+", 10, 10), (21, "+", 20, 1)}
        cands = []
        for idx, extra in enumerate([
            {(10, "*", 2, 5), (20, "+", 10, 10), (21, "+", 20, 1)},
            {(10, "*", 2, 5), (20, "+", 10, 10), (21, "+", 20, 1)},  # exact duplicate
            {(10, "+", 3, 7), (20, "*", 4, 5), (21, "+", 20, 1)},
            {(15, "*", 3, 5), (20, "+", 15, 5), (21, "+", 20, 1)},
        ]):
            cands.append({
                "dag_hash": f"h{idx}",
                "structural_cost": 3,
                "distance_to_incumbent": structural_distance(r_inc, extra),
                "new_hubs": [],
                "validation_status": "VALID_PHYSICAL",
                "_rset": extra,
            })
        bank = select_diversity_bank(cands, max_bank_size=2, min_pair_distance=0.05)
        self.assertEqual(len(bank), 2)
        self.assertNotEqual(bank[0]["_rset"], bank[1]["_rset"])

    def test_penalization_plateau_perturbation_and_reproducibility(self):
        """1,2,3,7,8,9,10,11,12,13. Hubs/frequent penalization, plateau, delta, tabu, determinism, incumbent safety."""
        # Seeds {1, 2, 3, 5}, targets {14, 16, 18} -> multiple distinct valid DAGs exist!
        p = Puzzle(id="syn_p21", starting_values=[1, 2, 3, 5], targets=[14, 16, 18], value_limit=1000)
        # 5-op incumbent: 15=3*5, 14=15-1, 16=15+1, 18=15+3 (4 ops) -> already tight, so plateau/delta must find alternatives!
        prog = [
            ["*", 2, 3, 4],  # 15
            ["-", 4, 0, 5],  # 14
            ["+", 4, 0, 6],  # 16
            ["+", 4, 2, 7],  # 18
        ]
        validate(p, prog)

        best_m1_a, rep_m1_a = run_multistart_puzzle(
            p, prog, arm_name="M1", total_seconds=0.8, base_seed=42, n_restarts=2,
            penalty_mode="hubs", penalty_lambda=1.0, perturb_delta=0, enable_plateau=True,
            binary_path=self.bin_path,
        )
        best_m1_b, rep_m1_b = run_multistart_puzzle(
            p, prog, arm_name="M1", total_seconds=0.8, base_seed=42, n_restarts=2,
            penalty_mode="hubs", penalty_lambda=1.0, perturb_delta=0, enable_plateau=True,
            binary_path=self.bin_path,
        )
        validate(p, best_m1_a)
        self.assertLessEqual(len(best_m1_a), len(prog))
        # Seed reproducibility
        self.assertEqual(
            [c["dag_hash"] for c in rep_m1_a["bank"]],
            [c["dag_hash"] for c in rep_m1_b["bank"]],
        )
        # Hub penalization + plateau should discover at least 1 diverse alternative (e.g., via 16=14+2, 18=16+2, etc.)
        self.assertGreaterEqual(rep_m1_a["bank_size"], 1)

        # Bounded perturbation (delta=2) with frequent penalization must never worsen best_instructions
        best_m2, rep_m2 = run_multistart_puzzle(
            p, prog, arm_name="M2", total_seconds=0.8, base_seed=42, n_restarts=2,
            penalty_mode="frequent", penalty_lambda=1.0, perturb_delta=2, enable_plateau=True,
            binary_path=self.bin_path,
        )
        validate(p, best_m2)
        self.assertLessEqual(len(best_m2), len(prog))
        for entry in rep_m2["bank"]:
            self.assertLessEqual(entry["structural_cost"], len(prog) + 2)
            self.assertGreater(entry["distance_to_incumbent"], 0.0)

    def test_c3_regression_scored_0338_no_missing_deps(self):
        """C3 Regression: scored_0338 must have 0 invalid_cycle and 0 invalid_missing_dep after fix."""
        puz_csv = REPO_ROOT / "puzzles.csv"
        sub_csv = REPO_ROOT / "reports" / "public_frontier_128182" / "submission.csv"
        if not (puz_csv.exists() and sub_csv.exists()):
            self.skipTest("Scored files not present")
        with puz_csv.open() as f:
            p = next(Puzzle.from_dict(r) for r in csv.DictReader(f) if r["id"] == "scored_0338")
        with sub_csv.open() as f:
            prog = next(json.loads(r["program"]) for r in csv.DictReader(f) if r["id"] == "scored_0338")

        best, rep = optimize_puzzle(p, prog, DagLnsConfig(seconds=3.0, seed=42), binary_path=self.bin_path)
        validate(p, best)
        self.assertEqual(rep["cpp_summary"]["invalid_cycle"], 0)
        self.assertEqual(rep["cpp_summary"]["invalid_missing_dep"], 0)

    def test_multistart_scored_guards(self):
        """14 & 15. Multi-start runner enforces scored 100-ID safety and preserves original portfolio."""
        puz_csv = REPO_ROOT / "puzzles.csv"
        sub_csv = REPO_ROOT / "reports" / "public_frontier_128182" / "submission.csv"
        if not (puz_csv.exists() and sub_csv.exists()):
            self.skipTest("Scored files not present")

        # Blocked without --allow-scored-experiment
        args = parse_args([
            "--puzzles", str(puz_csv),
            "--baseline", str(sub_csv),
            "--subset", "scored_0005",
            "--arm", "M1",
        ])
        with self.assertRaises(SystemExit):
            run_multistart_experiment(args)

        # Blocked on --subset all even with authorization
        args_all = parse_args([
            "--puzzles", str(puz_csv),
            "--baseline", str(sub_csv),
            "--subset", "all",
            "--arm", "M1",
            "--allow-scored-experiment",
        ])
        with self.assertRaises(SystemExit):
            run_multistart_experiment(args_all)

        # Authorized 1-ID run exports full 1000-program portfolio and validates cleanly
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "ms_micro"
            args_ok = parse_args([
                "--puzzles", str(puz_csv),
                "--baseline", str(sub_csv),
                "--subset", "scored_0005",
                "--arm", "M1",
                "--seconds", "0.6",
                "--restarts", "2",
                "--workers", "1",
                "--out-dir", str(out_dir),
                "--allow-scored-experiment",
            ])
            run_multistart_experiment(args_ok)
            summary = json.loads((out_dir / "summary.json").read_text())
            self.assertTrue(summary["validation_ok"])
            self.assertEqual(summary["full_baseline_total"], 128182)
            self.assertLessEqual(summary["full_final_total"], 128182)


if __name__ == "__main__":
    unittest.main()
