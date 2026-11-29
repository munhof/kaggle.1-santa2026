# Santa 2026 · Informe Final del Ciclo `cycle_gemini_s4_g5` (S4 Beam Compiler + G5 Independent Scaffolds + MILP 4 Brazos)

## 1. Resumen Ejecutivo

- **Práctica consolidada (200/200 válidos):** **`31.329 → 31.326` instrucciones** (**−3 instrucciones físicas validadas** vía `S4 Beam Compiler`, `0` regresiones, `validate_submission.py` OK).
- **S1 elegible (97/97 válidos, excluyendo `scored_0223`, `scored_0287`, `scored_0369`):** **`12.372 → 12.372` instrucciones** (`0` ahorro, `0` regresiones, `0` IDs `tkm2261`).
- **Línea 1 (S4 Beam Compiler):** convirtió **3 de 7 instrucciones latentes** (`practice_0078`: `239→237`, `practice_0035`: `233→232` con **0 recomputaciones** en `< 0,85 s` CPU) y recortó el spill en `97–192` pasos frente a `S0/S1/S3` en los otros dos DAG (`practice_0076`, `practice_0057`).
- **Línea 2 & 3 (G5-A + G5-B + MILP):** ambos constructores independientes en C++20 generaron bancos masivamente ortogonales al frontier de `128.182` (**distancia Jaccard `0,964–0,969`**, **`+18.316` productores exclusivos frente a `prev`**, elevando el pool combinado S1 a **`62.459` reglas**), pero MILP certificó `86 INFEASIBLE` y `11 TIME_LIMIT` bajo el corte `L - 1`.

---

## 2. Línea 1 — S4 Beam Compiler (4 DAG con Mejora Estructural Latente)

Comparación exacta sobre los mismos 4 DAG congelados (`s4_compiler/four_dags.json`), `beam_width=24`, tope `15 s/puzzle`:

