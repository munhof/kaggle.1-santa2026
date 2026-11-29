"""Thorough unit tests for Santa 2026 G11 independent auditing and validation suite."""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

VALIDATOR_DIR = Path(__file__).resolve().parent
CYCLE_DIR = VALIDATOR_DIR.parent
REPO_ROOT = VALIDATOR_DIR.parents[4]

if str(VALIDATOR_DIR) not in sys.path:
    sys.path.insert(0, str(VALIDATOR_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from elf_calculator.constructors.elf_baselines import MAX_BYTES, MAX_STEPS, Puzzle
from validate_g11 import (
    audit_benchmark_integrity,
    audit_classification,
    audit_provenance,
    consolidate_and_verify_portfolios,
    validate_dag_independent,
    validate_program_independent,
)

PRACTICE_PUZZLES_CSV = REPO_ROOT / "practice_puzzles.csv"
SCORED_PUZZLES_CSV = (
    REPO_ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv"
)
BASELINE_PRACTICE_CSV = (
    REPO_ROOT / "experiments/research_coordination/runs/cycle_g10_scaffold01/portfolios/practice.csv"
)
BASELINE_SCORED_CSV = (
    REPO_ROOT / "experiments/research_coordination/runs/cycle_g10_scaffold01/portfolios/scored.csv"
)
SOURCES_CSV = REPO_ROOT / "reports/public_frontier_128182/sources.csv"


class G11ValidatorTests(unittest.TestCase):
    def setUp(self) -> None:
        # Synthetic puzzle: seeds [2, 3], targets [12, 20], limit 40.
        self.puzzle = Puzzle("synthetic_g11", [2, 3], [12, 20], 40)
        # Valid 5-step program: 4, 6, 12, 16, 20
        self.incumbent_longer = [
            ["+", 0, 0, 2],  # 4
            ["+", 2, 0, 3],  # 6
            ["+", 3, 3, 4],  # 12 (target)
            ["*", 2, 2, 5],  # 16
            ["+", 5, 2, 6],  # 20 (target)
        ]
        # Valid 4-step shorter witness: 6, 12, 18, 20
        self.witness_shorter = [
            ["*", 0, 1, 2],  # 6
            ["+", 2, 2, 3],  # 12 (target)
            ["+", 3, 2, 4],  # 18
            ["+", 4, 0, 5],  # 20 (target)
        ]

    # ------------------------------------------------------------------
    # 1. DAG validation tests
    # ------------------------------------------------------------------

    def test_validate_dag_independent_valid_and_errors(self) -> None:
        # Valid DAG using +, -, *, /
        valid_dag = {
            1: ("-", 3, 2),
            4: ("+", 2, 2),
            6: ("*", 2, 3),
            12: ("+", 6, 6),
            24: ("*", 4, 6),
            20: ("-", 24, 4),
            10: ("/", 20, 2),  # extra dead node, still valid
        }
        res = validate_dag_independent(self.puzzle, valid_dag)
        self.assertTrue(res["valid"])
        self.assertEqual(res["dag_size"], 7)
        self.assertEqual(res["covered_targets"], 2)
        self.assertLess(res["live_dag_size"], res["dag_size"])

        # Reject 2-node cycle: 8 = 10 - 2 and 10 = 8 + 2
        cyclic_dag = {
            6: ("*", 2, 3),
            12: ("+", 6, 6),
            8: ("-", 10, 2),
            10: ("+", 8, 2),
            20: ("+", 10, 10),
        }
        with self.assertRaisesRegex(ValueError, "Cycle"):
            validate_dag_independent(self.puzzle, cyclic_dag)

        # Reject self-loop: 12 = 12 * 1 (with 1 = 3 - 2)
        self_loop = {
            1: ("-", 3, 2),
            12: ("*", 12, 1),
            20: ("+", 12, 8),
            8: ("+", 6, 2),
            6: ("*", 2, 3),
        }
        with self.assertRaisesRegex(ValueError, "Cycle"):
            validate_dag_independent(self.puzzle, self_loop)

        # Reject free/unanchored backward value (operand 5 never produced)
        free_val_dag = {
            12: ("+", 7, 5),
            7: ("+", 5, 2),
            20: ("*", 4, 5),
            4: ("+", 2, 2),
        }
        with self.assertRaisesRegex(ValueError, "Unanchored|free"):
            validate_dag_independent(self.puzzle, free_val_dag)

        # Reject overflow (> value_limit=40)
        overflow_dag = {
            6: ("*", 2, 3),
            12: ("+", 6, 6),
            42: ("*", 6, 7),
            7: ("+", 4, 3),
            4: ("+", 2, 2),
            20: ("-", 42, 22),
            22: ("+", 12, 10),
            10: ("+", 6, 4),
        }
        with self.assertRaisesRegex(ValueError, "out of bounds"):
            validate_dag_independent(self.puzzle, overflow_dag)

        # Reject non-positive subtraction
        non_pos_sub = {
            6: ("*", 2, 3),
            12: ("+", 6, 6),
            20: ("+", 12, 8),
            8: ("+", 6, 2),
            1: ("-", 2, 3),
        }
        with self.assertRaisesRegex(ValueError, "Non-positive subtraction"):
            validate_dag_independent(self.puzzle, non_pos_sub)

        # Reject non-exact division
        bad_div = {
            6: ("*", 2, 3),
            12: ("+", 6, 6),
            20: ("+", 12, 8),
            8: ("+", 6, 2),
            1: ("/", 3, 2),
        }
        with self.assertRaisesRegex(ValueError, "Non-exact division"):
            validate_dag_independent(self.puzzle, bad_div)

        # Reject arithmetic mismatch
        mismatch = {
            6: ("+", 2, 3),  # 2 + 3 = 5 != 6
            12: ("+", 6, 6),
            20: ("+", 12, 8),
            8: ("+", 6, 2),
        }
        with self.assertRaisesRegex(ValueError, "Arithmetic mismatch"):
            validate_dag_independent(self.puzzle, mismatch)

        # Reject missing target (20 missing)
        missing_target = {
            6: ("*", 2, 3),
            12: ("+", 6, 6),
        }
        with self.assertRaisesRegex(ValueError, "Missing target"):
            validate_dag_independent(self.puzzle, missing_target)

    # ------------------------------------------------------------------
    # 2. Program validation tests
    # ------------------------------------------------------------------

    def test_validate_program_independent_valid_and_errors(self) -> None:
        res = validate_program_independent(self.puzzle, self.incumbent_longer)
        self.assertTrue(res["valid"])
        self.assertEqual(res["steps"], 5)
        self.assertEqual(res["covered"], 2)

        # JSON string accepted
        res_str = validate_program_independent(self.puzzle, json.dumps(self.witness_shorter))
        self.assertEqual(res_str["steps"], 4)

        # Register out of bounds (48 and -1)
        with self.assertRaisesRegex(ValueError, "Register"):
            validate_program_independent(self.puzzle, [["+", 0, 0, 48]] + self.witness_shorter)
        with self.assertRaisesRegex(ValueError, "Register"):
            validate_program_independent(self.puzzle, [["+", -1, 0, 2]] + self.witness_shorter)

        # Uninitialized source register
        with self.assertRaisesRegex(ValueError, "Uninitialized"):
            validate_program_independent(self.puzzle, [["+", 10, 0, 2]] + self.witness_shorter)

        # Overflow (> value_limit=40)
        overflow_prog = [
            ["*", 0, 1, 2],  # 6
            ["*", 2, 2, 3],  # 36
            ["+", 3, 2, 4],  # 42 > 40
        ]
        with self.assertRaisesRegex(ValueError, "out of bounds"):
            validate_program_independent(self.puzzle, overflow_prog)

        # Non-positive subtraction (2 - 2 = 0)
        with self.assertRaisesRegex(ValueError, "Non-positive subtraction"):
            validate_program_independent(self.puzzle, [["-", 0, 0, 2]] + self.witness_shorter)

        # Non-exact division (3 / 2)
        with self.assertRaisesRegex(ValueError, "Non-exact division"):
            validate_program_independent(self.puzzle, [["/", 1, 0, 2]] + self.witness_shorter)

        # Missing target
        with self.assertRaisesRegex(ValueError, "Missing target"):
            validate_program_independent(self.puzzle, self.witness_shorter[:-1])

        # Exceeding 4096 instructions
        too_many = [["+", 0, 0, 2]] * (MAX_STEPS + 1)
        with self.assertRaisesRegex(ValueError, "4096"):
            validate_program_independent(self.puzzle, too_many)

        # Exceeding 131072 UTF-8 bytes (padded JSON string)
        padded = json.dumps(self.witness_shorter) + (" " * (MAX_BYTES + 10))
        with self.assertRaisesRegex(ValueError, "131072"):
            validate_program_independent(self.puzzle, padded)

    # ------------------------------------------------------------------
    # 3. Provenance audit tests
    # ------------------------------------------------------------------

    def test_audit_provenance(self) -> None:
        with SCORED_PUZZLES_CSV.open(newline="", encoding="utf-8") as fp:
            eligible_ids = [r["id"] for r in csv.DictReader(fp)]
        self.assertEqual(len(eligible_ids), 97)

        res = audit_provenance(eligible_ids)
        self.assertTrue(res["clean"])
        self.assertEqual(res["excluded_count"], 36)
        self.assertEqual(res["checked_count"], 97)

        # Reject excluded tkm2261 IDs
        for bad_id in ("scored_0223", "scored_0287", "scored_0369"):
            with self.assertRaisesRegex(ValueError, "tkm2261"):
                audit_provenance(eligible_ids + [bad_id])

        # Reject sources.csv with wrong tkm2261 count
        with tempfile.TemporaryDirectory() as tmp:
            bad_sources = Path(tmp) / "sources.csv"
            bad_sources.write_text("id,instructions,source\nscored_0001,10,tkm2261\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Expected 36"):
                audit_provenance(eligible_ids, sources_csv=bad_sources)

    # ------------------------------------------------------------------
    # 4. Classification audit tests
    # ------------------------------------------------------------------

    def _build_valid_classification_dir(self, root: Path) -> None:
        with SCORED_PUZZLES_CSV.open(newline="", encoding="utf-8") as fp:
            scored_ids = [r["id"] for r in csv.DictReader(fp)]

        # Clean feature manifest + confusion matrix with matching metrics
        # CM: 2x2 diagonal 45, 55, off-diagonal 5, 5 => total 110, acc = 100/110
        cv_summary = {
            "feature_names": ["num_starts", "num_targets", "log_value_limit"],
            "confusion_matrix": {
                "mixed": {"mixed": 45, "shared": 5},
                "shared": {"mixed": 5, "shared": 55},
            },
            "accuracy": 100 / 110,
        }
        (root / "cv_summary.json").write_text(json.dumps(cv_summary), encoding="utf-8")

        pred_path = root / "scored_predictions.csv"
        with pred_path.open("w", newline="", encoding="utf-8") as fp:
            writer = csv.writer(fp)
            writer.writerow(
                [
                    "id",
                    "predicted_family",
                    "confidence",
                    "p_mixed",
                    "p_shared",
                    "p_multiplicative",
                    "model_hash",
                    "feature_hash",
                ]
            )
            for idx, pid in enumerate(scored_ids):
                if idx % 2 == 0:
                    writer.writerow([pid, "mixed", "0.70", "0.70", "0.20", "0.10", "mhash123", "fhash456"])
                else:
                    writer.writerow([pid, "shared", "0.60", "0.25", "0.60", "0.15", "mhash123", "fhash456"])

    def test_audit_classification_valid_and_rejections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cdir = Path(tmp)
            self._build_valid_classification_dir(cdir)
            report = audit_classification(cdir)
            self.assertTrue(report["valid"])
            self.assertEqual(report["scored_count"], 97)
            self.assertIn("cv_summary.json", report["recomputed_cv_metrics"])
            self.assertAlmostEqual(
                report["recomputed_cv_metrics"]["cv_summary.json"]["accuracy"], 100 / 110, places=6
            )

        # Reject forbidden feature column ('design_tier')
        with tempfile.TemporaryDirectory() as tmp:
            cdir = Path(tmp)
            self._build_valid_classification_dir(cdir)
            bad_json = json.loads((cdir / "cv_summary.json").read_text(encoding="utf-8"))
            bad_json["feature_names"].append("design_tier")
            (cdir / "cv_summary.json").write_text(json.dumps(bad_json), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Forbidden"):
                audit_classification(cdir)

        # Reject probabilities not summing to 1.0
        with tempfile.TemporaryDirectory() as tmp:
            cdir = Path(tmp)
            self._build_valid_classification_dir(cdir)
            lines = (cdir / "scored_predictions.csv").read_text(encoding="utf-8").splitlines()
            parts = lines[1].split(",")
            parts[3] = "0.75"  # sum becomes 1.05
            lines[1] = ",".join(parts)
            (cdir / "scored_predictions.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "sum to"):
                audit_classification(cdir)

        # Reject predicted_family != argmax
        with tempfile.TemporaryDirectory() as tmp:
            cdir = Path(tmp)
            self._build_valid_classification_dir(cdir)
            lines = (cdir / "scored_predictions.csv").read_text(encoding="utf-8").splitlines()
            parts = lines[1].split(",")
            parts[1] = "shared"  # argmax is mixed (0.70)
            lines[1] = ",".join(parts)
            (cdir / "scored_predictions.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "argmax"):
                audit_classification(cdir)

        # Reject tkm2261 ID in scored_predictions.csv
        with tempfile.TemporaryDirectory() as tmp:
            cdir = Path(tmp)
            self._build_valid_classification_dir(cdir)
            lines = (cdir / "scored_predictions.csv").read_text(encoding="utf-8").splitlines()
            parts = lines[1].split(",")
            parts[0] = "scored_0223"
            lines[1] = ",".join(parts)
            (cdir / "scored_predictions.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "tkm2261"):
                audit_classification(cdir)

        # Reject CV metric mismatch vs confusion matrix
        with tempfile.TemporaryDirectory() as tmp:
            cdir = Path(tmp)
            self._build_valid_classification_dir(cdir)
            bad_json = json.loads((cdir / "cv_summary.json").read_text(encoding="utf-8"))
            bad_json["accuracy"] = 0.99
            (cdir / "cv_summary.json").write_text(json.dumps(bad_json), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "CV accuracy mismatch"):
                audit_classification(cdir)

    # ------------------------------------------------------------------
    # 5. Benchmark integrity audit tests
    # ------------------------------------------------------------------

    def _build_valid_benchmark(self, root: Path) -> Path:
        puzzle_dict = {
            "id": self.puzzle.id,
            "starting_values": self.puzzle.starting_values,
            "targets": self.puzzle.targets,
            "value_limit": self.puzzle.value_limit,
            "registers": 48,
        }
        inputs = [
            {"pair_id": "pair_dev_1", "puzzle": puzzle_dict, "incumbent_longer": self.incumbent_longer},
            {"pair_id": "pair_cal_1", "puzzle": puzzle_dict, "incumbent_longer": self.incumbent_longer},
            {"pair_id": "pair_hold_1", "puzzle": puzzle_dict, "incumbent_longer": self.incumbent_longer},
        ]
        witnesses = [
            {"pair_id": "pair_dev_1", "witness_shorter": self.witness_shorter},
            {"pair_id": "pair_cal_1", "witness_shorter": self.witness_shorter},
            {"pair_id": "pair_hold_1", "witness_shorter": self.witness_shorter},
        ]
        g10_control = [
            {
                "pair_id": pid,
                "executed": True,
                "cpu_seconds": 0.42,
                "contracts_tested": 3,
                "recovered_improvement": False,
                "g10_best_steps": len(self.incumbent_longer),
            }
            for pid in ("pair_dev_1", "pair_cal_1", "pair_hold_1")
        ]
        (root / "synthesizer_inputs.json").write_text(json.dumps(inputs), encoding="utf-8")
        (root / "private_witnesses.json").write_text(json.dumps(witnesses), encoding="utf-8")
        (root / "g10_control.json").write_text(json.dumps(g10_control), encoding="utf-8")
        manifest = {
            "splits": {
                "dev": ["pair_dev_1"],
                "calibration": ["pair_cal_1"],
                "holdout": ["pair_hold_1"],
            },
            "synthesizer_inputs_path": "synthesizer_inputs.json",
            "witnesses_path": "private_witnesses.json",
            "g10_control_path": "g10_control.json",
        }
        mpath = root / "benchmark_manifest.json"
        mpath.write_text(json.dumps(manifest), encoding="utf-8")
        return mpath

    def test_audit_benchmark_integrity_valid_and_rejections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mpath = self._build_valid_benchmark(Path(tmp))
            res = audit_benchmark_integrity(mpath)
            self.assertTrue(res["valid"])
            self.assertTrue(res["splits_disjoint"])
            self.assertTrue(res["witness_leakage_free"])
            self.assertTrue(res["g10_control_verified"])
            self.assertEqual(res["pair_count"], 3)
            self.assertEqual(res["total_witness_savings"], 3)

        # Reject overlapping splits
        with tempfile.TemporaryDirectory() as tmp:
            mpath = self._build_valid_benchmark(Path(tmp))
            m = json.loads(mpath.read_text(encoding="utf-8"))
            m["splits"]["holdout"].append("pair_dev_1")
            mpath.write_text(json.dumps(m), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not disjoint"):
                audit_benchmark_integrity(mpath)

        # Reject witness leakage inside synthesizer_inputs.json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mpath = self._build_valid_benchmark(root)
            inputs = json.loads((root / "synthesizer_inputs.json").read_text(encoding="utf-8"))
            inputs[0]["witness_shorter"] = self.witness_shorter
            (root / "synthesizer_inputs.json").write_text(json.dumps(inputs), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Witness leakage"):
                audit_benchmark_integrity(mpath)

        # Reject witness not strictly shorter than incumbent
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mpath = self._build_valid_benchmark(root)
            witnesses = json.loads((root / "private_witnesses.json").read_text(encoding="utf-8"))
            witnesses[0]["witness_shorter"] = self.incumbent_longer
            (root / "private_witnesses.json").write_text(json.dumps(witnesses), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "len\\(witness_shorter\\) < len\\(incumbent_longer\\)"):
                audit_benchmark_integrity(mpath)

        # Reject unexecuted G10 control
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mpath = self._build_valid_benchmark(root)
            ctrl = json.loads((root / "g10_control.json").read_text(encoding="utf-8"))
            ctrl[1]["executed"] = False
            (root / "g10_control.json").write_text(json.dumps(ctrl), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not executed"):
                audit_benchmark_integrity(mpath)

        # Reject G10 control that recovered the improvement
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mpath = self._build_valid_benchmark(root)
            ctrl = json.loads((root / "g10_control.json").read_text(encoding="utf-8"))
            ctrl[2]["g10_best_steps"] = len(self.witness_shorter)
            (root / "g10_control.json").write_text(json.dumps(ctrl), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "improved pair"):
                audit_benchmark_integrity(mpath)

    # ------------------------------------------------------------------
    # 6. Portfolio consolidation & external verification tests
    # ------------------------------------------------------------------

    def test_consolidate_and_verify_portfolios_non_regression_and_acceptance(self) -> None:
        # Part A: Test against frozen G10 baselines (rejects regressions, invalid, tkm2261)
        with BASELINE_PRACTICE_CSV.open(newline="", encoding="utf-8") as fp:
            first_row = next(csv.DictReader(fp))
        pid = first_row["id"]
        base_prog = json.loads(first_row["program"])
        longer_prog = list(base_prog) + [["/", 0, 0, 47]]

        with tempfile.TemporaryDirectory() as tmp:
            ver = consolidate_and_verify_portfolios(
                baseline_practice_csv=BASELINE_PRACTICE_CSV,
                baseline_scored_csv=BASELINE_SCORED_CSV,
                improved_practice={
                    pid: longer_prog,
                    "practice_0002": [["+", 0, 0, 99]],
                },
                improved_scored={
                    "scored_0223": base_prog,
                },
                out_dir=tmp,
                practice_puzzles_csv=PRACTICE_PUZZLES_CSV,
                scored_puzzles_csv=SCORED_PUZZLES_CSV,
            )
            self.assertTrue(ver["baselines_immutable"])
            self.assertEqual(ver["datasets"]["practice"]["baseline_total"], 31323)
            self.assertEqual(ver["datasets"]["practice"]["final_total"], 31323)
            self.assertEqual(ver["datasets"]["practice"]["accepted_count"], 0)
            self.assertEqual(ver["datasets"]["practice"]["rejected_count"], 2)
            self.assertEqual(ver["datasets"]["practice"]["external_validator_returncode"], 0)
            self.assertEqual(ver["datasets"]["scored"]["baseline_total"], 12372)
            self.assertEqual(ver["datasets"]["scored"]["final_total"], 12372)
            self.assertEqual(ver["datasets"]["scored"]["accepted_count"], 0)
            self.assertEqual(ver["datasets"]["scored"]["rejected"][0]["reason"], "excluded_tkm2261_id")
            self.assertTrue((Path(tmp) / "verification.json").is_file())

        # Part B: Refuse to overwrite baseline directory
        with self.assertRaisesRegex(ValueError, "Refusing to overwrite"):
            consolidate_and_verify_portfolios(
                baseline_practice_csv=BASELINE_PRACTICE_CSV,
                baseline_scored_csv=BASELINE_SCORED_CSV,
                improved_practice={},
                improved_scored={},
                out_dir=BASELINE_PRACTICE_CSV.parent,
                practice_puzzles_csv=PRACTICE_PUZZLES_CSV,
                scored_puzzles_csv=SCORED_PUZZLES_CSV,
            )

        # Part C: Verify strict improvement acceptance on a synthetic temp portfolio
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            p_puzzles = troot / "prac_puzzles.csv"
            s_puzzles = troot / "scor_puzzles.csv"
            p_base = troot / "prac_base.csv"
            s_base = troot / "scor_base.csv"
            out_dir = troot / "out"

            for ppath, pid_name in ((p_puzzles, "practice_synth_1"), (s_puzzles, "scored_synth_1")):
                with ppath.open("w", newline="", encoding="utf-8") as fp:
                    w = csv.writer(fp)
                    w.writerow(["id", "starting_values", "targets", "value_limit", "registers"])
                    w.writerow([pid_name, "[2,3]", "[12,20]", 40, 48])

            for bpath, pid_name in ((p_base, "practice_synth_1"), (s_base, "scored_synth_1")):
                with bpath.open("w", newline="", encoding="utf-8") as fp:
                    w = csv.writer(fp)
                    w.writerow(["id", "program"])
                    w.writerow([pid_name, json.dumps(self.incumbent_longer, separators=(",", ":"))])

            ver_acc = consolidate_and_verify_portfolios(
                baseline_practice_csv=p_base,
                baseline_scored_csv=s_base,
                improved_practice={"practice_synth_1": self.witness_shorter},
                improved_scored={},
                out_dir=out_dir,
                practice_puzzles_csv=p_puzzles,
                scored_puzzles_csv=s_puzzles,
            )
            self.assertEqual(ver_acc["datasets"]["practice"]["baseline_total"], 5)
            self.assertEqual(ver_acc["datasets"]["practice"]["final_total"], 4)
            self.assertEqual(ver_acc["datasets"]["practice"]["net_saved"], 1)
            self.assertEqual(ver_acc["datasets"]["practice"]["accepted_count"], 1)
            self.assertEqual(ver_acc["datasets"]["practice"]["external_validator_returncode"], 0)
            self.assertEqual(ver_acc["datasets"]["scored"]["final_total"], 5)


if __name__ == "__main__":
    unittest.main()
