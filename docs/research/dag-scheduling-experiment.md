# Planificación de los dos DAG de practice_0005

**Resultado A. Ambos DAG se ejecutan en 199 instrucciones.** La secuencia de primeras apariciones de metas del programa original permite asignar los 199 productores con 48 registros y sin repetir una operación. El control los ejecutaba en 288 pasos. Para el mismo puzzle, replanificar el DAG original con S3 da 200 pasos frente a los 202 guardados. La comparación entre ejecuciones sin repeticiones atribuye **un paso** a la diferencia de estructura. La mejora frente al programa congelado es de tres pasos en cualquiera de las dos alternativas.

## Procedencia y contrato

Se leyó la fila de `practice_0005` del baseline de 31.830 y se recuperaron las dos firmas de parche de los eventos E1 del piloto. Al enumerar los adaptadores de un paso para 48 desde las anclas registradas, el hash canónico de **un solo productor cambiado** coincide exactamente con la firma de cada parche. Fusionar ese cambio con los productores originales y recalcular el cierre de las 32 metas devuelve 199 nodos. El productor de 8, raíz de búsqueda registrada, quedó igual. El cambio efectivo es el de 48: el original usaba 31+17 y los dos parches usan 3×16 y 64−16 respectivamente. El nodo 31 deja de ser alcanzable en ambos casos. [Manifiesto](../../reports/dag_schedule_0005_ldz7bzjb/manifest.json) · [DAG multiplicativo](../../reports/dag_schedule_0005_ldz7bzjb/23994e8b/dag.json) · [DAG sustractivo](../../reports/dag_schedule_0005_ldz7bzjb/93d95850/dag.json)

Identificadores abreviados del parche multiplicativo M y el sustractivo R: `23994e8b` y `93d95850`. Los hashes completos de parches y cierres están en los resultados. El SHA-256 de la celda UTF-8 del programa inicial es `7a439ed0a53fc01a973995d82c9d0a2b5bd65f25f064e5fe2031d4cfcf018a97`. Se mantuvieron fijas las tres semillas, las metas, el límite del puzzle y los productores del cierre. No hay aleatoriedad. [Resultados completos y repeticiones por nodo](../../reports/dag_schedule_0005_ldz7bzjb/results.json)

## Auditoría del compilador de control

1. `ordered` hace un recorrido en profundidad desde las metas, en el orden suministrado y con el operando izquierdo primero. Un valor terminado entra una sola vez en el orden nominal. `allocate` cuenta lecturas, libera el registro en el último uso y permite reutilizar el registro fuente como destino. En ambos DAG falla para el orden original.
2. El fallback intenta `compile_graph` en ese orden. Sólo si falla prueba reordenar metas por tamaño del cono pendiente. Devuelve el primer programa válido. Se comprobó que la lista completa de instrucciones de S0 coincide con la primera llamada, sin reordenar y sin ponderar. No se eligió por comparación de longitud entre varios horarios.
3. `compile_graph` conserva las tres semillas, llena registros vacíos y, una vez llenos, elige entre los destinos no bloqueados. Prefiere el valor cuyo siguiente uso nominal está más lejos; un valor sin uso previsto tiene distancia infinita. Desempata por índice de registro. El modo ponderado también considera un coste estimado de reconstrucción, pero S0 usó el modo sin ponderar.
4. El compilador descuenta el uso nominal antes de emitir cada productor. Si falta un operando, lo reconstruye recursivamente desde su receta. Protege el primer operando mientras obtiene el segundo; tras leer ambos puede sobrescribir una fuente. Las futuras lecturas que surgirán por reconstrucción no figuran necesariamente en la cola de usos nominales. El coste estructural cuenta productores alcanzables y el físico cuenta todas las emisiones. [Asignador](../../elf_calculator/optimizers/elf_partial.py) · [Compilador con recomputación](../../scripts/tail_cross.py) · [Selección del fallback](../../scripts/cross_puzzle_segments.py)

## Comparación reproducida

