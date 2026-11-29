# G7 — Adaptive Deep Search Portfolio · Informe Final de Recuperación y Cierre

**Run ID:** `cycle_g7_deep01`  
**Recuperación:** `experiments/research_coordination/runs/cycle_g7_deep01/recovery_gemini/`  
**Manifiesto de recuperación:** [recovery_manifest.json](../recovery_manifest.json)

---

## 1. Inventario del Estado Recuperado

La auditoría inicial al momento del handoff confirmó **0 procesos activos** y verificó los 6 hashes SHA-256 congelados de [manifest.json](../manifest.json) (práctica: **31.325** en 200 puzzles; `scored` elegible: **12.372** en 97 puzzles; histórico: **128.182**; 36 IDs `tkm2261` excluidos; submuestra G7 congelada: **12 puzzles**).

Codex se detuvo a las 09:28 inmediatamente después de terminar las ejecuciones T1, T2, T3, el replay de `deep`, el control continuo de HiGHS y el piloto online P0/P1, dejando pendientes las cuatro tareas finales de cierre que completamos en esta recuperación sin sobrescribir ningún archivo original de Codex:

| Componente | Estado al auditar | Estado final | Evidencia |
|---|---|---|---|
| **T1 (48 pares, 10 s)** | `COMPLETE` | `COMPLETE` | `benchmarks/t1_snapshot/` + `validation/deep_t1_verification.json` |
| **T2 (8 pares, 60 s)** | `COMPLETE` | `COMPLETE` | `benchmarks/t2/` + `benchmarks/t2_snapshot/` |
| **T3 (2 pares, 300 s)** | `COMPLETE` (sin auditar) | `COMPLETE` y validado | `benchmarks/t3/results.json` (`exit_code=0` en ambos) |
| **Control continuo HiGHS (`scored_0989`)** | `COMPLETE` | `COMPLETE` | `engines/exact/continuous/metrics.json` |
| **Scheduler P0/P1 (offline + online)** | `COMPLETE` | `COMPLETE` | `scheduler/policy_report.md` + `benchmarks/online_pilot/summary.json` |
| **Suite de tests unitarios + regresión** | `UNVERIFIED` | **41/41 OK** | 38 tests G7 + 3 tests de regresión en `recovery_gemini/` |
| **Consolidación de trazas y curvas** | `INCOMPLETE` | `COMPLETE` | `events.jsonl`, `benchmarks/curves.csv`, `benchmarks/curves.png`, `summary.json` |
| **Recombinación selectiva (`merge.py`)** | `INCOMPLETE` | `COMPLETE` | `benchmarks/merge/metrics.jsonl` (10 `INFEASIBLE`, 2 sin par complementario) |
| **Validación independiente + carteras** | `INCOMPLETE` | `COMPLETE` | `validation/recovery_final/` + `portfolios/recovery_final/` |

---

## 2. Procesos y Checkpoints Auditados (Diagnóstico Deep Arithmetic)

- **Procesos activos:** ninguno al inicio ni al cierre.
- **Checkpoints finales (`checkpoints/`):** **48/48 presentes, 0 desajustes de `binding`, 48/48 aceptados** por `validate_g7.py --strict`.
- **Causa raíz de la incompatibilidad en `deep`:** `checkpoint_binding()` calcula el SHA-256 de todos los archivos `.py`/`.cpp` en `engines/<engine>/`, incluyendo `test_engine.py`. Una modificación posterior en `engines/deep/test_engine.py` invalidó la huella de los 12 checkpoints originales de T1 (conservados como evidencia en `benchmarks/t1_deep_binding_replay/*.original.json` y visibles en `t1_snapshot`/`t2_snapshot`). Codex repitió T1 `deep` con código congelado (9,989 s CPU), reproduciendo estados, 2.489 DAGs y mejores programas idénticos (`validation/deep_t1_verification.json`).
- **Prueba de regresión agregada:** [test_checkpoint_binding_regression.py](test_checkpoint_binding_regression.py) verifica sin desactivar controles que: (1) los 12 checkpoints finales `deep` pasan auditoría estricta, (2) los checkpoints archivados con huella vieja son rechazados con `ValueError`, y (3) cualquier alteración de `binding` es rechazada.

