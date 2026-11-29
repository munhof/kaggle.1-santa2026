"""Comprehensive unit tests for Santa 2026 G12 independent auditing and validation suite."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

VALIDATOR_DIR = Path(__file__).resolve().parent
REPO_ROOT = VALIDATOR_DIR.parents[4]

if str(VALIDATOR_DIR) not in sys.path:
    sys.path.insert(0, str(VALIDATOR_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from elf_calculator.constructors.elf_baselines import Puzzle
from validate_g12 import (
    audit_gap_metrics,
    audit_provenance,
    audit_small_gap_benchmark,
    canonical_dag,
    consolidate_and_verify_portfolios,
    live_dag,
    sha256_file,
    validate_dag_independent,
    validate_program_independent,
)

PRACTICE_PUZZLES_CSV = REPO_ROOT / "practice_puzzles.csv"
SCORED_PUZZLES_CSV = (
    REPO_ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv"
)
BASELINE_PRACTICE_CSV = (
    REPO_ROOT / "experiments/research_coordination/runs/cycle_g11_macro01/portfolios/practice.csv"
)
BASELINE_SCORED_CSV = (
    REPO_ROOT / "experiments/research_coordination/runs/cycle_g11_macro01/portfolios/scored.csv"
)
SOURCES_CSV = REPO_ROOT / "reports/public_frontier_128182/sources.csv"


def _make_clean_chain_program(steps_to_target: int) -> tuple[Puzzle, list[list[Any]]]:
    """Build a puzzle with seed [1] and target [steps_to_target + 1] via pure +1 chain.

    Every step produces a distinct live value (2, 3, ..., steps_to_target + 1),
    so len(program) == len(live_dag(puzzle, program)) == steps_to_target.
    """
    target = steps_to_target + 1
    puzzle = Puzzle(f"chain_{steps_to_target}", [1], [target], max(100, target * 2))
    prog: list[list[Any]] = []
    # reg 0 holds 1; reg 1 accumulates 2, 3, ..., target
    prog.append(["+", 0, 0, 1])  # 2
    for _ in range(steps_to_target - 1):
        prog.append(["+", 1, 0, 1])
    return puzzle, prog


class G12ValidatorTests(unittest.TestCase):
    def setUp(self) -> None:
        # Synthetic puzzle: seeds [2, 3], targets [12, 20], limit 100.
        self.puzzle = Puzzle("synthetic_g12", [2, 3], [12, 20], 100)
        # Clean 5-step incumbent: produces 4, 6, 12, 16, 20 (all 5 unique & live)
        self.incumbent_5 = [
            ["+", 0, 0, 2],  # 4
            ["+", 2, 0, 3],  # 6
            ["+", 3, 3, 4],  # 12 (target)
            ["*", 2, 2, 5],  # 16
            ["+", 5, 2, 6],  # 20 (target)
        ]
        # Clean 4-step witness: produces 6, 12, 18, 20 (all 4 unique & live; gap = 1)
        self.witness_4 = [
            ["*", 0, 1, 2],  # 6
            ["+", 2, 2, 3],  # 12 (target)
            ["+", 3, 2, 4],  # 18
            ["+", 4, 0, 5],  # 20 (target)
        ]

    # ------------------------------------------------------------------
    # 1. Core re-exported validators & DAG helpers
    # ------------------------------------------------------------------

    def test_reexported_validators_and_dag_helpers(self) -> None:
        dag = {6: ("*", 2, 3), 12: ("+", 6, 6), 18: ("+", 12, 6), 20: ("+", 18, 2)}
        res_dag = validate_dag_independent(self.puzzle, dag)
        self.assertTrue(res_dag["valid"])
        self.assertEqual(res_dag["live_dag_size"], 4)

        res_prog = validate_program_independent(self.puzzle, self.witness_4)
        self.assertTrue(res_prog["valid"])
        self.assertEqual(res_prog["steps"], 4)

        self.assertEqual(len(live_dag(self.puzzle, self.incumbent_5)), 5)
        self.assertEqual(len(live_dag(self.puzzle, self.witness_4)), 4)
        self.assertNotEqual(
            canonical_dag(self.puzzle, self.incumbent_5),
            canonical_dag(self.puzzle, self.witness_4),
        )

        # Commutative operand swap produces identical canonical DAG
        witness_swapped = [
            ["*", 1, 0, 2],  # 3 * 2 = 6
            ["+", 2, 2, 3],  # 12
            ["+", 2, 3, 4],  # 6 + 12 = 18
            ["+", 0, 4, 5],  # 2 + 18 = 20
        ]
        self.assertEqual(
            canonical_dag(self.puzzle, self.witness_4),
            canonical_dag(self.puzzle, witness_swapped),
        )

    # ------------------------------------------------------------------
    # 2. Provenance audit (explicit tkm2261 rejection)
    # ------------------------------------------------------------------

    def test_provenance_audit_rejects_scored_0223(self) -> None:
        clean = audit_provenance(["practice_0001", "scored_0001"], sources_csv=SOURCES_CSV)
        self.assertTrue(clean["clean"])
        self.assertEqual(clean["excluded_count"], 36)

        with self.assertRaisesRegex(ValueError, "tkm2261.*scored_0223"):
            audit_provenance(["scored_0001", "scored_0223"], sources_csv=SOURCES_CSV)

        with self.assertRaisesRegex(ValueError, "tkm2261"):
            audit_provenance(["scored_0287", "scored_0369"], sources_csv=SOURCES_CSV)

    # ------------------------------------------------------------------
    # 3. Small-gap benchmark audit tests
    # ------------------------------------------------------------------

    def _write_small_gap_fixture(
        self,
        tmpdir: Path,
        *,
        case_incumbent: list[list[Any]] | None = None,
        case_witness: list[list[Any]] | None = None,
        case_puzzle: Puzzle | None = None,
        splits: dict[str, list[str]] | None = None,
        inject_witness_leakage: bool = False,
        g10_override: dict[str, Any] | None = None,
        case_id_dev: str = "case_dev",
    ) -> Path:
        p = case_puzzle or self.puzzle
        inc = case_incumbent if case_incumbent is not None else self.incumbent_5
        wit = case_witness if case_witness is not None else self.witness_4

        p_dict = {
            "id": p.id,
            "starting_values": p.starting_values,
            "targets": p.targets,
            "value_limit": p.value_limit,
            "registers": p.registers,
        }

        inputs = {
            case_id_dev: {
                "pair_id": case_id_dev,
                "puzzle": p_dict,
                "incumbent_longer": inc,
            },
            "case_cal": {
                "pair_id": "case_cal",
                "puzzle": {
                    "id": self.puzzle.id,
                    "starting_values": self.puzzle.starting_values,
                    "targets": self.puzzle.targets,
                    "value_limit": self.puzzle.value_limit,
                    "registers": self.puzzle.registers,
                },
                "incumbent_longer": self.incumbent_5,
            },
            "case_hold": {
                "pair_id": "case_hold",
                "puzzle": {
                    "id": self.puzzle.id,
                    "starting_values": self.puzzle.starting_values,
                    "targets": self.puzzle.targets,
                    "value_limit": self.puzzle.value_limit,
                    "registers": self.puzzle.registers,
                },
                "incumbent_longer": self.incumbent_5,
            },
        }
        if inject_witness_leakage:
            inputs[case_id_dev]["witness_shorter"] = wit

        witnesses = {
            case_id_dev: {"pair_id": case_id_dev, "witness_shorter": wit},
            "case_cal": {"pair_id": "case_cal", "witness_shorter": self.witness_4},
            "case_hold": {"pair_id": "case_hold", "witness_shorter": self.witness_4},
        }

        g10_dev = (
            g10_override
            if g10_override is not None
            else {
                "g10_executed": True,
                "cpu_seconds": 0.12,
                "contracts_tested": 15,
                "g10_best_steps": len(inc),
                "recovered": False,
            }
        )
        g10 = {
            case_id_dev: g10_dev,
            "case_cal": {
                "g10_executed": True,
                "cpu_seconds": 0.10,
                "contracts_tested": 10,
                "g10_best_steps": 5,
                "recovered": False,
            },
            "case_hold": {
                "g10_executed": True,
                "cpu_seconds": 0.11,
                "contracts_tested": 12,
                "g10_best_steps": 5,
                "recovered": False,
            },
        }

        inputs_path = tmpdir / "small_gap_inputs.json"
        witnesses_path = tmpdir / "small_gap_witnesses.json"
        manifest_path = tmpdir / "manifest.json"

        inputs_path.write_text(json.dumps(inputs, indent=2), encoding="utf-8")
        witnesses_path.write_text(json.dumps(witnesses, indent=2), encoding="utf-8")
        manifest = {
            "benchmark_id": "test_small_gap_v1",
            "splits": splits
            if splits is not None
            else {
                "dev": [case_id_dev],
                "calibration": ["case_cal"],
                "holdout": ["case_hold"],
            },
            "small_gap_inputs_path": "small_gap_inputs.json",
            "small_gap_witnesses_path": "small_gap_witnesses.json",
            "g10_control": g10,
        }
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return manifest_path

    def test_audit_small_gap_benchmark_valid(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mpath = self._write_small_gap_fixture(Path(td))
            res = audit_small_gap_benchmark(mpath, sources_csv=SOURCES_CSV)
            self.assertTrue(res["valid"])
            self.assertTrue(res["splits_disjoint"])
            self.assertTrue(res["witness_leakage_free"])
            self.assertTrue(res["dag_purity_verified"])
            self.assertTrue(res["structural_difference_verified"])
            self.assertTrue(res["g10_control_verified"])
            self.assertEqual(res["case_count"], 3)
            self.assertEqual(res["min_gap_observed"], 1)
            self.assertEqual(res["max_gap_observed"], 1)

    def test_audit_small_gap_rejects_gap_gt_10(self) -> None:
        # Target = 16:
        # Pure +1 chain has 15 steps (all unique & live).
        # Doubling witness: 2, 4, 8, 16 has 4 steps (all unique & live).
        # Gap = 15 - 4 = 11 > 10 -> MUST BE REJECTED!
        puzzle_16, chain_15 = _make_clean_chain_program(15)
        witness_doubling_4 = [
            ["+", 0, 0, 1],  # 2
            ["+", 1, 1, 2],  # 4
            ["+", 2, 2, 3],  # 8
            ["+", 3, 3, 4],  # 16
        ]
        self.assertEqual(len(live_dag(puzzle_16, chain_15)), 15)
        self.assertEqual(len(live_dag(puzzle_16, witness_doubling_4)), 4)

        with tempfile.TemporaryDirectory() as td:
            mpath = self._write_small_gap_fixture(
                Path(td),
                case_puzzle=puzzle_16,
                case_incumbent=chain_15,
                case_witness=witness_doubling_4,
            )
            with self.assertRaisesRegex(ValueError, "gap=11.*\\[1, 10\\]"):
                audit_small_gap_benchmark(mpath, sources_csv=SOURCES_CSV)

    def test_audit_small_gap_rejects_dead_op_degradation(self) -> None:
        # Witness (4 steps) + 1 dead instruction -> 5 steps, gap=1, but dead op!
        incumbent_with_dead_op = [
            ["+", 0, 0, 10],  # 4 (DEAD! Never used)
            ["*", 0, 1, 2],   # 6
            ["+", 2, 2, 3],   # 12 (target)
            ["+", 3, 2, 4],   # 18
            ["+", 4, 0, 5],   # 20 (target)
        ]
        with tempfile.TemporaryDirectory() as td:
            mpath = self._write_small_gap_fixture(
                Path(td),
                case_incumbent=incumbent_with_dead_op,
                case_witness=self.witness_4,
            )
            with self.assertRaisesRegex(ValueError, "dead ops or scheduling-only degradation"):
                audit_small_gap_benchmark(mpath, sources_csv=SOURCES_CSV)

    def test_audit_small_gap_rejects_scheduling_only_degradation(self) -> None:
        # Witness (4 steps) with value 6 recomputed/rematerialized twice (scheduling-only spill!)
        incumbent_with_spill = [
            ["*", 0, 1, 2],  # 6
            ["+", 2, 2, 3],  # 12 (target)
            ["*", 0, 1, 2],  # 6 (rematerialized! duplicate value)
            ["+", 3, 2, 4],  # 18
            ["+", 4, 0, 5],  # 20 (target)
        ]
        with tempfile.TemporaryDirectory() as td:
            mpath = self._write_small_gap_fixture(
                Path(td),
                case_incumbent=incumbent_with_spill,
                case_witness=self.witness_4,
            )
            with self.assertRaisesRegex(ValueError, "dead ops or scheduling-only degradation"):
                audit_small_gap_benchmark(mpath, sources_csv=SOURCES_CSV)

    def test_audit_small_gap_rejects_leakage_splits_and_missing_g10(self) -> None:
        # 1. Witness leakage in small_gap_inputs.json
        with tempfile.TemporaryDirectory() as td:
            mpath = self._write_small_gap_fixture(Path(td), inject_witness_leakage=True)
            with self.assertRaisesRegex(ValueError, "Witness leakage"):
                audit_small_gap_benchmark(mpath, sources_csv=SOURCES_CSV)

        # 2. Non-disjoint splits
        with tempfile.TemporaryDirectory() as td:
            mpath = self._write_small_gap_fixture(
                Path(td),
                splits={"dev": ["case_dev"], "calibration": ["case_dev", "case_cal"], "holdout": ["case_hold"]},
            )
            with self.assertRaisesRegex(ValueError, "not disjoint"):
                audit_small_gap_benchmark(mpath, sources_csv=SOURCES_CSV)

        # 3. G10 control not executed
        with tempfile.TemporaryDirectory() as td:
            mpath = self._write_small_gap_fixture(
                Path(td),
                g10_override={"g10_executed": False, "cpu_seconds": 0.1, "contracts_tested": 5},
            )
            with self.assertRaisesRegex(ValueError, "not empirically executed"):
                audit_small_gap_benchmark(mpath, sources_csv=SOURCES_CSV)

        # 4. G10 control executed=True but zero execution evidence
        with tempfile.TemporaryDirectory() as td:
            mpath = self._write_small_gap_fixture(
                Path(td),
                g10_override={"g10_executed": True, "cpu_seconds": 0.0, "contracts_tested": 0},
            )
            with self.assertRaisesRegex(ValueError, "lacks execution evidence"):
                audit_small_gap_benchmark(mpath, sources_csv=SOURCES_CSV)

    # ------------------------------------------------------------------
    # 4. Gap metrics audit tests
    # ------------------------------------------------------------------

    def test_audit_gap_metrics_valid_and_rejections(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)

            # Valid mixed compiled + uncompiled JSONL
            valid_records = [
                {
                    "puzzle_id": "practice_0001",
                    "incumbent_dag_cost": 50,
                    "global_dag_cost": 48,
                    "structural_gap": -2,
                    "incumbent_length": 50,
                    "physical_length": 49,
                    "physical_gap": -1,
                    "validation_status": "valid",
                },
                {
                    "puzzle_id": "scored_0001",
                    "incumbent_dag_cost": 80,
                    "global_dag_cost": 79,
                    "structural_gap": -1,
                    "incumbent_length": 80,
                    "physical_length": None,
                    "physical_gap": None,
                    "validation_status": "compile_failed",
                },
            ]
            p_valid = tdp / "valid.jsonl"
            p_valid.write_text("\n".join(json.dumps(r) for r in valid_records) + "\n", encoding="utf-8")
            res = audit_gap_metrics(p_valid, sources_csv=SOURCES_CSV)
            self.assertTrue(res["valid"])
            self.assertEqual(res["record_count"], 2)
            self.assertEqual(res["compiled_count"], 1)
            self.assertEqual(res["uncompiled_count"], 1)

            # Reject conflated physical_gap when physical_length is None
            conflated_none = [
                {
                    "puzzle_id": "practice_0001",
                    "incumbent_dag_cost": 50,
                    "global_dag_cost": 48,
                    "structural_gap": -2,
                    "incumbent_length": 50,
                    "physical_length": None,
                    "physical_gap": -2,  # Conflated!
                    "validation_status": "compile_failed",
                }
            ]
            p_conf1 = tdp / "conflated_none.jsonl"
            p_conf1.write_text(json.dumps(conflated_none[0]) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "conflates structural/physical gap"):
                audit_gap_metrics(p_conf1, sources_csv=SOURCES_CSV)

            # Reject physical_length is None with validation_status == "valid"
            invalid_status = [
                {
                    "puzzle_id": "practice_0001",
                    "incumbent_dag_cost": 50,
                    "global_dag_cost": 48,
                    "structural_gap": -2,
                    "incumbent_length": 50,
                    "physical_length": None,
                    "physical_gap": None,
                    "validation_status": "valid",
                }
            ]
            p_inv_status = tdp / "invalid_status.jsonl"
            p_inv_status.write_text(json.dumps(invalid_status[0]) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "validation_status='valid'"):
                audit_gap_metrics(p_inv_status, sources_csv=SOURCES_CSV)

            # Reject conflated physical_gap != physical_length - incumbent_length
            conflated_compiled = [
                {
                    "puzzle_id": "practice_0001",
                    "incumbent_dag_cost": 50,
                    "global_dag_cost": 48,
                    "structural_gap": -2,
                    "incumbent_length": 50,
                    "physical_length": 51,
                    "physical_gap": -2,  # Copied structural_gap instead of +1!
                    "validation_status": "valid",
                }
            ]
            p_conf2 = tdp / "conflated_compiled.jsonl"
            p_conf2.write_text(json.dumps(conflated_compiled[0]) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "physical_gap mismatch"):
                audit_gap_metrics(p_conf2, sources_csv=SOURCES_CSV)

            # Reject wrong structural_gap
            bad_struct = [
                {
                    "puzzle_id": "practice_0001",
                    "incumbent_dag_cost": 50,
                    "global_dag_cost": 48,
                    "structural_gap": -5,
                    "incumbent_length": 50,
                    "physical_length": 49,
                    "physical_gap": -1,
                    "validation_status": "valid",
                }
            ]
            p_bad_struct = tdp / "bad_struct.jsonl"
            p_bad_struct.write_text(json.dumps(bad_struct[0]) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "structural_gap mismatch"):
                audit_gap_metrics(p_bad_struct, sources_csv=SOURCES_CSV)

            # Reject tkm2261 provenance overlap (scored_0223)
            bad_prov = [
                {
                    "puzzle_id": "scored_0223",
                    "incumbent_dag_cost": 50,
                    "global_dag_cost": 49,
                    "structural_gap": -1,
                    "incumbent_length": 50,
                    "physical_length": 49,
                    "physical_gap": -1,
                    "validation_status": "valid",
                }
            ]
            p_bad_prov = tdp / "bad_prov.jsonl"
            p_bad_prov.write_text(json.dumps(bad_prov[0]) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "tkm2261.*scored_0223"):
                audit_gap_metrics(p_bad_prov, sources_csv=SOURCES_CSV)

    # ------------------------------------------------------------------
    # 5. Portfolio consolidation & external validate_submission.py tests
    # ------------------------------------------------------------------

    def test_consolidate_and_verify_portfolios_g12_baselines(self) -> None:
        base_prac_sha = sha256_file(BASELINE_PRACTICE_CSV)
        base_scor_sha = sha256_file(BASELINE_SCORED_CSV)

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "portfolios"
            # Pass an excluded tkm2261 candidate and an invalid candidate; both must be rejected
            verification = consolidate_and_verify_portfolios(
                baseline_practice_csv=BASELINE_PRACTICE_CSV,
                baseline_scored_csv=BASELINE_SCORED_CSV,
                improved_practice={"practice_0001": [["+", 0, 0, 99]]},  # invalid register
                improved_scored={"scored_0223": [["+", 0, 0, 1]]},  # excluded tkm2261
                out_dir=out_dir,
                practice_puzzles_csv=PRACTICE_PUZZLES_CSV,
                scored_puzzles_csv=SCORED_PUZZLES_CSV,
                sources_csv=SOURCES_CSV,
            )

            self.assertTrue(verification["baselines_immutable"])
            self.assertEqual(sha256_file(BASELINE_PRACTICE_CSV), base_prac_sha)
            self.assertEqual(sha256_file(BASELINE_SCORED_CSV), base_scor_sha)
            self.assertEqual(verification["datasets"]["practice"]["baseline_total"], 31323)
            self.assertEqual(verification["datasets"]["practice"]["final_total"], 31323)
            self.assertEqual(verification["datasets"]["practice"]["external_validator_returncode"], 0)
            self.assertEqual(verification["datasets"]["scored"]["baseline_total"], 12372)
            self.assertEqual(verification["datasets"]["scored"]["final_total"], 12372)
            self.assertEqual(verification["datasets"]["scored"]["external_validator_returncode"], 0)
            self.assertEqual(verification["datasets"]["scored"]["rejected"][0]["reason"], "excluded_tkm2261_id")
            self.assertTrue((out_dir / "verification.json").is_file())

        # Must refuse to overwrite baseline CSV directly
        with self.assertRaisesRegex(ValueError, "overwrite"):
            consolidate_and_verify_portfolios(
                baseline_practice_csv=BASELINE_PRACTICE_CSV,
                baseline_scored_csv=BASELINE_SCORED_CSV,
                improved_practice={},
                improved_scored={},
                out_dir=BASELINE_PRACTICE_CSV.parent,
                practice_puzzles_csv=PRACTICE_PUZZLES_CSV,
                scored_puzzles_csv=SCORED_PUZZLES_CSV,
                sources_csv=SOURCES_CSV,
            )


if __name__ == "__main__":
    unittest.main()