Los registros ocupados tienen algún valor escrito, aunque haya caducado. El pico físico vivo cuenta valores residentes que la traza vuelve a leer antes de sobrescribirlos. El pico lógico cuenta valores ya obtenidos que aún tienen un consumidor pendiente de su **primera** emisión. Esta frontera puede superar 48 si algunos de sus valores se han desalojado. Los tiempos incluyen planificación y comprobaciones internas de cada estrategia en un proceso, excluyen exportación y elaboración de trazas; son mediciones de una corrida.

| DAG | Estrategia | Pasos | Reemisiones / sobrecoste | Ocupados máx. | Vivos físicos máx. | Vivos lógicos máx. | CPU ms | Replay |
|---|---|---:|---:|---:|---:|---:|---:|---|
| M | S0 actual | 288 | 89 | 48 | 48 | 62 | 3,9 | válido |
| M | S1 por objetivos | 199 | 0 | 48 | 48 | 48 | 9,0 | válido |
| M | S2 último uso | 279 | 80 | 48 | 46 | 57 | 8,2 | válido |
| M | S3 presión y proximidad | 199 | 0 | 48 | 44 | 44 | 7,2 | válido |
| M | S4 beam físico | 199 | 0 | 48 | 44 | 44 | 399,6 | válido |
| R | S0 actual | 288 | 89 | 48 | 48 | 62 | 3,7 | válido |
| R | S1 por objetivos | 199 | 0 | 48 | 48 | 48 | 9,1 | válido |
| R | S2 último uso | 276 | 77 | 48 | 46 | 57 | 7,9 | válido |
| R | S3 presión y proximidad | 199 | 0 | 48 | 44 | 44 | 7,2 | válido |
| R | S4 beam físico | 199 | 0 | 48 | 44 | 44 | 405,9 | válido |

Todos tienen 199 productores. S1 probó tres órdenes. Usar la primera aparición de cada meta en el programa base dio 199/199 (M/R), invertirla dio 264/268 y priorizar el mayor solapamiento con los conos ya visitados dio 296/294. Esto muestra por qué compartir más valores históricos no garantiza que sigan residentes cuando se los necesite.

S2 emite entre las operaciones listas la que agota más operandos distintos, con desempate por valor. S3 minimiza el cambio neto de la frontera y desempata por la posición del consumidor pendiente más próximo según el programa base, y luego por la posición del productor. Para ambos, el emisor intenta primero la asignación por último uso y sólo recompone si ésta falla. S2 recuperó 9/12 pasos. S3 recuperó los 89 en ambos y redujo el pico físico a 44.

S4 mantiene por estado los productores ejecutados, la imagen física de registros y las instrucciones emitidas (incluidas recomputaciones). Las operaciones pendientes y las metas cubiertas se derivan de los productores ejecutados y las semillas. Considera hasta cuatro operaciones listas por estado, priorizando operandos disponibles y últimos usos. Si hace falta un operando desalojado, emite su productor, conservando las fuentes bloqueadas. Fusiona estados con el mismo conjunto ejecutado y los mismos registros y retiene ocho por nivel, priorizando longitud, valores vivos ausentes y tamaño de la frontera. Presupuesto de expansión: 8 s CPU, con finalización voraz si se agota. Ambas búsquedas terminaron antes del límite. S0–S3 tienen número finito de órdenes (uno, tres, uno y uno respectivamente), sin búsqueda por tiempo.

## De dónde salen exactamente las 89 emisiones

Se reconstruyeron las lecturas y escrituras reales desde las semillas y se cotejaron **operación y valores fuente** con el productor congelado. Sólo se permite permutar operandos de suma o producto. Para cada DAG, S0 contiene 199 primeras emisiones, 89 reemisiones de 50 valores distintos y cero operaciones auxiliares ajenas al cierre. Las 89 se vincularon a la escritura previa que había eliminado la última copia del valor. Los valores más repetidos fueron 7 (6 veces adicionales), 5 y 65.536 (5 cada uno), 256 y 64 (4 cada uno). El histograma completo por estrategia y DAG acompaña los resultados.

