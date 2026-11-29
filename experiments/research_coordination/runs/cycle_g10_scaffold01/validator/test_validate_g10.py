"""Unit tests for Santa 2026 G10 independent validator and portfolio consolidator."""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

VALIDATOR_DIR = Path(__file__).resolve().parent
CYCLE_DIR = VALIDATOR_DIR.parent
MANIFEST_PATH = CYCLE_DIR / "manifest.json"

if str(VALIDATOR_DIR) not in sys.path:
    sys.path.insert(0, str(VALIDATOR_DIR))

from elf_calculator.constructors.elf_baselines import Puzzle
from validate_g10 import (
    REQUIRED_CONTRACT_METRICS,
    consolidate_g10_portfolios,
    validate_contract_metrics_row,
    validate_program_g10,
    validate_scaffold_contract,
    verify_g10_provenance,
)


class G10ValidatorTests(unittest.TestCase):
    def setUp(self) -> None:
        # Simple synthetic puzzle: starting [2, 3], targets [12, 20], limit 40.
        # Live DAG:
        #   r2 = 2 + 2 = 4   (inputs: 2)
        #   r3 = 4 + 2 = 6   (inputs: 4, 2)
        #   r4 = 6 + 6 = 12  (target 12)
        #   r5 = 4 * 4 = 16
        #   r6 = 16 + 4 = 20 (target 20)
        self.puzzle = Puzzle("synthetic_g10", [2, 3], [12, 20], 40)
        self.incumbent = [
            ["+", 0, 0, 2],  # 4
            ["+", 2, 0, 3],  # 6
            ["+", 3, 3, 4],  # 12 (target)
            ["*", 2, 2, 5],  # 16
            ["+", 5, 2, 6],  # 20 (target)
        ]

    def test_required_contract_metrics_schema(self) -> None:
        expected = (
            "puzzle_id",
            "contract_id",
            "region_size",
            "input_count",
            "output_count",
            "target_count",
            "slack",
            "shared_outputs",
            "private_producers",
            "expansion_depth",
            "method",
            "status",
            "regional_cost_before",
            "regional_cost_after",
            "global_dag_before",
            "global_dag_after",
            "physical_before",
            "physical_after",
            "cpu_seconds",
            "states_explored",
            "candidate_hash",
            "validation_status",
        )
        self.assertEqual(REQUIRED_CONTRACT_METRICS, expected)
        self.assertEqual(len(REQUIRED_CONTRACT_METRICS), 22)

        complete_row = {k: 0 for k in REQUIRED_CONTRACT_METRICS}
        validate_contract_metrics_row(complete_row)

        incomplete_row = dict(complete_row)
        del incomplete_row["slack"]
        with self.assertRaisesRegex(ValueError, "slack"):
            validate_contract_metrics_row(incomplete_row)

    def test_provenance_valid_manifest_and_rejections(self) -> None:
        report = verify_g10_provenance(MANIFEST_PATH)
        self.assertTrue(report["clean"])
        self.assertEqual(report["excluded_source"], "tkm2261")
        self.assertEqual(report["excluded_count"], 36)
        self.assertEqual(report["scored_eligible_count"], 97)
        self.assertEqual(report["practice_count"], 200)
        self.assertEqual(report["scored_historical"], 128182)
        self.assertIn("scored_0223", report["excluded_ids"])
        self.assertIn("scored_0287", report["excluded_ids"])
        self.assertIn("scored_0369", report["excluded_ids"])

        # Reject excluded ID in candidates or cohorts.
        with self.assertRaisesRegex(ValueError, "tkm2261"):
            verify_g10_provenance(MANIFEST_PATH, candidate_ids=["scored_0223"])
        with self.assertRaisesRegex(ValueError, "tkm2261"):
            verify_g10_provenance(MANIFEST_PATH, cohorts={"s1": ["scored_0287"]})

        # Reject tampered SHA-256 in a temporary manifest copy.
        manifest_data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        manifest_data["baselines"]["sha256"]["practice_puzzles.csv"] = "0" * 64
        with tempfile.TemporaryDirectory() as tmp:
            bad_manifest = Path(tmp) / "manifest.json"
            bad_manifest.write_text(json.dumps(manifest_data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                verify_g10_provenance(bad_manifest)

    def test_contract_validation_valid_and_rejections(self) -> None:
        # Valid convex contract: nodes={4, 6, 12}, inputs=[2], outputs=[4, 12],
        # external_consumers=[[4, 16], [4, 20]], slack = 3 - 1 - 2 = 0, target_count = 1.
        valid_contract = {
            "nodes": [4, 6, 12],
            "inputs": [2],
            "outputs": [4, 12],
            "external_consumers": [[4, 16], [4, 20]],
            "region_size": 3,
            "input_count": 1,
            "output_count": 2,
            "target_count": 1,
            "slack": 0,
        }
        res = validate_scaffold_contract(self.puzzle, self.incumbent, valid_contract)
        self.assertTrue(res["valid"])
        self.assertTrue(res["convex"])
        self.assertTrue(res["acyclic"])
        self.assertEqual(res["slack"], 0)
        self.assertEqual(res["target_count"], 1)

        # Reject non-convex boundary: nodes={4, 12}, inputs=[2, 6] where 6 depends on removed 4.
        non_convex = {
            "nodes": [4, 12],
            "inputs": [2, 6],
            "outputs": [4, 12],
            "external_consumers": [[4, 6], [4, 16], [4, 20]],
            "target_count": 1,
            "slack": -1,
        }
        with self.assertRaisesRegex(ValueError, "Non-convex"):
            validate_scaffold_contract(self.puzzle, self.incumbent, non_convex)

        # Reject wrong slack.
        wrong_slack = dict(valid_contract, slack=1)
        with self.assertRaisesRegex(ValueError, "slack"):
            validate_scaffold_contract(self.puzzle, self.incumbent, wrong_slack)

        # Reject missing output (omitting 4 which is consumed externally by 16 and 20).
        missing_output = dict(valid_contract, outputs=[12], output_count=1, slack=1)
        with self.assertRaisesRegex(ValueError, "outputs"):
            validate_scaffold_contract(self.puzzle, self.incumbent, missing_output)

        # Reject wrong target_count.
        wrong_targets = dict(valid_contract, target_count=0)
        with self.assertRaisesRegex(ValueError, "target_count"):
            validate_scaffold_contract(self.puzzle, self.incumbent, wrong_targets)

    def test_program_replay_valid_and_rejections(self) -> None:
        res = validate_program_g10(self.puzzle, self.incumbent)
        self.assertTrue(res["valid"])
        self.assertEqual(res["steps"], 5)
        self.assertEqual(res["covered"], 2)

        # Also accepts JSON string form.
        res_str = validate_program_g10(self.puzzle, json.dumps(self.incumbent))
        self.assertEqual(res_str["steps"], 5)

        # Reject non-exact division (3 / 2).
        bad_div = [["/", 1, 0, 2]] + self.incumbent
        with self.assertRaisesRegex(ValueError, "division"):
            validate_program_g10(self.puzzle, bad_div)

        # Reject >48 registers (register index 48).
        bad_reg = [["+", 0, 0, 48]] + self.incumbent
        with self.assertRaisesRegex(ValueError, "Register"):
            validate_program_g10(self.puzzle, bad_reg)

        # Reject missing target (drops last instruction producing 20).
        missing_target = self.incumbent[:-1]
        with self.assertRaisesRegex(ValueError, "Missing target"):
            validate_program_g10(self.puzzle, missing_target)

        # Reject non-positive subtraction (2 - 3 = -1).
        bad_sub = [["-", 0, 1, 2]] + self.incumbent
        with self.assertRaisesRegex(ValueError, "subtraction"):
            validate_program_g10(self.puzzle, bad_sub)

        # Reject uninitialized source register (reg 10 not yet written).
        bad_uninit = [["+", 10, 0, 2]] + self.incumbent
        with self.assertRaisesRegex(ValueError, "Uninitialized"):
            validate_program_g10(self.puzzle, bad_uninit)

    def test_consolidation_rejects_regressions_invalid_and_excluded(self) -> None:
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        repo_root = CYCLE_DIR.parents[3]
        practice_base_path = repo_root / manifest["baselines"]["practice_portfolio"]
        with practice_base_path.open(newline="", encoding="utf-8") as fp:
            first_row = next(csv.DictReader(fp))
        pid = first_row["id"]
        base_prog = json.loads(first_row["program"])

        # Candidate 1: equal length (no strict improvement -> must reject).
        equal_len_cand = list(base_prog)
        # Candidate 2: strictly longer regression (+1 harmless step -> must reject).
        longer_cand = list(base_prog) + [["/", 0, 0, 47]]
        # Candidate 3: invalid program -> must reject.
        invalid_cand = [["+", 0, 0, 99]]

        with tempfile.TemporaryDirectory() as tmp:
            # Test equal-length regression, invalid program, and excluded tkm2261 ID.
            improved = {
                "practice": {
                    pid: equal_len_cand,
                    "practice_0002": invalid_cand,
                },
                "scored": {
                    "scored_0223": base_prog,  # Excluded tkm2261 ID
                },
            }
            ver = consolidate_g10_portfolios(MANIFEST_PATH, improved, tmp)
            self.assertTrue(ver["baselines_immutable"])
            self.assertEqual(ver["datasets"]["practice"]["baseline_total"], 31323)
            self.assertEqual(ver["datasets"]["practice"]["final_total"], 31323)
            self.assertEqual(ver["datasets"]["practice"]["accepted_count"], 0)
            self.assertEqual(ver["datasets"]["practice"]["rejected_count"], 2)
            self.assertEqual(ver["datasets"]["practice"]["external_validator_returncode"], 0)

            self.assertEqual(ver["datasets"]["scored"]["baseline_total"], 12372)
            self.assertEqual(ver["datasets"]["scored"]["final_total"], 12372)
            self.assertEqual(ver["datasets"]["scored"]["accepted_count"], 0)
            self.assertEqual(ver["datasets"]["scored"]["rejected_count"], 1)
            self.assertEqual(
                ver["datasets"]["scored"]["rejected"][0]["reason"], "excluded_tkm2261_id"
            )
            self.assertEqual(ver["datasets"]["scored"]["external_validator_returncode"], 0)

            portfolios_dir = Path(tmp) / "portfolios"
            self.assertTrue((portfolios_dir / "practice.csv").is_file())
            self.assertTrue((portfolios_dir / "scored.csv").is_file())
            self.assertTrue((portfolios_dir / "verification.json").is_file())

            # Also confirm strictly longer candidate is rejected as regression.
            ver2 = consolidate_g10_portfolios(
                MANIFEST_PATH, {"practice": {pid: longer_cand}, "scored": {}}, tmp
            )
            self.assertEqual(ver2["datasets"]["practice"]["final_total"], 31323)
            self.assertEqual(ver2["datasets"]["practice"]["accepted_count"], 0)
            self.assertEqual(
                ver2["datasets"]["practice"]["rejected"][0]["reason"],
                "regression_or_no_improvement",
            )


if __name__ == "__main__":
    unittest.main()
