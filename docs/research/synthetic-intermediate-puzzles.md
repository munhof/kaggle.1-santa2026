# Puzzles sintéticos entre valores intermedios

BFS certificó que las 317 regiones distintas ensayadas ya alcanzaban su menor longitud para sus entradas y salidas concretas. La muestra comprendió 272 regiones de tres instrucciones, 41 de cuatro y cuatro de cinco. Este resultado local explica por qué la síntesis de sustituciones más cortas quedó sin candidatos físicos en los 20 receptores. [Eventos por región](../../reports/global_regions_kc68m1o3/pilot_a9setgrd/R2/events.jsonl)

## Qué problema resuelve la búsqueda

El extractor genera segmentos consecutivos y cortes conectados por dependencias. Para cada productor, el corte conectado crece hacia atrás eligiendo la definición pendiente más reciente. La extracción también conserva recetas de una instrucción en el índice. Para los receptores se configuraron regiones de 3–8 instrucciones, con 1–3 entradas y 1–3 salidas. Una entrada debe estar presente al comienzo del corte. Las metas transitorias y cada valor interno que alimenta una instrucción exterior integran las salidas. El contrato puede exigir una meta aunque otro productor la cubra fuera del corte. Es una elección conservadora relevante al interpretar los certificados.

La selección dirigida prioriza la diferencia entre instrucciones y salidas y desempata por reutilización interna. La selección aleatoria utiliza semilla fija por ID. Las dos políticas operan sobre los mismos segmentos y cortes y entregaron 209 regiones cada una, con 101 regiones en común. Los programas de entrada aportan testigos válidos para cada contrato. Se replayaron por separado los 317 testigos distintos usando el límite de valor del receptor. [Verificación](../../reports/global_regions_kc68m1o3/pilot_a9setgrd/R2/verification.json)

Cada estado contiene todos los valores disponibles. Una instrucción válida agrega a lo sumo un valor. Suma y producto permiten ordenar los operandos. Para resta positiva y división entera positiva basta el orden mayor-menor, incluida división por el mismo valor. Generar de nuevo un valor presente no mejora un camino mínimo en este modelo que conserva valores. Se deduplican conjuntos completos a igual profundidad. Al elegir un representante por estado se pueden perder productores diferentes con la misma longitud y distinto costo físico. Los certificados se refieren al problema local abstracto.

Si faltan (k) salidas distintas, hacen falta al menos (k) instrucciones. BFS explora solamente profundidades que aún pueden superar estrictamente el testigo original. Una solución en la primera capa que alcanza el objetivo es óptima. Si se agotan todas las capas admisibles sin mejora, el testigo original certifica el óptimo. Si se alcanza el presupuesto se registra búsqueda inconclusa. Beam mantiene hasta 24 estados por capa con prioridad por salidas faltantes y distancia numérica. Esta última solo ordena la búsqueda. Beam acredita optimalidad cuando el testigo alcanza la cota inferior. Ambos algoritmos reciben hasta 500 estados expandidos y 55 ms de CPU por región dentro de la misma ventana física de 120 ms.

## Resultados de R2

| Selección y búsqueda | Regiones | Óptimos acreditados | Alternativas más cortas | Estados expandidos | CPU búsqueda | CPU total |
|---|---:|---:|---:|---:|---:|---:|
| Aleatoria, BFS | 209 | 209 | 0 | 386 | 0,005 s | 0,161 s |
| Dirigida, BFS | 209 | 209 | 0 | 884 | 0,014 s | 0,170 s |
| Aleatoria, beam | 209 | 155 | 0 | 386 | 0,006 s | 0,164 s |
| Dirigida, beam | 209 | 61 | 0 | 876 | 0,014 s | 0,172 s |

Ninguna búsqueda agotó el presupuesto. La reducción estructural y el ahorro físico en receptores fueron cero. La tasa de conversión de reducción estructural a física queda sin denominador. El resultado de entrenamiento fue distinto. Beam encontró una reducción de 3 a 2, la validó y la dejó disponible para R3 con procedencia sintética. La búsqueda guardó esa solución como mejor conocida. R3 no encontró coincidencias con ella. [Resultados por receptor](../../reports/global_regions_kc68m1o3/pilot_a9setgrd/R2/results.csv) · [Banco sintético](../../reports/global_regions_kc68m1o3/pilot_a9setgrd/synthetic.sqlite)

## Otras búsquedas para este modelo

A* podría ordenar por profundidad más número de salidas faltantes. Es admisible porque cada transición añade un solo valor. Su utilidad frente a BFS dependerá del número de estados con el mismo puntaje. Una búsqueda bidireccional tendría que representar familias de estados finales que contienen todas las salidas. Invertir una operación desde un solo objetivo no identifica el otro operando ni los auxiliares presentes. SMT o CP-SAT podrían fijar una longitud y elegir por paso operación y referencias anteriores, condicionando la división a exactitud, positividad y rango. Para estos contratos, las capas BFS se agotaron en milisegundos. El primer experimento que escalaría es variar las entradas intermedias disponibles, manteniendo la obligación de conservar valores externos y validar globalmente cualquier ganancia.
