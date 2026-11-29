# G10 Protocol — Exhaustive Internal Scaffold Mining

## Formal Definition of Slack and Eligible Internal Scaffolds
For a convex connected region $R$ of live incumbent producers (`nodes`):
- `inputs`: external operands used by nodes in $R$ (`inputs` must have no ancestor inside $R$, guaranteeing acyclicity of any replacement).
- `outputs`: nodes in $R$ that are either puzzle targets or consumed by surviving nodes outside $R$.
- `target_count`: $|R \cap \text{targets}|$.
- `region_size`: $|R|$.
- **`slack` (uniform across all agents and reports)**:
  $$\text{slack}(R) = \text{region\_size} - 1 - \text{output\_count}$$
  Because any strictly shorter replacement has at most `region_size - 1` steps and must emit all `output_count` distinct outputs, `slack` is the exact maximum number of non-output auxiliary steps available to a strictly shorter replacement. Regions with `slack < 0` are trivially `UNSAT`.

## Enumerated Contract Family (Defined Exhaustivity)
A1 enumerates all convex connected internal scaffolds within the explicitly defined family $\mathcal{F}_{\text{G10}}$:
1. Backward cones (from every live non-target node),
2. Topological intervals (over the incumbent topological order),
3. Low-input forward/seed-anchored clusters (growing from each node/seed by always adding the neighbor that minimizes `input_count`), and
4. 1-hop frontier expansions (`S1`, `expansion_depth = 1`) of eligible base contracts.
All contracts are filtered by `5 <= region_size <= 12`, `1 <= input_count <= 3`, `0 <= slack <= 3`, `target_count == 0`, and deduplicated semantically by `(inputs, outputs, region_size)`. Exhaustivity is claimed ONLY over $\mathcal{F}_{\text{G10}}$, never over all arbitrary subgraphs.

## Phases & Budgets
- **Global CPU Cap:** 600 s (1 worker, 60 s reserved for validation & consolidation).
- **P0 (Mandatory Regression Controls):** Reproduce `practice_0143` (136 → 135, S0) and `practice_0087` (220 → 219, S3) from the pre-G9 baseline before running scored.
- **P1 (Scored Mining):** Mine and freeze the complete contract bank across all 97 eligible scored puzzles (0 `tkm2261` IDs).
- **P2 (Fast Synthesis R1 = 0.25 s):** Run exact regional synthesis (reusing G8/G9 native C++20 solver) across eligible contracts, immediately integrating and validating any SAT candidate.
- **P3 (Expansion S1 & Promotion R2 = 1 s / R3 = 5 s):** Compare S0 (no expansion) vs S1 (1-hop expansion) and selectively promote promising/inconclusive contracts with justification (R4 disabled).
- **P4 (Independent Validation & Consolidation):** Audit contracts, DAGs, physical programs, provenance, and consolidate portfolios via `validate_submission.py`.
