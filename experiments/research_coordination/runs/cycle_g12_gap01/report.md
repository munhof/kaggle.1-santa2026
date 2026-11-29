# G12 — Frontier-Gap Guided Search · Informe Técnico Final

**Run ID:** `cycle_g12_gap01`
**Directorio:** `experiments/research_coordination/runs/cycle_g12_gap01/`
**Recuperación:** Continuado sin reinicio desde el estado preservado tras la interrupción por cuota (`recovery_manifest.json`).
**Pregunta central:** *¿Podemos transformar la diversidad estructural de G11 en circuitos suficientemente cercanos al incumbente para obtener finalmente mejoras físicas `scored`?*

---

## 1. Resumen Ejecutivo

1. **Diagnóstico del Frontier Gap (E1 — A1, 48 puzzles / 144 registros, 100 % compilaciones válidas):**
   - Frente al frontier optimizado (`practice` 31.323 + `scored` 12.372; 23 puzzles no-`tiny`), los generadores *ab initio* de G11 tenían **0,0 % de candidatos en `+1..+3`** y **91,3 % en `> +10`** (mediana $\Delta_D = +29$, media $+63,3$, ratio mediano **$1,55\times$**).
   - **100 % de la brecha (+63,3 instrucciones)** provenía de la **explosión de productores privados** (**113,1** en G11 vs **48,0** en el incumbente, **$2,36\times$**), junto con un universo de valores no-meta casi disjunto (**Jaccard mediano 2,0 %**, solapamiento no-meta **6,2 %**), déficit de restas (**22,4 %** vs **29,5 %**) y spill severo en `independent` difícil (`scored_0514`: `+103`).
2. **Validación en Benchmark Small-Gap 1–10 instrucciones (E2 — A2/A3/A4/A5, 20 casos, 4/familia, splits disjuntos `dev: 5 / calibration: 5 / holdout: 10`):**
   - Benchmark auditado al 100 % por A5 (`valid: true`, 0 instrucciones muertas, 0 degradaciones de scheduling, 0 filtración de testigos, control empírico **G10 = 0/20**).
   - **G11 Macro:** `4/20` (`20,0 %`, solo los 4 `tiny`; `12/89 = 13,48 %` de brecha).
   - **G11 Bidirectional:** `5/20` (`25,0 %`; `14/89 = 15,73 %`).
   - **G12 Guided (C5):** `7/20` (`35,0 %`; `36/89 = 40,45 %` en `0,72 s` CPU).
   - **G12 Guided + M2:** **`16/20` (`80,0 %` recall, `71/89 = 79,78 %` de brecha recuperada, 73 productores exclusivos nuevos seleccionados por M2 en `2,36 s` CPU)** — y en **`holdout-10`: `9/10` (`90,0 %` recall, `39/44 = 88,64 %`, 44 productores nuevos)**. Incluso superó en `-1` al witness de 31.323 en `practice_0120` (`139 → 138`) y `practice_0170` (`27 → 26`).
   - **Decisión de promoción a E3 `scored`:** **PROMOVIDO**.
3. **Ablación Causal E4 (`C0..C5 + C5+M2` en `holdout-10`, CPU equiparada = 1,0 s):**
   - `C0`, `C1` (solo costo), `C2` (costo + penalización privados sin compatibilidad) y `C3` (costo + restas sin compatibilidad) permanecen todos en gap mediano `+96` y recall `2/10` (`15,9 %`).
   - **C4 (Costo + Compatibilidad H3)** produce el quiebre causal: gap mediano **`+96 → 0`**, productores privados **`137,9 → 24,0` (-82,6 %)**, overlap útil **`0,081 → 0,411` (5×)** y recall `5/10` (`50,0 %`).
   - **Sinergia demostrada:** C5 solo recupera `4/10` y G11 solo `2/10`, pero **combinar los candidatos compatibles cercanos al frontier de C5 con los productores globales complementarios de G11 dentro de A4 M2 MILP** dispara la recuperación en `holdout-10` a **`9/10` (`88,64 %`)**.
4. **Evaluación sobre los 97 `scored` elegibles (E3a piloto 20 + E3b expansión 77 + E3c Tier T2 sobre los 6 no-`tiny` más cortos — 0 `tkm2261`):**
   - **Progreso real en proximidad al frontier:** G12 generó **176 candidatos en `<= 0`** (en 25/97 puzzles) y **143 candidatos en `+1..+3`** (en 25/97 puzzles), frente a **0,0 %** de G11 en no-`tiny`.
   - **Resultado competitivo en `scored` (RESULTADO NEGATIVO REGISTRADO):** **0 mejoras estructurales y 0 mejoras físicas** en los 97 `scored` elegibles (97/97 `INFEASIBLE` en T1 y 6/6 `INFEASIBLE` en T2 sobre los bancos finitos M2 en `30,76 s` CPU total).
   - **Carteras consolidadas y validadas externamente (`validate_submission.py`):** Práctica **31.323** (200/200 válidos) y Scored elegible **12.372** (97/97 válidos; 0 regresiones; baselines inmutables).

