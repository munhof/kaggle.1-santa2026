# Competitive Solver v2.1 — Contract Selection & Budget Scaling Protocol

## 1. Frozen Baselines & Provenance (E0)

- **Historical scored reference:** `128,182` instructions (`reports/public_frontier_128182/submission.csv`, immutable).
- **Scored eligible baseline (97/97 valid):** `12,372` instructions (`experiments/competitive_solver/runs/campaign_v1/portfolios/scored.csv`, identical to `campaign_v2/portfolios/scored.csv`; puzzles in `experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv`).
- **Practice baseline (200/200 valid):** `31,323` instructions (`experiments/competitive_solver/runs/campaign_v1/portfolios/practice.csv`).
- **Provenance exclusion:** All 36 `tkm2261` IDs in `reports/public_frontier_128182/sources.csv` are excluded (`scored_0223`, `scored_0287`, `scored_0369` absent from eligible 97).
- **Scope:** Strictly 97 eligible scored puzzles. No runs on all 1,000 scored puzzles. No Kaggle submissions.

## 2. Reused Engine (No New Synthesizer)

- Reuses the exact Competitive Solver v2 engine without introducing new arithmetic synthesizers:
  - `coupled_miner.py` (A1 region mining)
  - `boundary_optimizer.py` (flexible boundary variants: `flex_anchors`, `flex_backward_pull`, `flex_forward_pull`, `flex_combined`)
  - `coupled_synthesizer.py` (`synthesize_coupled`, hybrid MITM + G9 exact C++ + multi-output beam)
  - `coupled_integrator.py` (grafting, M2 MILP recombination, S0/S1/S3/S4 physical compilation)
  - `validator/validate_coupled.py` & `validate_submission.py` (independent replay validation)

## 3. Epistemology of Solver Statuses

- **`UNSAT` (certified regional):** Retained ONLY when produced by an exact proof over the full contract representation:
  - `regional_exact_bound` (`min_lb > max_ops` or empty inputs)
  - `regional_exact_forced_closure` (exact 1-step monotone closure theorem when `slack == 0`)
  - `regional_exact_g9` (G9 exact C++ branch-and-bound complete search with safe prunings)
- **`UNKNOWN`:** Heuristic search (MITM/beam) exhausted without exact completeness proof. Any heuristic exhaustion is strictly classified as `UNKNOWN`, never `UNSAT`.
- **`TIME_LIMIT`:** CPU budget exhausted before search completion.
- Regional `UNSAT` NEVER implies global optimality of the puzzle.

## 4. Hardware, Seeds & Frozen CPU Budget

- **Detected hardware:** AMD Ryzen 7 8845HS (8 cores / 16 threads, x86_64), 13 GiB RAM (~5.6 GiB available).
- **Concurrency:** Single-process sequential execution for all timed stages so CPU accounting (`process_time() + RUSAGE_CHILDREN`) is exact and free of contention.
- **Frozen random seed:** `20261129` (used for R0 stratified sampling, R4 CV splits, exploration fraction, and synthesizer tie-breaking).
- **Global CPU Budget Cap: `1200.0 s` CPU total** (global cap prevails over individual stage limits):

| Stage | Description | Budget Cap (CPU s) |
|---|---|---:|
| E0 | Audit & Contract Universe Preparation (A1 + A2) | 100.0 s |
| E1 | Ranking Pilot (R0–R4 comparable cohort @ T0=0.25s) | 150.0 s |
| E2 | Coverage Scaling (progressive unique contracts @ T0=0.25s, stratified across 97 puzzles) | 550.0 s |
| E3 | Budget Scaling (frozen cohort across T0=0.25s, T1=1.0s, T2=5.0s, T3=20.0s) | 300.0 s |
| E4/A5 | M2 Integration, Physical Compilation, Portfolio & Independent Validation | 100.0 s |
| **Total** | **Global Hard Cap** | **1200.0 s** |

## 5. Budget Tiers & Promotion Policy

- `T0 = 0.25 s`, `T1 = 1.0 s`, `T2 = 5.0 s`, `T3 = 20.0 s` CPU per contract.
- Exact deduplication cache: identical `(contract_id, search_method, budget_tier)` executions are never repeated; cached outcomes are attributed to every ranking policy that selected the contract.
- Real resumption tracking: G9 exact checkpoints (`checkpoint_id`, `min_steps`, `contract_sha256`) are persisted; restarted searches are explicitly flagged `resumed_from_checkpoint: false`.
- Promotion to higher tiers prioritizes verifiable partial structural progress, novel producers, tightened lower bounds (`lower_bound > min_lb`), and high ranking score, plus a 15% random exploration slice — never promoting solely on `TIME_LIMIT`.

## 6. Acceptance & Success Criteria

- **Competitive:** `ScoreGain = L_incumbent - L_best_valid > 0` on at least 1 eligible scored puzzle, verified by independent replay (`validate_submission.py` + `validate_coupled.py`).
- **Operational:** Reproducibly evaluate a strictly larger unique contract set than v2 (727 unique) across all 97 eligible puzzles with 0 regressions and lossless JSONL resumption.
- **Scientific:** Fairly compare R0–R4 rankings, coverage scaling curves, and T0–T3 budget scaling curves without retrospective attribution or unsubstantiated superiority claims.
