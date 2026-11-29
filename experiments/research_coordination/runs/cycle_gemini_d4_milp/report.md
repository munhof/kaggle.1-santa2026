# Santa 2026 · Informe Consolidado del Ciclo `cycle_gemini_d4_milp` (D4 Multiobjetivo + Síntesis Aritmética + MILP Guiado)

## 1. Resumen Ejecutivo

- **Práctica (`calibration20`, cartera de 200 puzzles):** **`31.334 → 31.329` instrucciones** (**−5 instrucciones físicas validadas**, `200/200` programas válidos vía `validate_submission.py`).
  - Se confirmó **sinergia superaditiva real** al combinar los bancos: `prev` solo ahorró `1`, `d4` solo ahorró `1`, `arith` solo ahorró `0`, y **`combined` ahorró `5`** (desbloqueando **3 mejoras exclusivas por mezcla** en `practice_0042`, `practice_0044` vía `S3`, y `practice_0099`).
- **S1 elegible (97 puzzles puntuables, excluyendo `scored_0223`, `scored_0287`, `scored_0369`):** **`12.372 → 12.372` instrucciones** (`0` ahorro, `97/97` programas válidos, `0` IDs `tkm2261`).
  - El banco combinado reunió **`15.698` DAG válidos** y **`+30.736` productores nuevos** (`43.108` reglas totales). HiGHS MILP certificó infactibilidad del corte estricto `L - 1` sobre ese banco finito en **95/97 puzzles** (`2` `TIME_LIMIT`: `scored_0014`, `scored_0137`) en `14,59 s` totales. *Esto certifica infactibilidad del banco finito evaluado, nunca optimalidad global.*

---

## 2. Etapa 1 y Etapa 2 — Migración y Auditoría Previa

- **Configuración Gemini CLI:** creados [AGENTS.md](../../../../AGENTS.md), [GEMINI.md](../../../../GEMINI.md) (importando `@AGENTS.md`) y los 6 subagentes en `.gemini/agents/*.md` (`arithmetic`, `dag_lns`, `multistart`, `recombination`, `synthesis`, `validator`). La configuración de Codex en `.codex/` quedó intacta.
- **Auditoría independiente de bancos A1 y A3 por A4 ([bank_audit.json](a4_validator/bank_audit.json)):**
  - `9.130 / 9.130` DAGs válidos (**100% PASS**): `0` inválidos, `0` ciclos, `0` errores aritméticos, `0` IDs `tkm2261` o fuera de cohorte.
  - Práctica: `practice_d4` (`417` DAGs, `+670` prod.), `practice_arith` (`1.054` DAGs, `+2.706` prod.) → unión `+3.306` productores nuevos.
  - S1 elegible: `scored_d4` (`2.283` DAGs, `+4.420` prod.), `scored_arith` (`5.376` DAGs, `+14.846` prod.) → unión `+18.789` productores nuevos.

---

## 3. Resultados Comparativos de los 4 Brazos MILP (A2)

Presupuesto comparable: `2,0 s` por puzzle en HiGHS MILP (`threads=1`, `OPENBLAS_NUM_THREADS=1`).

### 3.1 Práctica (`calibration20`, baseline `31.334`)

| Brazo | Productores nuevos | Reglas en pool | DAGs válidos | Mejoras estructurales | Mejoras físicas | Ahorro | CPU MILP+comp (s) | Estados del solver (`OPTIMAL` / `INFEASIBLE` / `TIME_LIMIT` / `SKIP`) |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `prev` | 5.900 | 8.521 | 2.141 | 5 | 1 | **1** | 2,682 | 1 / 19 / 0 / 0 |
| `d4` | 670 | 3.291 | 417 | 1 | 1 | **1** | 0,258 | 0 / 19 / 0 / 1 |
| `arith` | 2.706 | 5.327 | 1.054 | 0 | 0 | **0** | 1,074 | 0 / 20 / 0 / 0 |
| **`combined`** | **9.083** | **11.704** | **3.612** | **9** | **5** | **5** | **8,754** | **6 / 12 / 2 / 0** |

*Generación previa de bancos en práctica:* A1 (`d4`): `25,91 s` CPU (`6,69 s` pared, `−1` directo en `practice_0066`); A3 (`arith`): `3,39 s` CPU.

#### Ahorro físico consolidado por puzzle (validado por A4)

