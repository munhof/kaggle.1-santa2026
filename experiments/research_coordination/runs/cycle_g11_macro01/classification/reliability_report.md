# G11 — Family Classifier Reliability Report (A1)

> [!IMPORTANT]
> **Epistemological Notice:** Predictions on the 97 eligible scored puzzles are **model-inferred family estimates**, NOT official ground-truth labels. They are used solely as an auxiliary dispatch/prior signal for downstream synthesis and must never be treated as ground truth.

## 1. Data, Leakage Controls & Provenance
- **Training set:** `practice_puzzles.csv` (`200` puzzles, 5 families).
- **Allowed predictor columns ONLY:** `starting_values, targets, value_limit, registers`.
- **Strictly forbidden columns:** `family, design_tier, lower_bound, program, instructions, cost` (verified absent from feature extraction).
- **Feature count:** `106` deterministic arithmetic features.
- **Practice feature hash (SHA-256):** `2b8627cdb7e367612ebd70f536d6abfb77ecd558d8a21f8893053a4d31fe9f06`.
- **Scored feature hash (SHA-256):** `f5186a86467cc01ec0fcac3d052f0807760249690998045c5591826cfba51996`.
- **Scored eligible set:** `97` puzzles (`0` overlap with the 36 excluded `tkm2261` IDs).

## 2. Stratified 5-Fold Cross-Validation Comparison (seed=42)

| Model | Accuracy | Balanced Acc | Macro-F1 | Brier | Log-Loss | ECE | Train-CV F1 Gap | Time (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| DummyClassifier | 0.2550 | 0.2000 | 0.0813 | 0.7805 | 1.5510 | 0.0000 | -0.0000 | 0.00 |
| HeuristicRules | 0.8500 | 0.8624 | 0.8674 | 0.2720 | 0.6310 | 0.0100 | -0.0001 | 0.00 |
|  **LogisticRegression** | 0.9600 | 0.9510 | 0.9562 | 0.0678 | 0.1232 | 0.0211 | +0.0438 | 0.12 |
| RandomForest | 0.9500 | 0.9566 | 0.9556 | 0.0916 | 0.2026 | 0.0845 | +0.0444 | 8.10 |
| HistGradientBoosting | 0.9500 | 0.9574 | 0.9561 | 0.0719 | 0.1455 | 0.0283 | +0.0439 | 11.30 |

### Selected Model: `LogisticRegression`
- **Selection rule:** Strictly highest CV Macro-F1 (tie-break: Balanced Accuracy, then lowest Log-Loss) on the 200 practice puzzles; zero tuning on scored puzzles.
- **Model artifact hash (SHA-256):** `88cf3aa392dca33417d8d2847a0072f6ffcd93ec2efb15babea595562eec1dc6`.

#### Per-Family CV Recall & F1 (Selected Model)
| Family | Recall | Precision | F1 |
|---|---:|---:|---:|
| `independent` | 1.0000 | 1.0000 | 1.0000 |
| `shared` | 0.9216 | 1.0000 | 0.9592 |
| `mixed` | 0.9583 | 0.9583 | 0.9583 |
| `multiplicative` | 1.0000 | 0.8696 | 0.9302 |
| `tiny` | 0.8750 | 1.0000 | 0.9333 |

#### CV Confusion Matrix (rows = true, cols = predicted)

| True \ Pred | independent | shared | mixed | multiplicative | tiny |
|---|---:|---:|---:|---:|---:|
| `independent` | 45 | 0 | 0 | 0 | 0 |
| `shared` | 0 | 47 | 1 | 3 | 0 |
| `mixed` | 0 | 0 | 46 | 2 | 0 |
| `multiplicative` | 0 | 0 | 0 | 40 | 0 |
| `tiny` | 0 | 0 | 1 | 1 | 14 |

## 3. Overfitting & Calibration Assessment
- **Train vs CV Accuracy:** `1.0000` vs `0.9600` (gap `+0.0400`).
- **Train vs CV Macro-F1:** `1.0000` vs `0.9562` (gap `+0.0438`).
- **Train vs CV Log-Loss:** `0.0195` vs `0.1232` (gap `+0.1037`).
- **CV Brier / ECE:** `0.0678` / `0.0211`.

## 4. Scored Eligible Predictions Summary (97 Puzzles — Estimated, Not Ground Truth)

| Predicted Family | Count | Fraction | Mean Confidence | Mean Margin |
|---|---:|---:|---:|---:|
| `independent` | 25 | 0.258 | 0.9919 | 0.9853 |
| `shared` | 26 | 0.268 | 0.9278 | 0.8680 |
| `mixed` | 20 | 0.206 | 0.9441 | 0.9105 |
| `multiplicative` | 23 | 0.237 | 0.9037 | 0.8137 |
| `tiny` | 3 | 0.031 | 0.9984 | 0.9974 |

### Scored Uncertainty Statistics
- **Top-1 Confidence:** mean `0.9442`, median `0.9936`, q10 `0.8032`, min `0.5054`.
- **Top1-Top2 Margin:** mean `0.8981`, median `0.9903`, q10 `0.6466`, min `0.0118`.
- **Entropy (nats):** mean `0.1664`, median `0.0413`, max `0.9940`.
- **Uncertain puzzles (`confidence < 0.70`):** `7` / `97`.
- **Tight-margin puzzles (`margin < 0.30`):** `3` / `97`.

### Lowest-Confidence Scored Puzzles (for Stratified Pilot / Caution)
| Puzzle ID | Predicted Family | Confidence | Margin | Runner-Up |
|---|---|---:|---:|---|
| `scored_0332` | `shared` | 0.5054 | 0.0118 | `mixed` (0.494) |
| `scored_0973` | `multiplicative` | 0.6134 | 0.2392 | `shared` (0.374) |
| `scored_0451` | `multiplicative` | 0.6140 | 0.2361 | `shared` (0.378) |
| `scored_0221` | `mixed` | 0.6365 | 0.3997 | `multiplicative` (0.237) |
| `scored_0740` | `multiplicative` | 0.6582 | 0.3233 | `shared` (0.335) |
| `scored_0545` | `multiplicative` | 0.6595 | 0.3230 | `shared` (0.336) |
| `scored_0767` | `shared` | 0.6893 | 0.4899 | `multiplicative` (0.199) |
| `scored_0777` | `shared` | 0.7559 | 0.5141 | `multiplicative` (0.242) |
| `scored_0957` | `mixed` | 0.7624 | 0.6476 | `multiplicative` (0.115) |
| `scored_0534` | `shared` | 0.7786 | 0.6056 | `multiplicative` (0.173) |
