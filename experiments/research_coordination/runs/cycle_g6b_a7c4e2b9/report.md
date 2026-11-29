# G6-B — Joint Frontier and Arithmetic Circuit Synthesis · Informe Final

**Run ID:** `cycle_g6b_a7c4e2b9`  
**Directorio:** `experiments/research_coordination/runs/cycle_g6b_a7c4e2b9/`  
**Pregunta central:** *¿Podemos superar el estancamiento de Santa 2026 optimizando conjuntamente los valores frontera y el circuito aritmético completo, en lugar de conservar las dependencias heredadas del incumbente?*

---

## 1. Resumen Ejecutivo y Veredicto

1. **Resultado competitivo ($\Delta L$):**
   - **Práctica (200 puzzles / `calibration20`):** se mantuvo en **31.325 instrucciones** (200/200 válidos, `calibration20`: 2.612 instrucciones, $\Delta L = 0$). En `practice_0076`, B0–B2 reprodujeron la mejora estructural conocida del banco C0 (DAG de 286–287 nodos frente a 289), sin mejora física tras compilación S0/S1/S3/S4.
   - **Scored elegible (97 puzzles S1, excluidos los 36 IDs `tkm2261`):** se mantuvo en **12.372 instrucciones** (97/97 válidos, $\Delta L = 0$, 0 mejoras estructurales globales, 0 mejoras físicas).
2. **Experimento preliminar (11 `TIME_LIMIT` de G6-A C3):**
   - A **15 s**: los **11/11** modelos continuaron en `TIME_LIMIT`.
   - A **30 s**: **4** modelos se certificaron **`INFEASIBLE`** sobre el banco congelado C3 (`scored_0630`, `scored_0880`, `scored_0957`, `scored_0989`) y **7** permanecen abiertos en `TIME_LIMIT` (`scored_0014`, `scored_0137`, `scored_0221`, `scored_0233`, `scored_0654`, `scored_0777`, `scored_0981`), con **0** testigos competitivos.
   - Epistemología: los 4 `INFEASIBLE` certifican ausencia de mejora *únicamente dentro del banco finito C3*, no optimalidad global; los 7 `TIME_LIMIT` siguen inconclusos y no se declaran infactibles.
3. **Evaluación de la hipótesis G6-B:**
   - **Éxito principal (mejora física en scored):** No alcanzado ($\Delta L = 0$).
   - **Éxito estructural (DAG global más corto en scored):** No alcanzado (0/97).
   - **Éxito diagnóstico:** **Confirmado parcialmente con hallazgo crítico de escalabilidad MILP.** La selección flexible de frontera (`F1/F2/F3`) y la síntesis de hubs compartidos (`A2`) generaron alta diversidad y complementariedad frente al control `B0` (**11.077–16.648** pares `(puzzle, hub)` nuevos no presentes en `B0` en `scored`) y reducciones de costo regional en el ciclo iterativo (`B3`: 73/97, `B4`: 58/97). Sin embargo, **ninguna combinación logró reducir el costo global completo del DAG** bajo el presupuesto igualado de CPU, y el aumento del tamaño del banco en el MILP (+44.522 a +62.209 reglas en `scored`) incrementó los `TIME_LIMIT` de 13/97 (`B0–B2`) a 23–26/97 (`B3–B4`).

---

## 2. Etapa 2 — Recheck de los 11 `TIME_LIMIT` de G6-A C3

Ejecutado con exactamente los mismos bancos congelados C3, formulación MILP (`milp_backend.py`, HiGHS monohilo, aciclicidad SCC) y corte estricto $L - 1$ ([recheck_results.jsonl](timelimit_recheck/recheck_results.jsonl), [summary.json](timelimit_recheck/summary.json)).

