# Replay independiente y consolidación

Agentes evaluados en esta corrida: arithmetic, dag_lns, multistart, recombination, recombination/joint, synthesis.

| Conjunto | IDs válidos | Base de la muestra | Final de la muestra | Base de la cartera | Final de la cartera | Ahorro | Puzzles mejorados | CPU (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| practice | 200 | 2653 | 2621 | 31366 | 31334 | 32 | 14 | 0.1987 |
| scored | 97 | 12372 | 12372 | 12372 | 12372 | 0 | 0 | 0.0955 |

La cartera puntuable contiene los 97 IDs elegibles de S1. La atribución histórica excluyó 0223, 0287 y 0369. Cada cartera conserva la versión de referencia de sus demás IDs.

Cada fila candidata pasó los controles de esquema, tamaño bruto y alcance. El replay revisó el uso de los registros, cada operación y la cobertura de objetivos de las filas seleccionadas. La consolidación retuvo únicamente ahorros estrictos y volvió a ejecutar el validador sobre ambos CSV completos. Para longitudes empatadas ganó el nombre de agente anterior en orden lexicográfico. El CSV por ID registra todos los empates.

| Agente | Conjunto | Aceptados | Fuera de alcance sin cambio | Rechazados | Filas inválidas | Ahorro verificado | Ahorro marginal |
|---|---|---:|---:|---:|---:|---:|---:|
| arithmetic | practice | 0 | 180 | 20 | 0 | 0 | 0 |
| dag_lns | practice | 6 | 0 | 0 | 0 | 7 | 0 |
| multistart | practice | 2 | 180 | 18 | 0 | 2 | 0 |
| recombination | practice | 12 | 0 | 0 | 0 | 27 | 0 |
| recombination/joint | practice | 14 | 0 | 0 | 0 | 32 | 3 |
| synthesis | practice | 6 | 0 | 0 | 0 | 6 | 0 |
| arithmetic | scored | 0 | 0 | 97 | 0 | 0 | 0 |
| dag_lns | scored | 0 | 0 | 0 | 0 | 0 | 0 |
| multistart | scored | 0 | 0 | 97 | 0 | 0 | 0 |
| recombination | scored | 0 | 0 | 0 | 0 | 0 | 0 |
| recombination/joint | scored | 0 | 0 | 0 | 0 | 0 | 0 |
| synthesis | scored | 0 | 0 | 0 | 0 | 0 | 0 |

El ahorro marginal mide la diferencia entre la cartera combinada y una consolidación que prescinde del agente. Los rechazos incluyen empates con la referencia y programas más largos.

El proceso de validación consumió 0.2988 s de CPU y alcanzó 27284 KiB de RSS. Los hashes fijan entradas, código y salidas.

Para repetir desde la raíz con un directorio de salida nuevo

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python -m unittest discover -s experiments/research_coordination/runs/cycle_43zo97pl/validator -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python experiments/research_coordination/runs/cycle_43zo97pl/validator/validate_cycle.py --agents arithmetic dag_lns multistart recombination recombination/joint synthesis --output repeat
```
