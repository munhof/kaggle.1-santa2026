# G10 — Exhaustive Internal Scaffold Mining · Informe Técnico Final

**Run ID:** `cycle_g10_scaffold01`  
**Directorio:** `experiments/research_coordination/runs/cycle_g10_scaffold01/`  
**CPU total medida:** **29,57 s** (presupuesto global congelado: 600 s; reserva validación: 60 s)  
**Pregunta central:** *¿Existen subcircuitos auxiliares internos de baja complejidad en los 97 `scored` elegibles que podamos reemplazar exactamente para reducir el número de instrucciones del frontier?*

---

## 1. Resumen Ejecutivo

1. **Respuesta directa a la pregunta central:** **No dentro de la familia exhaustiva $\mathcal{F}_{\text{G10}}$ (`in <= 3`, `slack <= 3`, `5 <= size <= 12`, `target_count == 0`, incluyendo expansiones 1-hop `S1`) ni en la extensión con metas (`in <= 3`, `slack <= 2`, `target_count >= 1`).**
   - El **100,0 %** de los **2.365/2.365** contratos internos elegibles en los 97 `scored` elegibles (`841 S0` + `1.524 S1` en 63/97 puzzles) se certificaron **`UNSAT` en apenas 13,9 s de CPU** (0 `TIME_LIMIT`, 0 `SAT`, ~5,9 ms/contrato).
   - Un barrido diagnóstico ampliado sobre los **364/364** contratos de baja entrada que incluyen metas (`in <= 3`, `slack <= 2`, `target_count >= 1` en 38/97 puzzles) también cerró el **100,0 % en `UNSAT` en 2,09 s** (total: **2.729/2.729 `UNSAT` en 16,0 s**, 0 `TIME_LIMIT`).
2. **Controles obligatorios P0 (G9) reproducidos al instante:** Antes de ejecutar `scored`, el minero A1 + adaptador A2 + integrador A3 + validador A4 recuperaron ambas mejoras de G9 sobre la cartera pre-G9 (31.325):
   - **`practice_0143`:** **136 → 135 (`S0`)** en el **contrato #1** (`0,00696 s`, `size=6, in=1, out=5, slack=0`).
   - **`practice_0087`:** **220 → 219 (`S3`, `topological_reordered=True`)** en el **contrato #3** (`0,00670 s`, `size=11, in=1, out=10, slack=0`).
3. **Carteras consolidadas y validadas externamente (`validate_submission.py`):**
   - **Práctica:** [portfolios/practice.csv](portfolios/practice.csv) — **200 programas válidos, 31.323 instrucciones** (SHA-256: `457d430b0bc4103ca981c8325c59dd3d5b0b07ba3140de8dd8d0388b45fc41f5`).
   - **Scored elegible:** [portfolios/scored.csv](portfolios/scored.csv) — **97 programas válidos, 12.372 instrucciones** (SHA-256: `42e6d7d594ee205bcde6cf750a86854225ff325b9ff996a0e4939b4c4eadb1b8`, 0 IDs `tkm2261`, inmutabilidad de baselines confirmada en [portfolios/verification.json](portfolios/verification.json)).

---

## 2. Arquitectura A1–A4 y Suite de Pruebas (24/24 OK)

- **A1 (`miner/scaffold_miner.py`):** Enumerador sistemático de la familia $\mathcal{F}_{\text{G10}}$ (`backward`, `interval`, `low_input_cluster` + expansiones 1-hop `expansion_upstream`/`expansion_downstream`), con definición formal uniforme $\text{slack} = \text{region\_size} - 1 - \text{output\_count}$, verificación de convexidad/conectividad y deduplicación semántica por `(inputs, outputs, region_size)`. **6/6 tests OK**.
- **A2 (`synthesis/regional_adapter.py`):** Adaptador sin duplicación sobre el motor exacto C++20 de G8/G9 (`solver.py`), con verificación independiente de aritmética exacta, sin constantes gratuitas y soporte de checkpoints R1/R2/R3. **5/5 tests OK**.
- **A3 (`integration/global_integrator.py`):** Injerto global preservando productores supervivientes, poda de productores muertos, detección de reordenamiento topológico, compilación S0/S1/S3/S4 y M2 selectivo. **8/8 tests OK**.
- **A4 (`validator/validate_g10.py`):** Auditoría de las 22 métricas por contrato, verificación de procedencia (`tkm2261`), replay independiente de 48 registros y consolidación externa con `validate_submission.py`. **5/5 tests OK**.

---

## 3. Resultados Cuantitativos (P0, P1, P2, P3, P4)

### 3.1 Fase P1 — Banco Congelado de Scaffolds Internos (`scored`, 97 elegibles)
Fuente: [contracts/scored_contracts_manifest.json](contracts/scored_contracts_manifest.json) (CPU minería: **5,84 s**).
- **Contratos únicos elegibles:** **2.365** en **63/97 puzzles** (34 puzzles no tienen ningún subgrafo convexo en $\mathcal{F}_{\text{G10}}$ que cumpla los filtros).
- **S0 (sin expansión):** **841** (`backward`: 435, `low_input_cluster`: 376, `interval`: 30).
- **S1 (expansión 1-hop):** **1.524** (`expansion_downstream`: 1.480, `expansion_upstream`: 44).
- **Distribución por entradas:** `in=1`: 99 · `in=2`: 566 · `in=3`: 1.700.
- **Distribución por `slack`:** `slack=0`: 1.819 · `slack=1`: 423 · `slack=2`: 106 · `slack=3`: 17.
- **Distribución por tamaño:** `5`: 93 · `6`: 174 · `7`: 210 · `8`: 285 · `9`: 329 · `10`: 373 · `11`: 436 · `12`: 465.
- **Descartes registrados:** `too_many_inputs`: 103.183 · `disconnected`: 74.360 · `nonzero_targets`: 32.453 · `duplicate_subgraph`: 32.164 · `non_convex`: 10.214 · `slack_out_of_range`: 7.908 · `duplicate_semantic`: 0.

