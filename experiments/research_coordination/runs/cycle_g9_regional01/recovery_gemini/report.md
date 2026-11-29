# G9 — Exact Arithmetic Superoptimization · Informe Final de Recuperación y Diagnóstico

**Run ID:** `cycle_g9_regional01`  
**Recuperación:** `experiments/research_coordination/runs/cycle_g9_regional01/recovery_gemini/`  
**Manifiesto de recuperación:** [recovery_manifest.json](recovery_manifest.json)

---

## 1. Resumen Ejecutivo y Validación de las Dos Mejoras de Práctica

1. **Nueva mejor cartera de práctica validada: 31.323 instrucciones (200/200 válidos, $\Delta L = 2$).**
   - Ambas mejoras descubiertas por G9 fueron verificadas mediante auditoría de contrato, reconstrucción del DAG completo, ausencia de ciclos, compilación física, validación independiente ([validator/recovery_final.json](../validator/recovery_final.json)) y replay externo con `validate_submission.py`:
     - **`practice_0143`:** **136 → 135 instrucciones** (DAG 136 → 135, compilador ganador `S0`, contrato de tamaño 5 → 4).
     - **`practice_0087`:** **220 → 219 instrucciones** (DAG 220 → 219, compilador ganador `S3`, contrato de tamaño 10 → 9).
   - **Cartera consolidada de práctica:** [portfolios/recovery_final/practice.csv](../portfolios/recovery_final/practice.csv) — **`200 programas válidos, 31323 instrucciones`** (SHA-256: `457d430b0bc4103ca981c8325c59dd3d5b0b07ba3140de8dd8d0388b45fc41f5`).
2. **Cohorte `scored` elegible (97 puzzles, 0 IDs `tkm2261`):** se mantiene en **12.372 instrucciones** ([portfolios/recovery_final/scored.csv](../portfolios/recovery_final/scored.csv), SHA-256: `42e6d7d594ee205bcde6cf750a86854225ff325b9ff996a0e4939b4c4eadb1b8`, replay `97 programas válidos, 12372 instrucciones`).
3. **Estado de R1 / R2 / R3:**
   - **R1 (`scored_r1` + `scored_large_r1`):** **COMPLETE** — 96 contratos (65 `UNSAT`, 31 `TIME_LIMIT`, 0 `SAT`, 37,28 s CPU).
   - **R2 (`integration/r2_continuation/`):** **COMPLETE** — 6 regiones promovidas (3 práctica, 3 `scored`, 5 s cada una = 30,025 s CPU): **6/6 `TIME_LIMIT`**, 0 ahorros físicos, **0/3 avances de cota inferior en `scored`** (`scored_0946`: 5→5, `scored_0334`: 5→5, `scored_0784`: 5→5 tras 8,4M–8,8M estados cada una).
   - **R3:** **No llegó a comenzar** antes de la interrupción de Codex (solo existían dos borradores de tests inconclusos para `late_control`/`r3_control`). Dado que en R2 ninguna región `scored` avanzó su cota inferior ni produjo candidatos, según `protocol.md` no corresponde gastar CPU adicional en R3 sobre esas mismas regiones.
4. **CPU total medida de G9:** **142,57 s** (presupuesto global nominal: 480 s). Tests: **31/31** pruebas de módulos implementados aprobadas (los únicos 2 errores corresponden a los borradores inconclusos de Codex `integration/test_late_control.py` y `validator/test_validate_g9.py::test_run_path_scope`).

---

## 2. Comparación del Benchmark de Mejoras Conocidas (G8 vs G9 vs Controles)

Fuente: `benchmarks/{dev_r1,calibration_r1,holdout_r1,holdout_blind_r1}/results.jsonl` y [validator/holdout_verification.json](../validator/holdout_verification.json) (0 rechazos de validación).

