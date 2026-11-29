# G12 E1 — Frontier Gap Analysis Report

**Experiment:** `G12_E1_frontier_gap_analysis`  
**Script:** [`analyze_frontier_gap.py`](file:///home/munhof/Escritorio/proyectos/competencias/kaggle/santa-2026/experiments/research_coordination/runs/cycle_g12_gap01/gap_analysis/analyze_frontier_gap.py)  
**Data:** [`gap_analysis_records.jsonl`](file:///home/munhof/Escritorio/proyectos/competencias/kaggle/santa-2026/experiments/research_coordination/runs/cycle_g12_gap01/gap_analysis/gap_analysis_records.jsonl) (144 records), [`gap_summary.json`](file:///home/munhof/Escritorio/proyectos/competencias/kaggle/santa-2026/experiments/research_coordination/runs/cycle_g12_gap01/gap_analysis/gap_summary.json)  
**Budget:** 0.4s per synthesizer (G11 A2 `synthesize_macro` + G11 A3 `synthesize_bidirectional`), compiled strictly via `select_schedule` (S0/S1/S3, no fallback to `original`).  
**Provenance:** Cohort 3 audited against `tkm2261` (0 excluded IDs; 18/18 clean eligible scored pilot puzzles).

---

## 1. Executive Summary

G11 ab-initio synthesizers (A2 macro + A3 bidirectional C++20) recover massive synthetic gaps against **degraded** incumbents (Cohort 1: **100% $\Delta_D \le 0$**, median $\Delta_D = -209.5$), yet completely miss **optimized frontier** programs (Cohorts 2 & 3):

- **0.0% of frontier puzzles fall in the `+1..+3` near-miss bucket** (both $\Delta_D$ and $\Delta_L$).
- Across all **23 non-tiny frontier puzzles** (8 practice + 15 scored), **0/23** achieve $\Delta_D \le 0$, **0/23** are within `+1..+3`, only **2/23** (8.7%, both medium practice puzzles) are within `+4..+10`, and **21/23 (91.3%)** are at **`> +10`**, with median $\Delta_D = +29$, mean $\Delta_D = +63.3$, and median cost ratio **$1.55\times$** incumbent DAG cost.
- Every single candidate compiled cleanly via `select_schedule` (**144/144 valid physical programs, 0 compilation failures**), confirming that the bottleneck is overwhelmingly **structural ($\Delta_D$)** rather than physical compilation — except on hard `independent` puzzles where base-expansion DAGs incur **+90 to +103 spill instructions**.

---

## 2. Gap Distribution by Cohort (`best_A2_A3`)

| Cohort | Puzzles | $\Delta_D$ min / med / max | $\Delta_L$ min / med / max | $\le 0$ | `+1..+3` | `+4..+10` | `> +10` | Median $D_{cand}/D_{inc}$ |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Cohort 1 — E2 vs Degraded** | 20 | -820 / -209.5 / -1 | -770 / -209.5 / -1 | **100.0%** | 0.0% | 0.0% | 0.0% | 0.469× |
| *Cohort 1 — E2 vs Witness (Frontier)* | *20* | *0 / +45.5 / +119* | *0 / +45.5 / +199* | *20.0%* | *0.0%* | *5.0%* | *75.0%* | — |
| **Cohort 2 — Practice Frontier (31,323)** | 10 | 0 / +14.0 / +182 | 0 / +14.0 / +260 | 20.0% | 0.0% | 20.0% | 60.0% | 1.324× |
| **Cohort 3 — Scored Pilot (12,372)** | 18 | 0 / +24.5 / +179 | 0 / +24.5 / +270 | 16.7% | 0.0% | 0.0% | 83.3% | 1.584× |
| **Combined Frontier (C2 + C3)** | **28** | **0 / +20.5 / +182** | **0 / +20.5 / +270** | **17.9%** | **0.0%** | **7.1%** | **75.0%** | **1.545×** |

*Note: All `<= 0` cases in Cohort 1 vs Witness (4/20), Cohort 2 (2/10), and Cohort 3 (3/18) are exclusively `tiny` puzzles ($\Delta_D = \Delta_L = 0$). On G9-improved practice puzzles, `practice_0143` (shared/hard) has $\Delta_D = \Delta_L = +92$ (227 vs 135) and `practice_0087` (mixed/hard) has $\Delta_D = \Delta_L = +182$ (401 vs 219).*

### Breakdown by Method & Family (Combined Frontier C2 + C3, 28 puzzles)

| Slice | n | $\Delta_D$ min / med / max | $\Delta_L$ min / med / max | $\le 0$ | `+1..+3` | `+4..+10` | `> +10` | Med $D_{cand}/D_{inc}$ |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Method: A2_macro** | 28 | 0 / +33.0 / +182 | 0 / +33.0 / +270 | 17.9% | 0.0% | 3.6% | 78.6% | 1.741× |
| **Method: A3_bidirectional** | 28 | 0 / +20.5 / +227 | 0 / +20.5 / +309 | 17.9% | 0.0% | 7.1% | 75.0% | 1.545× |
| **Method: best_A2_A3** | 28 | 0 / +20.5 / +182 | 0 / +20.5 / +270 | 17.9% | 0.0% | 7.1% | 75.0% | 1.545× |
| Family: `tiny` | 5 | 0 / 0.0 / 0 | 0 / 0.0 / 0 | 100.0% | 0.0% | 0.0% | 0.0% | 1.000× |
| Family: `multiplicative` | 6 | +6 / +34.0 / +58 | +6 / +34.0 / +58 | 0.0% | 0.0% | 16.7% | 83.3% | 1.500× |
| Family: `mixed` | 6 | +14 / +19.0 / +182 | +14 / +19.0 / +182 | 0.0% | 0.0% | 0.0% | 100.0% | 1.660× |
| Family: `independent` | 5 | +14 / +68.0 / +169 | +14 / +68.0 / +270 | 0.0% | 0.0% | 0.0% | 100.0% | 1.710× |
| Family: `shared` | 6 | +6 / +55.5 / +150 | +6 / +55.5 / +150 | 0.0% | 0.0% | 16.7% | 83.3% | 1.720× |

Head-to-head on the 23 non-tiny frontier puzzles: **A3 beats A2 on 14/23** (including **6/6 `multiplicative`** at $1.50\times$ vs $1.79\times$, and 4/6 `mixed`), while **A2 beats A3 on 9/23** (4/6 `shared`, 3/5 `independent`).

---

## 3. Quantitative Diagnosis: Why G11 Ab-Initio Candidates Miss the Frontier

Comparing `best_A2_A3` against the incumbent across the **23 non-tiny frontier puzzles** isolates four concrete structural failure modes:

| Structural Metric (23 non-tiny frontier puzzles) | Incumbent Mean (Med) | Candidate Mean (Med) | Ratio / Delta |
|---|---:|---:|---:|
| Live DAG cost ($D$) | 85.5 (73.0) | 148.7 (112.0) | **+63.3 (+74%)** |
| DAG depth | 16.7 (15.0) | 17.3 (14.0) | ~equal |
| Shared hubs ($\ge 2$ consumers) | 37.5 (34.0) | 35.6 (31.0) | **-1.9 (-5%)** |
| **Private producers** ($\le 1$ consumer) | **48.0 (39.0)** | **113.1 (72.0)** | **+65.2 (2.36×)** |
| **Toolkit cost** (non-target producers) | **66.2 (42.0)** | **129.4 (81.0)** | **+63.3 (1.96×)** |
| Useful overlap (all live values) | — | 34.2% (33.3%) | Mostly trivial target overlap |
| **Non-target useful overlap** | — | **9.9% (6.2%)** | **93.8% disjoint toolkit** |
| **Non-target Jaccard similarity** | — | **3.9% (2.0%)** | Near-zero bridge values |
| **Exact recipe overlap** | — | **3.8% (2.9%)** | Disjoint arithmetic paths |
| Structural distance ($|V_{inc} \triangle V_{cand}|$) | — | 183.1 (119.0) | Massive edit distance |

### Root Cause 1 — Private-Producer Explosion (Not Hub Shortage)
Candidates actually generate roughly as many shared hubs as incumbents (35.6 vs 37.5), and comparable DAG depth (17.3 vs 16.7). **100% of the structural gap (+63.3 instructions) comes from private per-target assembly chains** (113.1 vs 48.0 private producers, **2.36×** higher). Ab-initio base/factorization decompositions pay a large private-assembly tax for each target instead of reusing existing intermediate values across targets.

### Root Cause 2 — Disjoint Value Universes Starve M2 Recombination
Once targets are excluded, ab-initio candidates share a median of only **6.2% of incumbent non-target values** (**2.0% non-target Jaccard**, **2.9% exact recipe overlap**). Because the candidate and incumbent live in disjoint value universes, M2 MILP recombination over `incumbent U candidate` has almost no shared bridge nodes: adopting any candidate sub-circuit forces M2 to pay for the candidate's entire supporting toolkit, directly explaining why G11 M2 returned `INFEASIBLE` on 18/18 scored pilot puzzles.

### Root Cause 3 — Systematic Subtraction Deficit (Signed-Residual Gap)
Across the 23 non-tiny frontier puzzles, operator usage diverges sharply:

| Operator | Incumbent Share | Candidate Share | Gap |
|---|---:|---:|---:|
| `+` | 33.3% (654) | 35.4% (1,210) | +2.1 pp |
| **`-`** | **29.5% (580)** | **22.4% (766)** | **-7.1 pp (32% more `-` in incumbents)** |
| `*` | 34.4% (677) | 40.2% (1,374) | +5.8 pp |
| `/` | 2.8% (55) | 2.1% (71) | -0.7 pp |

Frontier programs heavily exploit signed residuals (`a*b - c`, `h1 - h2` bridges), whereas ab-initio synthesizers over-rely on forward multiplicative/additive ladders.

### Root Cause 4 — Spill Overhead Concentrates in Hard `independent` Puzzles
Compilation via S0/S1/S3 succeeded on **144/144 records (0 failures)**, and spill overhead ($L_{cand} - D_{cand}$) is **0** on nearly all `shared`, `mixed`, `multiplicative`, and `tiny` candidates. However, on hard `independent` puzzles, wide base-expansion working sets exceed 48 registers and add massive spill penalties:
- `scored_0514` (`independent`): $D=369 \to L=472$ (**+103 spill**)
- `practice_0181` (`independent`): $D=408 \to L=499$ (**+91 spill**)
- `practice_0013` (`independent`, E2): $D=299 \to L=389$ (**+90 spill**)

---

## 4. Actionable Hypotheses for G12 (Frontier-Gap Guided Search)

1. **H1 — Incumbent-Anchored Sub-DAG Synthesis (Close the 94% Toolkit Disconnect):**  
   Pure ab-initio synthesis sits $1.55\times$ above the frontier with only 6.2% non-target overlap. G12 must **condition synthesis on the incumbent's live hub/value toolkit** (treating preserved incumbent values as zero-cost seeds) so new sub-circuits immediately share bridge nodes with the incumbent and become spliceable via M2/local replacement.
2. **H2 — Destroy-and-Resynthesize Private-Producer Cones:**  
   Even on the frontier, incumbents contain a mean of **48.0 private producers** (56% of live nodes). Selecting a target or small target cluster, removing its exclusive private-producer cone (saving $k$ nodes), and running **budgeted bidirectional / guided search** from the *remaining* incumbent live values to reach the detached target(s) in $< k$ steps directly attacks the exact source of structural slack.
3. **H3 — Subtraction-Rich & Residual-Guided Backward Moves:**  
   Prioritize signed-residual decompositions (`target = u*v - r`, `target = h - r`, `target = h + r` where `u, v, h` are existing incumbent values) to match the incumbent's 29.5% subtraction density and minimize private assembly cost.
4. **H4 — Register-Pressure Guardrails for `independent` Puzzles:**  
   Because hard `independent` candidates suffer +90..+103 spill overhead even when structurally compact, G12 must either preserve incumbent register-friendly backbone structure (via H1/H2) or penalize high live-width hubs before physical compilation.
