"""Train, cross-validate, select, and apply the Santa 2026 family classifier.

Runs Stratified 5-Fold CV (seed=42) over the 200 practice puzzles, selects the
winning model strictly by CV Macro-F1 (tie-break: Balanced Accuracy, Log-Loss),
retrains on all 200 practice puzzles, and predicts on the 97 eligible scored puzzles.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import time
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

import numpy as np

from features import (
    ALLOWED_PREDICTOR_COLUMNS,
    FAMILIES,
    FORBIDDEN_COLUMNS,
    extract_feature_matrix,
    load_puzzles_csv,
)
from models import BaseClassifier, N_CLASSES, build_all_models

REPO_ROOT = Path(__file__).resolve().parents[5]
PRACTICE_CSV = REPO_ROOT / "practice_puzzles.csv"
SCORED_ELIGIBLE_CSV = (
    REPO_ROOT
    / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv"
)
SOURCES_CSV = REPO_ROOT / "reports/public_frontier_128182/sources.csv"
OUT_DIR = Path(__file__).resolve().parent


def stratified_kfold_indices(
    y: np.ndarray, n_splits: int = 5, seed: int = 42
) -> List[Tuple[np.ndarray, np.ndarray]]:
    """Deterministic stratified k-fold splits."""
    rng = np.random.default_rng(seed)
    folds: List[List[int]] = [[] for _ in range(n_splits)]
    for c in range(N_CLASSES):
        idx_c = np.where(y == c)[0].copy()
        rng.shuffle(idx_c)
        for i, idx in enumerate(idx_c):
            folds[i % n_splits].append(int(idx))

    splits: List[Tuple[np.ndarray, np.ndarray]] = []
    all_idx = set(range(len(y)))
    for k in range(n_splits):
        val_idx = np.array(sorted(folds[k]), dtype=np.int64)
        train_idx = np.array(sorted(all_idx - set(folds[k])), dtype=np.int64)
        splits.append((train_idx, val_idx))
    return splits


def compute_metrics(y_true: np.ndarray, probs: np.ndarray) -> Dict[str, Any]:
    """Compute classification, calibration, and uncertainty metrics."""
    n = len(y_true)
    y_pred = np.argmax(probs, axis=1)

    # Confusion matrix (rows=true, cols=pred)
    cm = np.zeros((N_CLASSES, N_CLASSES), dtype=np.int64)
    for t, p in zip(y_true, y_pred):
        cm[int(t), int(p)] += 1

    acc = float(np.mean(y_pred == y_true))
    recalls: Dict[str, float] = {}
    precisions: Dict[str, float] = {}
    f1s: Dict[str, float] = {}
    for k, fam in enumerate(FAMILIES):
        tp = float(cm[k, k])
        fn = float(np.sum(cm[k, :]) - tp)
        fp = float(np.sum(cm[:, k]) - tp)
        rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        recalls[fam] = rec
        precisions[fam] = prec
        f1s[fam] = f1

    balanced_acc = float(np.mean(list(recalls.values())))
    macro_f1 = float(np.mean(list(f1s.values())))

    # Multiclass Brier score & Log-loss
    y_oh = np.zeros((n, N_CLASSES), dtype=np.float64)
    y_oh[np.arange(n), y_true] = 1.0
    brier = float(np.mean(np.sum((probs - y_oh) ** 2, axis=1)))
    p_true = np.clip(probs[np.arange(n), y_true], 1e-15, 1.0)
    log_loss = float(-np.mean(np.log(p_true)))

    # Expected Calibration Error (10 equal-width bins on top-1 confidence)
    confidences = np.max(probs, axis=1)
    correct = (y_pred == y_true).astype(np.float64)
    n_bins = 10
    ece = 0.0
    for b in range(n_bins):
        lo = b / n_bins
        hi = (b + 1) / n_bins
        if b == 0:
            mask = (confidences >= lo) & (confidences <= hi)
        else:
            mask = (confidences > lo) & (confidences <= hi)
        cnt = int(np.sum(mask))
        if cnt > 0:
            ece += (cnt / float(n)) * abs(
                float(np.mean(correct[mask])) - float(np.mean(confidences[mask]))
            )

    # Uncertainty stats
    sorted_p = np.sort(probs, axis=1)
    margins = sorted_p[:, -1] - sorted_p[:, -2]
    entropies = -np.sum(probs * np.log(np.clip(probs, 1e-15, 1.0)), axis=1)

    return {
        "accuracy": acc,
        "balanced_accuracy": balanced_acc,
        "macro_f1": macro_f1,
        "brier_score": brier,
        "log_loss": log_loss,
        "ece": float(ece),
        "recall_per_family": recalls,
        "precision_per_family": precisions,
        "f1_per_family": f1s,
        "confusion_matrix": cm.tolist(),
        "uncertainty": {
            "confidence_mean": float(np.mean(confidences)),
            "confidence_min": float(np.min(confidences)),
            "confidence_q10": float(np.percentile(confidences, 10)),
            "confidence_median": float(np.median(confidences)),
            "margin_mean": float(np.mean(margins)),
            "margin_min": float(np.min(margins)),
            "margin_q10": float(np.percentile(margins, 10)),
            "margin_median": float(np.median(margins)),
            "entropy_mean": float(np.mean(entropies)),
            "entropy_max": float(np.max(entropies)),
            "entropy_median": float(np.median(entropies)),
            "low_conf_lt_070_count": int(np.sum(confidences < 0.70)),
            "low_margin_lt_030_count": int(np.sum(margins < 0.30)),
        },
    }


def evaluate_model_cv(
    model_factory_idx: int,
    X: np.ndarray,
    y: np.ndarray,
    feature_names: Sequence[str],
    splits: List[Tuple[np.ndarray, np.ndarray]],
    seed: int = 42,
) -> Dict[str, Any]:
    """Run stratified 5-fold CV and measure both OOF and train performance."""
    n = len(y)
    oof_probs = np.zeros((n, N_CLASSES), dtype=np.float64)
    fold_train_accs: List[float] = []
    fold_train_f1s: List[float] = []
    fold_train_losses: List[float] = []
    fold_val_f1s: List[float] = []
    fold_val_bal_accs: List[float] = []

    t0 = time.perf_counter()
    model_name = ""
    for fold_idx, (tr_idx, va_idx) in enumerate(splits):
        model = build_all_models(seed=seed + fold_idx)[model_factory_idx]
        model_name = model.name
        model.fit(X[tr_idx], y[tr_idx], feature_names=feature_names)

        tr_probs = model.predict_proba(X[tr_idx])
        va_probs = model.predict_proba(X[va_idx])
        oof_probs[va_idx] = va_probs

        tr_m = compute_metrics(y[tr_idx], tr_probs)
        va_m = compute_metrics(y[va_idx], va_probs)
        fold_train_accs.append(tr_m["accuracy"])
        fold_train_f1s.append(tr_m["macro_f1"])
        fold_train_losses.append(tr_m["log_loss"])
        fold_val_f1s.append(va_m["macro_f1"])
        fold_val_bal_accs.append(va_m["balanced_accuracy"])

    elapsed = time.perf_counter() - t0
    oof_metrics = compute_metrics(y, oof_probs)
    train_acc_mean = float(np.mean(fold_train_accs))
    train_f1_mean = float(np.mean(fold_train_f1s))
    train_loss_mean = float(np.mean(fold_train_losses))

    return {
        "model_name": model_name,
        "elapsed_sec": elapsed,
        "cv_oof": oof_metrics,
        "cv_fold_macro_f1_mean": float(np.mean(fold_val_f1s)),
        "cv_fold_macro_f1_std": float(np.std(fold_val_f1s)),
        "cv_fold_balanced_acc_mean": float(np.mean(fold_val_bal_accs)),
        "cv_fold_balanced_acc_std": float(np.std(fold_val_bal_accs)),
        "train_mean": {
            "accuracy": train_acc_mean,
            "macro_f1": train_f1_mean,
            "log_loss": train_loss_mean,
        },
        "overfitting_gap": {
            "accuracy_gap": train_acc_mean - oof_metrics["accuracy"],
            "macro_f1_gap": train_f1_mean - oof_metrics["macro_f1"],
            "log_loss_gap": oof_metrics["log_loss"] - train_loss_mean,
        },
    }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_tkm_ids() -> set[str]:
    tkm: set[str] = set()
    if SOURCES_CSV.exists():
        with open(SOURCES_CSV, "r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                if any("tkm2261" in str(v).lower() for v in row.values()):
                    pid = row.get("id") or row.get("puzzle_id") or ""
                    if pid:
                        tkm.add(pid.strip())
    return tkm


def write_reliability_report(
    out_path: Path,
    cv_summary: Dict[str, Any],
    scored_summary: Dict[str, Any],
    scored_rows: List[Dict[str, Any]],
) -> None:
    winner = cv_summary["selected_model"]
    lines: List[str] = [
        "# G11 — Family Classifier Reliability Report (A1)",
        "",
        "> [!IMPORTANT]",
        "> **Epistemological Notice:** Predictions on the 97 eligible scored puzzles are **model-inferred family estimates**, NOT official ground-truth labels. They are used solely as an auxiliary dispatch/prior signal for downstream synthesis and must never be treated as ground truth.",
        "",
        "## 1. Data, Leakage Controls & Provenance",
        f"- **Training set:** `practice_puzzles.csv` (`{cv_summary['n_practice']}` puzzles, 5 families).",
        f"- **Allowed predictor columns ONLY:** `{', '.join(ALLOWED_PREDICTOR_COLUMNS)}`.",
        f"- **Strictly forbidden columns:** `{', '.join(FORBIDDEN_COLUMNS)}` (verified absent from feature extraction).",
        f"- **Feature count:** `{cv_summary['n_features']}` deterministic arithmetic features.",
        f"- **Practice feature hash (SHA-256):** `{cv_summary['practice_feature_hash']}`.",
        f"- **Scored feature hash (SHA-256):** `{scored_summary['scored_feature_hash']}`.",
        f"- **Scored eligible set:** `{scored_summary['n_scored']}` puzzles (`0` overlap with the 36 excluded `tkm2261` IDs).",
        "",
        "## 2. Stratified 5-Fold Cross-Validation Comparison (seed=42)",
        "",
        "| Model | Accuracy | Balanced Acc | Macro-F1 | Brier | Log-Loss | ECE | Train-CV F1 Gap | Time (s) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for m in cv_summary["models"]:
        oof = m["cv_oof"]
        gap = m["overfitting_gap"]["macro_f1_gap"]
        star = " **" if m["model_name"] == winner else ""
        end = "**" if m["model_name"] == winner else ""
        lines.append(
            f"| {star}{m['model_name']}{end} | "
            f"{oof['accuracy']:.4f} | {oof['balanced_accuracy']:.4f} | "
            f"{oof['macro_f1']:.4f} | {oof['brier_score']:.4f} | "
            f"{oof['log_loss']:.4f} | {oof['ece']:.4f} | "
            f"{gap:+.4f} | {m['elapsed_sec']:.2f} |"
        )

    w_entry = next(m for m in cv_summary["models"] if m["model_name"] == winner)
    w_oof = w_entry["cv_oof"]
    lines.extend(
        [
            "",
            f"### Selected Model: `{winner}`",
            f"- **Selection rule:** Strictly highest CV Macro-F1 (tie-break: Balanced Accuracy, then lowest Log-Loss) on the 200 practice puzzles; zero tuning on scored puzzles.",
            f"- **Model artifact hash (SHA-256):** `{cv_summary['selected_model_hash']}`.",
            "",
            "#### Per-Family CV Recall & F1 (Selected Model)",
            "| Family | Recall | Precision | F1 |",
            "|---|---:|---:|---:|",
        ]
    )
    for fam in FAMILIES:
        lines.append(
            f"| `{fam}` | {w_oof['recall_per_family'][fam]:.4f} | "
            f"{w_oof['precision_per_family'][fam]:.4f} | {w_oof['f1_per_family'][fam]:.4f} |"
        )

    lines.extend(
        [
            "",
            "#### CV Confusion Matrix (rows = true, cols = predicted)",
            "",
            "| True \\ Pred | " + " | ".join(FAMILIES) + " |",
            "|---|" + "|".join(["---:"] * len(FAMILIES)) + "|",
        ]
    )
    for fam, row_vals in zip(FAMILIES, w_oof["confusion_matrix"]):
        lines.append(f"| `{fam}` | " + " | ".join(str(v) for v in row_vals) + " |")

    lines.extend(
        [
            "",
            "## 3. Overfitting & Calibration Assessment",
            f"- **Train vs CV Accuracy:** `{w_entry['train_mean']['accuracy']:.4f}` vs `{w_oof['accuracy']:.4f}` (gap `{w_entry['overfitting_gap']['accuracy_gap']:+.4f}`).",
            f"- **Train vs CV Macro-F1:** `{w_entry['train_mean']['macro_f1']:.4f}` vs `{w_oof['macro_f1']:.4f}` (gap `{w_entry['overfitting_gap']['macro_f1_gap']:+.4f}`).",
            f"- **Train vs CV Log-Loss:** `{w_entry['train_mean']['log_loss']:.4f}` vs `{w_oof['log_loss']:.4f}` (gap `{w_entry['overfitting_gap']['log_loss_gap']:+.4f}`).",
            f"- **CV Brier / ECE:** `{w_oof['brier_score']:.4f}` / `{w_oof['ece']:.4f}`.",
            "",
            "## 4. Scored Eligible Predictions Summary (97 Puzzles — Estimated, Not Ground Truth)",
            "",
            "| Predicted Family | Count | Fraction | Mean Confidence | Mean Margin |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for fam in FAMILIES:
        sub = [r for r in scored_rows if r["predicted_family"] == fam]
        cnt = len(sub)
        frac = cnt / float(len(scored_rows)) if scored_rows else 0.0
        mc = float(np.mean([r["confidence"] for r in sub])) if sub else 0.0
        mm = float(np.mean([r["margin"] for r in sub])) if sub else 0.0
        lines.append(f"| `{fam}` | {cnt} | {frac:.3f} | {mc:.4f} | {mm:.4f} |")

    u = scored_summary["uncertainty"]
    lines.extend(
        [
            "",
            "### Scored Uncertainty Statistics",
            f"- **Top-1 Confidence:** mean `{u['confidence_mean']:.4f}`, median `{u['confidence_median']:.4f}`, q10 `{u['confidence_q10']:.4f}`, min `{u['confidence_min']:.4f}`.",
            f"- **Top1-Top2 Margin:** mean `{u['margin_mean']:.4f}`, median `{u['margin_median']:.4f}`, q10 `{u['margin_q10']:.4f}`, min `{u['margin_min']:.4f}`.",
            f"- **Entropy (nats):** mean `{u['entropy_mean']:.4f}`, median `{u['entropy_median']:.4f}`, max `{u['entropy_max']:.4f}`.",
            f"- **Uncertain puzzles (`confidence < 0.70`):** `{u['low_conf_lt_070_count']}` / `{scored_summary['n_scored']}`.",
            f"- **Tight-margin puzzles (`margin < 0.30`):** `{u['low_margin_lt_030_count']}` / `{scored_summary['n_scored']}`.",
            "",
            "### Lowest-Confidence Scored Puzzles (for Stratified Pilot / Caution)",
            "| Puzzle ID | Predicted Family | Confidence | Margin | Runner-Up |",
            "|---|---|---:|---:|---|",
        ]
    )
    sorted_uncertain = sorted(scored_rows, key=lambda r: r["confidence"])[:10]
    for r in sorted_uncertain:
        probs_map = {fam: r[f"p_{fam}"] for fam in FAMILIES}
        ordered = sorted(probs_map.items(), key=lambda kv: kv[1], reverse=True)
        runner = f"`{ordered[1][0]}` ({ordered[1][1]:.3f})"
        lines.append(
            f"| `{r['puzzle_id']}` | `{r['predicted_family']}` | "
            f"{r['confidence']:.4f} | {r['margin']:.4f} | {runner} |"
        )

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Load practice data & extract features
    p_ids, p_rows, y_practice = load_puzzles_csv(PRACTICE_CSV, require_labels=True)
    assert y_practice is not None and len(p_ids) == 200
    X_practice, feature_names, practice_fhash = extract_feature_matrix(p_rows)

    # 2. Stratified 5-Fold CV for all 5 models
    splits = stratified_kfold_indices(y_practice, n_splits=5, seed=42)
    n_models = len(build_all_models(seed=42))
    cv_models: List[Dict[str, Any]] = []
    for idx in range(n_models):
        res = evaluate_model_cv(
            idx, X_practice, y_practice, feature_names, splits, seed=42
        )
        cv_models.append(res)

    # 3. Select winner strictly by CV Macro-F1, tie-break Balanced Acc, then lower Log-loss
    best_idx = max(
        range(n_models),
        key=lambda i: (
            round(cv_models[i]["cv_oof"]["macro_f1"], 8),
            round(cv_models[i]["cv_oof"]["balanced_accuracy"], 8),
            -round(cv_models[i]["cv_oof"]["log_loss"], 8),
        ),
    )
    winner_name = cv_models[best_idx]["model_name"]

    # 4. Retrain winning model on all 200 practice puzzles
    winner_model: BaseClassifier = build_all_models(seed=42)[best_idx]
    winner_model.fit(X_practice, y_practice, feature_names=feature_names)
    model_hash = winner_model.model_hash()

    # 5. Load 97 eligible scored puzzles & verify zero tkm2261 overlap
    s_ids, s_rows, _ = load_puzzles_csv(SCORED_ELIGIBLE_CSV, require_labels=False)
    tkm_ids = _load_tkm_ids()
    overlap = set(s_ids) & tkm_ids
    if overlap:
        raise RuntimeError(f"Forbidden tkm2261 IDs found in scored set: {sorted(overlap)}")
    if len(s_ids) != 97:
        raise RuntimeError(f"Expected 97 eligible scored puzzles, got {len(s_ids)}")

    X_scored, scored_fnames, scored_fhash = extract_feature_matrix(s_rows)
    assert scored_fnames == feature_names

    scored_probs = winner_model.predict_proba(X_scored)
    scored_preds = np.argmax(scored_probs, axis=1)

    scored_records: List[Dict[str, Any]] = []
    for i, pid in enumerate(s_ids):
        p = scored_probs[i]
        sp = np.sort(p)
        conf = float(sp[-1])
        margin = float(sp[-1] - sp[-2])
        rec: Dict[str, Any] = {
            "puzzle_id": pid,
            "predicted_family": FAMILIES[int(scored_preds[i])],
            "p_independent": float(p[0]),
            "p_shared": float(p[1]),
            "p_mixed": float(p[2]),
            "p_multiplicative": float(p[3]),
            "p_tiny": float(p[4]),
            "confidence": conf,
            "margin": margin,
            "model_hash": model_hash,
            "feature_hash": scored_fhash,
        }
        scored_records.append(rec)

    # Save scored_predictions.csv with exact required columns
    csv_cols = [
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
    pred_csv_path = OUT_DIR / "scored_predictions.csv"
    with open(pred_csv_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=csv_cols)
        writer.writeheader()
        for r in scored_records:
            writer.writerow(r)

    # Scored uncertainty & distribution summary
    confidences = np.array([r["confidence"] for r in scored_records], dtype=np.float64)
    margins = np.array([r["margin"] for r in scored_records], dtype=np.float64)
    entropies = -np.sum(
        scored_probs * np.log(np.clip(scored_probs, 1e-15, 1.0)), axis=1
    )
    fam_dist = {
        fam: int(sum(1 for r in scored_records if r["predicted_family"] == fam))
        for fam in FAMILIES
    }

    scored_summary = {
        "disclaimer": "Model-inferred estimates only; NOT official ground-truth family labels.",
        "n_scored": len(scored_records),
        "tkm2261_overlap": 0,
        "selected_model": winner_name,
        "model_hash": model_hash,
        "scored_feature_hash": scored_fhash,
        "practice_feature_hash": practice_fhash,
        "family_distribution": fam_dist,
        "uncertainty": {
            "confidence_mean": float(np.mean(confidences)),
            "confidence_min": float(np.min(confidences)),
            "confidence_q10": float(np.percentile(confidences, 10)),
            "confidence_median": float(np.median(confidences)),
            "margin_mean": float(np.mean(margins)),
            "margin_min": float(np.min(margins)),
            "margin_q10": float(np.percentile(margins, 10)),
            "margin_median": float(np.median(margins)),
            "entropy_mean": float(np.mean(entropies)),
            "entropy_max": float(np.max(entropies)),
            "entropy_median": float(np.median(entropies)),
            "low_conf_lt_070_count": int(np.sum(confidences < 0.70)),
            "low_margin_lt_030_count": int(np.sum(margins < 0.30)),
        },
        "predictions": scored_records,
    }
    (OUT_DIR / "scored_predictions.json").write_text(
        json.dumps(scored_summary, indent=2) + "\n", encoding="utf-8"
    )

    cv_summary = {
        "n_practice": len(p_ids),
        "n_features": len(feature_names),
        "feature_names": feature_names,
        "allowed_predictor_columns": list(ALLOWED_PREDICTOR_COLUMNS),
        "forbidden_columns": list(FORBIDDEN_COLUMNS),
        "practice_feature_hash": practice_fhash,
        "cv_folds": 5,
        "cv_seed": 42,
        "selection_criterion": "highest CV Macro-F1 (tie-break: Balanced Accuracy, then lowest Log-Loss)",
        "selected_model": winner_name,
        "selected_model_hash": model_hash,
        "models": cv_models,
    }
    (OUT_DIR / "cv_results.json").write_text(
        json.dumps(cv_summary, indent=2) + "\n", encoding="utf-8"
    )

    model_artifact = {
        "selected_model": winner_name,
        "model_hash": model_hash,
        "practice_feature_hash": practice_fhash,
        "feature_names": feature_names,
        "families": list(FAMILIES),
        "parameters": winner_model.to_dict(),
    }
    (OUT_DIR / "model_artifact.json").write_text(
        json.dumps(model_artifact, indent=2) + "\n", encoding="utf-8"
    )

    write_reliability_report(
        OUT_DIR / "reliability_report.md", cv_summary, scored_summary, scored_records
    )

    print(f"Selected model: {winner_name} (hash={model_hash[:12]})")
    for m in cv_models:
        oof = m["cv_oof"]
        print(
            f"  {m['model_name']:22s} | acc={oof['accuracy']:.4f} "
            f"bal_acc={oof['balanced_accuracy']:.4f} f1={oof['macro_f1']:.4f} "
            f"brier={oof['brier_score']:.4f} logloss={oof['log_loss']:.4f} "
            f"ece={oof['ece']:.4f} gap_f1={m['overfitting_gap']['macro_f1_gap']:+.4f}"
        )
    print("Scored family distribution:", fam_dist)
    print("Scored uncertainty:", json.dumps(scored_summary["uncertainty"], indent=2))


if __name__ == "__main__":
    main()