| Puzzle ID | Base / DAG | Corte | Reglas | Vars | Restr. | Estado 15 s | Estado 30 s | Mejor cota | Mejor sol. | Gap | CPU 15 s | CPU 30 s | Wall 30 s | Ahorro |
|---|---:|---:|---:|---:|---:|---|---|---:|---:|---:|---:|---:|---:|---:|
| `scored_0014` | 24 | 23 | 1.638 | 1.830 | 4.339 | `TIME_LIMIT` | `TIME_LIMIT` | — | — | — | 14,69 s | 29,40 s | 30,03 s | 0 |
| `scored_0137` | 49 | 48 | 2.664 | 4.149 | 10.462 | `TIME_LIMIT` | `TIME_LIMIT` | — | — | — | 14,89 s | 29,80 s | 30,01 s | 0 |
| `scored_0221` | 34 | 33 | 2.319 | 3.191 | 7.419 | `TIME_LIMIT` | `TIME_LIMIT` | — | — | — | 14,87 s | 29,73 s | 30,07 s | 0 |
| `scored_0233` | 32 | 31 | 1.837 | 2.823 | 7.301 | `TIME_LIMIT` | `TIME_LIMIT` | — | — | — | 14,72 s | 29,51 s | 30,02 s | 0 |
| `scored_0630` | 25 | 24 | 1.397 | 1.978 | 4.586 | `TIME_LIMIT` | **`INFEASIBLE`** | — | — | — | 14,66 s | 14,79 s | 15,11 s | 0 |
| `scored_0654` | 30 | 29 | 1.717 | 2.569 | 6.740 | `TIME_LIMIT` | `TIME_LIMIT` | — | — | — | 14,80 s | 29,71 s | 30,06 s | 0 |
| `scored_0777` | 34 | 33 | 2.163 | 3.113 | 7.147 | `TIME_LIMIT` | `TIME_LIMIT` | — | — | — | 14,81 s | 29,60 s | 30,01 s | 0 |
| `scored_0880` | 32 | 31 | 2.033 | 3.262 | 8.482 | `TIME_LIMIT` | **`INFEASIBLE`** | — | — | — | 14,90 s | 25,76 s | 25,93 s | 0 |
| `scored_0957` | 26 | 25 | 1.775 | 2.002 | 4.675 | `TIME_LIMIT` | **`INFEASIBLE`** | — | — | — | 14,68 s | 27,32 s | 27,76 s | 0 |
| `scored_0981` | 25 | 24 | 1.327 | 1.504 | 3.571 | `TIME_LIMIT` | `TIME_LIMIT` | — | — | — | 14,80 s | 29,60 s | 30,01 s | 0 |
| `scored_0989` | 77 | 76 | 2.183 | 2.322 | 5.793 | `TIME_LIMIT` | **`INFEASIBLE`** | — | — | — | 14,88 s | 16,35 s | 16,50 s | 0 |

**Total Etapa 2:** 454,26 s CPU / 460,71 s pared · **4 `INFEASIBLE`**, **7 `TIME_LIMIT`**, **0 mejoras**.

---

## 3. Arquitectura Implementada (Subagentes A1–A4) y Pruebas

| Agente | Módulo | Pruebas | Estado |
|---|---|---:|---|
| **A1** | [flexible_frontier.py](frontier_selection/flexible_frontier.py) (`F0/F1/F2/F3`, análisis de cierres y dependencias externas) | 12/12 | OK |
| **A2** | [shared_hub_synth.py](hub_synthesis/shared_hub_synth.py) (bases, potencias, residuos con signo, divisiones exactas, MITM, utilidad $U(h)=S(h)-C(h)$ sin doble conteo) | 5/5 | OK |
| **A3** | [joint_milp.py](iterative_milp/joint_milp.py) (atribución de costo global, MILP SCC sin anclas gratuitas, bucle iterativo $G_k \to G_{k+1}$, S0/S1/S3/S4, checkpoints) | 8/8 | OK |
| **A4** | [validate_g6b.py](validator/validate_g6b.py) (validación independiente de contratos, DAGs, programas 48 regs, procedencia `tkm2261`, consolidación y replay `validate_submission.py`) | 19/19 | OK |
| **Integración** | [test_g6b_integration.py](benchmarks/test_g6b_integration.py) (flujo completo A1+A2+A3+A4 + inmutabilidad de baselines) | 2/2 | OK |

**Total suite G6-B:** **46/46 pruebas aprobadas** en 2,15 s.

---

## 4. Resultados Experimentales — Comparación B0–B4

Todos los brazos partieron exactamente del mismo baseline y banco base congelado (incumbente + históricos + G5-A + G5-B + G6-A), con presupuestos de CPU igualados por puzzle y brazo (`2,0 s` en práctica `calibration20`, `1,5 s` en `scored` 97 elegibles, monohilo, bloques `{2, 4, 6, 8}`).

### 4.1 Práctica (`calibration20`, baseline subconjunto = 2.612, cartera completa = 31.325)

Fuente: [benchmarks/practice_filtered/summary.json](benchmarks/practice_filtered/summary.json)

| Brazo | Estrategia | Mejoras Estr. | Mejoras Fís. | $\Delta L$ | Anclas Rem. / Reemp. | Hubs Nuevos | Reglas Nuevas | Reglas Sel. MILP | Estados MILP (`INF / TL / FNP`) | CPU Gen (s) | CPU MILP (s) | CPU Comp (s) | CPU Total (s) |
|---|---|---:|---:|---:|---|---:|---:|---:|---|---:|---:|---:|---:|
| **B0** | Control frontera fija (`F0`) | 1 | 0 | 0 | 0 / 0 | 2.838 | 9.546 | 286 | `10 / 9 / 1` | 11,92 | 9,68 | 0,50 | 22,10 |
| **B1** | Eliminación selectiva (`F1`) | 1 | 0 | 0 | 47 / 0 | 3.052 | 10.061 | 287 | `10 / 9 / 1` | 13,58 | 9,29 | 0,51 | 23,38 |
| **B2** | Sustitución por hubs (`F2`+A2) | 1 | 0 | 0 | 16 / 32 | 3.012 | 9.735 | 287 | `10 / 9 / 1` | 13,66 | 9,50 | 0,51 | 23,67 |
| **B3** | Bucle iterativo (`F1`+A3) | 0 | 0 | 0 | 95 / 0 | 4.032 | 13.483 | 0 | `6 / 14 / 0` | 19,36 | 8,95 | 0,00 | 28,31 |
| **B4** | Combinado (`F3`+A2+A3) | 0 | 0 | 0 | 81 / 73 | 3.996 | 13.293 | 0 | `6 / 14 / 0` | 20,75 | 8,46 | 0,00 | 29,20 |

