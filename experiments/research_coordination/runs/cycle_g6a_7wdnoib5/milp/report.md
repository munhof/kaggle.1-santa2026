# G6-A · Recombinación incremental de productores

El piloto puntuable mantuvo **12 372 instrucciones en los 97 IDs elegibles** en los cinco brazos. C3 combinó los dos constructores anclados y añadió 4107 reglas sobre C0. La ablación Z añadió 1446. Ninguno de los dos produjo un testigo estructural más corto en esta cohorte. Ambos certificaron 86 cortes infactibles en sus respectivos bancos finitos y dejaron abiertos los mismos 11 puzzles por tiempo.

En práctica, cada brazo pasó de **2613 a 2612 instrucciones** en calibration20. El reemplazo de `practice_0057`, de 224 a 223 mediante S3, apareció en C0 y usó sólo productores del banco común. Los cinco brazos obtuvieron además un DAG de 286 nodos para `practice_0076` frente a 289, con un costo físico superior a 289 en la compilación de esta corrida.

## Modelo y control de presupuestos

Se reutilizó el modelo disperso de HiGHS con una variable binaria por productor, soporte de operandos y rangos topológicos dentro de las componentes fuertemente conexas. Únicamente las semillas originales son gratuitas. Cada productor de frontera que un testigo utilice debe seguir seleccionado, o contar con otro productor del mismo valor que satisfaga las restricciones. Las recetas se comprobaron con aritmética entera exacta, unicidad de productor, clausura desde semillas y orden acíclico. Se agruparon reglas conmutativas equivalentes.

C0 incluye el incumbente y todos los bancos históricos y G5 del control combinado previo. C1 y C2 añaden el banco anclado A o B respectivamente. C3 incorpora ambos y Z usa ambos en modo regional con semillas. Los conjuntos se procesaron en secuencia, usando un hilo. Cada brazo aplicó un corte de longitud física inicial menos uno. El G5 previo usaba un corte más restrictivo en presencia de un testigo estructural conocido y una búsqueda de vecindades previa. El nuevo corte admite soluciones de igual costo estructural si aún permiten reducir recomputaciones.

La corrida usó 2 s por puzzle y brazo para preparación MILP y búsqueda. HiGHS aplica el tiempo restante como límite de tiempo transcurrido con un hilo. CPU y estados efectivos quedaron en los JSONL. Se probaron los tres DAG directos más cortos bajo el corte y el testigo válido de HiGHS cuando lo hubo. Cada candidato recibió S0, S1 y S3. S4 recibió hasta 0,7 s en el primer testigo prometedor donde los demás compiladores quedaron por encima del costo del DAG. Cada reemplazo aceptado mostró ahorro físico estricto y pasó replay. El hash del programa queda vinculado a su DAG y a su estrategia ganadora.

## Resultados por brazo

| Cohorte | Brazo | Reglas del banco | Reglas nuevas sobre C0 | DAG G6 distintos | OPTIMAL | INFEASIBLE | TIME_LIMIT | Ahorro lógico total | Ahorro físico | CPU del brazo (s) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Práctica | C0 | 23 632 | 0 | 0 | 2 | 10 | 8 | 4 | 1 | 21,594 |
| Práctica | C1 | 23 869 | 237 | 32 | 2 | 11 | 7 | 4 | 1 | 21,277 |
| Práctica | C2 | 24 566 | 934 | 57 | 1 | 10 | 9 | 4 | 1 | 22,064 |
| Práctica | C3 | 24 785 | 1153 | 85 | 1 | 11 | 8 | 4 | 1 | 21,916 |
| Práctica | Z | 23 992 | 360 | 38 | 2 | 11 | 7 | 4 | 1 | 20,515 |
| S1 elegible | C0 | 62 459 | 0 | 0 | 0 | 86 | 11 | 0 | 0 | 28,601 |
| S1 elegible | C1 | 63 325 | 866 | 128 | 0 | 86 | 11 | 0 | 0 | 27,719 |
| S1 elegible | C2 | 65 766 | 3307 | 240 | 0 | 85 | 12 | 0 | 0 | 29,127 |
| S1 elegible | C3 | 66 566 | 4107 | 364 | 0 | 86 | 11 | 0 | 0 | 28,895 |
| S1 elegible | Z | 63 905 | 1446 | 121 | 0 | 86 | 11 | 0 | 0 | 28,814 |

La fase de práctica acumuló 107,365 s de CPU de evaluación y 0,953 s de lectura y validación de bancos, con 361 824 KiB de RSS pico. S1 acumuló 143,156 s de CPU de evaluación y 3,490 s de carga, con 729 352 KiB de RSS pico. Los tiempos de generación de G6 figuran en el manifiesto del generador. La cohorte puntuable no produjo un DAG competitivo para compilar y consumió 0 s de CPU de compilación.

En `practice_0057` C2 y C3 agotaron el tiempo con un testigo válido de 223 productores que luego dio 223 instrucciones físicas. C0, C1 y Z certificaron el mínimo de sus respectivos bancos. Los estados TIME_LIMIT conservan la distinción entre testigos válidos y ausencia de testigo. En S1 los 11 IDs con tiempo agotado fueron idénticos en C0, C1, C3 y Z. C2 agotó el tiempo en esos mismos IDs y en `scored_0696`.

## Ablación e interpretación

La exposición de frontera generó en C3 más DAG y productores que Z, con mayor solapamiento de estructura respecto del incumbente. La distancia media al incumbente en S1 fue 0,275 en C3 y 0,479 en Z. En práctica fue 0,325 y 0,471. En S1, A aportó 866 reglas nuevas y B 3307, con 66 compartidas. En práctica aportaron 237 y 934, con 18 compartidas. Ningún testigo MILP seleccionó reglas exclusivas de G6 bajo el corte competitivo.

El siguiente contraste recomendable es priorizar la cantidad de productores privados eliminados después de pagar las fronteras. Vale la pena probar contratos de varias regiones coordinadas que reutilicen el mismo productor entre bloques. Los 11 casos persistentes de tiempo agotado admiten un ensayo separado con más presupuesto o formulaciones que fortalezcan las restricciones de soporte. Esas corridas deben conservar el estado original de este piloto y su comparación de bancos finitos.

## Reproducción y artefactos

Cada cohorte conserva CSV estrictos por brazo, DAG nominado por testigo y trazas por ID. Los manifiestos congelaron archivos de entrada, fuentes y resultados. La verificación adjunta a práctica sella la huella del manifiesto sin modificar su versión original. El lanzador de resultados posteriores publica el directorio tras excluir la autorreferencia del manifiesto.

```bash
D=experiments/research_coordination/runs/cycle_g6a_7wdnoib5/milp
export PYTHONPATH=/tmp/santa-cycle-milp:.
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python -m unittest discover -s "$D" -v
python "$D/run_g6_milp_scored.py" --dataset practice --name practice_repro
python "$D/run_g6_milp_scored.py" --dataset scored --name scored_repro
```

Pasaron ocho pruebas específicas de G6 y cuatro heredadas del modelo guiado. Los manifiestos registran el uso de SciPy 1.18.1. Las cotas de tiempo pueden alterar el estado del solver en casos cercanos al límite.

[Práctica](practice/summary.json) · [S1 elegible](scored/summary.json) · [Verificación de práctica](practice/verification.json) · [Manifiesto de S1](scored/manifest.json)