| Puzzle | Base | DAG | Latente | S0 (re / pico) | S1 (re / pico) | S3 (re / pico) | **S4 (re / pico)** | Ahorro físico | CPU S4 (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `practice_0076` | 289 | 286 | 3 | 489 (203 / 76) | 394 (108 / 62) | 433 (147 / 54) | **297** (11 / 53) | **0** | 15,01 |
| `practice_0078` | 239 | 237 | 2 | 267 (30 / 56) | 280 (43 / 56) | 379 (142 / 53) | **237** (0 / 47) | **2** | 0,84 |
| `practice_0057` | 224 | 223 | 1 | 383 (160 / 63) | 318 (95 / 69) | 322 (99 / 50) | **240** (17 / 50) | **0** | 11,35 |
| `practice_0035` | 233 | 232 | 1 | 343 (111 / 61) | 330 (98 / 61) | 345 (113 / 52) | **232** (0 / 48) | **1** | 0,81 |
| **Total** | **985** | **978** | **7** | 1.482 | 1.322 | 1.479 | **1.006** | **3 / 7** | **28,02** |

Tests unitarios: `s4_compiler/test_s4.py` → **5/5 OK** (`0,043 s`).

---

## 3. Línea 2 y Línea 3 — Bancos Independientes (G5-A / G5-B) y Evaluación MILP (4 Brazos)

Presupuesto MILP: `2,0 s/puzzle` en HiGHS (`threads=1`). Constructores G5-A (`3,0 s/puzzle`, `4 workers`, `6/6` tests OK) y G5-B (`3,0 s/puzzle`, `4 workers`, `6/6` tests OK) partieron **exclusivamente** de `(starting_values, targets, value_limit)` sin acceso a recetas ni valores del incumbente.

### 3.1 Complementariedad y Distancia Estructural

| Cohorte | Prod. excl. `prev` | Prod. excl. `G5-A` (vs inc / vs prev) | Prod. excl. `G5-B` (vs inc / vs prev) | Solapamiento `G5-A ∩ G5-B` | Jaccard media `G5-A` | Jaccard media `G5-B` |
|---|---:|---:|---:|---:|---:|---:|
| `calibration20` (20) | 10.819 | 3.780 / **3.603** | 6.920 / **6.733** | 200 | **0,8793** | **0,8805** |
| `S1 elegible` (97) | 32.258 | 10.119 / **9.793** | 8.855 / **8.523** | 644 | **0,9689** | **0,9640** |

### 3.2 Resultados MILP — Práctica (`calibration20`, baseline `31.329`)

| Brazo | DAGs válidos | Reglas pool | Prod. nuevos | Jaccard media | Mejoras est. | Mejoras fís. (S0–S3) | Ahorro | CPU (s) | Estados MILP (`OPT` / `INF` / `TL`) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `prev` | 2.963 | 13.435 | 10.819 | 0,3185 | 4 | 0 | 0 | 12,28 | 2 / 15 / 3 |
| `g5a` | 98 | 6.396 | 3.780 | 0,8793 | 0 | 0 | 0 | 4,16 | 0 / 18 / 2 |
| `g5b` | 109 | 9.536 | 6.920 | 0,8805 | 0 | 0 | 0 | 6,15 | 0 / 18 / 2 |
| **`combined`** | **3.170** | **23.632** | **21.016** | **0,3552** | **4** | **0** | **0** | **20,74** | **2 / 9 / 9** |

### 3.3 Resultados MILP — S1 Elegible (`97` puzzles, baseline `12.372`)

| Brazo | DAGs válidos | Reglas pool | Prod. nuevos | Jaccard media | Mejoras est. | Mejoras fís. | Ahorro | CPU (s) | Estados MILP (`OPT` / `INF` / `TL`) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `prev` | 13.164 | 44.630 | 32.258 | 0,1358 | 0 | 0 | 0 | 15,16 | 0 / 95 / 2 |
| `g5a` | 310 | 22.491 | 10.119 | 0,9689 | 0 | 0 | 0 | 5,04 | 0 / 96 / 1 |
| `g5b` | 241 | 21.227 | 8.855 | 0,9640 | 0 | 0 | 0 | 3,19 | 0 / 96 / 1 |
| **`combined`** | **13.715** | **62.459** | **50.087** | **0,1692** | **0** | **0** | **0** | **29,20** | **0 / 86 / 11** |

*Nota epistemológica: `INFEASIBLE` certifica exclusivamente que no existe un DAG estrictamente más corto dentro del banco finito de `62.459` reglas evaluado; no implica optimalidad global.*

---

## 4. Diagnóstico Estratégico: Por qué `S4` Ganó y Por qué `G5` No Desbloqueó S1 Todavía

1. **S4 Beam Compiler es una mejora estructural permanente del compilador:** al integrar búsqueda beam con presión de registros + desalojo ponderado por costo de rematerialización, convirtió **3/7** pasos latentes en práctica (`31.329 → 31.326`) y redujo el spill en más de 100 pasos en los otros dos DAG. Conviene integrarlo como fallback opcional tras `S0/S1/S3`.
2. **La paradoja de ortogonalidad extrema en G5 (`Jaccard = 0,964–0,969`):**
   - Los bancos anteriores (`prev`, Jaccard `0,136`) eran **demasiado cercanos** al incumbente de `128.182` (perturbaciones locales de 1–2 nodos ya saturadas).
   - Los bancos totalmente independientes (`G5-A`, `G5-B`, Jaccard `0,966`) son **demasiado ortogonales**: al no compartir casi ningún valor intermedio ("nodos puente") con el incumbente y medir `L + 15..30` globalmente, el MILP no puede injertar una sub-rama barata de G5 dentro del incumbente sin pagar el scaffold entero de G5.
3. **Siguiente paso de mayor potencial para lograr las primeras mejoras puntuables en S1:**
   - **Destrucción/Re-síntesis de Macro-Regiones Ancladas (`Jaccard objetivo 0,30–0,60`):** en vez de destruir 2–4 metas (demasiado chico) o el 100% del puzzle (sin nodos puente), destruir **bloques de 6–12 metas o la mitad inferior del scaffold** conservando el resto del DAG del incumbente como **frontera de nodos puente gratuitos**, y re-sintetizar ese bloque con los motores C++ de **G5-A / G5-B** (múltiples bases, power ladders, MST relacional), luego recombinar con **MILP** y compilar con **S4**.
   - También re-evaluar los `11` puzzles `TIME_LIMIT` de `combined/scored` con mayor tiempo MILP (`10–15 s`) o poda de productores sin nodos puente compartidos.

---

## 5. Carteras Consolidadas y Validación Independiente (A4)

- **Práctica consolidada:** [combined_practice.csv](validator/final/combined_practice.csv) → **`200 programas válidos, 31326 instrucciones`** (`−3` vs `31.329`, `0` regresiones).
- **S1 elegible consolidada:** [combined_scored.csv](validator/final/combined_scored.csv) → **`97 programas válidos, 12372 instrucciones`** (`0` regresiones, `0` IDs `tkm2261`).
- **Manifiesto SHA-256 y reporte de validación:** [manifest.json](validator/final/manifest.json) · [validation_report.md](validator/final/validation_report.md).
