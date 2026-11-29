# Competitive Solver v2.1 — Contract Selection & Budget Scaling Report

## 1. Executive Summary & Direct Answer to the Central Research Question

**Central Question:** *Can the existing coupled engine (Competitive Solver v2) achieve valid scored physical improvements by expanding coverage, prioritizing better contracts, and allocating more CPU to promising searches?*

**Direct Empirical Verdict:** **No — under the existing v2 coupled engine, expanding coverage by 13.75× (to 10,000 unique contracts across 96/97 eligible scored puzzles), testing 5 orthogonal contract rankings (`R0`–`R4`), and scaling per-contract CPU by 80× (`0.25s → 20.0s` with real G9 checkpoint continuation) produced `0` structural and `0` physical instructions saved (`ScoreGain = 0`).**

Crucially, v2.1 **isolates the exact cause** among the four hypotheses:

| Hypothesis | Verdict | Quantified Evidence |
|---|---|---|
| **1. Poor contract selection** | **Ruled out** | 5 orthogonal rankings (`R0` random stratified, `R1` structural, `R2` algebraic, `R3` private-cost, `R4` learned on B0 with 5-fold GroupKFold OOF ROC-AUC `0.7346`) evaluated `1,111` unique pilot contracts in E1 and `10,000` unique contracts in E2; all yielded `0 SAT`. |
| **2. Insufficient coverage** | **Ruled out** | Scaled from v2's `727` unique contracts (`16/97` puzzles) to **`10,000 / 10,585` unique contracts (94.47% of the bank) across `96/97` puzzles** (`1` `tiny` puzzle has 0 coupled pairs). Every milestone (`1,000 → 2,000 → 5,000 → 7,500 → 10,000`) remained at `0` improvements. |
| **3. Insufficient CPU per contract** | **Ruled out (for v2's search space)** | Scaling a frozen 36-contract non-`UNSAT` cohort across `T0 (0.25s) → T1 (1s) → T2 (5s) → T3 (20s)` with real G9 checkpoint resumption resolved **32/32 (100%)** of tested G9 `TIME_LIMIT` contracts into **mathematically certified regional `UNSAT`** (`14` at T1, `14` at T2, `4` at T3), while **4/4** non-G9 `UNKNOWN` contracts terminated early in `< 0.2s` regardless of the 20s budget. |
| **4. Real limitations of the implemented search space** | **Confirmed (two distinct mechanisms)** | **(a) Local tightness:** `5,981 / 10,000` (59.81%) unique contracts are mathematically certified regional `UNSAT` (and 100% of tested G9 `TIME_LIMIT` contracts converged to `UNSAT` under higher budget). **(b) Fixed-width heuristic saturation:** `2,682 / 10,000` (26.82%) larger/higher-slack cuts returned `UNKNOWN` (`mitm+beam`) in `< 0.2s` because v2's MITM/beam branching caps do not scale with `budget_s`. These `2,682` open cuts are **not** proven optimal. |

### Success Criteria Verdict (Sections 20–22)

| Criterion | Status | Evidence |
|---|---|---|
| **Competitive (Section 20)** | **NOT ACHIEVED (`0` physical saved)** | Scored eligible portfolio remains **`12,372` instructions (97/97 valid, 0 regressions)**; practice preserved at **`31,323` (200/200 valid)**. Historical frontier **`128,182`** untouched. |
| **Operational (Section 21)** | **ACHIEVED** | Evaluated **`10,000` unique contracts** (`13.75×` v2's `727`) across **`96/97` puzzles** in **`346.20s` total CPU** (`28.9%` of the `1,200s` global cap), with `0` duplicate `(contract_id, budget_tier)` runs, `0` unverified `UNSAT`, lossless JSONL resumption, `64/64` passing unit tests, and full A5 + `validate_submission.py` verification. |
| **Scientific (Section 22)** | **ACHIEVED** | Decisively separated coverage, selection, budget, exact regional optimality, and fixed-width heuristic saturation without claiming unsubstantiated ranking superiority under zero improvements. |

---

## 2. E0 — Audit of Competitive Solver v2 & Baselines

Full audit recorded in `agents/e0_audit.json`:
- **Baselines verified:** Historical scored `128,182` (immutable); scored eligible `12,372` (`97/97` valid); practice `31,323` (`200/200` valid).
- **Provenance verified:** All `36` `tkm2261` IDs in `reports/public_frontier_128182/sources.csv` excluded (`0` overlap with eligible 97; `scored_0223`, `scored_0287`, `scored_0369` absent).
- **v2 contract log audit (`campaign_v2/coupled_synthesis/contracts_eval.jsonl`):**
  - `893` logged rows across `16/97` puzzles (`81` puzzles untouched), containing **`166` duplicate evaluations** (`727` unique `contract_id`s).
  - **UNSAT audit:** All `487` raw `UNSAT` rows (`409` unique) came from exact regional proofs (`45` exact lower bound `slack < 0`, `88` exact forced closure `slack == 0`, `354` G9 exact C++ branch-and-bound). **`0` `UNSAT` rows required reclassification to `UNKNOWN`.**
  - **Checkpoints:** `0` checkpoints were persisted by v2.
  - **CPU audit:** `26.2764s` total (`19.5609s` pure synthesis + `6.7155s` mining/flex/overhead).

---

## 3. A1 — Contract Universe & Coverage

Built by `v21_contracts.py` (`contracts/contract_bank.jsonl`, `contracts/coverage_report.json`):
- **Enumerated unions:** `2,666,566` across `97` eligible scored puzzles.
- **Frozen deduplicated bank:** **`10,585` unique contracts** across **`96/97` puzzles** (`1` `tiny` puzzle has `0` coupled region pairs; `0` duplicate IDs).
- **Strict contract identity:** SHA-256 over `[puzzle_id, live_contract_recipes, sorted_inputs, external_consumers, sorted_outputs, boundary_type, expansion_semantics]`, guaranteeing contracts with different boundary constraints are never merged.
- **v2 provenance recovery:** `756` bank entries matched v2 evaluations, including **`419` certified regional `UNSAT`** reused without redundant CPU spend.
- **Preparation CPU:** `42.33s` (within `100s` E0 cap).

---

## 4. A2 & E1 — Contract Ranking & Pilot Comparison (`T0 = 0.25s`)

Implemented in `v21_ranking.py` (`ranking/scores.jsonl`, `ranking/comparisons.json`, `ranking/stability_report.json`, `ranking/e1_pilot_summary.json`):
- **R4 Learned Ranking Validation:** Trained via L2-regularized logistic regression on B0 benchmark contracts (`93` contracts, `14` positives across `16` distinct B0 cases) using strictly domain-invariant, puzzle-normalized features and 5-fold **GroupKFold by original B0 `case_id`** (zero puzzle leakage). Achieved **OOF ROC-AUC = `0.73463`** (fold AUCs: `0.633, 0.852, 0.825, 1.000, 0.950`). Feature domain-shift audit noted `mult_private_ratio` shift (`0.49` B0 vs `0.23` scored), confirming B0 has denser multiplicative private chains than scored incumbents.
- **E1 Controlled Pilot (`240` stratified contracts/ranking, `1,111` unique in union, `29.32s` CPU, `0` duplicate evaluations):**

| Ranking | Cohort Eval | Unique-Only | Puzzles | Cached v2 UNSAT | UNSAT (Exact) | UNKNOWN (Heur) | TIME_LIMIT | LB Tightened | Struct / Phys Saved | Attributed CPU (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **R0** (Random strat.) | 240 | 212 | 96 | 7 | 149 | 66 | 25 | 136 | 0 / 0 | 5.55 |
| **R1** (Structural) | 240 | 175 | 96 | 13 | 191 | 23 | 26 | 150 | 0 / 0 | 4.64 |
| **R2** (Algebraic) | 240 | 188 | 96 | 8 | 205 | 18 | 17 | 127 | 0 / 0 | 3.35 |
| **R3** (Private-cost) | 240 | 225 | 96 | 3 | 51 | 122 | 67 | 118 | 0 / 0 | 14.45 |
| **R4** (Learned B0) | 240 | 230 | 96 | 8 | 83 | 156 | 1 | 81 | 0 / 0 | 2.79 |

*Epistemological note:* Because all 5 rankings yielded `0` physical and `0` structural savings, **no competitive superiority is claimed** among `R0`–`R4`. Methodologically, `R3` and `R4` provided the highest diversity (`225` and `230` unique-only selections) and avoided trivial `regional_exact_bound` cuts (`0` for `R3`, `3` for `R4`, vs `95` for `R2` and `67` for `R1`).

---

## 5. E2 — Coverage Scaling (`T0 = 0.25s`, Stratified Across 96/97 Puzzles)

Full curve in `coverage/e2_coverage_scaling.json`:

| Milestone | Unique Contracts | Bank Coverage | Puzzles | Best Physical Cost | Physical Saved | Cumulative CPU (s) | UNSAT | UNKNOWN | TIME_LIMIT |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| E1 end / E2 start | 1,111 | 10.50% | 96/97 | 12,372 | 0 | 72.39 | 613 | 369 | 129 |
| Milestone 2,000 | 2,000 | 18.89% | 96/97 | 12,372 | 0 | 95.18 | 1,116 | 647 | 237 |
| Milestone 3,000 | 3,000 | 28.34% | 96/97 | 12,372 | 0 | 120.67 | 1,701 | 943 | 356 |
| Milestone 4,000 | 4,000 | 37.79% | 96/97 | 12,372 | 0 | 146.66 | 2,285 | 1,232 | 483 |
| Milestone 5,000 | 5,000 | 47.24% | 96/97 | 12,372 | 0 | 172.87 | 2,865 | 1,514 | 621 |
| Milestone 7,500 | 7,500 | 70.85% | 96/97 | 12,372 | 0 | 239.02 | 4,353 | 2,180 | 967 |
| **Milestone 10,000** | **10,000** | **94.47%** | **96/97** | **12,372** | **0** | **308.87** | **5,949** | **2,682** | **1,369** |

---

## 6. E3 — Budget Scaling (`T0 → T1 → T2 → T3`)

Frozen cohort of `36` non-`UNSAT` contracts across `32` puzzles (`31` priority + `5` random exploration = `13.9%`), tracked in `budget_scaling/e3_budget_scaling.json`:

| Tier | Budget / Contract | Evaluated | Resumed (Real G9 Ckpt) | Restarted / Cached | UNSAT Certified | TIME_LIMIT | UNKNOWN | LB Tightened | New SAT | Tier CPU (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **T0** | 0.25 s | 36 | 0 | 36 (cached) | 0 | 32 | 4 | 0 | 0 | 0.00 |
| **T1** | 1.00 s | 30 | 30 | 0 | **14** | 16 | 0 | **14** | 0 | 8.93 |
| **T2** | 5.00 s | 18 | 18 | 0 | **14** | 4 | 0 | **14** | 0 | 16.78 |
| **T3** | 20.00 s | 8 | 4 | 4 | **4** | 0 | 4 | **4** | 0 | 11.58 |

**Key E3 Finding:** Increasing CPU by 80× (`0.25s → 20.0s`) **did** produce measurable mathematical progress — tightening lower bounds and certifying **`32/32` (100%)** of tested G9 `TIME_LIMIT` contracts as regional `UNSAT` — but produced **`0` new `SAT` candidates**. Meanwhile, `4/4` non-G9 `UNKNOWN` contracts (`mitm+beam`) finished in `< 0.2s` even at `T3 = 20.0s` without expanding their fixed-width heuristic search.

---

## 7. Aggregate Telemetry by Engine, Boundary Type & Family

### By Search Engine & Proof Scope (`10,056` total evaluation rows, `10,000` unique contracts)

| Search Method | Solver Status | Proof Scope | Count |
|---|---|---|---:|
| `bound` | `UNSAT` | `regional_exact_bound` | 1,261 |
| `mitm` | `UNSAT` | `regional_exact_forced_closure` | 800 |
| `mitm+exact` | `UNSAT` | `regional_exact_g9` | 3,515 |
| `v2_cached_exact` | `UNSAT` | `regional_exact_*` (`45` bound, `77` closure, `283` g9) | 405 |
| `mitm+exact+beam` | `TIME_LIMIT` | `incomplete_time_limit` | 1,389 |
| `mitm+beam` | `UNKNOWN` | `heuristic_exhausted` | 2,686 |

### By Boundary Type (`10,056` evaluation rows)

| Boundary Type | Evaluations | SAT | UNSAT | UNKNOWN | TIME_LIMIT |
|---|---:|---:|---:|---:|---:|
| `fixed` | 4,087 | 0 | 3,378 | 124 | 585 |
| `flex_anchors` | 2,459 | 0 | 1,243 | 1,174 | 42 |
| `flex_forward_pull` | 1,384 | 0 | 521 | 469 | 394 |
| `flex_backward_pull` | 1,299 | 0 | 701 | 243 | 355 |
| `flex_combined` | 827 | 0 | 138 | 676 | 13 |

### By Predicted Family (`10,000` unique contracts)

| Predicted Family | Puzzles | Unique Eval | SAT | UNSAT | UNKNOWN | TIME_LIMIT | Saved | CPU (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `shared` | 26 | 2,869 | 0 | 1,269 | 1,031 | 569 | 0 | 126.90 |
| `independent` | 25 | 2,467 | 0 | 2,002 | 350 | 115 | 0 | 31.75 |
| `multiplicative` | 23 | 2,465 | 0 | 1,303 | 764 | 398 | 0 | 78.87 |
| `mixed` | 20 | 2,150 | 0 | 1,358 | 537 | 255 | 0 | 66.26 |
| `tiny` | 2 | 49 | 0 | 49 | 0 | 0 | 0 | 0.12 |

---

## 8. CPU Accounting, E4/A5 Validation & Reproducibility

- **CPU Accounting (Hard Cap `1200.0s`):**
  - `E0` (Audit + A1 + A2): `43.07s` / `100.0s`
  - `E1` (Ranking Pilot): `29.32s` / `150.0s`
  - `E2` (Coverage Scaling to 10,000 unique): `236.48s` / `550.0s`
  - `E3` (Budget Scaling T0–T3): `37.33s` / `300.0s`
  - `E4` (M2 + Consolidation): `0.004s` / `100.0s` (`0` SAT candidates to feed M2)
  - **Total CPU:** **`346.20s` / `1200.0s`** (`0.0301s` synthesis CPU / unique contract; `0.0` physical saved / CPU hour).
- **A5 Independent Audit (`validator/a5_audit_report.json`):** `valid = true`, `0` errors, `0` warnings, `0` duplicate `(contract_id, budget_tier)` pairs, `0` unverified `UNSAT` statuses.
- **Official Replay Verification:**
  - `validate_submission.py experiments/competitive_solver/runs/campaign_v21/portfolios/scored.csv --puzzles experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv` → **97 valid, 12,372 instructions**.
  - `validate_submission.py experiments/competitive_solver/runs/campaign_v21/portfolios/practice.csv --puzzles practice_puzzles.csv` → **200 valid, 31,323 instructions**.
- **Unit Tests:** `64/64` passing (`40` in `experiments/competitive_solver/tests/`, `24` in `experiments/competitive_solver/validator/`).
- **Reproduction Commands:**
  1. `python3 -m experiments.competitive_solver.v21_contracts`
  2. `python3 -m experiments.competitive_solver.v21_ranking`
  3. `python3 -m experiments.competitive_solver.campaign_v21 --stage all`
  4. `python3 -m experiments.competitive_solver.v21_validator`
