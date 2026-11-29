# G11 — Family-Aware Macro Arithmetic Synthesis · Informe Técnico Final

**Run ID:** `cycle_g11_macro01`
**Directorio:** `experiments/research_coordination/runs/cycle_g11_macro01/`
**Pregunta central:** *¿Podemos descubrir construcciones aritméticas globalmente diferentes del incumbente, especializando la búsqueda por familia, y convertirlas en programas `scored` físicamente más cortos?*

---

## 1. Resumen Ejecutivo

1. **Éxito metodológico (Sección 21 — CUMPLIDO):** Sobre un benchmark congelado de **20 pares de mejoras globales conocidas** (4 por cada una de las 5 familias, splits disjuntos `dev: 5 / calibration: 5 / holdout: 10`, testigos estrictamente aislados) donde el control empírico **G10 recuperó 0/20 casos (0 instrucciones ahorradas en 6,29 s CPU)**:
   - **A2 (Macro Arithmetic Decomposition):** recuperó **20/20** mejoras físicas válidas (**4.614 / 5.924 = 77,89 %** de la brecha total; **79,73 %** promedio; **6,23 s** CPU — presupuesto equivalente a G10).
   - **A3 (Bidirectional C++20 Engine):** recuperó **20/20** mejoras físicas válidas (**4.502 / 5.924 = 76,00 %** de la brecha total; **81,03 %** promedio; **2,23 s** CPU — **0,11 s/mejora**).
   - **A2 + A3 + A4 (Recombinación MILP M2):** recuperó **20/20** (**4.954 / 5.924 = 83,63 %** de la brecha total; **86,61 %** promedio), superando estrictamente a ambos motores individuales en 13/16 casos no-`tiny`.
2. **Éxito científico (Sección 23 — CUMPLIDO):**
   - **A1 (Family Classifier):** alcanzó **0,9600 Accuracy / 0,9562 Macro-F1 / 0,9510 Balanced Accuracy / 0,0678 Brier / 0,0211 ECE** en CV estratificada 5-fold sobre los 200 puzzles de práctica con 106 features puramente aritméticas (0 filtración auditada por A5).
   - **Complementariedad por familia:** en E2, **A2 Macro** dominó `independent` y `shared`; **A3 Bidireccional C++20** dominó `multiplicative` (84 %–90 % vs 72 %–77 %) y fue 2,8× más rápido; ambos resolvieron `tiny` al 100 % exacto.
   - **Ablación E4 (CPU equiparada en `holdout`):** la especialización por familia redujo el CPU de síntesis en **-15,4 %** (`macro`, +18,2 % ahorro/s) y **-10,9 %** (`combined`, +12,2 % ahorro/s) a igual calidad (77,79 % de la brecha), mientras que la **recombinación MILP M2 sobre A2 + A3** aportó el salto cualitativo de **+5,84 pp** (`77,79 % → 83,63 %`).
3. **Éxito competitivo en `scored` (Sección 22 — RESULTADO NEGATIVO REGISTRADO):**
   - **0 mejoras estructurales y 0 mejoras físicas** en el piloto estratificado **E3a** (18 IDs `scored` elegibles), en la pasada profunda **E3b** (6 `scored` no-`tiny` más cortos) y en el enriquecimiento con banco MITM + M2 **E3c** (10 `scored` no-`tiny` más cortos, pools de 2.346–2.751 reglas: 9/10 `INFEASIBLE` sobre el banco finito y 1/10 `TIME_LIMIT`).
   - Los 3 puzzles `tiny` elegibles (`scored_0798`: 2, `scored_0887`: 3, `scored_0883`: 7) fueron igualados exactamente por A2 y A3.
   - **Carteras consolidadas y validadas externamente (`validate_submission.py`):** Práctica **31.323** (200/200 válidos) y Scored elegible **12.372** (97/97 válidos; 0 IDs `tkm2261`; baselines inmutables).

---

## 2. Arquitectura Multi-Agente A1–A5 y Pruebas Unitarias (30/30 OK)