---

## 3. Tests Aprobados

Se ejecutaron y aprobaron **41/41 pruebas** en todo el ecosistema G7:
- `engines/deep`: 5/5 OK · `engines/shared`: 3/3 OK · `engines/lns`: 4/4 OK · `engines/exact`: 6/6 OK · `engines/exact/continuous`: 4/4 OK.
- `scheduler` (`runtime`, `policy`, `merge`, `online`): 9/9 OK.
- `validation/test_validate_g7.py`: 7/7 OK.
- `recovery_gemini/test_checkpoint_binding_regression.py`: 3/3 OK.

---

## 4. Resultados T1 (48 pares, corte 10 s)

| Motor | Pares | CPU búsqueda (s) | Overhead (s) | Estados | DAG únicos | Estados finales | Mejoras físicas |
|---|---:|---:|---:|---:|---:|---|---:|
| `deep` | 12 | 9,70 (replay: 9,99) | 0,47 (0,50) | 43.463 | 2.489 | 12 `exhausted` | 0 |
| `shared` | 12 | 91,03 | 0,24 | 727 | 1.785 | 9 `running`, 3 `exhausted` | 0 |
| `lns` | 12 | 120,13 | 0,17 | 7.259 | 1.727 | 10 `running`, 2 `stalled` | 0 |
| `exact` | 12 | 49,66 | 0,00 | 18 | 0 | 8 `exhausted`, 4 `TIME_LIMIT` | 0 |
| **Total T1** | **48** | **270,52** | **0,88** | **51.467** | **6.001** | — | **0** |

---

## 5. Resultados T2 (8 pares promovidos, corte 60 s)

Presupuesto incremental medido: **+378,345 s** (acumulado: **648,865 s**), **+4.717 DAG únicos**, **0 mejoras físicas**.

| Puzzle | Motor | CPU T1→T2 (s) | $\Delta$ CPU (s) | DAG T1→T2 | $\Delta$ DAG | Estados T1→T2 | Estado T2 |
|---|---|---:|---:|---:|---:|---:|---|
| `scored_0989` | `exact` | 10,00→60,01 | +50,00 | 0→0 | 0 | 2→12 | `TIME_LIMIT` |
| `scored_0630` | `shared` | 10,00→38,33 | +28,33 | 650→2.101 | +1.451 | 77→264 | `exhausted` |
| `scored_0014` | `lns` | 10,01→60,01 | +50,01 | 275→1.332 | +1.057 | 352→1.757 | `running` |
| `scored_0630` | `lns` | 10,01→60,01 | +50,00 | 199→965 | +766 | 280→1.367 | `running` |
| `scored_0696` | `shared` | 10,00→60,00 | +50,00 | 156→567 | +411 | 40→234 | `running` |
| `scored_0630` | `exact` | 10,00→60,01 | +50,00 | 0→0 | 0 | 2→14 | `TIME_LIMIT` |
| `scored_0221` | `lns` | 10,02→60,01 | +50,00 | 127→668 | +541 | 149→925 | `running` |
| `scored_0769` | `lns` | 10,01→60,01 | +50,00 | 107→598 | +491 | 147→885 | `running` |

---

## 6. Resultados T3 (2 pares promovidos, corte 300 s) y Control Continuo

Presupuesto incremental medido: **+248,897 s** (acumulado final 48 checkpoints: **897,762 s**), **+103 DAG únicos**, **0 mejoras físicas**.

| Puzzle | Motor | CPU anterior (s) | CPU adicional (s) | CPU acumulada (s) | Semilla | Estados | DAG nuevos (total) | Mejor DAG / Físico | Estado final | Validación |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| `scored_0696` | `shared` | 60,00 | +8,61 | 68,61 | 42 | 264 (+30) | +103 (670) | 73 / 73 | `exhausted` | `accepted` |
| `scored_0989` | `exact` | 60,01 | +240,00 | 300,01 | 42 | 77 (+65) | 0 (0) | 77 / 77 | `TIME_LIMIT` | `accepted` |

