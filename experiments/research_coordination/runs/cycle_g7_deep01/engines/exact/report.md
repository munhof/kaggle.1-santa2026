# A4 · Búsqueda exacta y diagnóstico MILP

## Resultado de T1

El motor cerró ocho de los doce casos registrados con un costo total de **49,663 s de CPU** y un pico de **362 068 KiB** de RSS. Seis cierres de MILP certifican que su banco finito carece de un DAG con costo menor que la longitud física incumbente. Los otros dos corresponden a enumeración exhaustiva de todas las instrucciones aritméticas admisibles hasta el corte. Cuatro casos conservaron subproblemas pendientes. En T1 se obtuvieron cero DAG testigo y cero mejoras físicas.

| Puzzle | CPU (s) | Resultado | Productores en el último subproblema | Variables | Restricciones |
|---|---:|---|---:|---:|---:|
| scored_0014 | 10,011 | TIME_LIMIT | 1530 | 1696 | 4014 |
| scored_0131 | 1,204 | INFEASIBLE en banco | 511 | 567 | 1300 |
| scored_0221 | 10,016 | TIME_LIMIT | 2268 | 3124 | 7242 |
| scored_0445 | 1,120 | INFEASIBLE en banco | 477 | 493 | 1296 |
| scored_0545 | 1,149 | INFEASIBLE en banco | 521 | 614 | 1428 |
| scored_0630 | 10,001 | TIME_LIMIT | 1333 | 1818 | 4192 |
| scored_0696 | 3,141 | INFEASIBLE en banco | 1155 | 1512 | 3705 |
| scored_0769 | 1,092 | INFEASIBLE en banco | 541 | 609 | 1416 |
| scored_0798 | <0,001 | BFS exhaustiva hasta 1 instrucción | — | — | — |
| scored_0883 | 1,926 | INFEASIBLE en banco | 60 | 71 | 164 |
| scored_0887 | <0,001 | BFS exhaustiva hasta 2 instrucciones | — | — | — |
| scored_0989 | 10,003 | TIME_LIMIT | 2143 | 2280 | 5687 |

Los cuatro casos con límite completaron dos llamadas y conservaron tres subproblemas disjuntos cada uno. El mayor modelo observado al final de T1 tenía 3124 variables y 7242 restricciones. El caso de 71 variables necesitó más CPU total que otros de más de 500, con ~1 s de preparación de archivos por proceso en esta cohorte. Los recuentos dimensionan la formulación y el tiempo de búsqueda debe medirse por separado. [Métricas T1](t1_summary.json)

## Modelo y estado persistente

El adaptador conserva el banco puntuable C3 de G6-A congelado. Verifica los hashes de los nueve archivos fuente y filtra por los doce IDs antes de interpretar recetas como DAG. El banco contiene 10 830 productores canónicos en los doce casos antes de añadir los productores alternativos observados en el programa incumbente de cada puzzle. El modelo reutiliza el MILP con variables de rango sólo en componentes fuertemente conexas con ciclos. Selecciona un productor por valor usado y paga cada uno de los operandos que requiera productor externo a las semillas.

El flujo calcula la clausura hacia adelante por hiperarcos alcanzables desde semillas y retiene sus dependencias hacia atrás desde las metas. Este presolve es necesario pero insuficiente para garantizar que todas esas recetas puedan coexistir en un solo DAG. El MILP comprueba conjuntamente selección, cierre y orden. Por ejemplo, en scored_0989 la poda y la restricción de la última partición T1 redujeron el banco de 2183 a 2143 reglas. La versión T1 de G7 combina ambas modificaciones, por lo que la diferencia en tamaño mide el efecto conjunto, sin una ablación que aísle el presolve.

Cuando termina una llamada sin certificado, se parte el dominio del productor obligatorio de una meta siempre que quede más de una alternativa. Cada solución factible pertenece a exactamente una de las dos ramas. El checkpoint conserva ramas pendientes y cerradas, testigo estructural, resultado físico, semillas y huella del banco. En la reanudación HiGHS vuelve a construir su árbol interno dentro de la rama programada. Los resultados de ramas ya certificadas se conservan. Un TIME_LIMIT sólo cede su rama a la cola o la divide. La prueba del banco completo exige cerrar todas las ramas. Los testigos se conservan incluso si su planificación física no mejora. El motor usa S0/S1/S3 y puede dedicar hasta 0,3 s de la porción restante a S4. El coordinador puede compilar DAG pendientes dentro de su administrador común.

La BFS pequeña usa un estado de todos los valores disponibles desde el comienzo. Con semillas y a lo sumo tres resultados nuevos que caben simultáneamente en 48 registros, toda ejecución candidata más corta admite una versión que conserva todos sus valores distintos. Para construirla se omiten repeticiones de un valor ya disponible y se lee la copia previa. Así se puede enumerar la aritmética completa con deduplicación por conjunto de valores sin perder programas competitivos. Se poda cuando faltan más metas distintas que instrucciones restantes. La frontera de BFS, la capa siguiente y el cursor se guardan sin perder estados ya ampliados.

Los siete modelos inconclusos de G6-B se evaluaron con otra política y presupuesto. La coincidencia de un ID entre ambos ensayos no convierte una rama pendiente de G7 en una prueba anterior y cada estado conserva su ámbito.

## Reproducción y pruebas

Desde la raíz, activar SciPy 1.18.1 disponible en el entorno temporal y elegir el mismo intérprete.

```bash
g7=experiments/research_coordination/runs/cycle_g7_deep01
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONPATH="$g7/engines/exact:/tmp/santa-cycle-milp:." \
  python -B -m unittest discover -s "$g7/engines/exact" -v
```

Pasaron seis pruebas de G7 y ocho regresiones de G6-B. Una comprobación nativa de HiGHS encontró un DAG sintético de una operación que S0 compiló y validó. El benchmark experimental usa `scheduler/runtime.py exact <id> <cpu-acumulada>` con checkpoints compatibles y su registro de recursos. Los tiempos del solver pueden variar con el entorno. [Hashes de entradas y código](manifest.json) · [Pruebas](tests_after.log) · [Smoke](smoke.log)

## Continuación a T2

| Puzzle | CPU acumulada (s) | Llamadas acumuladas | Cierres infactibles | TIME_LIMIT | Pendientes | Ahorro |
|---|---:|---:|---:|---:|---:|---:|
| scored_0630 | 60,006 | 14 | 4 | 10 | 7 | 0 |
| scored_0989 | 60,008 | 12 | 0 | 12 | 13 | 0 |

En scored_0630 se certificaron cuatro restricciones de productor desde T1 y el último modelo bajó a 1250 reglas, 1601 variables y 3680 restricciones. En scored_0989 la cantidad de reglas bajó a 2011 y quedaron más ramas pendientes. Los dos seguían sin testigo ni cota informada por el solver al llegar a 60 s. Los 26 intentos son modelos visitados, no circuitos aritméticos distintos. El progreso exacto observable a T2 se concentró en cerrar ramas de scored_0630. Una sola llamada larga a HiGHS con presupuesto igual sería el control adecuado para medir cuánto cuesta reconstruir el árbol interno frente a la partición persistente. [Métricas T2](t2_summary.json)
