# A3 · DAG-LNS con reinicios adaptativos

El adaptador reutiliza el buscador C++ D4 multiobjetivo y el formato de entrada de DAG-LNS. Alterna un reinicio de explotación desde el mejor DAG, un modo que explora D4 sin D1–D3, y reinicios penalizados desde el DAG exploratorio. Cambia las semillas de forma determinista a partir del puzzle, la semilla del ensayo y el índice persistido del reinicio. Los modos usan penalizaciones de hubs, frecuencia o una selección aleatoria reproducible. Tras reinicios sin DAG nuevo amplía el haz de 16 a un máximo de 32, la profundidad de 10 a 16 y el tamaño del cluster de 4 a 5. El DAG exploratorio puede tener hasta cinco productores más que el mejor estructural.

El motor nativo reconstruye el diccionario por frontera en cada cluster, expande con operaciones aritméticas exactas y vuelve a consultar con penalización de productores del incumbente para diversificar la reparación. El adaptador modifica el presupuesto y los puntos de partida de estas reparaciones. Sus candidatos son DAG completos para el planificador y el replay del coordinador.

## Estado y CPU

El checkpoint conserva el DAG exploratorio, el mejor DAG estructural, el índice de reinicio, los hashes canónicos de todos los DAG vistos y la CPU acumulada. El motor rechaza checkpoints incompatibles por puzzle, configuración, semilla, programa inicial y hashes de código y binario. Cada llamada nativa inicia de nuevo sus diccionarios, tabu local y búsqueda interna. El nivel persistido es la trayectoria entre reinicios, incluidos sus productores y su secuencia de semillas. La compilación física y el mejor programa validado pertenecen al gestor de cartera.

La CPU se mide con el tiempo de proceso de Python y la CPU de hijos recolectados. D4-Multi limita su búsqueda interna mediante `std::clock()`. El reporte del motor separa CPU nativa de CPU total, registra salidas anticipadas, clusters visitados, mesetas, pasos ascendentes, tabu y reinicios. `states` cuenta estados aceptados por el buscador nativo, excluyendo los estados iniciales de los reinicios. `unique` cuenta DAG completos distintos respecto del banco persistido. Tres reinicios sucesivos sin descubrimientos producen el estado `stalled`, que indica bajo rendimiento reciente y admite continuar.

Las comprobaciones de cada DAG incluyen positividad, límite, resultado exacto de cada operación, clausura desde semillas originales, cobertura de metas y ausencia de ciclos. El scheduler aplica S0/S1/S3 donde el tamaño estructural permite ahorro y admite programas sólo tras replay.

## Pruebas y ablación sintética

Pasaron cuatro pruebas específicas y tres regresiones existentes. El fixture produce 9 a partir de 2 y 3 con un incumbente de tres instrucciones. Con presupuesto nominal de 0,11 s y semilla 42, tanto DAG-LNS convencional como el adaptador produjeron el programa de una instrucción `3 * 3`, validado por replay. El control emitió un DAG y consumió 0,0065 s de CPU. El adaptador emitió dos DAG distintos, visitó siete estados aceptados entre reinicios y consumió 0,0882 s de CPU. Este fixture verifica la integración y la distinción entre presupuesto nominal y trabajo ejecutado. La comparación puntuable usa la muestra y los puntos temporales comunes en el benchmark central. [Ablación sintética](synthetic_ablation.json)

```bash
PYTHONDONTWRITEBYTECODE=1 python -B -m unittest discover -s experiments/research_coordination/runs/cycle_g7_deep01/engines/lns -v
```