---

## 2. Tablas Comparativas Principales

### 2.1 E2 — Benchmark Small-Gap (20 casos totales / 10 `holdout`, brechas `+1..+10`)

| Método | Recall (All-20) | Ahorro (All-20) | Recall (Holdout-10) | Ahorro (Holdout-10) | Gap med. $\Delta_D$ | Privados (med.) | Nuevos prod. M2 | CPU total (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **G10 control** | 0/20 (0 %) | 0/89 (0,0 %) | 0/10 (0 %) | 0/44 (0,0 %) | — | — | 0 | 1,75 |
| **G11 Macro** | 4/20 (20 %) | 12/89 (13,5 %) | 2/10 (20 %) | 7/44 (15,9 %) | +76 | 117,3 | 0 | 3,01 |
| **G11 Bidirectional** | 5/20 (25 %) | 14/89 (15,7 %) | 2/10 (20 %) | 7/44 (15,9 %) | +34 | 105,9 | 0 | 1,86 |
| **G12 Guided (C5)** | 7/20 (35 %) | 36/89 (40,5 %) | 4/10 (40 %) | 21/44 (47,7 %) | **0** | **11,9** | 0 | **0,72** |
| **G12 Guided + M2** | **16/20 (80 %)** | **71/89 (79,8 %)** | **9/10 (90 %)** | **39/44 (88,6 %)** | **-2** | **11,9** | **73** (44 HO) | **2,36** |

### 2.2 E4 — Ablación Causal `C0..C5` (`holdout-10`, CPU equiparada = 1,0 s)

| Variante | Costo | Privados (H1) | Restas (H2) | Compat. (H3) | Recall | Ahorro % | Gap med. $\Delta_D$ | Privados | Overlap útil | Restas % | CPU (s) |
|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| **C0** | No | No | No | No | 2/10 | 15,9 % | +96 | 137,9 | 0,081 | 26,3 % | 1,92 |
| **C1** | Sí | No | No | No | 2/10 | 15,9 % | +96 | 151,7 | 0,086 | 23,0 % | 1,51 |
| **C2** | Sí | Sí | No | No | 2/10 | 15,9 % | +96 | 151,7 | 0,086 | 23,0 % | 1,50 |
| **C3** | Sí | No | Sí | No | 2/10 | 15,9 % | +96 | 144,6 | 0,084 | 24,5 % | 1,99 |
| **C4** | Sí | No | No | Sí | **5/10** | **50,0 %** | **0** | **24,0** | **0,411** | 14,9 % | **0,25** |
| **C5** | Sí | Sí | Sí | Sí | 4/10 | 47,7 % | **0** | **19,1** | 0,314 | 12,5 % | 0,45 |
| **C5+G11+M2 (E2)** | Sí | Sí | Sí | Sí (+M2) | **9/10** | **88,6 %** | **-2** | **19,1** | 0,314 | 12,5 % | 1,32 |

### 2.3 E3 — Proximidad al Frontier por Familia Predicha (97 `scored` elegibles)

| Familia predicha (G11 A1) | `n` | Puzzles con cand. $\le 0$ | Puzzles con cand. `+1..+3` | Total cand. `+1..+3` | Estado M2 (T1) | Mejoras estr. / fís. |
|---|---:|---:|---:|---:|---|---:|
| `shared` | 26 | **12** | **12** | **79** | 26 `INFEASIBLE` | 0 / 0 |
| `multiplicative` | 23 | 5 | 7 | 35 | 23 `INFEASIBLE` | 0 / 0 |
| `mixed` | 20 | 4 | 4 | 23 | 20 `INFEASIBLE` | 0 / 0 |
| `tiny` | 3 | 3 | 2 | 6 | 3 `INFEASIBLE` | 0 / 0 |
| `independent` | 25 | 1 | 0 | 0 | 25 `INFEASIBLE` | 0 / 0 |
| **Total `scored` elegibles** | **97** | **25** | **25** | **143** | **97 `INFEASIBLE`** | **0 / 0** |

---

## 3. Respuestas a las 12 Preguntas Requeridas (Sección 12)

1. **¿Qué distancia estructural separa G11 del frontier?** Sobre los 23 puzzles de frontier no-`tiny` (A1 E1: 8 práctica + 15 scored), la mediana es **$\Delta_D = +29$** (media $+63,3$, ratio mediano **$1,55\times$**; `0,0 %` en `+1..+3`, `91,3 %` en `> +10`).
2. **¿Cuánto de esa distancia proviene de productores privados?** Prácticamente el **100 %**: los candidatos G11 emiten **113,1** productores privados frente a **48,0** del incumbente (**+65,2**, ratio **$2,36\times$**), mientras que los hubs compartidos (`35,6` vs `37,5`) y la profundidad (`17,3` vs `16,7`) son casi idénticos.
3. **¿La guía de G12 reduce el gap?** **Sí, drásticamente cuando incluye compatibilidad (H3):** en E2 small-gap, el gap mediano cayó de `+76` (G11 Macro) / `+34` (G11 Bidir) a **`0`** (G12 directo) y **`-2`** (G12+M2); en `scored`, pasó de `0` candidatos no-`tiny` en `<= +3` a **176 candidatos en `<= 0`** y **143 en `+1..+3`**.
4. **¿Aumentar las restas mejora los circuitos?** En modo aislado desde semillas (`C3` vs `C1`), aumentó la proporción de restas (`23,0 % → 24,5 %`) y redujo levemente el gap medio (`83,3 → 82,3`) y privados (`151,7 → 144,6`), pero **no fue suficiente sin compatibilidad** para superar el 2/10 de recall.
5. **¿La compatibilidad con el incumbente mejora M2?** **Sí, de forma decisiva:** sin compatibilidad (G11), el Jaccard no-meta era `2,0 %` y M2 devolvía `INFEASIBLE` sin poder empalmar nada. Con compatibilidad (G12 C5 + G11 + M2), M2 seleccionó **73 productores exclusivos nuevos** en E2 All-20 (44 en `holdout-10`), elevando el recall en `holdout` de `4/10` (C5 solo) a **`9/10` (`88,64 %`)**.
6. **¿G12 recupera más mejoras small-gap que G11?** **Sí, por amplio margen:** **`16/20` (`80 %`)** y **`9/10` (`90 %`)** en `holdout` para G12+M2, frente a `5/20` (`25 %`) / `2/10` (`20 %`) de G11 Bidirectional, `4/20` (`20 %`) / `2/10` (`20 %`) de G11 Macro y `0/20` de G10.
7. **¿Cuántos candidatos llegan a `+1..+3`?** En E3 sobre los 97 `scored` elegibles: **143 candidatos en `+1..+3`** (en **25/97 puzzles**, concentrados en `shared` 12/26 y `multiplicative` 7/23) más **176 candidatos en `<= 0`**.
8. **¿Hay mejoras estructurales `scored`?** **No (0/97).** Todos los modelos M2 (97/97 en T1 y 6/6 en T2) cerraron `INFEASIBLE` sobre sus bancos finitos (lo que **no** prueba optimalidad global).
9. **¿Hay mejoras físicas `scored`?** **No (0/97).** Cartera `scored` consolidada y validada: **12.372 instrucciones** (97/97 válidos).
10. **¿Cuál fue el costo CPU?** Aproximadamente **~65 s totales** de CPU efectiva (E1 análisis ~15 s; A2 construcción + control G10 ~10 s; E2 evaluación 8,0 s; E4 ablación 8,5 s; E3 97 `scored` + T2 **30,76 s**; tests/validación < 3 s), muy por debajo del tope global de 600 s.
11. **¿Qué limitación concreta impide seguir mejorando en `scored`?** El incumbente `scored` ya carece de ineficiencias de bloques pequeños/medianos de profundidad 1–3 pasos respecto a su propio contexto (`guided_mitm` agota su vecindario en ~30–50 ms por puzzle, y en `independent` casi 0/25 puzzles generan alternativas en `<= +3`). Las mejoras restantes en `scored`, si existen, requieren **sustituir simultáneamente un hub profundo (profundidad 4–8) junto con 3–8 metas acopladas**, algo que ni la descomposición local de G10 ni los reemplazos de 1–3 pasos de `guided_mitm` alcanzan.
12. **¿Qué experimento posterior tendría mayor valor?** **Síntesis exacta/beam profunda en C++20 sobre subproblemas de 2–4 metas acopladas (profundidad 5–8) y puzzles `scored` cortos completos (`scored_0014`, `scored_0981`, `scored_0630`, `scored_0957`, `len 24..26`)** con tablas de transposición, simetría canónica y cotas inferiores exactas, acoplada a destrucción de bloques grandes (40–60 % del DAG) para generar productores verdaderamente profundos que alimenten a M2.
