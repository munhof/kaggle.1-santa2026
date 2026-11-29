# G8 Protocol — Exact Arithmetic Synthesis & Solver Engineering

## Formal Semantics (Santa 2026)
- 48 registers (`0..47`), initialized with `starting_values` in `0..len(starting_values)-1`, remaining registers uninitialized (`None`).
- Operations: `+`, `-`, `*`, `/` on two initialized registers `i, j` (`i == j` is legal).
- Exact integer arithmetic: result `v` must satisfy `1 <= v <= value_limit`; subtraction strictly positive (`a > b`); division exact with zero remainder (`a % b == 0`).
- Destination register `d in 0..47` is overwritten with `v`.
- Historical target coverage: every `t in targets` must appear in the initial registers or as the output `v` of at least one instruction (may be overwritten later).
- Maximum 4,096 instructions and 131,072 UTF-8 JSON bytes.

## Epistemological Distinction
- **Global optimality (`is_globally_complete = true`)**: the model represents ALL legal Santa 2026 instructions and intermediate values `1..value_limit` with no unproved symmetry breaking or value restrictions.
- **Restricted optimality (`is_globally_complete = false`)**: the model restricts the candidate value/producer pool (e.g., finite producer bank MILP) or uses heuristic pruning. Never conflated with global optimality.

## Experiments & Progressive Budgets
- **Experiment A (Correctness)**: Semantic equivalence between A1 (Direct Exact MILP Synthesizer), A2 (C++ Exact Branch-and-Bound), and official `validate()` on synthetic controls + smallest practice puzzles.
- **Experiment B (Exact Synthesis)**: Test `Feasible(L - 1)` on frozen `practice_low` (14 puzzles) and `scored_12` (12 shortest eligible scored puzzles) at E1 (5 s) and E2 (30 s, promoted/justified cases only; E4 disabled).
- **Experiment C (MILP Solver Engineering)**: Compare baseline `milp_backend.py` vs engineered formulations (explicit node activation `y_v`, dead-producer & unreachable-value presolve, active-consumer valid inequalities, 2-cycle elimination, tightened SCC big-M) under identical continuous budgets on `scored_0989` and the 9 `TIME_LIMIT` scored puzzles from `scored_12`.
