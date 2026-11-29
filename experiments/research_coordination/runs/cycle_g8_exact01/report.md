# G8 — Exact Arithmetic Synthesis & Solver Engineering · Informe Técnico Final

**Run ID:** `cycle_g8_exact01`  
**Directorio:** `experiments/research_coordination/runs/cycle_g8_exact01/`  
**CPU total medida:** **702,77 s** (presupuesto global máximo: 1.200 s)  
**Pregunta central:** *¿Podemos encontrar soluciones puntuables más cortas, o demostrar cotas inferiores rigurosas, mediante síntesis aritmética exacta que no dependa de bancos de productores previamente generados?*

---

## 1. Resumen Ejecutivo

1. **Mejora competitiva ($\Delta L$):** No se encontró ningún programa más corto en la muestra `practice_low` (14 puzzles) ni en `scored_12` (12 puzzles) ni en el banco C3 de `scored_0989` ($\Delta L = 0$). Las carteras validadas permanecen en **31.325** (200/200 práctica) y **12.372** (97/97 `scored` elegible).
2. **Certificados de optimalidad global verificados de forma cruzada (sin banco de productores):**
   - **14/14** puzzles de `practice_low` ($L \in [1, 5]$) y **3/12** puzzles de `scored_12` (**`scored_0798` $L^*=2$**, **`scored_0887` $L^*=3$**, **`scored_0883` $L^*=7$**) fueron **demostrados óptimos globalmente** (`Feasible(L-1) = UNSAT` sobre el universo completo $[1, \text{value\_limit}]$) por **dos motores exactos independientes**: **A1** (MILP directo paso a paso sobre el dominio completo) y **A2** (Branch-and-Bound / IDA* exacto en C++20).
3. **Cotas inferiores globales rigurosas (C++20 Exact IDA*):** En los **9 puzzles restantes** de `scored_12` ($L \in [24, 34]$), A2 exploró **12,7M–117,3M estados** por puzzle (~3,5M estados/s) y demostró cotas inferiores globales admisibles entre **$12$ y $18$**.
4. **Avance de Ingeniería MILP (Experimento C — M0 vs M1 vs M2):** Bajo presupuesto continuo idéntico de **25,0 s** sobre los 10 puzzles más duros del banco congelado C3 (`scored_0989` + los 9 `TIME_LIMIT` de `scored_12`):
   - **M0 (`baseline_scc`):** certificó **2/10** `INFEASIBLE` (8 `TIME_LIMIT`, 227,62 s CPU).
   - **M1 (`presolve_y_var`):** certificó **4/10** `INFEASIBLE` (6 `TIME_LIMIT`, 209,92 s CPU).
   - **M2 (`tightened_cuts`):** certificó **9/10** `INFEASIBLE` en **145,21 s CPU** (sólo `scored_0777` quedó en `TIME_LIMIT`), acelerando **`scored_0989` de 15,68 s (M0) a 3,79 s (4,14× más rápido; >79× frente a los 300 s particionados de G7)** y cerrando 5 modelos que habían agotado 30 s en G6-B (`scored_0014`, `scored_0981`, `scored_0654`, `scored_0233`, `scored_0221`).

---

## 2. Arquitectura Implementada y Pruebas (42/42 OK)

- **A1 (`smt/direct_synth.py`):** Sintetizador directo paso a paso con HiGHS MILP (`scipy 1.18.1`, sin `z3`/`ortools` instalados) sobre el dominio completo $[1, \text{value\_limit}]$ (100 % globalmente completo cuando `value_limit <= 64` y $|S| + K \le 48$; devuelve `UNKNOWN` fuera de ese régimen sin restringir silenciosamente). **13/13 tests OK**.
- **A2 (`branch_bound/exact_bb.cpp` + `bb_runner.py`):** Motor C++20 (`g++ -O3 -std=c++20`, aritmética `__int128`) de IDA* exacto con tabla de transposición libre de colisiones (2M entradas) y cotas inferiores admisibles (`max(|missing_targets|, lb_reach)` + chequeo exacto en 1 paso). **8/8 tests OK**.
- **A3 (`solver_engineering/engineered_milp.py`):** Tres formulaciones sobre el banco finito de productores (`is_globally_complete = False`): `M0` (baseline SCC), `M1` (presolve sin pérdida + variables binarias explícitas `y_v`), `M2` (M1 + eliminación de reglas dominadas por semillas + desigualdades válidas de consumidores activos $y_v \le \sum_{r \ni v} x_r$ + cortes de 2-ciclos + SCC MTZ post-presolve). Se verificó que `scipy.optimize.milp` 1.18.1 no expone warm starts (`warm_start_supported = False`). **7/7 tests OK**.
- **A4 (`validator/validate_g8.py`):** Replay independiente de 48 registros + `validate()`, verificación de las 18 métricas obligatorias, guardia epistemológica que impide marcar modelos restringidos como `is_globally_complete = True`, archivado de certificados en `certificates/` y consolidación con `validate_submission.py`. **14/14 tests OK**.

