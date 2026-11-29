# A5 · Asignación adaptativa sobre trazas congeladas

## Comparación causal T1

P0 reparte en orden determinista al par puzzle–motor con menos CPU asignada. P1 reserva el primer turno de cada cinco a esa misma exploración. En los demás turnos prioriza ahorro físico, cercanía estructural, programas válidos por CPU y descubrimientos recientes de DAG y estados. Los empates se resuelven por ID y motor. Cada turno asigna hasta 5 s virtuales.

La simulación revela un punto de control únicamente cuando la asignación acumulada del par alcanza su CPU registrada. No hay interpolación hacia el siguiente punto. La ventana se limita a 10 s por par. Los estados terminales sólo se excluyen cuando la política puede observarlos. Una porción de CPU virtual puede quedar sin observaciones al alcanzar la última medición disponible. El costo virtual de ambos brazos es igual, incluso para esas colas censuradas.

| Política | CPU virtual (s) | Ahorro físico | DAG observados | Cola censurada (s) |
|---|---:|---:|---:|---:|
| P0 | 240 | 0 | 2498 | 95,67 |
| P1 | 240 | 0 | 2876 | 91,80 |

P1 asignó 50 s a exploración explícita. Reveló 378 DAG más dentro de las trazas T1. Este conteo depende del punto de observación y del volumen que reporta cada motor. Ambos brazos empataron en ahorro físico. La simulación offline cobra CPU virtual y no estima el costo de una confrontación online.

## Profundización

La selección en vivo considera únicamente el checkpoint ya consumido. Excluye agotados y errores. Entre pares activos, el primer turno de cada cinco controla el sesgo de promoción seleccionando un par de baja prioridad y favorece la cobertura de motores. Las demás promociones priorizan la evidencia observable y la cobertura. Se cobra como máximo la diferencia nominal entre el objetivo acumulado y el último checkpoint. El conductor central registra la CPU efectivamente consumida.

El presupuesto incremental nominal de 410 s propuso ocho pares a T2. Son dos configuraciones exactas, dos de circuitos compartidos y cuatro LNS. La promoción a T3 permite imponer una exposición mínima a T2 y una reserva presupuestaria por separado.

## Reproducción

Desde la raíz del repositorio.

```bash
G7=experiments/research_coordination/runs/cycle_g7_deep01
python -B -m unittest discover -s "$G7/scheduler" -p test_policy.py
python -B "$G7/scheduler/policy.py" --output policy_t1_reproduce.json \
  --checkpoints "$G7/benchmarks/t1_snapshot" --promote-cpu 410
```

La réplica coincide byte por byte con el resultado original [policy_t1.json](policy_t1.json). Los cinco tests cubren censura temporal, determinismo, igualdad de presupuesto, promoción desde una fase observada y alcance de la muestra.

## Promociones observadas

En T2, los ocho pares consumieron aproximadamente 378,35 s incrementales. Los cuatro pares LNS conservaron exploración activa y aportaron 2855 DAG adicionales. El motor compartido produjo 1451 DAG adicionales en scored_0630 y agotó su frontera a 38,33 s acumulados. En scored_0696 agregó 411 DAG entre T1 y T2 y continuó activo. El motor exacto no devolvió un DAG nuevo en los dos controles y ambos permanecieron con límite de tiempo al corte T2. El registro de CPU y el estado proceden de las instantáneas de ambas fases.

El presupuesto nominal incremental de 490 s promovió dos pares a T3. Scored_0989 con el motor exacto sirve como control sin ganancia temprana. Scored_0696 con el motor compartido conservó descubrimientos entre 50 y 60 s. La comprobación requiere al menos 59 s efectivos observados en el checkpoint para tolerar la granularidad del último turno de T2.

## Piloto online con checkpoints emparejados

Ambas políticas partieron de copias de los mismos cuatro checkpoints T1. Se usaron 0630 y 0696 con circuitos compartidos, y 0014 y 0221 con LNS. Cada política recibió cuatro turnos de 5 s nominales. Los cuatro hashes de origen se comprobaron después de ambas corridas. La CPU efectiva suma el incremento medido del adaptador y de los procesos hijos.

| Política | CPU nominal (s) | CPU efectiva (s) | DAG nuevos | Ahorro físico |
|---|---:|---:|---:|---:|
| P0 | 20 | 20,035 | 404 | 0 |
| P1 | 20 | 20,040 | 667 | 0 |

P0 repartió los turnos uniformemente. P1 exploró LNS en 0014 una vez y dedicó los tres turnos siguientes a circuitos compartidos en 0630. P1 produjo 263 DAG adicionales con CPU comparable en este piloto. La métrica agrega DAG únicos por par, inclusive alternativas lejanas al incumbente. El efecto sobre el score fue cero en ambos brazos. [Decisiones y hashes](../benchmarks/online_pilot/summary.json)

Para repetir, usar un nombre nuevo con `--name`.

```bash
G7=experiments/research_coordination/runs/cycle_g7_deep01
PYTHONPATH=/tmp/santa-cycle-milp:. OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
  python -B "$G7/scheduler/online.py" --name online_reproduce --budget 20
```
