# G12 Small-Gap Benchmark Report

## 1. Summary
- **Benchmark ID:** `g12_small_gap_v1`
- **Total cases:** 20 (4 per family across `independent`, `shared`, `mixed`, `multiplicative`, `tiny`)
- **Witness source:** `experiments/research_coordination/runs/cycle_g11_macro01/portfolios/practice.csv` (31,323 verified practice frontier)
- **Gap distribution:** `+1..+3`: **10** cases | `+4..+10`: **10** cases | min=1, max=10, mean=4.45
- **Disjoint splits:** `dev` (5), `calibration` (5), `holdout` (10)
- **G10 Empirical Control:** executed on **20/20** cases (`budget=0.25s/contract`, `max_contracts=25`, total CPU `1.48s`), recovered: **0/20**
- **Quality Audit:** ZERO dead instructions (`prog == live_dag` on 20/20 incumbents and 20/20 witnesses), ZERO scheduling-only waste, ZERO trivial identity detours, strict witness isolation verified.

## 2. Per-Case Breakdown

| Split | Puzzle ID | Family | Tier | Witness | Incumbent | Gap | Degradation Type | SymDiff | G10 Mined | G10 Tested | G10 Saved | G10 CPU (s) |
|---|---|---|---|---:|---:|---:|---|---:|---:|---:|---:|---:|
| dev | `practice_0186` | independent | medium | 100 | 101 | +1 | `donor_target_rederivation` | 1 | 56 | 25 | 0 | 0.07 |
| calibration | `practice_0187` | independent | hard | 186 | 192 | +6 | `hub_offset_rederivation` | 6 | 248 | 25 | 0 | 0.14 |
| holdout | `practice_0052` | independent | hard | 184 | 186 | +2 | `hub_offset_rederivation` | 2 | 881 | 25 | 0 | 0.18 |
| holdout | `practice_0069` | independent | hard | 189 | 199 | +10 | `hub_offset_rederivation` | 10 | 567 | 25 | 0 | 0.16 |
| dev | `practice_0036` | shared | hard | 115 | 118 | +3 | `hub_unshare_rederivation` | 3 | 29 | 25 | 0 | 0.06 |
| calibration | `practice_0004` | shared | hard | 118 | 126 | +8 | `hub_unshare_rederivation` | 12 | 32 | 25 | 0 | 0.06 |
| holdout | `practice_0153` | shared | hard | 127 | 129 | +2 | `donor_target_rederivation` | 4 | 16 | 16 | 0 | 0.07 |
| holdout | `practice_0120` | shared | hard | 139 | 144 | +5 | `donor_target_rederivation` | 5 | 16 | 16 | 0 | 0.07 |
| dev | `practice_0136` | mixed | medium | 47 | 50 | +3 | `hub_offset_rederivation` | 3 | 201 | 25 | 0 | 0.04 |
| calibration | `practice_0023` | mixed | hard | 170 | 176 | +6 | `hub_offset_rederivation` | 6 | 335 | 25 | 0 | 0.13 |
| holdout | `practice_0082` | mixed | hard | 204 | 207 | +3 | `hub_offset_rederivation` | 3 | 359 | 25 | 0 | 0.16 |
| holdout | `practice_0087` | mixed | hard | 219 | 228 | +9 | `context_offset_rederivation` | 9 | 1002 | 25 | 0 | 0.21 |
| dev | `practice_0178` | multiplicative | hard | 87 | 90 | +3 | `hub_unshare_rederivation` | 5 | 3 | 3 | 0 | 0.02 |
| calibration | `practice_0170` | multiplicative | medium | 27 | 37 | +10 | `hub_unshare_rederivation` | 10 | 91 | 25 | 0 | 0.03 |
| holdout | `practice_0066` | multiplicative | hard | 98 | 100 | +2 | `donor_target_rederivation` | 2 | 0 | 0 | 0 | 0.03 |
| holdout | `practice_0156` | multiplicative | hard | 95 | 99 | +4 | `hub_unshare_rederivation` | 8 | 37 | 25 | 0 | 0.05 |
| dev | `practice_0098` | tiny | easy | 1 | 2 | +1 | `baseline_alternative_dag` | 1 | 0 | 0 | 0 | 0.00 |
| calibration | `practice_0169` | tiny | easy | 3 | 7 | +4 | `baseline_alternative_dag` | 4 | 0 | 0 | 0 | 0.00 |
| holdout | `practice_0128` | tiny | easy | 2 | 4 | +2 | `baseline_alternative_dag` | 2 | 0 | 0 | 0 | 0.00 |
| holdout | `practice_0072` | tiny | easy | 5 | 10 | +5 | `baseline_alternative_dag` | 5 | 0 | 0 | 0 | 0.00 |

## 3. Degradation Types & Structural Distance
- `baseline_alternative_dag`: 4 cases
- `context_offset_rederivation`: 1 cases
- `donor_target_rederivation`: 4 cases
- `hub_offset_rederivation`: 6 cases
- `hub_unshare_rederivation`: 5 cases

## 4. Artifact Integrity (SHA-256)
- `small_gap_inputs.json`: `eaa6a22f61e52a3287e473a4b18598051cd192d99c76d14eeb2c90f196663082` (strictly NO witness programs or lengths)
- `small_gap_witnesses_private.json`: `61396816821b12d88c2c6f4078257ebc3912d3dd56a754b0b235bb3c9ef46403`
