# Competitive Solver v2 — Coupled Circuit Superoptimization Report

## 1. Executive Summary & Success Criteria Verdict

| Criterion | Status | Evidence |
|---|---|---|
| **Methodological success (Section 21)** | **ACHIEVED** | On the independently audited B0 benchmark (20 cases, 32 available physical instructions across dev/cal/holdout), `Coupled_flex_M2` recovered **23/32 instructions (71.9%)** in `0.303s` CPU vs best control `G11_macro` at **14/32 (43.8%)** (`0.368s`), `G12_guided` at **9/32**, `G9_regional` at **4/32**, and `G10_scaffold` at **0/32**. On the unseen **holdout** split (8 cases, 13 instructions), `Coupled_flex_M2` recovered **7/13** vs best control **5/13** (`G11_macro`) and **0/13** (`G9`/`G10`). |
| **Competitive success (Section 22)** | **NOT ACHIEVED (0 physical instructions saved)** | Across 16 stratified eligible scored puzzles (Stage 1 @ 2.0s CPU) plus a controlled 4-puzzle intensification probe (@ 10.0s CPU) — 20 evaluations, `26.28s` CPU, 893 coupled contracts evaluated — **0 structural and 0 physical instructions** were saved. Final scored eligible portfolio remains **12,372 instructions (97/97 valid)**; practice preserved at **31,323 instructions (200/200 valid)**. |
| **Operational success (Section 23)** | **ACHIEVED** | All 5 multi-agent modules (`A1–A5`) implemented and verified (**58/58 unit tests passing**); zero regressions; zero provenance violations (`tkm2261` excluded); full official + independent replay validation; SHA-256 manifest recorded. |

**Direct answer to the central research question:** Under the tested coupled superoptimization budget (up to union size 12, 893 coupled contracts across fixed and flexible boundaries, plus M2 recombination), coupled substitutions **do** unlock substantial savings on circuits with multi-region hub/anchor coupling (B0: +64% instructions over best G9–G12 control), **but did not reduce physical cost on the evaluated eligible scored incumbents**. Notably, **487/893 (54.5%)** evaluated scored contracts were mathematically certified `UNSAT` within their boundary, while **406/893 (45.5%)** ended in `UNKNOWN` (271) or `TIME_LIMIT` (135) — meaning local optimality is proven on over half of the evaluated coupled cuts, while larger/higher-slack cuts remain open (not proven optimal).

---

## 2. P0 — Baseline & Infrastructure Audit

- **Practice baseline:** `31,323` instructions, 200/200 valid (`campaign_v1/portfolios/practice.csv`).
- **Scored eligible baseline:** `12,372` instructions, 97/97 valid (`campaign_v1/portfolios/scored.csv`; `scored_0223`, `scored_0287`, `scored_0369` excluded; all 36 `tkm2261` IDs excluded).
- **Historical scored reference:** `128,182` (untouched).
- **Hardware:** 16 CPU cores (Linux x86_64), 13 GiB RAM; `scipy 1.18.1` available for G8 M2 MILP.
- **Reused engines (no copied global generators):** G9 exact C++ regional solver (`cycle_g9_regional01`), G10 DAG/convexity utilities (`cycle_g10_scaffold01`), G11 Macro/Bidirectional controls (`cycle_g11_macro01`), G12 `clean_and_verify_dag` + `recombine_and_compile` / G8 M2 MILP (`cycle_g12_gap01`), S0/S1/S3 (`select_schedule`), S4 (`s4_compile`), and independent validator (`validate_candidate.py`).

---

## 3. Multi-Agent Architecture (A1–A5)

