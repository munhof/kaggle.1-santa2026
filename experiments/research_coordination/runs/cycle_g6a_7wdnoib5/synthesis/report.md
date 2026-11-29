# A2 · Síntesis multiobjetivo anclada

## Construcción

La búsqueda consume contratos de A1. Cada circuito regional admite las semillas originales y, en la variante anclada, hasta ocho valores disponibles en el DAG superviviente. Se reconstruye la clausura para los objetivos originales del puzzle desde las semillas originales. Cuando coinciden valores de la región y del superviviente se conserva el productor superviviente. El costo global incluye los productores necesarios para fabricar los valores de frontera. La clausura topológica descarta ciclos y dependencias ausentes. Todas las reglas se comprueban con aritmética entera exacta y el límite del puzzle.

Cada constructor genera circuitos regionales de dos maneras. La primera entrega las salidas originales del contrato al motor G5. La segunda reduce el contrato a auxiliares que el motor fabrica conjuntamente.

- La proyección de G5-A usa bases ya disponibles. Para cada salida construye un múltiplo y un residuo con signo. Considera cocientes por defecto y por exceso. La selección favorece coeficientes y productos que sirven a más de una salida.
- La proyección de G5-B despeja un auxiliar libre en una identidad de suma, diferencia, multiplicación o división exacta con un operando conocido. Elige auxiliares según su cantidad de salidas compatibles y una estimación de magnitud. Los auxiliares seleccionados se resuelven juntos mediante G5-B y se añaden las identidades terminales.

Los cómputos regionales pueden superar el costo anterior en hasta 16 productores. El banco exporta DAG globales completos aunque superen al incumbente. La atribución de un ahorro físico requiere la selección global de productores y replay posterior.

## Ablación

Los dos brazos usan la misma región, semilla, motor, referencia, margen de productores y límite de candidatos. Se toma el contrato de mayor rango por tamaño real y puzzle. Cada intento pide 15 ms al motor. G5-A aplica un mínimo interno de 50 ms y G5-B ejecuta por lo menos tres planes. El límite externo detiene invocaciones que exceden 400 ms en el protocolo medido. Se escoge hasta un circuito por intento por costo global y luego regional. Se deduplican productores completos por puzzle, constructor y brazo. Se registra Jaccard sobre reglas aritméticas canónicas y se evita imponer un umbral sobre esa distancia.

## Práctica

Entre los 20 puzzles se utilizaron 70 regiones. Se ejecutaron 560 intentos y el banco conservó 132 DAG completos. Los 89 del brazo anclado incluyen 76 que realmente usaron una frontera. El banco sin anclas aportó 43. Ningún reemplazo individual redujo la cantidad global de productores del incumbente.

| Motor | Anclas | DAG | Jaccard media | DAG con uso real de anclas |
|---|---|---:|---:|---:|
| G5-A | Sí | 32 | 0,488 | 27 |
| G5-A | Semillas | 15 | 0,687 | 0 |
| G5-B | Sí | 57 | 0,495 | 49 |
| G5-B | Semillas | 28 | 0,663 | 0 |

Antes de deduplicar el banco, ambos brazos hallaron circuitos viables para 29 pares región y constructor. En 25 pares sólo el brazo anclado halló un circuito. Entre los 27 pares con DAG exportados en ambos brazos, el anclado obtuvo menor costo global en 12, el brazo de semillas obtuvo menor costo en uno y hubo 14 empates. Los 112 intentos de 12 metas agotaron su oportunidad sin una emisión regional dentro de la configuración del constructor. Los intentos con ocho metas sí emitieron 92 circuitos regionales y 47 pasaron los filtros del intento antes de seleccionar y deduplicar el banco. La CPU total fue **24,451 s** y el pico de RSS fue **33 328 KiB**. Las seis pruebas sintéticas pasaron. [Ablación de práctica](practice_comparison.json) · [Manifiesto de práctica](practice_manifest.json)

## S1 elegible

La búsqueda abarcó los 97 IDs congelados. Se ensayaron 376 regiones en los 96 puzzles que admitían un bloque y 3008 intentos en total. El banco conservó 490 filas deduplicadas por puzzle, familia y brazo. De las 368 ancladas, **349** requirieron un valor de la frontera para cerrar la región. Los 122 DAG del control usan sólo semillas como entradas regionales. Todos los DAG individuales empataron o superaron el costo estructural completo del incumbente.

| Motor | Anclas | DAG | Jaccard media | Mediana de exceso global | DAG con uso real de anclas |
|---|---|---:|---:|---:|---:|
| G5-A | Sí | 128 | 0,585 | 5 | 124 |
| G5-A | Semillas | 40 | 0,661 | 11 | 0 |
| G5-B | Sí | 240 | 0,629 | 10 | 225 |
| G5-B | Semillas | 82 | 0,702 | 13 | 0 |

En 141 pares región y constructor se obtuvo un DAG exportado sólo con anclas. Entre los 76 pares en que ambos brazos exportaron, el anclado obtuvo menos productores globales en **61** y empató en 15. En estos 76 pares, la reducción mediana fue de **7** productores y la máxima fue de 15. La comparación emparejada usa el menor costo registrado para cada brazo. Los 535 pares restantes quedaron sin un candidato global válido dentro de los límites medidos. G5-B aportó tres DAG globales de bloques de 12 metas por brazo. En las 696 llamadas de dicho tamaño se emitieron 88 circuitos y 38 pasaron los filtros por intento antes de la selección y deduplicación. La CPU total de síntesis fue **136,248 s** y el pico RSS fue **44 148 KiB**. [Ablación de S1](scored_comparison.json) · [Manifiesto de S1](scored_manifest.json)

## Interpretación

La frontera multiplicó la cobertura y redujo el costo de construir los bloques frente al método regional con semillas originales. La menor distancia Jaccard de los DAG anclados es coherente con la reutilización de una parte mayor del incumbente. Las regiones grandes siguen siendo las más difíciles de cerrar dentro del margen de productores. Para el próximo ensayo conviene orientar la selección de anclas y auxiliares hacia varios bloques grandes con un conjunto compartido de productores reutilizables. Compensa comparar la cota regional antes y después de cada frontera para distinguir el costo de fabricar el resto de los auxiliares del valor que aporta el ancla. El motor MILP posterior mide cuánto sirve cada banco para recombinar productores de cursos de construcción diferentes.

## Reproducción

Desde la raíz del repositorio, ejecutar ambos conjuntos de forma secuencial en directorios nuevos. Se fijan las fuentes y los binarios G5 por SHA-256. El uso de límites temporales internos puede alterar cuántos planes nativos terminan en otra máquina. Los bancos congelados y sus hashes fijan las entradas de MILP y de la validación independiente.

```bash
G6A=experiments/research_coordination/runs/cycle_g6a_7wdnoib5/synthesis
PYTHONPATH=. python -B -m unittest discover -s "$G6A" -v
PYTHONPATH=. python -B "$G6A/run_anchored.py" practice --output practice_replica
PYTHONPATH=. python -B "$G6A/run_anchored.py" scored --output scored_replica
python -B "$G6A/compare_banks.py" practice
python -B "$G6A/compare_banks.py" scored
```
