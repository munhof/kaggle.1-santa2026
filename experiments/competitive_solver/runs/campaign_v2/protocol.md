# Competitive Solver v2 — Coupled Circuit Superoptimization Protocol

## 1. Frozen Baselines & Provenance (P0)

- **Practice (200/200 valid):** `31,323` instructions (`experiments/competitive_solver/runs/campaign_v1/portfolios/practice.csv`).
- **Scored eligible (97/97 valid):** `12,372` instructions (`experiments/competitive_solver/runs/campaign_v1/portfolios/scored.csv`, puzzles in `experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv`).
- **Historical scored reference:** `128,182` instructions (immutable, never modified).
- **Provenance exclusion:** All 36 `tkm2261` IDs excluded (`scored_0223`, `scored_0287`, `scored_0369` absent from eligible 97).
- **No full 1,000 scored runs and no Kaggle submissions.**

## 2. Hardware & Frozen CPU Budget

- **Detected hardware:** 16 CPU cores (Linux x86_64), 13 GiB RAM (~7.1 GiB available).
- **Concurrency rule:** Single-process sequential execution for benchmark & scored stages to keep CPU accounting exact and avoid contention.
- **Frozen CPU budget allocation (total cap <= 300s CPU):**
  - P1 (B0 benchmark construction & control verification): <= 30s CPU.
  - P2 (Comparative evaluation G9–G12 vs Coupled Fixed/Flexible/+M2 on B0): <= 60s CPU.
  - P3 Stage 1 (16 stratified eligible scored puzzles @ 2.0s CPU/puzzle): <= 32s CPU.
  - P3 Stage 2 (expansion to remaining eligible scored puzzles @ 2.0s CPU/puzzle, ONLY if Stage 1 shows verifiable global structural or physical progress): <= 120s CPU.
  - P3 Intensification (up to 10s CPU/puzzle on promising puzzles) & Deepening (up to 60s CPU ONLY on puzzles with verified improvement): within remaining budget.
  - P4 (Consolidation & independent validation): reserved >= 15s CPU.

## 3. Promotion Gate (B0 -> P3)

- Coupled synthesis (fixed, flexible, or +M2) MUST recover strictly more coupled improvements on B0 holdout/calibration splits than G9, G10, G11, and G12 controls under equalized CPU budgets.
- Witness solutions in B0 remain strictly hidden from all synthesizers during evaluation.
- If promotion gate fails, P3 scored campaign is halted and full diagnostic is reported.

## 4. Success Criteria

- **Methodological:** Recover coupled improvements that G9–G12 controls fail to recover under comparable CPU.
- **Competitive:** Reduce >= 1 physical instruction on eligible scored puzzles, verified by official and independent replay.
- **Operational:** Complete reproducible experiments with 0 regressions and SHA-256 manifest.
