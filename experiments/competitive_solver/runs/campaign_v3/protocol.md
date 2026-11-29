# Competitive Solver v3 — Frozen Protocol

## Scope and baselines

Only the 97 IDs in `cycle_43zo97pl/scored_eligible_puzzles.csv` are eligible for scored execution. Exclude all 36 `tkm2261` IDs; no full 1,000-puzzle scored input is permitted. Frozen references: historical scored 128,182; eligible scored 12,372 (97 valid); practice 31,323 (200 valid). v2.1 is closed: 10,000 unique contracts evaluated, 346.2006 CPU seconds, no structural or physical savings. Do not rerun it.

Before campaign execution, recompute SHA-256 for the eligible puzzle file, v2.1 summary/manifest, and baseline portfolios. Results go only under this new directory.

## Independence contract

Every construction function receives only `(starting_values, targets, value_limit, register_count, strategy, seed, budget)`. It must not receive the incumbent program, recipe map, DAG, hubs, or ordering. The incumbent is loaded by the evaluator after construction, for gap calculation and fallback only. Record the constructor input hash to make this boundary auditable.

## Resource envelope

Hardware observed: 16 logical CPUs, 13 GiB RAM (~5.7 GiB available at audit). Campaign CPU hard cap: 1,800 seconds including child processes; sequential CPU accounting. Stage caps follow the requested allocation: audit 150, baselines 250, multi-target 350, physical search 350, multi-start 300, scored+validation 400 seconds. Each stage may stop early at a promotion gate. Record CPU at puzzle, attempt, and stage levels. No automatic 600-second per-puzzle tier.

Fixed master seed: `20261129`; derive attempt seeds by stable hash of `(master_seed,puzzle_id,strategy,restart_id)`. Freeze the 12–20 puzzle scored cohort before seeing new constructor outcomes, stratified by G11 predicted family and incumbent size.

## Gates and experiment order

1. G0: constructor validity and independent replay on synthetic/unit cases and practice smoke cohort. No scored search before G0.
2. E1: historical seed-only constructors, same per-puzzle CPU ceiling, compile and replay physically. Publish full gap distribution and G1 metrics.
3. E2/E3: compare target-order/shared-intermediate planner and physical-aware search against the best seed-only control at CPU-matched budgets. Heuristic scores are ranking estimates, never admissible lower bounds unless separately proved.
4. E4: 1, 10, and 100 restarts only on a frozen cohort; CPU-match comparisons and emit anytime records.
5. E5: run scored only if G0 holds and cohort competitiveness is sufficient to justify the 400-second cap; otherwise explicitly report the failed gate and preserve the incumbent. The scored set can never exceed the 97 eligible IDs.

## Acceptance and validation

Candidate portfolios are accepted only when physical length is strictly shorter per puzzle, official validation passes, independent replay passes, and provenance checks pass. No regression is allowed in the competitive portfolio. Keep independent-best separate from competitive-best. Hash every artifact and record strategy, seed, CPU, physical length, DAG size, register pressure, recomputations, spill, and validation status. Negative outcomes are retained.