**Control continuo HiGHS (`scored_0989`):** una única llamada continua certificó **`INFEASIBLE`** sobre el mismo banco de 2.183 reglas (corte 76) en **18,610 s CPU**, frente al modo particionado de G7 que siguió en `TIME_LIMIT` tras 60,01 s (T2) y 300,01 s (T3).

---

## 7. Comparación P0 vs P1 (Offline Causal y Online Emparejado)

Fuente: [scheduler/policy_report.md](../scheduler/policy_report.md), [benchmarks/online_pilot/summary.json](../benchmarks/online_pilot/summary.json).

| Modo | Política | Presupuesto CPU (s) | CPU efectiva (s) | DAG observados / nuevos | Cola censurada (s) | Ahorro físico |
|---|---|---:|---:|---:|---:|---:|
| Offline causal T1 | **P0** (uniforme) | 240,0 virtual | — | 2.498 | 95,67 | 0 |
| Offline causal T1 | **P1** (adaptativa) | 240,0 virtual | — | 2.876 (+378) | 91,80 | 0 |
| Online emparejado (4 pares) | **P0** (uniforme) | 20,0 nominal | 20,035 | 404 | — | 0 |
| Online emparejado (4 pares) | **P1** (adaptativa) | 20,0 nominal | 20,040 | 667 (+263) | — | 0 |

---

## 8. Candidatos Estructurales, Recombinación Selectiva y Mejoras Físicas

- **DAG distintos retenidos y validados:** **10.821** (`lns`: 4.582, `shared`: 3.750, `deep`: 2.489, `exact`: 0).
- **Mejoras estructurales globales ($D_i < D_{\text{base}}$):** **0/12**.
- **Recombinación selectiva entre motores (`scheduler/merge.py`):** ejecutada en **0,287 s CPU** sobre los 12 puzzles ([benchmarks/merge/metrics.jsonl](../benchmarks/merge/metrics.jsonl)): **10 puzzles certificados `INFEASIBLE`** sobre el banco complementario inter-motor y **2 sin par complementario** (`scored_0445`, `scored_0989`), **0 testigos**.
- **Mejoras físicas validadas ($\Delta L$):** **0**.

---

## 9. CPU Total Consumida y Carteras Validadas

| Componente | CPU medida (s) |
|---|---:|
| Búsqueda acumulada 48 checkpoints finales (T1+T2+T3) | 897,762 |
| Overhead de checkpoints/compilación en runtime | 1,338 |
| Repetición `t1_deep_binding_replay` (12 pares) | 9,989 |
| Control continuo HiGHS (`scored_0989`) | 18,610 |
| Piloto online P0/P1 | 40,075 |
| Recombinación selectiva (`merge.py`) | 0,287 |
| Validación independiente + replay (`validate_g7.py`) | 3,699 |
| **Total CPU medida** | **971,760 s** (presupuesto nominal: 1.600 s) |

**Carteras validadas e independientes (`validate_g7.py recovery_final --export --strict --include-merge`):**
- **Scored (97 elegibles):** [portfolios/recovery_final/scored.csv](../portfolios/recovery_final/scored.csv) — **97/97 válidos, 12.372 instrucciones** (SHA-256: `42e6d7d594ee205bcde6cf750a86854225ff325b9ff996a0e4939b4c4eadb1b8`).
- **Práctica (200 puzzles):** [portfolios/recovery_final/practice.csv](../portfolios/recovery_final/practice.csv) — **200/200 válidos, 31.325 instrucciones** (SHA-256: `f945aebc317100e06fdb955468abcbebcff9d34ac9282f50b8f5d67af46088a8`).
- **Auditoría completa:** [validation/recovery_final/summary.json](../validation/recovery_final/summary.json) y [validation/recovery_final/report.md](../validation/recovery_final/report.md). Curvas consolidadas en [benchmarks/curves.csv](../benchmarks/curves.csv), [benchmarks/curves.png](../benchmarks/curves.png) y [events.jsonl](../events.jsonl).