| Puzzle | Base | Final | Ahorro | Agente ganador | Scheduler |
|---|---:|---:|---:|---|---|
| `practice_0030` | 129 | 128 | **1** | `a2_milp_combined` (empate `prev`) | `S0` |
| `practice_0042` | 150 | 149 | **1** | `a2_milp_combined` (exclusivo mezcla) | `S0` |
| `practice_0044` | 194 | 193 | **1** | `a2_milp_combined` (exclusivo mezcla) | **`S3`** |
| `practice_0066` | 99 | 98 | **1** | `a1_d4` (empate `d4`, `combined`) | `S0` |
| `practice_0099` | 117 | 116 | **1** | `a2_milp_combined` (exclusivo mezcla) | `S0` |
| **Total** | **31.334** | **31.329** | **5** | — | — |

*(Nota: `combined` también halló 4 mejoras estructurales en práctica — `practice_0076` `289→286`, `practice_0078` `239→237`, `practice_0057` `224→223`, `practice_0035` `233→232` — que no redujeron longitud física tras `S0/S1/S3`.)*

### 3.2 S1 Elegible (97 puzzles puntuables, baseline `12.372`)

| Brazo | Productores nuevos | Reglas en pool | DAGs válidos | Mejoras estructurales | Mejoras físicas | Ahorro | CPU MILP+comp (s) | Estados del solver (`OPTIMAL` / `INFEASIBLE` / `TIME_LIMIT` / `SKIP`) |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `prev` | 12.502 | 24.874 | 8.039 | 0 | 0 | **0** | 4,887 | 0 / 95 / 0 / 2 |
| `d4` | 4.420 | 16.792 | 2.283 | 0 | 0 | **0** | 1,184 | 0 / 96 / 0 / 1 |
| `arith` | 14.846 | 27.218 | 5.376 | 0 | 0 | **0** | 2,900 | 0 / 97 / 0 / 0 |
| **`combined`** | **30.736** | **43.108** | **15.698** | **0** | **0** | **0** | **14,586** | **0 / 95 / 2 / 0** |

*Generación previa de bancos en S1:* A1 (`d4`): `142,44 s` CPU (`36,29 s` pared); A3 (`arith`): `16,21 s` CPU.

---

## 4. Diagnóstico del Bloqueo en S1 (97 Elegibles)

- **¿Bloqueo en compilación física?** **No** (`structural_improvements = 0` en los 4 brazos).
- **¿Bloqueo en MILP (timeout / escalabilidad)?** **No** (`95/97` certificados `INFEASIBLE` en `14,59 s` totales; solo `scored_0014` y `scored_0137` alcanzaron `TIME_LIMIT` de 2 s).
- **¿Bloqueo en generación y cobertura de productores?** **Sí — es el cuello de botella real.** Aunque el banco combinado contiene `+30.736` productores nuevos, todos fueron generados mediante perturbaciones locales (D1–D4 y checkpoints de 1–2 ops) *sobre el mismo scaffold global del frontier público de `128.182`*. Esas recetas alternan ramas locales sin cambiar la escalera de bases/potencias principal del puzzle.

---

## 5. Carteras Consolidadas y Validación Independiente (A4)

- **Práctica consolidada:** [combined_practice.csv](a4_validator/final/combined_practice.csv) → **`200 programas válidos, 31329 instrucciones`** (`−5` vs `31.334`, `0` regresiones).
- **S1 elegible consolidada:** [combined_scored.csv](a4_validator/final/combined_scored.csv) → **`97 programas válidos, 12372 instrucciones`** (`0` regresiones, `0` IDs `tkm2261`).
- **Manifiesto SHA-256 y replay completo:** [manifest.json](a4_validator/final/manifest.json) · [validation_report.md](a4_validator/final/validation_report.md) · [savings_by_id.csv](a4_validator/final/savings_by_id.csv).

---

## 6. Recomendación para el Próximo Ciclo

1. **En práctica (`31.329`):** consolidar los `4` DAG estructuralmente mejores que no compilaron bajo `S0/S1/S3` (`practice_0076`, `0078`, `0057`, `0035`) probando el compilador beam físico (`S4`) como fallback acotado.
2. **En S1 puntuable (`12.372`):** dejar de generar variaciones locales alrededor del mismo scaffold de `128.182`. Para que el MILP combinado (ya probado como superaditivo en práctica) desbloquee ahorros en S1, el banco necesita **soluciones completas construidas desde cero con scaffolds independientes** (p. ej. constructores backward multi-base/potencias aleatorizados desde las semillas + `solver64.cpp` con semillas/bases distintas o beam más ancho, aunque cada solución aislada sea +10 a +30 pasos más larga que el incumbente) e inyectar sus DAGs completos en `a2_milp` (`combined`).