---

## 3. Experimento A — Correctitud y Equivalencia Semántica

Sobre 6 controles sintéticos (`syn_add_self`, `syn_div_self`, `syn_noncomm_sub`, `syn_exact_div`, `syn_pow_sub`, `syn_multi_target`), evaluados tanto en $K = L^*$ (`SAT`) como en $K = L^* - 1$ (`UNSAT`), se registró **12/12 (100 %) de coincidencia exacta** entre A1, A2 y el validador independiente A4 ([exp_a_correctness.json](benchmarks/exp_a_correctness.json)).

---

## 4. Experimento B — Síntesis Exacta (`Feasible(L - 1)`)

Fuente: [benchmarks/exp_b_exact_synthesis.jsonl](benchmarks/exp_b_exact_synthesis.jsonl).

### 4.1 Práctica (`practice_low`, 14 puzzles, E1 = 5 s)
Todos los **14/14** puzzles (`practice_0098`, `0140`, `0047`, `0123`, `0128`, `0172`, `0174`, `0050`, `0125`, `0169`, `0056`, `0175`, `0051`, `0072`; $L \in [1, 5]$, `value_limit <= 16`) resultaron **`UNSAT` en $K = L - 1$ tanto en A1 ($\le 6,2$ ms) como en A2 ($\le 0,01$ ms)**, certificando su **optimalidad global** ($L^* = L_{\text{incumbente}}$).

### 4.2 Scored Elegible (`scored_12`, 12 puzzles más cortos, E1 = 5 s / E2 = 30 s promovidos)

| Puzzle ID | $L$ | $K=L-1$ | `value_limit` | A1 (Direct MILP) | A2 (C++20 B&B) | Cota inf. global ($LB$) | Estados A2 | CPU A2 (s) | Conclusión global |
|---|---:|---:|---:|---|---|---:|---:|---:|---|
| `scored_0798` | 2 | 1 | 16 | `UNSAT` (0,000 s) | `UNSAT` | **2** | 0 | 0,000 | **Óptimo global ($L^*=2$)** |
| `scored_0887` | 3 | 2 | 10 | `UNSAT` (0,000 s) | `UNSAT` | **3** | 4 | 0,000 | **Óptimo global ($L^*=3$)** |
| `scored_0883` | 7 | 6 | 13 | `UNSAT` (0,021 s) | `UNSAT` | **7** | 33 | 0,000 | **Óptimo global ($L^*=7$)** |
| `scored_0014` | 24 | 23 | 6.817.815 | `UNKNOWN` (dom>64) | `TIME_LIMIT` (30 s) | **12** | 117.272.576 | 29,992 | Inconcluso ($12 \le L^* \le 24$) |
| `scored_0630` | 25 | 24 | 882.942.237.444 | `UNKNOWN` (dom>64) | `TIME_LIMIT` (30 s) | **15** | 82.542.592 | 29,992 | Inconcluso ($15 \le L^* \le 25$) |
| `scored_0981` | 25 | 24 | 3.234.107 | `UNKNOWN` (dom>64) | `TIME_LIMIT` (30 s) | **14** | 107.409.408 | 29,991 | Inconcluso ($14 \le L^* \le 25$) |
| `scored_0957` | 26 | 25 | 12.944.559 | `UNKNOWN` (dom>64) | `TIME_LIMIT` (5 s) | **13** | 18.624.512 | 4,999 | Inconcluso ($13 \le L^* \le 26$) |
| `scored_0654` | 30 | 29 | 5.882.687 | `UNKNOWN` (dom>64) | `TIME_LIMIT` (5 s) | **18** | 13.709.312 | 4,999 | Inconcluso ($18 \le L^* \le 30$) |
| `scored_0233` | 32 | 31 | 78.424.898 | `UNKNOWN` (dom>64) | `TIME_LIMIT` (5 s) | **18** | 14.675.968 | 5,000 | Inconcluso ($18 \le L^* \le 32$) |
| `scored_0880` | 32 | 31 | 44.346.343 | `UNKNOWN` (dom>64) | `TIME_LIMIT` (5 s) | **15** | 17.539.072 | 4,999 | Inconcluso ($15 \le L^* \le 32$) |
| `scored_0221` | 34 | 33 | 940.514 | `UNKNOWN` (dom>64) | `TIME_LIMIT` (5 s) | **16** | 14.458.880 | 5,000 | Inconcluso ($16 \le L^* \le 34$) |
| `scored_0777` | 34 | 33 | 6.711.807.178 | `UNKNOWN` (dom>64) | `TIME_LIMIT` (5 s) | **16** | 12.726.272 | 5,000 | Inconcluso ($16 \le L^* \le 34$) |