- **A1 (`classification/`):** `features.py` (106 features aritméticas deterministas), `models.py` (5 modelos puros en NumPy sin dependencias nuevas), `train_eval.py`, `scored_predictions.csv`, `reliability_report.md`. **5/5 tests OK**.
- **A2 (`macro_synthesis/macro_generator.py`):** 5 mecanismos globales *ab initio* (`base_decomp`, `mult_decomp`, `shared_hub_decomp`, `mixed_decomp`, `tiny_decomp`) + dispatcher consciente de familia y fallback multi-estrategia cuando `confidence < 0,70`. **5/5 tests OK**.
- **A3 (`bidirectional/bidirectional_synth.cpp` + `bidirectional_engine.py`):** Motor C++20 (`g++ -std=c++20 -O3 -march=native -Wall -Wextra`, 0 warnings) con búsqueda forward anclada en semillas, obligaciones backward sin valores gratuitos, meet-in-the-middle multi-paso y doble verificación (`__int128` en C++ + replay arbitrario en Python). **5/5 tests OK**.
- **A4 (`integration/circuit_integrator.py`):** Verificación/poda de DAGs, recombinación selectiva MILP **M2** (G8/HiGHS vía `/tmp/santa-cycle-milp`), compilación física **S0/S1/S3/S4** y no regresión estricta. **7/7 tests OK**.
- **A5 (`validator/validate_g11.py`):** Replay independiente de 48 registros, auditoría de DAGs/ciclos, procedencia (`tkm2261`), auditoría de clasificación (0 filtración), integridad del benchmark E2 y consolidación con `validate_submission.py`. **6/6 suites OK**.

---

## 3. E1 — Clasificación Supervisada de Familias

Entrenamiento sobre `practice_puzzles.csv` (200 puzzles; 0 uso de `family`, `design_tier`, `lower_bound` ni programas incumbentes como predictores; CV estratificada 5-fold, `seed=42`):