- **A1 — Coupled Region Miner (`experiments/competitive_solver/coupled_miner.py`, 6/6 tests):** Enumerates convex coupled region pairs across 5 coupling classes (`shared_hub`, `hub_connected`, `related_outputs`, `shared_predecessors`, `private_product`), deduplicates by union node set, computes exact union cost (never double-counting overlap), and ranks by private producer elimination potential and low input count.
- **A2 — Coupled Arithmetic Synthesizer (`experiments/competitive_solver/coupled_synthesizer.py`, 12/12 tests):** Multi-output hybrid engine combining 1-step/2-step shared-hub Meet-in-the-Middle, lower-bound-pruned multi-output beam search (emitting up to 8 distinct paths for M2), and G9 exact C++ branch-and-bound when `len(inputs) <= 10`, `max_ops <= 10`, and `slack <= 3`. Strictly separates proven `UNSAT` from `TIME_LIMIT`/`UNKNOWN`.
- **A3 — Flexible Boundary & Hub Optimizer (`experiments/competitive_solver/boundary_optimizer.py`, 9/9 tests):** Generates convexity-verified boundary expansions that genuinely alter the synthesis space: `flex_anchors` (zero-cost available non-descendant anchor injection), `flex_backward_pull` (pulling private input producers into the union), `flex_forward_pull` (absorbing 1–2 external consumers to unfreeze non-target hubs), and `flex_combined`.
- **A4 — Global Integration & Physical Optimization (`experiments/competitive_solver/coupled_integrator.py`, 5/5 tests):** Validates and grafts replacements onto the surviving DAG, prunes dead producers, canonicalizes and hashes via G12, filters novel/improving DAGs for M2 MILP recombination, compiles via S0/S1/S3/S4, and enforces strict non-regression.
- **A5 — Independent Validator & Benchmark Auditor (`experiments/competitive_solver/validator/validate_coupled.py`, 19/19 tests):** Independently audits coupled contracts (union cost, convexity, completeness), coupled replacements (exact arithmetic, no free constants, acyclicity, dual replay), B0 benchmark cases (zero dead instructions, strict structural & physical gap 1–5), and provenance/portfolio non-regression.

---

## 4. P1 & P2 — B0 Coupled Benchmark & Control Comparison

All 20 B0 cases (6 development, 6 calibration, 8 holdout; 32 total available physical instructions; 0 dead instructions in incumbents) passed independent A5 audit (`benchmarks/b0_audit.json`). Witness programs remained hidden from all solvers. Equalized budget: `0.5s` CPU/case.

