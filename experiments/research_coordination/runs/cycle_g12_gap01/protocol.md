# G12 — Frontier-Gap Guided Search · Protocol

**Run ID:** `cycle_g12_gap01`
**Directory:** `experiments/research_coordination/runs/cycle_g12_gap01/`

## 1. Frozen Baselines & Provenance
- **Practice (200 puzzles):** `practice_puzzles.csv` — baseline `cycle_g11_macro01/portfolios/practice.csv` (**31,323 instructions**, 200/200 valid).
- **Scored eligible (97 puzzles):** `cycle_43zo97pl/scored_eligible_puzzles.csv` — baseline `cycle_g11_macro01/portfolios/scored.csv` (**12,372 instructions**, 97/97 valid).
- **Scored historical reference:** `128,182` instructions (`reports/public_frontier_128182/submission.csv`, read-only).
- **Provenance:** 36 `tkm2261` IDs strictly excluded (0 overlap). No runs on all 1,000 scored puzzles; no Kaggle submissions.

## 2. Experimental Plan
- **E0 (Audit):** Verify repo, baselines, hardware, and G11/G10/G9/G8 artifacts.
- **E1 (Frontier Gap Analysis — A1):** Measure structural gap ($\Delta_D$) and physical gap ($\Delta_L$), DAG depth, shared/private producers, toolkit cost, overlap, and spill across G11 E2, G9-improved practice, and scored eligible cohorts.
- **E2 (Small-Gap Benchmark — A2):** Build 20 clean 1–10 instruction structural degradations on optimized practice programs (zero dead ops, zero scheduling-only waste), run G10 control, freeze disjoint `dev`/`calibration`/`holdout` splits with hidden witnesses, and compare G10, G11 Macro, G11 Bidirectional, G12 Guided, and G12 Guided+M2 under equal CPU budgets. Promote to E3 scored only if G12 beats controls or shows clear efficiency advantage.
- **E3 (Scored Eligible):** Stratified evaluation of 16–20 eligible scored puzzles across predicted families using T1 (2 s) -> T2 (10 s) progressive budgets (T4 300 s disabled by default). Expand progressively only on structural/physical improvements or measurable near-frontier progress.
- **E4 (Ablations):** Compare `unguided`, `cost_guided`, `reuse_guided`, `combined_guided`, and `combined_guided+M2` under matched CPU on the E2 holdout split.

## 3. Resource Budget & Validation
- Hardware: 16 CPUs, 6.3 GiB RAM available.
- Global CPU cap: 600 s (validation reserve: 60 s).
- Tiered budgets per puzzle: T1 = 2 s, T2 = 10 s, T3 = 60 s (selective only), T4 = 300 s (off).
- Every physical candidate compiled via S0/S1/S3/S4 and independently verified via A5 + `validate_submission.py`.