| Paso S0 (desde 1) | Qué se observa en ambos DAG |
|---|---|
| 45–46 | Al terminar el paso 45 los 48 registros ya tienen contenido. En el 46 se escribe 1.027 sobre el 13 en el registro 15. El 13 reaparece en el 177. Tras el paso 46 toda la frontera lógica todavía es residente. |
| 60–161 | Durante estos 102 pasos la frontera lógica supera 48. En el paso 81 hay 60 valores lógicamente vivos y 48 físicamente vivos. La escritura de ese paso desaloja 6.574. |
| 113–116 | Se escribe 194 sobre la última copia de 1 en el paso 113. Tras el paso 116 la frontera alcanza 62 valores, de los cuales **16 están ausentes**. Hay 48 valores físicos vivos; algunos se volverán a leer para recomputaciones. |
| 158–161 | Primera cadena observada de reemisión: 1=776/776 en 158, 5=4+1 en 159 y 6.574=32.870/5 en 160. Este último alimenta un productor nuevo en 161. El encadenamiento explica por qué un único operando ausente puede exigir varias instrucciones. |

El campo `remaining_consumers` da los consumidores distintos del nodo de la fila que aún no han tenido primera emisión. Cada fila incluye valores vivos antes y después, destino, valor sobrescrito, última expulsión, frontera lógica y valores ausentes. Se guardó una traza por estrategia y DAG. [Traza S0 multiplicativa](../../reports/dag_schedule_0005_ldz7bzjb/23994e8b/S0_trace.jsonl.gz) · [Traza S0 sustractiva](../../reports/dag_schedule_0005_ldz7bzjb/93d95850/S0_trace.jsonl.gz)

## Antecedentes y alcance

