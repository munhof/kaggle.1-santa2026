# MILP de práctica sobre calibration20

La muestra pasa de 2613 a 2612 instrucciones en los cinco brazos. El único reemplazo físico es `practice_0057`, de 224 a 223 mediante S3 con productores de C0. La mejora de 289 a 286 nodos para `practice_0076` quedó como testigo estructural. Su compilación más corta dentro del presupuesto observado siguió por encima del incumbente.

| Brazo | Reglas globales | Reglas adicionales | DAG G6 distintos | OPTIMAL | INFEASIBLE | TIME_LIMIT | CPU total del brazo (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| C0 | 23 632 | 0 | 0 | 2 | 10 | 8 | 21,594 |
| C1 | 23 869 | 237 | 32 | 2 | 11 | 7 | 21,277 |
| C2 | 24 566 | 934 | 57 | 1 | 10 | 9 | 22,064 |
| C3 | 24 785 | 1153 | 85 | 1 | 11 | 8 | 21,916 |
| Z | 23 992 | 360 | 38 | 2 | 11 | 7 | 20,515 |

El banco anclado C3 aumentó la cantidad de productores de 360 en Z a 1153. Los productores anclados nuevos de A y B comparten 18 reglas. La distancia media de los DAG agregados al incumbente fue 0,325 en C3 y 0,471 en Z. Los testigos MILP de todos los brazos usaron cero productores exclusivos de G6. Las dos ramas con tiempo agotado para `practice_0057` sí devolvieron un testigo íntegro de 223 productores. El replay del código S3 conservó esa mejora.

El costo total de la fase fue 107,365 s de CPU distribuida entre brazos, más 0,953 s de carga de los bancos. RSS pico de 361 824 KiB. El presupuesto fue 2 s de MILP por puzzle y brazo. S4 dispuso de 0,7 s para el primer DAG prometedor cuyo compilador de referencia aún superaba el costo estructural. Las trazas registran cada compilación y cada estado del solver.
