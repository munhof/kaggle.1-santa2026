"""Unit tests for Santa 2026 G8 Independent Validator and Certificates."""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
_RUN_DIR = _THIS_DIR.parent
_REPO_ROOT = _THIS_DIR.parents[4]

if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from elf_calculator.constructors.elf_baselines import Puzzle  # noqa: E402
from validate_g8 import (  # noqa: E402
    REQUIRED_G8_METRICS,
    consolidate_g8_portfolios,
    record_certificate,
    sha256_file,
    validate_metrics_row,
    validate_program_g8,
    verify_g8_provenance,
)

MANIFEST_PATH = _RUN_DIR / "manifest.json"


def _sample_metrics_row(**overrides):
    row = {
        "puzzle_id": "synthetic_001",
        "method": "a2_cpp_bnb",
        "model_type": "exact_full_state_bnb",
        "is_globally_complete": True,
        "incumbent_length": 4,
        "target_length": 3,
        "status": "UNSAT",
        "best_found_length": None,
        "lower_bound": 4,
        "gap": 0.0,
        "variables": 0,
        "constraints": 0,
        "states_explored": 128,
        "cpu_seconds": 0.05,
        "wall_seconds": 0.05,
        "peak_rss": 16384,
        "candidate_hash": None,
        "validation_status": "verified",
    }
    row.update(overrides)
    return row


class TestProgramReplayG8(unittest.TestCase):
    def test_valid_register_reuse_and_target_overwrite(self):
        # Register reuse i == j: ["/", 0, 0, 1] -> 1, ["+", 0, 0, 2] -> 6.
        # Target overwrite: reg[1] holds target 1, then overwritten with 7 (still historically covered).
        puzzle = Puzzle("syn_reuse", [3], [1, 6, 7], 10, 48)
        program = [
            ["/", 0, 0, 1],  # reg[1] = 1 (target)
            ["+", 0, 0, 2],  # reg[2] = 6 (target)
            ["+", 2, 1, 1],  # reg[1] = 7 (target; overwrites target 1)
        ]
        res = validate_program_g8(puzzle, program)
        self.assertTrue(res["valid"])
        self.assertTrue(res["official_cross_check"])
        self.assertEqual(res["steps"], 3)
        self.assertEqual(res["covered"], 3)

    def test_rejects_non_exact_division(self):
        puzzle = Puzzle("syn_div", [5, 2], [2], 10, 48)
        program = [["/", 0, 1, 2]]  # 5 / 2 is not exact
        with self.assertRaises(ValueError):
            validate_program_g8(puzzle, program)

    def test_rejects_out_of_range_and_non_positive_subtraction(self):
        puzzle = Puzzle("syn_range", [5, 5], [10], 9, 48)
        # 5 + 5 = 10 > value_limit=9
        with self.assertRaises(ValueError):
            validate_program_g8(puzzle, [["+", 0, 1, 2]])
        # 5 - 5 = 0 (not strictly positive)
        with self.assertRaises(ValueError):
            validate_program_g8(puzzle, [["-", 0, 1, 2]])

    def test_rejects_register_index_out_of_48_or_bool(self):
        puzzle = Puzzle("syn_reg", [3], [6], 10, 48)
        with self.assertRaises(ValueError):
            validate_program_g8(puzzle, [["+", 0, 0, 48]])
        with self.assertRaises(ValueError):
            validate_program_g8(puzzle, [["+", 0, 0, -1]])
        with self.assertRaises(ValueError):
            validate_program_g8(puzzle, [["+", False, 0, 1]])

    def test_rejects_uninitialized_operand(self):
        puzzle = Puzzle("syn_uninit", [3], [6], 10, 48)
        with self.assertRaises(ValueError):
            validate_program_g8(puzzle, [["+", 0, 1, 2]])


class TestMetricsAndEpistemologyG8(unittest.TestCase):
    def test_schema_has_18_fields(self):
        self.assertEqual(len(REQUIRED_G8_METRICS), 18)
        res = validate_metrics_row(_sample_metrics_row())
        self.assertTrue(res["valid"])

    def test_rejects_missing_field_or_bad_status(self):
        bad = _sample_metrics_row()
        del bad["cpu_seconds"]
        with self.assertRaises(ValueError):
            validate_metrics_row(bad)

        with self.assertRaises(ValueError):
            validate_metrics_row(_sample_metrics_row(status="PROVEN_GLOBAL"))

    def test_rejects_restricted_finite_bank_labeled_globally_complete(self):
        for status in ("UNSAT", "INFEASIBLE", "OPTIMAL"):
            row = _sample_metrics_row(
                model_type="finite_producer_bank_milp",
                is_globally_complete=True,
                status=status,
            )
            with self.assertRaises(ValueError):
                validate_metrics_row(row)

        # Same model with is_globally_complete=False is valid.
        ok = _sample_metrics_row(
            model_type="finite_producer_bank_milp",
            is_globally_complete=False,
            status="INFEASIBLE",
        )
        res = validate_metrics_row(ok)
        self.assertTrue(res["valid"])
        self.assertFalse(res["is_globally_complete"])