---

## 5. Experimento C — Ingeniería del Solver MILP (`M0` vs `M1` vs `M2`)

Presupuesto continuo idéntico de **25,0 s** por modelo, mismos bancos congelados C3 (`is_globally_complete = False`, certificados restringidos en `certificates/`). Fuente: [benchmarks/exp_c_solver_engineering.jsonl](benchmarks/exp_c_solver_engineering.jsonl).

| Puzzle ID | $L$ | Reglas | M0 (`baseline_scc`) | M1 (`presolve_y_var`) | M2 (`tightened_cuts`) | SCC max (M0→M2) | Speedup M2 vs M0 |
|---|---:|---:|---|---|---|---:|---:|
| `scored_0989` | 77 | 2.183 | `INFEASIBLE` (15,68 s) | `INFEASIBLE` (16,69 s) | **`INFEASIBLE` (3,79 s)** | 84 → 55 | **4,14×** |
| `scored_0014` | 24 | 1.638 | `TIME_LIMIT` (24,47 s) | `TIME_LIMIT` (24,55 s) | **`INFEASIBLE` (17,85 s)** | 172 → 172 | Resuelto (antes TL 30 s) |
| `scored_0630` | 25 | 1.397 | `INFEASIBLE` (14,91 s) | `INFEASIBLE` (9,78 s) | **`INFEASIBLE` (5,49 s)** | 581 → 467 | **2,72×** |
| `scored_0981` | 25 | 1.327 | `TIME_LIMIT` (24,63 s) | `INFEASIBLE` (16,45 s) | **`INFEASIBLE` (12,33 s)** | 121 → 121 | Resuelto (antes TL 30 s) |
| `scored_0957` | 26 | 1.775 | `TIME_LIMIT` (24,58 s) | `INFEASIBLE` (19,02 s) | **`INFEASIBLE` (13,85 s)** | 135 → 135 | Resuelto |
| `scored_0654` | 30 | 1.717 | `TIME_LIMIT` (24,68 s) | `TIME_LIMIT` (24,73 s) | **`INFEASIBLE` (12,79 s)** | 852 → 774 | Resuelto (antes TL 30 s) |
| `scored_0233` | 32 | 1.837 | `TIME_LIMIT` (24,53 s) | `TIME_LIMIT` (24,51 s) | **`INFEASIBLE` (20,25 s)** | 986 → 946 | Resuelto (antes TL 30 s) |
| `scored_0880` | 32 | 2.033 | `TIME_LIMIT` (24,84 s) | `TIME_LIMIT` (24,78 s) | **`INFEASIBLE` (14,68 s)** | 1.229 → 888 | Resuelto |
| `scored_0221` | 34 | 2.319 | `TIME_LIMIT` (24,66 s) | `TIME_LIMIT` (24,71 s) | **`INFEASIBLE` (19,35 s)** | 864 → 864 | Resuelto (antes TL 30 s) |
| `scored_0777` | 34 | 2.163 | `TIME_LIMIT` (24,63 s) | `TIME_LIMIT` (24,71 s) | `TIME_LIMIT` (24,82 s) | 945 → 849 | — |
| **Resumen** | — | — | **2/10 INF** (227,62 s) | **4/10 INF** (209,92 s) | **9/10 INF** (145,21 s) | **596,9 → 527,1** | **+7 modelos cerrados** |

**¿Qué pierde HiGHS al reiniciarse en modo particionado (`scored_0989`)?** En G7, particionar en turnos de 5 s con reinicio perdió los planos de corte generados en la raíz, las estadísticas de pseudo-costos de ramificación, el conflicto aprendido y las reducciones de presolve globales: 300 s particionados quedaron en `TIME_LIMIT`, mientras que `M0` continuo resolvió en 15,68 s y `M2` continuo en **3,79 s**.

---

## 6. Validación Independiente, Certificados y Carteras

