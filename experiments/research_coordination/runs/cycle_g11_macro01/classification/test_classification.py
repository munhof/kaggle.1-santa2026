"""Unit tests for G11 family classification pipeline (A1).

Verifies:
    - Zero leakage (forbidden columns ignored / not used)
    - Probability sum == 1.0 and valid bounds across all models & scored predictions
    - Deterministic feature_hash and model_hash
    - Exactly 97 scored rows with 0 tkm2261 IDs and exact required CSV schema
"""

from __future__ import annotations

import csv
import json
import unittest
from pathlib import Path

import numpy as np

from features import (
    ALLOWED_PREDICTOR_COLUMNS,
    FAMILIES,
    FORBIDDEN_COLUMNS,
    extract_feature_matrix,
    extract_puzzle_features,
    load_puzzles_csv,
)
from models import build_all_models
from train_eval import OUT_DIR, PRACTICE_CSV, SCORED_ELIGIBLE_CSV, SOURCES_CSV

REQUIRED_CSV_COLUMNS = [
    "puzzle_id",
    "predicted_family",
    "p_independent",
    "p_shared",
    "p_mixed",
    "p_multiplicative",
    "p_tiny",
    "confidence",
    "margin",
    "model_hash",
    "feature_hash",
]


class TestClassificationPipeline(unittest.TestCase):
    def test_zero_leakage_forbidden_columns_ignored(self) -> None:
        _, rows, _ = load_puzzles_csv(PRACTICE_CSV, require_labels=False)
        sample = dict(rows[0])
        base_feats = extract_puzzle_features(sample)

        # Inject extreme values in every forbidden column
        poisoned = dict(sample)
        poisoned["family"] = "tiny"
        poisoned["design_tier"] = "extreme_leak"
        poisoned["lower_bound"] = 999999999
        poisoned["program"] = "0 = 0 + 0"
        poisoned["instructions"] = 4096
        poisoned["cost"] = 12345
        poisoned_feats = extract_puzzle_features(poisoned)

        self.assertEqual(base_feats, poisoned_feats)
        for col in FORBIDDEN_COLUMNS:
            self.assertNotIn(col, base_feats)
        for r in rows[:5]:
            self.assertEqual(set(r.keys()), set(ALLOWED_PREDICTOR_COLUMNS))

    def test_deterministic_feature_and_model_hashes(self) -> None:
        _, rows, y = load_puzzles_csv(PRACTICE_CSV, require_labels=True)
        assert y is not None
        X1, names1, h1 = extract_feature_matrix(rows)
        X2, names2, h2 = extract_feature_matrix(rows)
        self.assertEqual(names1, names2)
        self.assertEqual(h1, h2)
        self.assertTrue(np.array_equal(X1, X2))
        self.assertTrue(np.all(np.isfinite(X1)))

        m1 = build_all_models(seed=42)
        m2 = build_all_models(seed=42)
        for a, b in zip(m1, m2):
            a.fit(X1, y, feature_names=names1)
            b.fit(X2, y, feature_names=names2)
            self.assertEqual(a.model_hash(), b.model_hash())
            p1 = a.predict_proba(X1[:10])
            p2 = b.predict_proba(X2[:10])
            self.assertTrue(np.allclose(p1, p2, atol=1e-12))

    def test_all_models_probabilities_sum_to_one(self) -> None:
        _, rows, y = load_puzzles_csv(PRACTICE_CSV, require_labels=True)
        assert y is not None
        X, names, _ = extract_feature_matrix(rows)
        for model in build_all_models(seed=42):
            model.fit(X[:160], y[:160], feature_names=names)
            probs = model.predict_proba(X[160:])
            self.assertEqual(probs.shape, (40, len(FAMILIES)))
            self.assertTrue(np.all(np.isfinite(probs)))
            self.assertTrue(np.all(probs >= 0.0))
            self.assertTrue(np.all(probs <= 1.0))
            self.assertTrue(np.allclose(np.sum(probs, axis=1), 1.0, atol=1e-9))

    def test_scored_predictions_csv_and_provenance(self) -> None:
        pred_csv = OUT_DIR / "scored_predictions.csv"
        self.assertTrue(pred_csv.exists(), "Run train_eval.py before running tests")

        with open(pred_csv, "r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            self.assertEqual(reader.fieldnames, REQUIRED_CSV_COLUMNS)
            rows = list(reader)

        self.assertEqual(len(rows), 97)

        # Verify zero tkm2261 IDs
        tkm_ids = set()
        with open(SOURCES_CSV, "r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                if any("tkm2261" in str(v).lower() for v in row.values()):
                    pid = row.get("id") or row.get("puzzle_id") or ""
                    if pid:
                        tkm_ids.add(pid.strip())
        self.assertGreaterEqual(len(tkm_ids), 36)

        scored_ids = [r["puzzle_id"] for r in rows]
        self.assertEqual(len(set(scored_ids)), 97)
        self.assertEqual(set(scored_ids) & tkm_ids, set())

        # Verify scored IDs match scored_eligible_puzzles.csv exactly
        expected_ids, _, _ = load_puzzles_csv(SCORED_ELIGIBLE_CSV, require_labels=False)
        self.assertEqual(scored_ids, expected_ids)

        # Verify probabilities sum to 1.0, confidence & margin consistent, hashes non-empty
        for r in rows:
            self.assertIn(r["predicted_family"], FAMILIES)
            probs = [float(r[f"p_{fam}"]) for fam in FAMILIES]
            self.assertAlmostEqual(sum(probs), 1.0, places=9)
            self.assertTrue(all(0.0 <= p <= 1.0 for p in probs))
            sp = sorted(probs)
            self.assertAlmostEqual(float(r["confidence"]), sp[-1], places=9)
            self.assertAlmostEqual(float(r["margin"]), sp[-1] - sp[-2], places=9)
            self.assertEqual(len(r["model_hash"]), 64)
            self.assertEqual(len(r["feature_hash"]), 64)

    def test_artifacts_exist_and_valid_json(self) -> None:
        for fname in ("cv_results.json", "scored_predictions.json", "model_artifact.json"):
            p = OUT_DIR / fname
            self.assertTrue(p.exists(), f"Missing {fname}")
            data = json.loads(p.read_text(encoding="utf-8"))
            self.assertIsInstance(data, dict)

        report = (OUT_DIR / "reliability_report.md").read_text(encoding="utf-8")
        self.assertIn("NOT official ground-truth labels", report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
