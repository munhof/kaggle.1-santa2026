# Validación Independiente y Consolidación — `cycle_gemini_d4_milp`

## Resumen de Carteras Consolidadas

| Conjunto | IDs válidos | Baseline | Final | Ahorro | Puzzles mejorados | No-regresión | Procedencia | CPU (s) |
|---|---:|---:|---:|---:|---:|:---:|:---:|---:|
| practice | 200 | 31329 | 31326 | 3 | 2 | PASS | PASS | 0.1841 |
| scored | 97 | 12372 | 12372 | 0 | 0 | PASS | PASS | 0.0921 |

## Verificación Independiente (`validate_submission.py` vía subproceso)

- **practice**: `200 programas válidos, 31326 instrucciones` (rc=0)
- **scored**: `97 programas válidos, 12372 instrucciones` (rc=0)

## Procedencia y No-Regresión

- **IDs `tkm2261` excluidos verificados:** 36 IDs (incluye `scored_0223`, `scored_0287`, `scored_0369`). Ningún ID excluido presente en puzzles, baselines ni candidatos.
- **No-regresión estricta:** todo programa final cumple `len(final) <= len(baseline)` y aprueba `validate()` + `validate_submission.py`.
- **Desempate determinista:** menor longitud física; en empate, nombre de agente en orden lexicográfico.

## Auditoría por Brazo Candidato

| Conjunto | Agente | Filas | Aceptados | Rechazados | Inválidos | Regresiones | Ahorro verificado | Ahorro marginal |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| practice | g5a_direct | 20 | 0 | 20 | 0 | 0 | 0 | 0 |
| practice | g5b_direct | 200 | 0 | 200 | 0 | 0 | 0 | 0 |
| practice | milp_combined | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| practice | milp_g5a | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| practice | milp_g5b | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| practice | milp_prev | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| practice | s4_beam | 2 | 2 | 0 | 0 | 0 | 3 | 3 |
| scored | g5a_direct | 97 | 0 | 97 | 0 | 0 | 0 | 0 |
| scored | g5b_direct | 97 | 0 | 97 | 0 | 0 | 0 | 0 |
| scored | milp_combined | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| scored | milp_g5a | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| scored | milp_g5b | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| scored | milp_prev | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

CPU total de validación: **0.2816 s** · RSS máximo: **143552 KiB**.
Todos los hashes SHA-256 de entradas, código y artefactos de salida constan en `manifest.json`.