class TestCertificateArchivingG8(unittest.TestCase):
    def test_records_global_and_restricted_certificates(self):
        puzzle = Puzzle("synthetic_001", [3], [1, 6, 7], 10, 48)
        with tempfile.TemporaryDirectory() as tmpdir:
            cert_dir = Path(tmpdir) / "certificates"

            # 1. Globally complete UNSAT
            global_row = _sample_metrics_row(
                puzzle_id="synthetic_001",
                method="a2_cpp_bnb",
                model_type="exact_full_state_bnb",
                is_globally_complete=True,
                status="UNSAT",
                solver_message="Exhausted all states at K=3",
            )
            out_global = record_certificate(cert_dir, global_row, puzzle)
            cert_path = Path(out_global["path"])
            self.assertTrue(cert_path.exists())
            self.assertEqual(cert_path.name, "synthetic_001_a2_cpp_bnb.json")
            data = json.loads(cert_path.read_text(encoding="utf-8"))
            self.assertTrue(data["is_globally_complete"])
            self.assertIsNone(data["restrictions"])
            self.assertEqual(data["optimality_scope"], "global_santa_2026_exact")
            self.assertIn("not a formal machine-checked proof", data["independent_verification_note"])

            # 2. Restricted finite producer bank INFEASIBLE
            restricted_row = _sample_metrics_row(
                puzzle_id="synthetic_001",
                method="a3_bank_milp",
                model_type="finite_producer_bank_milp",
                is_globally_complete=False,
                status="INFEASIBLE",
                restrictions={"pool_hash": "abc123", "rule_count": 42},
                solver_message="HiGHS infeasible on restricted pool",
            )
            out_res = record_certificate(cert_dir, restricted_row, puzzle)
            res_data = json.loads(Path(out_res["path"]).read_text(encoding="utf-8"))
            self.assertFalse(res_data["is_globally_complete"])
            self.assertEqual(res_data["optimality_scope"], "restricted_model_only")
            self.assertEqual(res_data["restrictions"]["rule_count"], 42)

            # 3. Rejects conflated restricted UNSAT
            bad_row = _sample_metrics_row(
                puzzle_id="synthetic_001",
                method="bad_bank",
                model_type="finite_producer_bank_milp",
                is_globally_complete=True,
                status="UNSAT",
            )
            with self.assertRaises(ValueError):
                record_certificate(cert_dir, bad_row, puzzle)

            # 4. Rejects non-UNSAT/INFEASIBLE
            sat_row = _sample_metrics_row(puzzle_id="synthetic_001", status="SAT")
            with self.assertRaises(ValueError):
                record_certificate(cert_dir, sat_row, puzzle)