| Split | Método | Recall físico | Ahorro total | CPU total (s) | CPU / mejora (s) |
|---|---|---:|---:|---:|---:|
| **dev_r1** | `G5-A` | 2/8 | 8 | 6,230 | 3,115 |
| **dev_r1** | `G8-full` | 2/8 | 8 | 6,070 | 3,035 |
| **dev_r1** | `LNS` | 2/8 | 8 | 5,974 | 2,987 |
| **dev_r1** | `G8-regional` | **6/8** | **31** | 1,813 | 0,302 |
| **dev_r1** | `G9` | **6/8** | **31** | **1,791** | **0,299** |
| **calibration_r1** | `G5-A` | 2/8 | 8 | 6,235 | 3,117 |
| **calibration_r1** | `G8-full` | 2/8 | 8 | 6,049 | 3,025 |
| **calibration_r1** | `LNS` | 4/8 | 19 | 6,195 | 1,549 |
| **calibration_r1** | `G8-regional` | **7/8** | **30** | **0,990** | **0,141** |
| **calibration_r1** | `G9` | **7/8** | **30** | 1,338 | 0,191 |
| **holdout_r1 (con pista de corte)** | `G5-A` | 2/8 | 8 | 6,033 | 3,017 |
| **holdout_r1 (con pista de corte)** | `G8-full` | 2/8 | 8 | 6,054 | 3,027 |
| **holdout_r1 (con pista de corte)** | `LNS` | 4/8 | 20 | 4,313 | 1,078 |
| **holdout_r1 (con pista de corte)** | `G8-regional` | **6/8** | **29** | **0,590** | **0,098** |
| **holdout_r1 (con pista de corte)** | `G9` | **6/8** | **29** | 0,642 | 0,107 |
| **holdout_blind_r1 (sin pistas)** | `G8-regional` | **6/8** | **25** | **0,580** | **0,097** |
| **holdout_blind_r1 (sin pistas)** | `G9` | **6/8** | **25** | 0,638 | 0,106 |

**Conclusión metodológica rigurosa:** **G9 NO supera a G8-regional.** Empatan exactamente en recall (6/8 dev, 7/8 cal, 6/8 holdout, 6/8 holdout sin pistas) y en instrucciones recuperadas (31, 30, 29, 25), con G8-regional levemente más rápido en calibration (0,99 s vs 1,34 s) y holdout (0,59 s vs 0,64 s). La ganancia real frente a `G8-full` (2/8) y `LNS` (4/8) provino de **la descomposición en contratos regionales exactos con múltiples salidas internas**, no de la regla de emisión temprana de G9. En todos los splits, los casos de clase **C** (mejoras históricas globales no locales, 0/2 en holdout) quedaron fuera del alcance de todos los motores.

---

## 3. Investigación Diagnóstica (Evidencia Medida vs Hipótesis)

### 3.1 ¿Qué transformación ahorró 1 instrucción en `practice_0143` (136 → 135)?
- **Evidencia medida:** En un scaffold interno de potencias de 2 (`size=5`, `inputs=2`, `outputs=[64, 4096, 65536, 1048576]`, **0 metas** en las salidas), el incumbente calculaba `256 = 1048576 / 4096` únicamente para computar `65536 = 256 * 256`. G9 eliminó `256` por completo y reemplazó `65536` por **`65536 = 64 * 1024`** (ambos operandos ya vivos en la región), reduciendo 5 productores a 4 en **< 10 ms**. No introdujo compartición nueva entre metas sino reutilización directa de valores del scaffold de potencias.

### 3.2 ¿Qué transformación ahorró 1 instrucción en `practice_0087` (220 → 219)?
- **Evidencia medida:** En un scaffold interno adyacente a la semilla `6` (`size=10`, `inputs=1` (`{6}`), `outputs=[1, 4, 5, 8, 32, 1024, 3328, 13312]`, **0 metas** en las salidas), el incumbente construía la cadena ascendente `1 = 6/6 → 2 = 1+1 → 4 = 2*2 → 5 = 4+1 → 8 = 2*4`. G9 eliminó `2 = 1 + 1` reescribiendo simultáneamente **3 nodos** e **invirtiendo el orden topológico de `4` y `5`**:
  - `5 = 4 + 1` → **`5 = 6 - 1`**
  - `4 = 2 * 2` → **`4 = 5 - 1`**
  - `8 = 2 * 4` → **`8 = 4 + 4`**
  Esto bajó la región de 10 a 9 productores y el programa físico de 220 a 219 mediante `S3`.

