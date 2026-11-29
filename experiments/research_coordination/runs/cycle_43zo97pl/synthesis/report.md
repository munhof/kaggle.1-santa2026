# Síntesis aritmética bidireccional en cortes con una raíz

En calibration20, seis reemplazos válidos redujeron el total de 2653 a **2647 instrucciones**. Aplicados a la cartera completa, dejan **31360**. En los 97 puntuables elegibles de S1, las 12372 instrucciones de referencia se conservan.

| Cohorte | IDs | Raíces exploradas | Parches distintos por visita a raíz | DAG reducidos y compilados | CPU (s) | RSS pico (KiB) | Ahorro |
|---|---:|---:|---:|---:|---:|---:|---:|
| Práctica | 20 | 1379 | 24 | 24 | 8,303 | 28584 | 6 |
| Puntuables S1 elegibles | 97 | 3766 | 0 | 0 | 11,265 | 28584 | 0 |

El RSS es el máximo acumulado del proceso. La CPU de cada cohorte incluye verificación de insumos, síntesis, compilación y replay de exportaciones. Los dos ensayos terminaron con cero errores y sin agotar el tiempo por ID. En práctica hubo 18 parches de una operación, cinco de dos y uno de tres. S3 produjo el programa más corto en 23 intentos y S0 en uno. La cartera conserva el mejor resultado por ID.

| ID | Inicial | Final |
|---|---:|---:|
| practice_0005 | 197 | 196 |
| practice_0076 | 290 | 289 |
| practice_0078 | 240 | 239 |
| practice_0030 | 130 | 129 |
| practice_0016 | 196 | 195 |
| practice_0158 | 198 | 197 |

Una comprobación separada sobre los seis IDs aplicó el planificador S0/S1/S3 al DAG original. En todos, el resultado empató el programa inicial. Cada programa de la exportación pasó replay al generarse y tras releer el CSV. Las exportaciones contienen sólo las filas mejoradas. El archivo puntuable contiene únicamente la cabecera.

## Búsqueda

El algoritmo recorre productores de un DAG de valores construido con las primeras recetas del programa. Da prioridad a las raíces cuyo reemplazo libera más operaciones. Un antecesor pertenece al corte si todos sus consumidores ya pertenecen al corte y su valor queda fuera de los objetivos de la instancia. Los productores retenidos que no dependen de la raíz forman, junto a las semillas, el conjunto de anclas lógicas. La programación y el replay comprueban si pueden materializarse bajo las restricciones físicas.

La búsqueda hacia atrás enumera los operandos complementarios de una operación cuyo resultado y otro operando se conocen. Para una división se prueban las dos orientaciones usando producto o divisibilidad exacta. Se exige que cada operando esté en el rango del puzzle. Las coincidencias directas con las anclas dan parches de una operación. Para dos operaciones se intersectan las necesidades inversas de la raíz con los valores alcanzados por un paso aritmético. Los casos con operandos iguales en la raíz también admiten mitades y raíces cuadradas exactas. Para tres operaciones se unen dos ramas de un paso o se invierte un segundo operador con un ancla conocida. La frontera hacia adelante usa hasta 28 anclas, priorizando los operandos del corte, semillas y valores reutilizados. Cada visita a una raíz comprueba hasta ocho parches distintos. Cada ronda conserva el mejor programa físico, y la segunda ronda sólo se activa si la primera mejora.

La búsqueda de tres operaciones cubre las dos familias anteriores y usa un productor por valor alcanzado. Quedan fuera, entre otras, las recetas donde el resultado combina dos productores nuevos y uno depende del otro. La muestra de anclas, el límite por raíz y la selección de un productor impiden interpretar la ausencia de parches como prueba de optimalidad. Los contratos admiten valores que se pueden conservar o reprogramar en un DAG completo. Su disponibilidad física se somete a S0/S1/S3 y replay. Cada aceptación exige tanto una reducción de nodos del DAG alcanzable como un programa físico estrictamente más corto.

## Reproducción

Desde la raíz del repositorio, donde se encuentran los archivos citados por el manifiesto.

```bash
synthesis_dir=experiments/research_coordination/runs/cycle_43zo97pl/synthesis
PYTHONPATH=. python -B -m unittest discover -s "$synthesis_dir" -p 'test_*.py'
PYTHONPATH=. python -B "$synthesis_dir/run.py" --seconds 2 --output "$synthesis_dir/replica"
```

Las cuatro pruebas cubren la inversión completa contra la tabla hacia adelante para valores de 1 a 25, unión de dos ramas con división exacta, protección de un objetivo compartido y un ahorro sintético comprobado por replay. El manifiesto fija hashes de fuentes y del manifiesto de elegibilidad. Los JSONL guardan el recuento de raíces verificadas, parches, alternativas de programación y el DAG ganador de cada ID mejorado.

Para otro ciclo, medir pares de salidas que compartan un ayudante y contrastarlos con los mejores programas post-recombinación. En puntuables, el resultado observado justifica cambiar la cobertura del corte antes de aumentar el tiempo.
