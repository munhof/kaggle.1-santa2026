# Auditoría independiente G7

Se aceptaron 48/48 checkpoints. Se validaron 10821 DAG retenidos y se repitió el replay de 48 programas retenidos.

El journal guarda sólo el hash de 0 programas candidatos sin copia física retenida. Los ahorros consolidados se basan en programas con contenido completo que pasó replay.

| Cartera | IDs válidos | Instrucciones |
|---|---:|---:|
| scored | 97 | 12372 |
| practice | 200 | 31325 |

El ahorro puntuable verificado fue de 0 instrucciones en 0 puzzles. La validación requirió 3.699 s de CPU y un pico RSS de 149908 KiB.

El manifiesto fija hashes de insumos, código de replay y salidas. El total histórico de 128182 se corroboró con la atribución por ID y el CSV histórico se identificó por hash. El replay puntuable usa los 97 programas de la cohorte elegible y las mejoras sólo pueden proceder de los 12 IDs congelados.