### 3.3 ¿Por qué DAG-LNS y los generadores anteriores (G5–G8) no encontraron estas soluciones?
- **Evidencia + explicación estructural:** En `practice_0087`, eliminar `2` exige **rewiring simultáneo de 3 productores acoplados con inversión topológica** (`4 → 5` pasa a `5 → 4`); las reescrituras locales de 1–2 nodos de DAG-LNS no pueden atravesar esa barrera sin crear un ciclo intermedio. Además, G5/G6 seleccionaban regiones centradas en *bloques de metas*, mientras que **ambos éxitos de G9 ocurrieron en scaffolds auxiliares puramente internos con 0 metas en las salidas**, `inputs <= 2` y `outputs >= 4`.

### 3.4 Anatomía de los 31 `TIME_LIMIT` vs 65 `UNSAT` en `scored` R1 y los 9 `SAT` en `practice`

| Conjunto y estado | $n$ | `avg_size` | `avg_in` | `avg_out` | `slack` medio ($\text{size}-1-\text{out}$) | `avg_states` | CPU total (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **`practice_r1` — `SAT`** | **4** | 6,50 | **2,00** | **4,75** | **0,75** | 1.282 | 0,03 |
| **`practice_large_r1` — `SAT`** | **5** | 10,40 | **2,40** | **7,80** | **1,60** | 14.613 | 0,08 |
| `scored_r1` — `UNSAT` | 36 | 6,31 | 4,00 | 3,69 | 1,62 | 168.910 | 4,04 |
| `scored_large_r1` — `UNSAT` | 29 | 10,66 | 2,59 | 9,41 | 0,25 | 20.744 | 0,59 |
| **`scored_r1` — `TIME_LIMIT`** | **12** | 7,08 | **6,75** | **1,92** | **4,16** | 1.624.683 | 12,03 |
| **`scored_large_r1` — `TIME_LIMIT`** | **19** | 10,26 | **8,47** | **3,53** | **5,73** | 1.491.766 | 19,05 |

- **Hallazgo central medido:** Los 31 `TIME_LIMIT` de `scored` R1 no fallan por tamaño absoluto del bloque (`avg_size` es casi igual a los `UNSAT`), sino por una **firma combinatoria específica**: **alto `input_count` (6,75–8,47)** combinado con **bajo `output_count` (1,92–3,53)**, lo que dispara el factor de ramificación inicial $O(\text{in}^2)$ y el *slack* de auxiliares libres (4–6 pasos). En contraste, **el 100 % de los `SAT` ganadores en práctica tuvieron `input_count <= 3` y `slack <= 2`**, resolviéndose en **< 16 ms** cada uno.

---

## 4. Recomendación Concreta para G10 (sin implementar todavía)

No aumentar CPU sobre regiones `TIME_LIMIT` de alto `input_count`, ni insistir en la poda de salida temprana de G9 (ya empatada por G8-regional).

**Propuesta G10 — *Exhaustive Low-Input Internal Scaffold Mining across all 97 Eligible Scored Puzzles*:**
1. **Filtrado estructural del selector de regiones:** Minar **exclusivamente** scaffolds auxiliares internos (potencias, cadenas adyacentes a semillas, subgrafos multiplicativos) con **`input_count <= 3`** y **`slack = size - 1 - out <= 3`** (el régimen exacto que produjo `practice_0143` y `practice_0087` en `< 16 ms`).
2. **Cobertura amplia sobre los 97 `scored` elegibles (no sólo 12 puzzles):** Como cada contrato con `in <= 3` se cierra (`SAT` o `UNSAT`) en **10–100 ms**, es posible barrer **centenares de scaffolds internos de los 97 puzzles elegibles** en menos de 60 s de CPU total sin caer en los `TIME_LIMIT` de `in >= 6`.
3. **Intercambio de frontera de 1 paso (*1-hop scaffold expansion*):** En los scaffolds `UNSAT` donde un auxiliar privado tiene un único consumidor cercano, ampliar el contrato 1 nodo hacia arriba/abajo manteniendo `in <= 3` para capturar inversiones topológicas de 3–4 nodos como la de `practice_0087`.