- **Certificados archivados en `certificates/`:** **49 archivos JSON** — **34 globalmente completos** (14 `practice_low` + 3 `scored` × 2 motores A1/A2) y **15 restringidos de banco finito** (explícitamente marcados `is_globally_complete: false`).
- **Carteras validadas (`portfolios/verification.json` + replay externo `validate_submission.py`):**
  - **Práctica:** [portfolios/practice.csv](portfolios/practice.csv) — **200 programas válidos, 31.325 instrucciones** (SHA-256: `f945aebc317100e06fdb955468abcbebcff9d34ac9282f50b8f5d67af46088a8`).
  - **Scored elegible:** [portfolios/scored.csv](portfolios/scored.csv) — **97 programas válidos, 12.372 instrucciones** (SHA-256: `42e6d7d594ee205bcde6cf750a86854225ff325b9ff996a0e4939b4c4eadb1b8`, 0 IDs `tkm2261`, inmutabilidad de baselines confirmada).

---

## 7. Respuestas a las 9 Preguntas del Informe Final

1. **¿Se encontró alguna mejora scored?** No ($\Delta L = 0$ en práctica y en los 97 `scored` elegibles).
2. **¿Qué puzzles fueron resueltos exactamente?** Con optimalidad **global** certificada de forma cruzada por A1 y A2: los **14/14** puzzles de `practice_low` y **3/12** de `scored_12` (`scored_0798` $L^*=2$, `scored_0887` $L^*=3$, `scored_0883` $L^*=7$). Con optimalidad **restringida al banco C3**: **9/10** modelos de Experimento C resueltos `INFEASIBLE` por M2.
3. **¿Qué cotas inferiores se demostraron?** Cotas globales exactas $L^* = L$ en los 17 puzzles arriba listados, y cotas inferiores globales estrictamente admisibles $LB \in [12, 18]$ en los 9 puzzles restantes de `scored_12` (`scored_0014` $\ge 12$, `scored_0957` $\ge 13$, `scored_0981` $\ge 14$, `scored_0630`/`0880` $\ge 15$, `scored_0221`/`0777` $\ge 16$, `scored_0654`/`0233` $\ge 18$).
4. **¿Qué métodos escalan mejor?** Para síntesis global exacta *ab initio*, **A2 (C++20 IDA* con TT)** escala mucho mejor que A1 (MILP indexado por dominio): es ~100× más rápido en dominios pequeños y maneja `value_limit` hasta $10^{12}$ sin explosión de variables. Para selección sobre bancos finitos, **A3 `M2` continuo** domina ampliamente a `M0`, `M1` y al MILP particionado.
5. **¿Qué restricciones dominan el costo?** En A1, la cardinalidad del dominio `value_limit` domina las variables ($O(K \cdot \text{limit}^2)$). En A2, el factor de ramificación cuadrático $O(|V|^2)$ a partir de profundidad $\ge 12$ impide cerrar la brecha entre $LB$ (12–18) y $L$ (24–34). En A3, las componentes fuertemente conexas cíclicas (`scc_max` hasta 1.229) y la relajación débil de productores no consumidos dominaban el tiempo de HiGHS antes de `M2`.
6. **¿Qué mejoras de formulación funcionaron?** En `M2`: (a) variables explícitas `y_v` (redujo `nnz` promedio de 23.583 a 15.610–18.834), (b) desigualdades válidas de consumidores activos ($y_v \le \sum_{r \ni v} x_r$), (c) cortes de 2-ciclos, y (d) eliminación sin pérdida de reglas dominadas por semillas (redujo `scc_max` promedio de 596,9 a 527,1). En conjunto pasaron de 2/10 a **9/10** modelos cerrados en 25 s.
7. **¿Qué instancias siguen inconclusas?** Globalmente: los 9 puzzles de `scored_12` con $L \in [24, 34]$. Sobre el banco finito C3 con `M2` (25 s): únicamente `scored_0777` (y `scored_0137` fuera de `scored_12`).
8. **¿Cuál es el mejor frontier validado?** Práctica: **31.325** (200/200 válidos); Scored elegible: **12.372** (97/97 válidos); referencia histórica completa: **128.182**.
9. **¿Qué dirección de investigación se recomienda?** Ahora que **M2** certifica `INFEASIBLE` sobre el banco C3 en 3–20 s para 9/10 de los puzzles más duros, queda demostrado que **el banco C3 está esencialmente agotado** para esos puzzles. Para romper el estancamiento se necesita generar **nuevos productores fuera del banco actual** mediante: (a) **búsqueda bidireccional exacta en C++** (expandiendo hacia atrás desde las metas con factorización/residuos + tabla de encuentros con expansión hacia adelante en A2, reduciendo la profundidad efectiva de $L$ a $L/2 \approx 12$ donde A2 ya opera!), y (b) **pricing dual (column generation)** aprovechando la velocidad de `M2` para guiar qué nuevos valores intermedios tienen costo reducido negativo.
