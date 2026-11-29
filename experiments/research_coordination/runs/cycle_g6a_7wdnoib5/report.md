# G6-A · Síntesis aritmética multiobjetivo anclada

En los **97 puntuables elegibles**, C0–C3 y la ablación Z mantuvieron **12 372 instrucciones**, con **97/97 válidos**. Ningún brazo encontró un DAG global más corto para esa cohorte. En práctica, los cinco brazos pasaron de **31 326 a 31 325 instrucciones**, con **200/200 válidos**. La reducción de `practice_0057` ya estaba al alcance de C0, cuyo banco contiene el incumbente, productores históricos propios y los constructores G5 independientes.

El anclaje sí mejoró la generación. Entre 76 pares región–constructor de S1 con un circuito alternativo en ambos modos, el mejor DAG anclado fue más corto en 61 y empató en 15, con una mediana de seis productores menos frente al control sin anclas. Aun así, ninguno de los DAG regionales injertados superó el incumbente por sí solo. C3 sumó 4107 reglas a C0 y no se observó una reducción al recombinarlas bajo el presupuesto del piloto.

## Diseño e implementación

A1 extrajo 134 contratos en práctica y 740 en S1. El bloque se define sobre las metas y sus dependencias, con el cierre superviviente de las metas externas. Se retiran hasta 101 productores en práctica y 88 en S1. Dos contratos de S1 preservan una meta seleccionada usada fuera del bloque. `scored_0887` tiene una sola meta y se evaluó en MILP sin una región multiobjetivo propia. [Macro-Destroy](macro/report.md)

A2 hizo construcciones regionales con un bloque de cada tamaño real disponible por puzzle y ambos constructores. La extensión A proyecta salidas mediante múltiplos y residuos con signo. La B busca auxiliares compartidos con inversas aditivas, multiplicativas y divisiones exactas. Ambas admiten también una construcción regional directa como variante. Los modos anclado y sólo semillas comparten contratos, semillas de búsqueda, margen de 16 productores y límite de un candidato por intento. Los valores frontera son hojas para la **síntesis regional** y se vuelven a conectar a productores pagados en el DAG global. Z mide el efecto de exponer esos valores al generador. Su injerto puede reutilizar coincidencias aritméticas descubiertas por el constructor. [Síntesis y ablación](synthesis/report.md) · [Manifiesto común](manifest.json) · [Protocolo](protocol.md)

A3 resolvió el costo de productores únicos con HiGHS en un hilo y corte físico de longitud base menos uno. La formulación conserva dependencias, metas y restricciones de aciclicidad. Usa el mismo presupuesto nominal de dos segundos por puzzle y brazo. Evalúa S0/S1/S3 y reserva S4 hasta 0,7 s para un candidato aún prometedor. El corte admite que una menor recomputación mejore físicamente un DAG del mismo costo estructural que otro. Los estados se registran aunque el solver deje un testigo factible. Las fases de generación y MILP se ejecutaron secuencialmente, primero en práctica y luego en S1. [Código, medición y estados del solver](milp/report.md)

## Comparación C0–C3 y ablación Z

`OPT/INF/TL` indica óptimo, infactible y límite de tiempo para el modelo y banco fijados. La CPU por brazo incluye preparación de su modelo, resolución y compilación. La carga compartida de bancos se contabiliza aparte.

| Cohorte | Brazo | DAG G6 únicos en el brazo | Reglas añadidas a C0 | IDs con mejora estructural | Ahorro físico | OPT / INF / TL | CPU (s) |
|---|---|---:|---:|---:|---:|---|---:|
| Práctica | C0 | 0 | 0 | 2 | 1 | 2 / 10 / 8 | 21,59 |
| Práctica | C1 | 32 | 237 | 2 | 1 | 2 / 11 / 7 | 21,28 |
| Práctica | C2 | 57 | 934 | 2 | 1 | 1 / 10 / 9 | 22,06 |
| Práctica | C3 | 85 | 1153 | 2 | 1 | 1 / 11 / 8 | 21,92 |
| Práctica | Z | 38 | 360 | 2 | 1 | 2 / 11 / 7 | 20,51 |
| S1 elegible | C0 | 0 | 0 | 0 | 0 | 0 / 86 / 11 | 28,60 |
| S1 elegible | C1 | 128 | 866 | 0 | 0 | 0 / 86 / 11 | 27,72 |
| S1 elegible | C2 | 240 | 3307 | 0 | 0 | 0 / 85 / 12 | 29,13 |
| S1 elegible | C3 | 364 | 4107 | 0 | 0 | 0 / 86 / 11 | 28,89 |
| S1 elegible | Z | 121 | 1446 | 0 | 0 | 0 / 86 / 11 | 28,81 |

