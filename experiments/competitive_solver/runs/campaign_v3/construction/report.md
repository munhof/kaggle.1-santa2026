# E1 — Construcción independiente

Se probaron ocho constructores por puzzle. Las seis variantes históricas emitieron código físico directamente. Para G11 se eligió el DAG independiente de menor costo declarado y se compiló con el asignador de registros existente. Cada programa incluido pasó dos replays.

| Conjunto | Familia | Puzzles | Mejor total independiente | Incumbente | Mediana del ratio físico | Empates | Mejoras |
|---|---|---:|---:|---:|---:|---:|---:|
| practice | independent | 45 | 20878 | 10495 | 1.9437 | 0 | 0 |
| practice | mixed | 48 | 16571 | 9249 | 1.8088 | 0 | 0 |
| practice | multiplicative | 40 | 7042 | 4510 | 1.5575 | 0 | 0 |
| practice | shared | 51 | 12040 | 7019 | 1.6866 | 0 | 0 |
| practice | tiny | 16 | 50 | 50 | 1.0 | 16 | 0 |
| scored | independent | 3 | 1490 | 605 | 2.5 | 0 | 0 |
| scored | mixed | 3 | 859 | 405 | 2.0982 | 0 | 0 |
| scored | multiplicative | 3 | 562 | 292 | 1.9314 | 0 | 0 |
| scored | shared | 3 | 722 | 307 | 2.4423 | 0 | 0 |
| scored | tiny | 3 | 12 | 12 | 1.0 | 3 | 0 |

Las familias en práctica son las etiquetas del CSV y las de scored son predicciones G11. Los motivos de fallo por constructor están en summary.json. La presión cuenta registros vivos por lectura futura. spill_count cuenta rematerializaciones de valores ausentes previamente calculados. dag_producers cuenta valores producidos distintos de las semillas.

Para reproducir desde la raíz, ejecutar `python3 -m experiments.competitive_solver.baseline_v3 --out /tmp/v3-e1-replica` con un destino nuevo. La cohorte congelada está en cohort.json. Los presupuestos temporales de G11 permiten variación entre máquinas.