- Sethi y Ullman (1970) calculan órdenes económicos para árboles de expresiones. Evaluar primero la rama que exige más registros es una referencia local. En Santa un auxiliar puede servir a varias ramas y metas, lo que extiende su vida más allá de una subexpresión. [The Generation of Optimal Code for Arithmetic Expressions](https://doi.org/10.1145/321607.321620)
- Kessler estudia planificación de DAG de expresiones para minimizar registros y aprovecha programación dinámica sobre órdenes parciales. Aquí, con rematerialización, dos estados con iguales productores emitidos pueden tener costes futuros diferentes según los valores residentes. El beam conserva esa información. [Scheduling expression DAGs for minimal register need](https://www.sciencedirect.com/science/article/abs/pii/S0096055198000022)
- Los métodos de planificación de instrucciones con presión de registros combinan prioridades locales de lista, transformaciones y búsqueda combinatoria. Santa es secuencial y cobra pasos, sin latencias por unidad funcional. S2/S3 toman sólo las decisiones de vivacidad y precedencia. [Graph Transformations for Register-Pressure-Aware Instruction Scheduling](https://conf.researchr.org/details/CC-2022/CC-2022-research-papers/5/Graph-Transformations-for-Register-Pressure-Aware-Instruction-Scheduling)
- Briggs, Cooper y Torczon estudian rematerializar frente a almacenar y recargar un resultado. Aquí no hay instrucciones de carga desde memoria secundaria. El juego de piedras sobre DAG modela mejor retención y recálculo; el juego rojo-azul de Hong y Kung optimiza transferencias entre dos memorias y sus cotas de E/S no se trasladan directamente. [Rematerialization](https://doi.org/10.1145/143095.143143) · [The Pebbling Problem is Complete in Polynomial Space](https://doi.org/10.1137/0209038) · [I/O complexity: The red-blue pebble game](https://doi.org/10.1145/800076.802486)
- Sabuncuoglu y Bayiz comparan anchos y reglas de prioridad en beam para scheduling. S4 toma el principio de retener varios prefijos; su criterio específico es la longitud física con precedencias y registros. El beam por sí solo no certifica optimalidad. [Job shop scheduling with beam search](https://doi.org/10.1016/S0377-2217(98)00319-1)

## Decisión y reproducción

**CONTINUAR CON PLANIFICACIÓN.** H1 queda demostrada para estos dos casos: cambiar únicamente el orden de metas basta para eliminar todo el sobrecoste. H2, entendida como una necesidad inevitable de recomputar con 48 registros, queda descartada para estos cierres por los programas testigo. H3 se observa en la traza de S0, donde desalojos tempranos provocan cadenas de reconstrucción; no hace falta optimizar esas cadenas si un orden sin reemisiones ya cabe. La primera opción a considerar en una integración futura es intentar el orden de primeras apariciones del programa receptor antes del compilador con desalojo. S3 ofrece otra opción cuando conviene reducir el pico vivo. Esta medición corresponde a un solo puzzle y dos cambios de productor relacionados.

199 es un óptimo certificado **para cada cierre fijo**: hay 199 resultados distintos no iniciales requeridos por sus dependencias y una instrucción produce como máximo uno. El replay aporta la cota superior coincidente. La optimalidad global del puzzle y el mínimo número de registros para lograr 199 siguen abiertos.

Desde la raíz:

```bash
python -m unittest tests.test_dag_scheduling_experiment
python -m scripts.dag_scheduling_experiment --width 8 --budget 8
```

El runner crea un directorio local nuevo por ejecución. Los diez programas guardados se volvieron a leer y validar con el simulador independiente y con el cotejo de productores. El programa y la cartera de entrada permanecen en sus rutas originales. [Runner](../../scripts/dag_scheduling_experiment.py) · [Pruebas sintéticas](../../tests/test_dag_scheduling_experiment.py) · [Programa S1 multiplicativo](../../reports/dag_schedule_0005_ldz7bzjb/23994e8b/S1.json) · [Programa S1 sustractivo](../../reports/dag_schedule_0005_ldz7bzjb/93d95850/S1.json)

## Extensión a los 200 puzzles de práctica

**Decisión A — integrar la selección multiestrategia con fallback al original.** En 27 puzzles se ahorraron 54 instrucciones verificando que el grafo conservaba todos los productores usados por el programa original. Al admitir también la recompilación de grafos normalizados, A ahorró 156 en 47 puzzles. Recuperar DAG archivados añadió otros 18 pasos al resultado de A. Los cuatro CSV completos pasaron un segundo replay de los 200 IDs y ninguna fila empeoró frente a la cartera congelada. [Informe de corrida](../../reports/practice_multi_schedule_5l2e52fb/report.md) · [Manifiesto y hashes](../../reports/practice_multi_schedule_5l2e52fb/manifest.json)

| Cartera | Total | Ahorro sobre 31.830 | Reducción | IDs mejorados | IDs iguales |
|---|---:|---:|---:|---:|---:|
| A, sólo atribución estricta | 31.776 | 54 | 0,170 % | 27 | 173 |
| A, selección completa con normalización identificada | 31.674 | 156 | 0,490 % | 47 | 153 |
| B, sólo alternativas recuperadas con fallback a 31.830 | 31.742 | 88 | 0,276 % | 25 | 175 |
| Mínimo por ID entre A, B y original | **31.656** | **174** | **0,547 %** | **50** | **150** |

### A. Estructura que se conservó

El runner registra las fuentes concretas de cada instrucción antes de sobrescribir el destino. Compara sus recetas con el cierre de primeros productores requerido por **todas** las metas; permite conmutar operandos en suma y producto. Marca un caso como estricto sólo si todas las emisiones corresponden a productores alcanzables de ese DAG, incluidas las repeticiones de una misma receta. Se pueden evitar estas últimas conservando el valor en un registro. Un productor alternativo, una emisión muerta o una reemisión de semilla activa la etiqueta de normalización. Para esas filas se ejecutaron igualmente los tres compiladores y se guardaron tanto sus resultados como una cartera estricta que conserva el original.

De los 200 puzzles, 174 pasaron el criterio estricto y 26 quedaron etiquetados. En el conjunto se detectaron 41 emisiones con otro productor del mismo valor, 16 emisiones de valores fuera del cierre y ninguna reemisión de semilla. En el grupo estricto, las recomputaciones bajaron de 60 a 6. En el otro grupo mejoraron 20 IDs por 102 pasos. El experimento no permite repartir esos 102 entre normalización y planificación. Para el lote completo las emisiones de valores ya vistos bajaron de 191 a 46; esta última cuenta incluye las filas de fallback con productores alternativos y no equivale a una atribución causal de 145 pasos al horario.

Esto precisa el resultado anterior de `practice_0005`: el programa de 202 pasos produce 69.495 inicialmente como 69.623−128 y vuelve a obtenerlo en el paso 157 como 68.066+1.429. S3 ejecuta en 200 pasos el DAG de primeros productores; por esa diferencia la comparación 202→200 queda en el grupo normalizado. La constatación 288→199 sobre cada DAG alternativo congelado sigue siendo una mejora exclusivamente de planificación.

| Estrategia, sin fallback | Total físico | IDs mejores que el original | Reemisiones sobre los cierres | Pico vivo físico, mediana / máximo |
|---|---:|---:|---:|---:|
| S0 | 37.134 | 0 | 5.511 | 46,5 / 48 |
| S1 | 32.341 | 9 | 718 | 46 / 48 |
| S3 | 32.014 | 47 | 391 | 40 / 48 |

La selección conserva el original en empate y luego prioriza S0, S1, S3 en ese orden. Hubo 153 originales, 9 selecciones S1 y 38 S3. En los nueve IDs de S1, S3 también alcanzó la longitud ganadora. Entre los estrictos, el desempate asignó seis a S1 y 21 a S3. Se reutilizó el S1 anterior: el orden de primeras apariciones ganó su comparación interna en 196 IDs y los órdenes inverso y compartido en dos cada uno. Restringir S1 a primeras apariciones da el mismo total seleccionado de 31.674.

Distribución de ahorros en A: 13 IDs ahorraron un paso, 13 dos, 4 tres, 4 cuatro, 4 cinco, 4 seis, 2 siete, 1 nueve, 1 diez y 1 doce. `practice_0119` ahorró cinco en el grupo estricto. `practice_0162` ahorró doce en el grupo normalizado (252→240). Sólo ocho programas seleccionados siguen por encima de su número de nodos, por 51 instrucciones en total; en los IDs estrictos el remanente suma seis. El pico vivo físico máximo seleccionado fue 48 y la mediana 44,5. [Comparación por ID, fallos, variantes S1 y CPU](../../reports/practice_multi_schedule_5l2e52fb/experiment_a.csv) · [Cartera A estricta](../../reports/practice_multi_schedule_5l2e52fb/portfolio_a_pure.csv) · [Cartera A completa](../../reports/practice_multi_schedule_5l2e52fb/portfolio_a.csv)

### B. Recuperación y comparadores históricos

El runner contrastó la evidencia con el control de **cada experimento histórico** antes de compilar. Se conservaron 107 observaciones de variantes del planificador de objetivos con código y conteo nativo de nodos, 62 observaciones de donantes identificados en el brazo E3 del cruce de colas y dos firmas del piloto parametrizado. En E3 se reconstruye el orden de donantes a partir de la cartera pulida y las nueve configuraciones guardadas. Se exige coincidencia entre el tamaño del cierre y el registrado para el donante, y que todas las longitudes observadas (programa de entrada y horarios históricos válidos) fueran mayores o iguales a la del control. En el planificador se exige además que el replay conserve todos los productores, que el conteo coincida con el DAG nativo y que el candidato no haya desplazado al programa seleccionado. Se deduplicó por ID y productores completos, conservando la posición izquierda/derecha que afecta al recorrido de S0.

Las 171 observaciones corresponden a **111 DAG distintos en 71 puzzles**. `structural_savings` compara con el cierre de la fuente histórica. `delta_vs_strong_dag` compara con el de la cartera de 31.830; en 77 de los 111 DAG el segundo delta es cero o negativo. Las filas conservan por separado el resultado del mejor compilador para el candidato, su ahorro físico firmado frente al baseline, el valor con fallback y la ventaja frente a A. Para comparar con programas conocidos se verificaron también los mínimos por ID en CSV archivados de práctica y los programas previos de 199 pasos de `practice_0005`. Se excluyen las salidas del propio runner de esa referencia anterior.

| ID donde B supera a A | Pasos adicionales ahorrados sobre A | Menor longitud B |
|---|---:|---:|
| practice_0002 | 1 | 233 |
| practice_0005 | 1 | 199 |
| practice_0023 | 1 | 171 |
| practice_0035 | 1 | 235 |
| practice_0045 | 2 | 136 |
| practice_0065 | 2 | 205 |
| practice_0096 | 8 | 190 |
| practice_0104 | 1 | 202 |
| practice_0148 | 1 | 156 |

En ocho de esos nueve IDs el DAG recuperado necesitó S1 o S3 para vencer a S0 **y** a A. El de `practice_0005` igualó su programa ya conocido de 199. Los otros ocho IDs mejoraron también el mínimo entre A y los archivos previos inspeccionados, por 17 pasos en conjunto. Destacan dos mecanismos:

- En `practice_0023`, un DAG de 171 nodos estaba registrado con 223 instrucciones en el planificador. Sobre ese DAG S0 emitió 243, S1 emitió 190 y S3 emitió 171. La cartera fuerte tenía 178 y A alcanzó 172. Es una recuperación por planificación más allá del caso inicial.
- En `practice_0096`, A pasó de 199 a 198, y el DAG archivado dio 190 con S0, 247 con S1 y 276 con S3. Los ocho pasos adicionales vienen de recuperar otra estructura y usar el compilador existente. Atribuirlos a S3 sería incorrecto.

**Cobertura del archivo.** Para los cruces exactos por pares sólo se reexaminaron los 44 receptores sin movimiento aceptado que registraban al menos un cierre menor que su programa físico y que no habían agotado intentos. Con los donantes E1–E4 de práctica se reprodujo una instancia de par con intersección y ningún cierre elegible estrictamente menor que el DAG original. Los 1.911 candidatos históricos se contaron contra longitud física e incluían donantes públicos; ese contador no equivale a 1.911 grafos recuperables de práctica. En los reportes de síntesis CP-SAT con `register_limit` se conserva el programa de respaldo y el estado, sin los productores seleccionados descartados. Las filas de CP cruzado con sólo longitud, estado y número de nodos tampoco identifican un DAG único. Las filas de cola con `dag` parcial miden el sufijo y no permiten usar ese número como tamaño del programa completo. No se resolvieron modelos nuevos ni se repitió la búsqueda general de recetas. El inventario recuperado es un conjunto verificable, no un censo de todas las oportunidades históricas. [Procedencia y métricas de cada candidato](../../reports/practice_multi_schedule_5l2e52fb/experiment_b.csv) · [DAG recuperados](../../reports/practice_multi_schedule_5l2e52fb/recovered_dags.jsonl.gz)

### Validación y decisión de integración

Se volvió a reproducir el caso de 288→199 antes de ejecutar el lote. Las 600 compilaciones de A y las 333 de B sobre DAG únicos se verificaron por replay del simulador y cotejo de cada operación con el productor del DAG. Se validaron también cabecera, células UTF-8 y cobertura de IDs al releer las cuatro exportaciones completas. En esta corrida no hubo fallos de puzzle o compilador. El CPU de compilación más replay/cotejo fue de 4,53 s para A y 4,26 s para B. El proceso empleó 11,55 s hasta terminar de verificar las carteras, incluyendo recuperación de archivos. [Resumen](../../reports/practice_multi_schedule_5l2e52fb/summary.json) · [Cartera combinada validada](../../reports/practice_multi_schedule_5l2e52fb/portfolio_combined.csv)

La evidencia favorece integrar en el futuro la selección validada, con el original siempre disponible. Para los grafos de la cartera base, S3 por sí solo empató o alcanzó cada mejora; para los recuperados, S0 ganó ocho pasos sobre A en un único puzzle y S1 alcanzó 199 en los dos grafos del piloto. Esto justifica mantener alternativas. Como hipótesis posterior, los ocho IDs con sobrecoste residual son un lote acotado para estudiar la política de recomputación. Esta entrega mantiene el runner experimental fuera del compilador predeterminado.

Reproducción desde la raíz con los reportes locales presentes:

```bash
python -m unittest tests.test_practice_dag_scheduling
python -m scripts.practice_dag_scheduling
```

Cada ejecución crea un directorio nuevo. [Runner de práctica](../../scripts/practice_dag_scheduling.py) · [Pruebas](../../tests/test_practice_dag_scheduling.py)
