# Línea 1 — S4 Beam Compiler Benchmark Report

## Summary

- **Target cohort:** 4 frozen MILP-improved DAGs from `cycle_gemini_d4_milp` (`four_dags.json`, SHA-256 `94049065ec86`).
- **Baseline:** `combined_practice.csv` (`31,329` instructions over 200 practice puzzles).
- **S4 configuration:** `beam_width=24`, `branch_factor=5`, `cpu_budget=15.0s/puzzle`.
- **Converted physical savings:** **`3 / 7` latent steps** (2/4 puzzles strictly improved, all programs independently validated via `validate()`).
- **Projected practice total (if merged):** `31,329 → 31326` instructions.
- **Total S4 CPU:** `28.0185s`.

## Per-Puzzle Comparison (S0 / S1 / S3 / S4 on Identical Frozen DAGs)

| Puzzle | Base | DAG | Latent | S0 (re / lpeak) | S1 (re / lpeak) | S3 (re / lpeak) | **S4 (re / lpeak)** | Saved | S4 CPU (s) | Winning Mode |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `practice_0076` | 289 | 286 | 3 | 489 (203 / 76) | 394 (108 / 62) | 433 (147 / 54) | **297** (11 / 53) | **0** | 15.01 | `stage2_phys:base:locality` |
| `practice_0078` | 239 | 237 | 2 | 267 (30 / 56) | 280 (43 / 56) | 379 (142 / 53) | **237** (0 / 47) | **2** | 0.84 | `stage1_zero_spill:pressure_excess` |
| `practice_0057` | 224 | 223 | 1 | 383 (160 / 63) | 318 (95 / 69) | 322 (99 / 50) | **240** (17 / 50) | **0** | 11.35 | `stage1_belady:base_pressure:belady_sq` |
| `practice_0035` | 233 | 232 | 1 | 343 (111 / 61) | 330 (98 / 61) | 345 (113 / 52) | **232** (0 / 48) | **1** | 0.81 | `stage1_zero_spill:pressure_excess` |

## Artifacts & Checksums

- `four_dags.json`: `94049065ec86c7fdabcc2de7d40506d4bbe4ba3b081f95af264e6d68278c29d7`
- `s4_improved.csv`: `3c1d68e48c0d6d9481aeebe38eb425bfa438b2705ca2ea1dfbb602bccffc85fe` (2 improved programs)
- `s4_summary.json`: detailed per-arm metrics and pass logs