Los conteos de DAG de esta tabla describen las entradas deduplicadas en cada brazo y pueden incluir un DAG igual al incumbente. En S1, C3 pasó de 62 459 a 66 566 reglas. La familia A agregó 866 reglas respecto de C0 y B agregó 3307, con 66 en común. Los DAG que devolvió MILP en práctica utilizaron cero reglas exclusivas de G6. En S1 no se devolvió ningún testigo bajo el corte físico. C0, C1, C3 y Z agotaron el tiempo en los mismos 11 IDs. C2 sumó `scored_0696` a ese conjunto. El conjunto de IDs con límite de tiempo sigue abierto. [Resultados de práctica](milp/practice/summary.json) · [Resultados de S1](milp/scored/summary.json)

## Qué aportaron las fronteras

La generación exportó 622 DAG válidos contando las ocurrencias por constructor y modo. Al normalizar los operandos de suma y multiplicación también en el incumbente, se identificaron siete exportaciones de práctica y 17 de S1 que eran idénticas al incumbente. Este detalle afectaba las métricas iniciales de diversidad y podía consumir cupos de exportación. Se recalculó el análisis sobre los bancos congelados, y el evaluador MILP ya normalizaba esos operandos al indexar sus reglas. [Análisis canónico](structural_analysis_canonical.json)

| Cohorte | DAG alternativos anclados | DAG alternativos sólo semillas | Pares con ambos | Anclado más corto / empate / más largo | Sólo anclado |
|---|---:|---:|---:|---|---:|
| Práctica | 85 | 40 | 25 | 12 / 13 / 0 | 26 |
| S1 elegible | 351 | 122 | 76 | 61 / 15 / 0 | 139 |

En S1, la distancia media de Jaccard del brazo A pasó de 0,457 sin anclas a 0,265 con anclas. En B pasó de 0,491 a 0,299. Dentro de los circuitos anclados exportados, la correlación descriptiva de Spearman entre distancia y exceso de costo fue 0,44 en A y 0,24 en B. La asociación varió según el generador y el modo. La comparación por pares controla región y constructor, mientras que las correlaciones agrupan casos de tamaños y puzzles distintos.

La cobertura cayó en bloques grandes. En S1, los bloques de 12 metas dieron tres DAG anclados y tres de control, todos con B, en 696 intentos. En práctica hubo cero emisiones nativas en 112 intentos de ese tamaño. El margen regional, el límite de un circuito y el presupuesto nativo condicionan este resultado. La falta de un testigo puntuable competitivo ocurrió antes de la planificación física.

## Ahorro por puzzle y replay

| Puzzle | Pasos base | Mejor resultado físico | Ahorro | Evidencia |
|---|---:|---:|---:|---|
| `practice_0057` | 224 | 223 | 1 | C0–C3/Z, MILP y S3 |
| `practice_0076` | 289 | 289 | 0 | DAG de 286 productores. En C0, S4 emitió 328 pasos y se retuvo el original. |

En `practice_0057` C0, C1 y Z terminaron en `OPTIMAL`. C2 y C3 llegaron al límite de tiempo con un testigo válido de 223 productores que también compiló a 223 pasos. Las longitudes físicas y los estados del solver se verificaron por separado.

A4 auditó **874/874 contratos**, **622/622 DAG sintetizados**, **25/25 DAG de MILP** y **585/585 filas por puzzle y brazo**. Una segunda pasada reprodujo byte por byte las 12 carteras, el registro por puzzle, la traza y los dos bancos certificados. Pasaron las pruebas específicas de cada módulo. La suite del repositorio registró 131 aprobadas y tres omitidas en 134 casos. Se dejó fuera la prueba histórica que ejecuta dos IDs puntuables ajenos a la muestra. [Informe A4](validator/final/report.md) · [Verificación y hashes](validator/final/verification.json) · [Ahorro por puzzle](validator/final/savings_by_puzzle.csv) · [Pruebas del repositorio](repository_tests.log)

- Práctica, 200/200 válidos y **31 325 instrucciones**. [Cartera combinada](validator/final/practice_best.csv)
- S1 elegible, 97/97 válidos y **12 372 instrucciones**. [Cartera combinada](validator/final/scored_best.csv)

Extracción de contratos 0,95 s de CPU. Generación 24,45 s en práctica y 136,25 s en S1. Evaluación MILP y compilación 107,37 s y 143,16 s, más 4,44 s de carga compartida. Auditoría final 1,73 s. La suma es aproximadamente **418,35 s de CPU** antes de pruebas y réplicas. El pico RSS de la evaluación conjunta de S1 fue de 729 352 KiB.

## Decisión

**Rediseñar la generación antes de escalar G6.** Las anclas aportan alternativas más cercanas y más baratas que la reconstrucción regional sin anclas. El cuello de botella medido es producir combinaciones que bajen el costo del DAG completo. Para el siguiente ensayo, conviene canonizar antes de limitar candidatos y elegir la frontera por costo de sus productores y cantidad de salidas que ayuda a conectar. Reservaría el ensayo de bloques de 8 a 12 metas para contratos con un auxiliar compartido previsto y mediría su costo de cierre frente a los mismos contratos sin anclas.

Los 11 casos inconclusos comunes a C3 y Z permiten un seguimiento acotado con los bancos congelados. Un presupuesto mayor en esos casos responde una pregunta distinta de la generación de productores y se puede evaluar por separado.
