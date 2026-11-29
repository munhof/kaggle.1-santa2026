# G11 — Family-Aware Macro Arithmetic Synthesis · Protocol

**Run ID:** `cycle_g11_macro01`
**Directory:** `experiments/research_coordination/runs/cycle_g11_macro01/`

## 1. Frozen Baselines & Provenance
- **Practice (200 puzzles):** `practice_puzzles.csv` — baseline portfolio `cycle_g10_scaffold01/portfolios/practice.csv` (**31,323 instructions**, 200/200 valid).
- **Scored eligible (97 puzzles):** `cycle_43zo97pl/scored_eligible_puzzles.csv` — baseline portfolio `cycle_g10_scaffold01/portfolios/scored.csv` (**12,372 instructions**, 97/97 valid).
- **Scored historical reference:** `128,182` instructions (`reports/public_frontier_128182/submission.csv`, read-only).
- **Provenance exclusion:** All 36 `tkm2261` IDs in `reports/public_frontier_128182/sources.csv` are strictly excluded (0 overlap with the 97 eligible scored puzzles). No runs on all 1,000 scored puzzles; no Kaggle submissions.

## 2. Experimental Phases
- **E0 (Audit):** Verify hardware, baselines, SHA-256 manifests, and provenance.
- **E1 (Family Classification — A1):** Train & compare Dummy, Heuristic Rules, L2 Multinomial Logistic Regression, Random Forest, and Gradient Boosted Trees on the 200 practice puzzles using only `starting_values`, `targets`, `value_limit`, `registers` (and arithmetic features derived strictly from them). Stratified 5-fold CV; select model by CV only; freeze scored predictions without claiming ground-truth labels.
- **E2 (Global-Improvement Benchmark & G10 Control):** Build a frozen benchmark of valid `(incumbent_longer, witness_shorter)` pairs across families where the improvement requires a global structural change. Verify empirically by running G10 (`mine_internal_scaffolds` + `solve_contract` under frozen G10 budgets) that G10 cannot recover the improvement. Split into `dev`, `calibration`, and `holdout`; never expose witness programs to A2/A3/A4. Promote to scored only if A2 or A3 recovers non-trivial improvements that G10 misses under comparable CPU.
- **E3 (Scored Eligible Evaluation):** Start with a stratified pilot of 16 eligible scored IDs spanning predicted families, uncertainty levels, and incumbent cost structures. Expand progressively to remaining eligible scored IDs only if structural or physical improvements emerge (or analyze progress curve first).
- **E4 (Ablation):** Compare family-blind vs family-aware dispatch, macro-only vs bidirectional-only vs macro+bidirectional under matched CPU budgets.

## 3. Resource Budget & Validation
- Hardware: 16 CPUs, ~6.1 GiB RAM available.
- Global CPU cap: 600 s (validation reserve: 60 s).
- Heavy CPU benchmarks run sequentially (`workers_max_parallel_cpu = 1`).
- Every physical candidate is compiled (S0/S1/S3/S4) and independently validated with `validate()` and `validate_submission.py`.
