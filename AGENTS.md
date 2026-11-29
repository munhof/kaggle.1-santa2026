# Santa 2026 — The Elf Calculator · Reglas Compartidas de Investigación

Este archivo define las reglas comunes para todos los agentes (Codex, Gemini CLI y Antigravity) que trabajan en este repositorio.

## Restricciones Inviolables

1. **Inmutabilidad de datos y fronteras congeladas:** nunca modificar `puzzles.csv`, `practice_puzzles.csv`, `reports/public_frontier_128182/submission.csv`, ni ninguna cartera histórica o manifiesto congelado.
2. **Procedencia limpia:** nunca utilizar soluciones privadas filtradas de otros participantes. En particular, excluir siempre los 36 IDs atribuidos a `tkm2261` en `reports/public_frontier_128182/sources.csv` (en la muestra S1, excluir `scored_0223`, `scored_0287` y `scored_0369`; operar únicamente sobre los **97 puzzles puntuables elegibles**).
3. **Sin envíos ni corridas sobre los 1.000 puntuables:** nunca generar ni enviar submissions a Kaggle ni ejecutar búsquedas sobre los 1.000 puzzles completos sin autorización explícita.
4. **Reglas aritméticas exactas:** 48 registros (`0..47`), operaciones `+`, `-`, `*`, `/`, enteros positivos `1 <= v <= value_limit`, restas estrictamente positivas, divisiones exactas sin resto, máximo 4.096 instrucciones y 131.072 bytes UTF-8, cobertura histórica de todas las metas.
5. **Separación entre costo lógico y físico:** una reducción del DAG no equivale a una mejora competitiva hasta ser compilada (S0/S1/S3) y validada por replay independiente (`validate_submission.py` / `validate()`).
6. **Epistemología estricta:** nunca confundir infactibilidad certificada de un MILP/CP-SAT sobre un banco finito con optimalidad global. No extrapolar ahorros de muestras a los 1.000 puzzles.
7. **Aislamiento y coordinación de cómputo:** cada experimento escribe en un directorio nuevo bajo `experiments/` o `reports/` con manifiesto SHA-256. No ejecutar benchmarks CPU-intensivos en paralelo sin coordinación; usar directorios o worktrees independientes cuando dos agentes editen los mismos archivos.

## Referencias Activas

- **Práctica (200 puzzles):** `experiments/research_coordination/runs/cycle_43zo97pl/validator/expanded/combined_practice.csv` (**31.334 instrucciones**, 200/200 válidos).
- **S1 elegible (97 puzzles):** `experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv` y `scored_eligible_baseline.csv` (**12.372 instrucciones**, 97/97 válidos; referencia histórica completa: `128.182`).
- **Validador independiente:** `python3 validate_submission.py <csv> --puzzles <puzzles_csv>`.
