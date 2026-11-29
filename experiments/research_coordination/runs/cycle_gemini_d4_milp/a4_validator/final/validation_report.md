# Validación Independiente y Consolidación — `cycle_gemini_d4_milp`

## Resumen de Carteras Consolidadas

| Conjunto | IDs válidos | Baseline | Final | Ahorro | Puzzles mejorados | No-regresión | Procedencia | CPU (s) |
|---|---:|---:|---:|---:|---:|:---:|:---:|---:|
| practice | 200 | 31334 | 31329 | 5 | 5 | PASS | PASS | 0.1832 |
| scored | 97 | 12372 | 12372 | 0 | 0 | PASS | PASS | 0.0740 |

## Verificación Independiente (`validate_submission.py` vía subproceso)

- **practice**: `200 programas válidos, 31329 instrucciones` (rc=0)
- **scored**: `97 programas válidos, 12372 instrucciones` (rc=0)

## Procedencia y No-Regresión

- **IDs `tkm2261` excluidos verificados:** 36 IDs (incluye `scored_0223`, `scored_0287`, `scored_0369`). Ningún ID excluido presente en puzzles, baselines ni candidatos.
- **No-regresión estricta:** todo programa final cumple `len(final) <= len(baseline)` y aprueba `validate()` + `validate_submission.py`.
- **Desempate determinista:** menor longitud física; en empate, nombre de agente en orden lexicográfico.

## Auditoría por Brazo Candidato

| Conjunto | Agente | Filas | Aceptados | Rechazados | Inválidos | Regresiones | Ahorro verificado | Ahorro marginal |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| practice | a1_d4 | 1 | 1 | 0 | 0 | 0 | 1 | 0 |
| practice | a2_milp_arith | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| practice | a2_milp_combined | 5 | 5 | 0 | 0 | 0 | 5 | 3 |
| practice | a2_milp_d4 | 1 | 1 | 0 | 0 | 0 | 1 | 0 |
| practice | a2_milp_prev | 1 | 1 | 0 | 0 | 0 | 1 | 0 |
| practice | a3_arith | 200 | 0 | 200 | 0 | 0 | 0 | 0 |
| scored | a1_d4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| scored | a2_milp_arith | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| scored | a2_milp_combined | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| scored | a2_milp_d4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| scored | a2_milp_prev | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| scored | a3_arith | 97 | 0 | 97 | 0 | 0 | 0 | 0 |

CPU total de validación: **0.2632 s** · RSS máximo: **147304 KiB**.
Todos los hashes SHA-256 de entradas, código y artefactos de salida constan en `manifest.json`.