class TestProvenanceAndConsolidationG8(unittest.TestCase):
    def test_verify_real_manifest_provenance(self):
        res = verify_g8_provenance(MANIFEST_PATH)
        self.assertTrue(res["valid"])
        self.assertEqual(res["excluded_source"], "tkm2261")
        self.assertEqual(res["excluded_count"], 36)
        self.assertEqual(res["excluded_ids_found"], [])
        self.assertEqual(len(res["verified_files"]), 5)

    def test_rejects_excluded_tkm2261_candidate_id(self):
        # scored_0223 is a known excluded tkm2261 ID from S1.
        with self.assertRaises(ValueError):
            verify_g8_provenance(MANIFEST_PATH, candidate_ids=["scored_0223"])

    def test_rejects_tampered_manifest_sha256(self):
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        manifest["baselines"]["sha256"]["practice_puzzles.csv"] = "0" * 64
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_manifest = Path(tmpdir) / "manifest.json"
            bad_manifest.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(ValueError):
                verify_g8_provenance(bad_manifest, repo_root=_REPO_ROOT)

    def test_consolidation_rejects_regressions_and_runs_external_validator(self):
        # Load one real baseline program from practice and scored to construct regression + invalid tests.
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        practice_base_path = _REPO_ROOT / manifest["baselines"]["practice_portfolio"]
        scored_base_path = _REPO_ROOT / manifest["baselines"]["scored_portfolio"]

        with practice_base_path.open(newline="", encoding="utf-8") as fp:
            first_practice = next(csv.DictReader(fp))
        with scored_base_path.open(newline="", encoding="utf-8") as fp:
            first_scored = next(csv.DictReader(fp))

        p_id = first_practice["id"]
        p_prog = json.loads(first_practice["program"])
        # Regression: append a harmless no-op instruction (strictly longer)
        p_longer = p_prog + [["/", 0, 0, 47]]

        s_id = first_scored["id"]
        s_prog = json.loads(first_scored["program"])
        # Equal length: identical program (not strictly shorter)
        s_equal = list(s_prog)

        candidates = {
            "practice": {
                p_id: p_longer,
                "practice_0002": [["/", 0, 47, 1]],  # invalid uninitialized reg
            },
            "scored": {
                s_id: s_equal,
                "scored_nonexistent": [["+", 0, 0, 1]],
            },
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "consolidated"
            report = consolidate_g8_portfolios(MANIFEST_PATH, candidates, out_dir)

            self.assertTrue(report["provenance_verified"])
            self.assertTrue(report["baseline_immutability_confirmed"])
            self.assertEqual(report["datasets"]["practice"]["puzzles_count"], 200)
            self.assertEqual(report["datasets"]["practice"]["baseline_total"], 31325)
            self.assertEqual(report["datasets"]["practice"]["consolidated_total"], 31325)
            self.assertEqual(report["datasets"]["practice"]["accepted_count"], 0)
            self.assertEqual(report["datasets"]["practice"]["rejected_count"], 2)
            self.assertEqual(report["datasets"]["practice"]["external_validator_returncode"], 0)

            self.assertEqual(report["datasets"]["scored"]["puzzles_count"], 97)
            self.assertEqual(report["datasets"]["scored"]["baseline_total"], 12372)
            self.assertEqual(report["datasets"]["scored"]["consolidated_total"], 12372)
            self.assertEqual(report["datasets"]["scored"]["accepted_count"], 0)
            self.assertEqual(report["datasets"]["scored"]["rejected_count"], 2)
            self.assertEqual(report["datasets"]["scored"]["external_validator_returncode"], 0)

            ver_path = Path(report["verification_json_path"])
            self.assertTrue(ver_path.exists())
            ver_data = json.loads(ver_path.read_text(encoding="utf-8"))
            self.assertTrue(ver_data["baseline_immutability_confirmed"])

    def test_consolidation_accepts_strictly_shorter_valid_program(self):
        # Isolated synthetic manifest to verify strict-improvement acceptance path end-to-end.
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            p_puzzles = tmp / "p_puzzles.csv"
            s_puzzles = tmp / "s_puzzles.csv"
            p_base = tmp / "p_base.csv"
            s_base = tmp / "s_base.csv"
            sources = _REPO_ROOT / "reports/public_frontier_128182/sources.csv"

            for path, pid in ((p_puzzles, "syn_p1"), (s_puzzles, "syn_s1")):
                with path.open("w", newline="", encoding="utf-8") as fp:
                    w = csv.DictWriter(
                        fp, fieldnames=["id", "starting_values", "targets", "value_limit", "registers"]
                    )
                    w.writeheader()
                    w.writerow(
                        {
                            "id": pid,
                            "starting_values": "[3]",
                            "targets": "[6]",
                            "value_limit": "10",
                            "registers": "48",
                        }
                    )

            # Baseline takes 2 instructions; candidate takes 1 instruction.
            longer_valid = [["/", 0, 0, 1], ["+", 0, 0, 2]]
            shorter_valid = [["+", 0, 0, 1]]

            for path, pid in ((p_base, "syn_p1"), (s_base, "syn_s1")):
                with path.open("w", newline="", encoding="utf-8") as fp:
                    w = csv.DictWriter(fp, fieldnames=["id", "program"])
                    w.writeheader()
                    w.writerow({"id": pid, "program": json.dumps(longer_valid, separators=(",", ":"))})

            syn_manifest = {
                "run_id": "synthetic_test",
                "baselines": {
                    "practice_puzzles": str(p_puzzles),
                    "practice_portfolio": str(p_base),
                    "practice_count": 1,
                    "scored_puzzles": str(s_puzzles),
                    "scored_portfolio": str(s_base),
                    "scored_eligible_count": 1,
                    "sources_csv": str(sources),
                    "excluded_source": "tkm2261",
                    "excluded_count": 36,
                    "sha256": {
                        str(p_puzzles): sha256_file(p_puzzles),
                        str(p_base): sha256_file(p_base),
                        str(s_puzzles): sha256_file(s_puzzles),
                        str(s_base): sha256_file(s_base),
                        str(sources): sha256_file(sources),
                    },
                },
                "cohorts": {"syn": ["syn_p1", "syn_s1"]},
            }
            mpath = tmp / "manifest.json"
            mpath.write_text(json.dumps(syn_manifest), encoding="utf-8")

            report = consolidate_g8_portfolios(
                mpath,
                {"practice": {"syn_p1": shorter_valid}, "scored": {"syn_s1": shorter_valid}},
                tmp / "out",
                repo_root=_REPO_ROOT,
            )
            self.assertEqual(report["datasets"]["practice"]["baseline_total"], 2)
            self.assertEqual(report["datasets"]["practice"]["consolidated_total"], 1)
            self.assertEqual(report["datasets"]["practice"]["delta"], -1)
            self.assertEqual(report["datasets"]["practice"]["accepted_count"], 1)
            self.assertEqual(report["datasets"]["scored"]["delta"], -1)
            self.assertEqual(report["datasets"]["scored"]["accepted_count"], 1)


if __name__ == "__main__":
    unittest.main()
