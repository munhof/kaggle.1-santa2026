# G6-B Protocol — Joint Frontier and Arithmetic Circuit Synthesis

## Hypothesis
A rigidly fixed frontier (`F_fixed`) prevents removing costly incumbent producers that could be replaced by a globally cheaper arithmetic circuit (`(F*, G*) = JointOptimize(T, S, G_0)`).

## Fundamental Cost Rule
No frontier value is free. Its cost includes every producer required to compute it from the puzzle's starting values, except producers already selected and counted in the complete global DAG. Shared producers are never double-counted.

## Cohorts and Baselines
- **Practice (`calibration20`)**: 20 frozen IDs (subset baseline: 2,612; full 200-puzzle portfolio baseline: 31,325 from `cycle_g6a_7wdnoib5/validator/final/practice_best.csv`).
- **Scored (S1 eligible)**: 97 frozen eligible IDs (baseline: 12,372; 36 `tkm2261` IDs strictly excluded, including `scored_0223`, `scored_0287`, `scored_0369`).

## Preliminary Experiment
Recheck the 11 `TIME_LIMIT` scored models from G6-A C3 using identical frozen banks, rules, MILP formulation, and strict cutoff `L - 1`, at 15s and (if still inconclusive) 30s per model.

## Experimental Arms (Matched CPU Budgets)
- **B0**: G6-A fixed frontier control (`F0`).
- **B1**: Selective removal of 1–2 costly frontier anchors (`F1`), synthesizing both region targets and any freed anchor dependencies.
- **B2**: Substitution of frontier anchors by new shared hubs (`F2` + A2 hub synthesis).
- **B3**: Iterative frontier–synthesis–MILP optimization (`G_k -> AnalyzeCost -> Generate -> MILP -> G_{k+1}`).
- **B4**: Combined `B1 + B2 + B3` with matched per-puzzle CPU budget.

## Validation & Promotion
Every candidate DAG must pass exact arithmetic, value_limit, acyclicity, and full target coverage checks. Physical improvements require compilation via S0/S1/S3/S4 and independent replay via `validate()` and `validate_submission.py`.