| Method | Cases Recovered | Case Recall | Instructions Recovered | Instr Recall | Holdout Saved (of 13) | Total CPU (s) | CPU / Instr (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `G9_regional` | 4 / 20 | 20.0% | 4 / 32 | 12.5% | 0 / 13 | 0.6861 | 0.1715 |
| `G10_scaffold` | 0 / 20 | 0.0% | 0 / 32 | 0.0% | 0 / 13 | 0.3121 | — |
| `G11_macro` | 10 / 20 | 50.0% | 14 / 32 | 43.8% | 5 / 13 | 0.3681 | 0.0263 |
| `G12_guided` | 7 / 20 | 35.0% | 9 / 32 | 28.1% | 4 / 13 | 0.1894 | 0.0210 |
| `Coupled_fixed` | 1 / 20 | 5.0% | 1 / 32 | 3.1% | 0 / 13 | 0.1915 | 0.1915 |
| `Coupled_flexible` | 15 / 20 | 75.0% | 17 / 32 | 53.1% | 4 / 13 | 0.2682 | 0.0158 |
| **`Coupled_flex_M2`** | **15 / 20** | **75.0%** | **23 / 32** | **71.9%** | **7 / 13** | **0.3033** | **0.0132** |

### Key Ablation Findings on B0
1. **Flexible boundaries (`A3`) are decisive:** Expanding from `Coupled_fixed` (1/32) to `Coupled_flexible` (17/32) delivered **+16 instructions (+14 cases)** at +0.077s CPU by exposing zero-cost surviving anchors and unfreezing internal hubs.
2. **M2 recombination (`A4`) adds compounding gains:** Adding M2 on top of `Coupled_flexible` recovered **+6 additional instructions** (17 -> 23/32, and 4 -> 7/13 on holdout) by combining disjoint coupled improvements across the same circuit.
3. **Promotion gate passed:** `Coupled_flex_M2` beat all controls globally (23 vs 14) and on unseen holdout (7 vs 5), authorizing promotion to P3.

---

## 5. P3 — Scored Campaign Results (Eligible 97 Only)

- **Stage 1 (16 stratified puzzles @ 2.0s CPU):** 4 `shared`, 4 `independent`, 4 `multiplicative`, 3 `mixed`, 1 `tiny`. Result: `0` structural savings, `0` physical savings.
- **Stage 2 (81 remaining eligible puzzles):** **SKIPPED** per Section 15 rule (zero verifiable global structural or physical progress in Stage 1).
- **Controlled Intensification Probe (4 coupling-rich puzzles @ 10.0s CPU):** `scored_0938`, `scored_0569`, `scored_0493`, `scored_0812`. Result: `0` structural savings, `0` physical savings.
- **Deepening (60s):** **NOT TRIGGERED** (zero verified improvements). No 300s runs executed.

### Aggregate P3 Telemetry (Section 18)
- **Evaluations:** 20 (16 unique scored puzzles), total CPU: `26.2764s`.
- **Contracts enumerated:** `509,025` | **Unique unions:** `55,854` | **Contracts evaluated:** `893` (`1.60%` of unique unions).
- **Solver status breakdown (strict epistemology):**
  - `UNSAT` (mathematically certified within contract boundary): **487** (`54.5%`)
  - `UNKNOWN` (heuristic beam/MITM exhausted without exact proof): **271** (`30.3%`)
  - `TIME_LIMIT`: **135** (`15.1%`)
  - `SAT`: **0**

| Boundary Type | Evaluated | SAT | UNSAT | TIME_LIMIT | UNKNOWN | Global Improved |
|---|---:|---:|---:|---:|---:|---:|
| `fixed` | 244 | 0 | 176 | 52 | 16 | 0 |
| `flex_anchors` | 277 | 0 | 149 | 11 | 117 | 0 |
| `flex_forward_pull` | 152 | 0 | 66 | 41 | 45 | 0 |
| `flex_backward_pull` | 129 | 0 | 77 | 25 | 27 | 0 |
| `flex_combined` | 91 | 0 | 19 | 6 | 66 | 0 |

| Predicted Family | Unique Puzzles | Evaluations | Contracts Evaluated | Structural Saved | Physical Saved | CPU (s) |
|---|---:|---:|---:|---:|---:|---:|
| `shared` | 4 | 6 | 289 | 0 | 0 | 11.3707 |
| `multiplicative` | 4 | 5 | 237 | 0 | 0 | 7.3321 |
| `mixed` | 3 | 4 | 206 | 0 | 0 | 4.6379 |
| `independent` | 4 | 4 | 161 | 0 | 0 | 2.9356 |
| `tiny` | 1 | 1 | 0 | 0 | 0 | 0.0001 |

---

## 6. P4 — Independent Validation & Reproducibility

- **Scored eligible portfolio:** `experiments/competitive_solver/runs/campaign_v2/portfolios/scored.csv` — **97/97 valid, 12,372 instructions, 0 regressions, clean provenance** (verified by `validate_submission.py`, `validate_portfolio`, and A5 `audit_provenance_and_portfolio`).
- **Practice portfolio:** `experiments/competitive_solver/runs/campaign_v2/portfolios/practice.csv` — **200/200 valid, 31,323 instructions**.
- **Unit tests:** `python3 -m unittest discover -s experiments/competitive_solver/tests` (34/34 OK) and `python3 -m unittest discover -s experiments/competitive_solver/validator` (24/24 OK).
- **Reproduction commands:**
  1. `python3 -m experiments.competitive_solver.coupled_benchmark`
  2. `python3 -m experiments.competitive_solver.campaign_v2`
  3. `python3 validate_submission.py experiments/competitive_solver/runs/campaign_v2/portfolios/scored.csv --puzzles experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv`
