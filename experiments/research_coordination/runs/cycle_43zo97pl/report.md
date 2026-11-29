# Santa 2026 · Resultados del ciclo coordinado

La cartera de práctica pasó de **31 366 a 31 334 instrucciones** con **200/200 programas válidos**. El ahorro de 32 instrucciones se distribuye en 14 puzzles de calibration20. En esa muestra, el total pasó de 2653 a 2621, una reducción del 1,206 %. Sobre la cartera completa de práctica, la reducción fue del 0,102 %.

La muestra puntuable elegible mantuvo **12 372 instrucciones en 97/97 programas válidos**. La atribución de la referencia identificó tres IDs de S1 asociados con una filtración. El protocolo excluyó esos IDs antes de las búsquedas puntuables y congeló físicamente los 97 restantes. La cartera de referencia de 128 182 queda como total histórico. [Protocolo](protocol.md) · [Manifiesto elegible](manifest_eligible.json)

## Resultados por línea

El ahorro de cada línea se mide contra la misma referencia. El combinado toma el mínimo físico válido por ID. La última fila de búsqueda es una ablación adicional de recombinación con bancos producidos por los agentes del ciclo.

| Línea | Ahorro en práctica | IDs mejorados | CPU práctica (s) | Ahorro en S1 elegible | CPU S1 elegible (s) | Pico RSS (KiB) |
|---|---:|---:|---:|---:|---:|---:|
| [Recombinación MILP](recombination/report.md) | 27 | 12 | 5,668 | 0 | 5,135 | 177 060 |
| [DAG-LNS](dag_lns/report.md) | 7 | 6 | 15,685 | 0 | 84,416 | 28 708 |
| [Multiarranque penalizado](multistart/report.md) | 2 | 2 | 40,643 | 0 | 202,663 | 94 056 |
| [Bases y residuos](arithmetic/report.md) | 0 | 0 | 0,686 | 0 | 3,220 | 39 248 |
| [Síntesis bidireccional](synthesis/report.md) | 6 | 6 | 8,303 | 0 | 11,265 | 28 584 |
| [MILP con bancos nuevos](recombination/joint/report.md) | 32 | 14 | 7,350 | 0 | 5,519 | 201 024 |

- **Recombinación.** De las 27 instrucciones, 18 se recuperaron de los mejores donantes individuales archivados y 9 se obtuvieron al mezclar productores. La primera combinación de agentes llegó a 29. El banco ampliado agregó una instrucción en cada uno de 0005, 0016 y 0158.
- **DAG-LNS.** La reparación en torno a auxiliares compartidos (D4) aportó 6 de los 7 pasos en práctica, con 0,726 segundos de CPU para ese brazo. Es un ensayo pareado con D1–D3, que aportaron el paso restante.
- **Multiarranque.** M3 generó 2678 DAG distintos en puntuables y archivó 944 físicamente válidos. Al añadir sus productores al modelo entero, el banco puntuable ganó 7464 reglas y los 97 cortes de mejora siguieron siendo infactibles en ese banco finito.
- **Bases y residuos.** El filtro de dependencias aumentó la cantidad de sustituciones acíclicas examinadas de 28 a 150 entre ambas muestras. La cantidad de productores alcanzables igualó o excedió la longitud física de la referencia en las 150.
- **Síntesis.** La búsqueda de cortes de una salida produjo 24 DAG más cortos en práctica y ganó en seis IDs. En los mismos seis, la recompilación sin reemplazo mantuvo la longitud original. Los 3766 intentos por raíz en puntuables concluyeron sin un DAG candidato.

La CPU de la tabla corresponde a las corridas finales de cada variante. El costo de generar bancos históricos, los tanteos preliminares y las réplicas se detallan en cada informe. Los presupuestos nominales coinciden en el piloto inicial, con diferencias de exploración y de parada. El pico RSS es por proceso o árbol de procesos de cada runner según su instrumentación.

## Ahorros combinados por puzzle

| Puzzle | Base | Final | Ahorro |
|---|---:|---:|---:|
| practice_0005 | 197 | 194 | 3 |
| practice_0016 | 196 | 185 | 11 |
| practice_0030 | 130 | 129 | 1 |
| practice_0042 | 153 | 150 | 3 |
| practice_0057 | 225 | 224 | 1 |
| practice_0066 | 100 | 99 | 1 |
| practice_0076 | 290 | 289 | 1 |
| practice_0078 | 240 | 239 | 1 |
| practice_0099 | 118 | 117 | 1 |
| practice_0109 | 128 | 127 | 1 |
| practice_0116 | 59 | 57 | 2 |
| practice_0118 | 35 | 33 | 2 |
| practice_0143 | 138 | 136 | 2 |
| practice_0158 | 198 | 196 | 2 |

La cartera selecciona por ID el programa válido más corto. Los empates entre agentes constan en el registro por puzzle. Los hashes fijan las entradas y las exportaciones. [Replay independiente ampliado](validator/expanded/report.md) · [Ahorros y empates por ID](validator/expanded/savings_by_id.csv) · [Control de cinco líneas antes de ampliar el banco](validator/final/report.md)

## Carteras experimentales

| Conjunto | Programas válidos | Instrucciones | Archivo |
|---|---:|---:|---|
| Práctica | 200 | 31 334 | [Cartera de práctica](validator/expanded/combined_practice.csv) |
| S1 elegible | 97 | 12 372 | [Cartera de S1 elegible](validator/expanded/combined_scored.csv) |

## Próximo ciclo

1. Usar la cartera de 31 334 como referencia experimental de práctica. Evaluar recombinación con bancos nuevos frente a los mejores donantes individuales y frente al banco histórico. Los tres pasos marginales de la ablación ya tienen IDs concretos para regresión.
2. Mantener el banco puntuable elegible como prueba de generación. Ampliar qué productores se pueden descubrir, por ejemplo con síntesis de varias salidas y auxiliares compartidos. La recombinación ya evaluó con certificados los cortes estrictos de sus bancos finitos y M3 amplió su diversidad sin reducir las instrucciones.
3. Medir D4 por separado como generador de bajo costo para el banco. Comparar diversidad útil y mejora física marginal antes de dedicar presupuesto adicional a multiarranque.