*Nota:* La mejora estructural en `B0–B2` corresponde a `practice_0076` (DAG 286–287 vs 289 base), ya presente en el control `B0`/C0; S0/S1/S3/S4 no lograron reducir los 289 pasos físicos.

### 4.2 Scored Elegible (97 puzzles S1, baseline = 12.372)

Fuente: [benchmarks/scored/summary.json](benchmarks/scored/summary.json)

| Brazo | Estrategia | Mejoras Estr. | Mejoras Fís. | $\Delta L$ | Anclas Rem. / Reemp. | Hubs Nuevos | Hubs Únicos vs B0 | Reglas Nuevas | Estados MILP (`INF / TL / SKIP`) | CPU Gen (s) | CPU MILP (s) | CPU Total (s) |
|---|---|---:|---:|---:|---|---:|---:|---:|---|---:|---:|---:|
| **B0** | Control frontera fija (`F0`) | 0 | 0 | 0 | 0 / 0 | 13.879 | — | 45.234 | `83 / 13 / 1` | 50,01 | 12,95 | 62,96 |
| **B1** | Eliminación selectiva (`F1`) | 0 | 0 | 0 | 277 / 0 | 14.394 | 11.493 | 45.270 | `83 / 13 / 1` | 65,87 | 13,36 | 79,23 |
| **B2** | Sustitución por hubs (`F2`+A2) | 0 | 0 | 0 | 85 / 188 | 14.082 | 11.077 | 44.522 | `83 / 13 / 1` | 67,78 | 13,48 | 81,26 |
| **B3** | Bucle iterativo (`F1`+A3) | 0 | 0 | 0 | 458 / 0 | 19.396 | 16.008 | 62.209 | `73 / 23 / 1` | 98,22 | 19,51 | 117,73 |
| **B4** | Combinado (`F3`+A2+A3) | 0 | 0 | 0 | 423 / 336 | 19.448 | 16.648 | 61.984 | `70 / 26 / 1` | 106,19 | 18,88 | 125,07 |

*(El puzzle `SKIPPED` corresponde a `scored_0887`, que tiene una sola meta construida sin región multiobjetivo.)*

---

## 5. Validación Independiente y Consolidación (A4)

A4 ejecutó auditoría de procedencia, verificación de hashes SHA-256 de todos los archivos congelados (confirmando inmutabilidad absoluta de baselines y 0 IDs `tkm2261`), consolidación de carteras por brazo y replay externo mediante `validate_submission.py`:

- **Práctica consolidada:** [practice_best.csv](portfolios/practice/practice_best.csv) — **`200 programas válidos, 31325 instrucciones`** ([verification.json](portfolios/practice/verification.json), SHA-256: `f945aebc317100e06fdb955468abcbebcff9d34ac9282f50b8f5d67af46088a8`).
- **Scored elegible consolidado:** [scored_best.csv](portfolios/scored/scored_best.csv) — **`97 programas válidos, 12372 instrucciones`** ([verification.json](portfolios/scored/verification.json), SHA-256: `42e6d7d594ee205bcde6cf750a86854225ff325b9ff996a0e4939b4c4eadb1b8`).

---

## 6. Análisis de Ablaciones y Recomendaciones para el Próximo Ciclo

1. **Por qué la diversidad de hubs no se tradujo en mejora global:** Aunque `B2/B4` descubrieron **11.077–16.648** hubs nuevos no vistos en `B0`, las reducciones locales obtenidas al sustituir 1–2 anclas no lograron compensar el costo total de reconstrucción desde las semillas frente a incumbentes ya fuertemente optimizados por DAG-LNS + recombinación histórica.
2. **Cuello de botella MILP en bucles iterativos (`B3/B4`):** Dividir un presupuesto fijo (1,5–2,0 s) en 3 iteraciones mientras el banco crece en +600 reglas por puzzle duplicó los `TIME_LIMIT` en `scored` (de 13 a 26/97). **Lección:** un bucle iterativo sólo es competitivo si (a) el generador realiza **column generation / pricing dual** (agregando únicamente productores con costo reducido negativo respecto de la relajación LP del MILP, en lugar de inyectar cientos de reglas por iteración) o (b) se resuelven primero subproblemas exactos de síntesis global sobre toda la cohorte de metas de puzzles pequeños ($L \le 35$, donde los 7 `TIME_LIMIT` restantes de Etapa 2 tienen $L \in [24, 49]$).
3. **Próxima línea recomendada:**
   - **Pricing basado en duales LP / CP-SAT de síntesis exacta sin banco previo** sobre los puzzles cortos de S1 (`scored_0014` $L=24$, `scored_0981` $L=25$, `scored_0654` $L=30$, `scored_0233` $L=32$, `scored_0221` $L=34$, `scored_0777` $L=34$), donde el espacio aritmético completo permite buscar circuitos *ab initio* sin depender de ningún banco ni frontera heredada del incumbente.