| Modelo | Accuracy | Balanced Acc | Macro-F1 | Brier | Log-Loss | ECE | Gap Train-CV F1 | CPU (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| DummyClassifier | 0,2550 | 0,2000 | 0,0813 | 0,7805 | 1,5510 | 0,0000 | 0,0000 | 0,00 |
| HeuristicRules | 0,8500 | 0,8624 | 0,8674 | 0,2720 | 0,6310 | 0,0100 | -0,0001 | 0,00 |
| **LogisticRegression (L2)** | **0,9600** | **0,9510** | **0,9562** | **0,0678** | **0,1232** | **0,0211** | +0,0438 | 0,12 |
| RandomForest | 0,9500 | 0,9566 | 0,9556 | 0,0916 | 0,2026 | 0,0845 | +0,0444 | 8,10 |
| HistGradientBoosting | 0,9500 | 0,9574 | 0,9561 | 0,0719 | 0,1455 | 0,0283 | +0,0439 | 11,30 |

- **Predicciones congeladas sobre los 97 `scored` elegibles** (`classification/scored_predictions.csv`; estimaciones probabilísticas, **no** etiquetas oficiales): `shared`: 26, `independent`: 25, `multiplicative`: 23, `mixed`: 20, `tiny`: 3.
- **Incertidumbre:** confianza media `0,9442` (mediana `0,9936`, min `0,5054`), `7/97` casos con `confidence < 0,70` (en los que G11 activa automáticamente la cartera multi-estrategia).

---

## 4. E2 — Benchmark de Mejoras Globales vs Control G10

Benchmark congelado (`benchmarks/e2_benchmark_manifest.json`, auditado por A5: `valid: true`, `splits_disjoint: true`, `witness_leakage_free: true`, `g10_control_verified: true`): 20 pares válidos (`dev: 5`, `calibration: 5`, `holdout: 10`), 4 por familia, brecha total conocida = **5.924 instrucciones** (`incumbent = 7.976`, `witness = 2.052`).

| Motor | Casos mejorados | Recall | Recall >=50% brecha | Ahorro físico total | % Brecha total | % Brecha media | CPU total (s) | CPU / mejora (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Control G10 (congelado)** | **0 / 20** | 0,0 % | 0,0 % | 0 | 0,00 % | 0,00 % | 6,29 | — |
| **A2 Macro Decomposition** | **20 / 20** | 100,0 % | 100,0 % | 4.614 | 77,89 % | 79,73 % | 6,23 | 0,31 |
| **A3 Bidirectional C++20** | **20 / 20** | 100,0 % | 100,0 % | 4.502 | 76,00 % | 81,03 % | 2,23 | 0,11 |
| **A2 + A3 + A4 (MILP M2)** | **20 / 20** | 100,0 % | 100,0 % | **4.954** | **83,63 %** | **86,61 %** | 22,90 | 1,15 |

- **Decisión de promoción a E3 `scored`:** **PROMOVIDO** (ambos motores superan masivamente al control G10 0/20 con CPU comparable, incluyendo 10/10 en `holdout`).

---

## 5. E3 — Evaluación sobre `scored` Elegibles (97 IDs, 0 `tkm2261`)

- **E3a (Piloto estratificado, 18 IDs):** cubriendo las 5 familias predichas + 3 casos inciertos (`confidence < 0,70`). **0 mejoras estructurales/físicas** en 2,21 s CPU. Los 3 `tiny` (`2`, `3`, `7`) se igualaron exactamente. En no-`tiny`, la síntesis *ab initio* A2/A3 produjo DAGs `1,5×–2,0×` más largos que el frontier público (p. ej., `scored_0014`: A3=37 vs inc=24; `scored_0981`: A3=38 vs inc=25; `scored_0957`: A3=40 vs inc=26; `scored_0654`: A3=47 vs inc=30).
- **E3b (Pasada profunda sobre los 6 no-`tiny` más cortos):** **0 mejoras** (curva plana porque las heurísticas *ab initio* convergen en < 40 ms sin acercarse al frontier).
- **E3c (Banco enriquecido A2 + A3 + MITM directo + MILP M2 sobre los 10 no-`tiny` más cortos, `len 24..49`):** pools de **2.346–2.751 reglas** por puzzle (~2.000 reglas MITM directas añadidas). **9/10 `INFEASIBLE`** en 0,04–0,18 s cada uno y **1/10 `TIME_LIMIT`** (`scored_0880`, 5,93 s); **0 mejoras**.
- **Nota epistemológica estricta:** `INFEASIBLE` certifica ausencia de mejora **únicamente dentro del banco finito evaluado**, no optimalidad global.

---

## 6. E4 — Estudio de Ablación (`holdout` E2, 10 puzzles, CPU equiparada = 0,40 s)

| Configuración | Recall | Ahorro físico | % Brecha total | CPU síntesis (s) | CPU total (s) | Ahorro / s síntesis |
|---|---:|---:|---:|---:|---:|---:|
| `macro_blind` | 10/10 | 2.935 | 77,79 % | 1,0896 | 3,2099 | 2.693,65 |
| `macro_family_aware` | 10/10 | 2.935 | 77,79 % | **0,9218** (-15,4 %) | **2,9429** | **3.183,99** (+18,2 %) |
| `bidir_blind` | 10/10 | 2.780 | 73,68 % | 0,0261 | 1,2241 | 106.513,41 |
| `bidir_family_aware` | 10/10 | 2.778 | 73,63 % | **0,0228** (-12,6 %) | **1,1380** | **121.842,11** (+14,4 %) |
| `combined_blind` | 10/10 | 2.935 | 77,79 % | 0,9090 | 2,6932 | 3.228,82 |
| `combined_family_aware` | 10/10 | 2.935 | 77,79 % | **0,8100** (-10,9 %) | **2,6553** | **3.623,46** (+12,2 %) |

**Conclusión de E4:** La clasificación de familias acelera consistentemente la síntesis (**11 %–15 % menos CPU** a calidad equivalente), mientras que el salto cualitativo de recuperación global (**+5,84 pp** en E2) proviene de combinar la diversidad estructural de **A2 + A3** mediante **recombinación MILP M2**.

---

## 7. Diagnóstico Científico y Próximo Paso Recomendado

- **Qué funciona:** G11 demostró que los generadores globales *ab initio* (A2 macro + A3 bidireccional C++20) acoplados a M2 recuperan **83,6 %** de mejoras globales inaccesibles a G10 (0 %).
- **Por qué aún no rompe el frontier `scored` (12.372):** El frontier público `scored` fue pulido intensivamente con DAG-LNS y búsquedas de grafos; un constructor *ab initio* de una sola pasada queda ~50 % por encima, y las 2.000 reglas MITM de 1 paso no generan los **hubs intermedios profundos de 2–4 pasos** necesarios para sustituir bloques completos de 10–25 instrucciones en los `scored` cortos (`len 24..34`).
- **Camino siguiente (G12):** Búsqueda exacta/beam **multi-objetivo acoplada** sobre puzzles `scored` cortos (`scored_0014`, `scored_0981`, `scored_0630`, `scored_0957`) que mantenga estados parciales de DAG completo (profundidad 12–15 en C++20 con tablas de transposición y poda por cota inferior de targets restantes), o bien **re-síntesis macro guiada por destrucción grande (Large-Block Macro Destruction)** que elimine 40 %–60 % del DAG incumbente (no `size <= 12` como G10) y reconstruya ese subproblema multi-meta con A2/A3 + M2.