### 3.2 Fases P2 y P3 — Síntesis Regional Exacta (`R1 = 0,25 s`) y Extensión con Metas

| Barrido (`scored`, 97 elegibles) | Contratos elegibles | Explorados | Cobertura | `SAT` | `UNSAT` | `TIME_LIMIT` | Mejoras estr. / fís. | CPU síntesis (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **P2 — `S0` (sin expansión, `target=0`)** | 841 | 841 | 100 % | 0 | 841 | 0 | 0 / 0 | 4,94 |
| **P2 — `S1` (expansión 1-hop, `target=0`)** | 1.524 | 1.524 | 100 % | 0 | 1.524 | 0 | 0 / 0 | 8,96 |
| **Total P2 ($\mathcal{F}_{\text{G10}}$ estricto)** | **2.365** | **2.365** | **100 %** | **0** | **2.365** | **0** | **0 / 0** | **13,90** |
| **P3 — Promoción R2/R3** | 0 (`TL=0`) | 0 | — | 0 | 0 | 0 | 0 / 0 | 0,00 |
| **P3 — Extensión `target>=1` (`in<=3, slack<=2, S0`)** | 364 | 364 | 100 % | 0 | 364 | 0 | 0 / 0 | 2,09 |
| **Total combinado G10 `scored`** | **2.729** | **2.729** | **100 %** | **0** | **2.729** | **0** | **0 / 0** | **15,99** |

---

## 4. Evaluación de Hipótesis y Respuestas a las 12 Preguntas

- **H1 (Cobertura):** **Confirmada** — 2.365 contratos elegibles en 63/97 puzzles (24,6× los 96 contratos de G9 en 12 puzzles).
- **H2 (Complejidad):** **Confirmada** — 100 % (2.729/2.729) cerrados en 15,99 s sin un solo `TIME_LIMIT`.
- **H3 (Expansión 1-hop `S1`):** Expandió el universo en +181 % (+1.524 contratos), todos cerrados `UNSAT` en R1; no produjo mejoras en `scored`.
- **H4 (Transferencia práctica → `scored`):** **Falsada** sobre los 97 `scored` elegibles: las redundancias locales de baja entrada que existían en nuestra cartera de práctica (`practice_0143`, `practice_0087`) ya fueron eliminadas en el frontier público `scored` (128.182).

### Respuestas a las 12 preguntas requeridas (Sección 22)
1. **¿Cuántos contratos elegibles existen?** 2.365 contratos únicos en $\mathcal{F}_{\text{G10}}$ (`target_count == 0`) en 63/97 puzzles, más 364 contratos de baja entrada con `target_count >= 1` en 38/97 puzzles.
2. **¿Qué proporción fue explorada?** **100,0 %** (2.365/2.365 en P2 y 364/364 en la extensión P3).
3. **¿Se reprodujeron las dos mejoras de G9?** **Sí**, en P0: `practice_0143` (136→135, S0, hit #1, 7,0 ms) y `practice_0087` (220→219, S3, hit #3, 6,7 ms).
4. **¿Cuántos contratos `scored` resultaron `SAT`?** **0**.
5. **¿Cuántos fueron `UNSAT`?** **2.365** en P2 estricta (+ **364** en extensión con metas = **2.729** totales).
6. **¿Cuántos quedaron inconclusos (`TIME_LIMIT`)?** **0**.
7. **¿La expansión de frontera `S1` produjo nuevas oportunidades?** Aumentó el universo en +1.524 contratos manejables, pero **0** resultaron `SAT` en `scored`.
8. **¿Qué mejoras redujeron el DAG global `scored`?** Ninguna (0/97).
9. **¿Qué mejoras redujeron instrucciones físicas `scored`?** Ninguna (0/97; cartera validada: **12.372**).
10. **¿Qué cantidad de CPU consumió el experimento?** **29,57 s** totales (minería P1: 5,84 s; síntesis P2: 13,90 s; minería+síntesis extensión P3: 7,70 + 2,09 s; controles P0 + validación P4: < 1 s).
11. **¿Qué propiedades distinguen las regiones exitosas?** En práctica (`practice_0143`, `practice_0087`): `in <= 2`, `slack <= 1`, `target_count == 0`, sobre scaffolds generados por heurísticas propias sin superoptimización regional previa. El frontier `scored` ya está saturado en ese régimen local (`in <= 3`, `size <= 12`).
12. **¿Qué estrategia conviene investigar después?** Queda descartada la superoptimización local de baja entrada (`in <= 3`, `size <= 12`) sobre los incumbentes `scored`. El único camino con potencial real para romper los 12.372 en `scored` es la **síntesis no local / *ab initio***: (a) **búsqueda bidireccional exacta en C++ (meet-in-the-middle)** sobre puzzles `scored` completos de longitud corta ($L \in [24, 34]$ como `scored_0014`, `scored_0630`, `scored_0981`), donde la expansión bidireccional reduce la profundidad de $L$ a $L/2 \approx 12$, y (b) **factorización algebraica / descomposición multi-objetivo global** (reemplazando 15–40 productores simultáneamente) acoplada al solver MILP **M2** de G8.