---

## 10. Respuestas a las Preguntas de Investigación (Observaciones vs Hipótesis)

1. **¿Qué motores continúan explorando después de 60 s?** *Observación:* únicamente `lns` (4/4 pares activos en T2 seguían en `running` a 60 s) y `exact` (en los 2 controles `TIME_LIMIT`, aunque sin emitir DAGs). `shared` agotó `scored_0630` a 38,33 s y `scored_0696` a 68,61 s.
2. **¿Cuáles agotan sus espacios de búsqueda?** *Observación:* `deep` agotó **12/12** puzzles en 9,99 s totales; `exact` agotó **8/12** en T1 (certificados `INFEASIBLE` sobre su banco finito); `shared` agotó **5/12** (3 en T1, 1 en T2, 1 en T3).
3. **¿La profundidad genera mejoras o solamente diversidad?** *Observación:* en esta submuestra de 12 puzzles, multiplicar la CPU de 10 s → 60 s → 300 s produjo **10.821 DAG válidos distintos**, pero **0 mejoras estructurales y 0 mejoras físicas**.
4. **¿Qué motores tienen mejor rendimiento por CPU?** *Observación:* en ahorro físico empatan en 0. En producción de DAGs únicos por segundo de CPU: `deep` (~249 DAG/s antes de agotarse), `shared` (~21,1 DAG/s), `lns` (~14,3 DAG/s), `exact` (0 DAG/s; diseñado para certificación/testigos estrictos).
5. **¿Qué puzzles presentan mayor potencial?** *Hipótesis basada en trazas:* los puzzles con alta fracción de auxiliares privados y muchos objetivos (`scored_0445`, `scored_0769`, `scored_0545`, `scored_0131`) y los 4 modelos `exact` que siguen inconclusos (`scored_0014`, `scored_0221`, `scored_0630`, `scored_0989` ya certificado en continuo sobre su banco actual) requieren *nuevas familias de productores* fuera del banco actual.
6. **¿La política adaptativa P1 supera a la uniforme P0?** *Observación:* P1 superó a P0 en volumen de DAGs descubiertos (+378 offline, +263 online con CPU idéntica), pero **empataron 0 a 0 en ahorro físico**. Sin mejoras competitivas reales, P1 optimiza proxy de diversidad, no score.
7. **¿Qué limitaciones aparecen al reanudar checkpoints?** *Observación:* (a) incluir archivos de prueba (`test_engine.py`) en el hash de `checkpoint_binding` rompe compatibilidad innecesariamente; (b) en `exact`, particionar el espacio en turnos cortos de 5 s con reinicio de HiGHS (`model_restart: true`) degradó drásticamente el solver: 300 s particionados quedaron en `TIME_LIMIT` donde 18,61 s continuos probaron `INFEASIBLE`.
8. **¿Conviene profundizar T4?** **No.** *Decisión basada en evidencia:* `deep` ya está 12/12 agotado, `shared` agota entre 38–69 s, `exact` particionado pierde frente a llamadas continuas, y `lns` acumula diversidad sin bajar `best_dag`. Asignar más CPU a T4 con los motores actuales tiene retorno esperado casi nulo.
9. **¿Necesitamos nuevos motores o mejorar los existentes?** **Ambas cosas, con foco quirúrgico:** (a) reemplazar el MILP particionado por **llamadas continuas** o **pricing dual (column generation)** que genere únicamente productores con costo reducido negativo, y (b) diseñar un motor de **síntesis aritmética *ab initio* exacta (CP-SAT / SAT / meet-in-the-middle global)** para puzzles cortos ($L \le 35$, como `scored_0014`, `scored_0221`, `scored_0630`) capaz de descubrir circuitos que no dependan de ninguna frontera heredada del incumbente.
