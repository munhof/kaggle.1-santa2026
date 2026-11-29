# G7 · Presupuesto y muestra

El límite nominal de búsqueda es 1600 segundos de CPU. Se ejecutan hasta cuatro procesos en una sola tanda coordinada, con un hilo numérico por proceso. El entorno inicial dispone de 16 núcleos lógicos y 9071 MiB de memoria disponible. T1 reserva 480 segundos para 12 puzzles y cuatro motores. T2 y T3 se asignan tras observar las trazas. T4 tiene presupuesto cero en este piloto.

La muestra congelada usa maximin en escala logarítmica por cantidad de metas, longitud física, auxiliares privados, hubs, magnitud y cantidad de registros destino distintos. Esta última es una aproximación de presión física. El CSV puntuable elegible carece de etiquetas de familia explícitas, por lo que se estratifica por las características observables. La semilla y el método de desempate por hash están fijados. La búsqueda usa exclusivamente estos 12 IDs.

El tiempo de búsqueda suma CPU del adaptador y sus hijos. La compilación y el replay centrales se contabilizan aparte. Un tiempo acumulativo queda etiquetado con el tiempo medido, incluso si el motor se agota antes del objetivo o una llamada indivisible lo supera. Cada checkpoint fija hashes del motor, del runtime, del manifiesto, y del programa original. El registro se reconstituye a partir de eventos comprometidos con el checkpoint. Los motores documentan el estado que pueden recuperar.

## Continuaciones autorizadas

T2 promueve ocho pares y reserva hasta 410 s incrementales. T3 promueve dos pares y reserva hasta 490 s incrementales. Las decisiones se congelaron en los JSON de asignación del scheduler antes de cada tanda. Se reservan además hasta 60 s para la llamada continua de HiGHS, 40 s para el contraste online, 120 s para la repetición T1 aritmética y 30 s para recombinación selectiva. La suma nominal de estas reservas es 1630 s incluyendo T1. Para respetar el máximo de 1600 s, la repetición T1 aritmética opera sobre una frontera finita y las tandas auxiliares se autorizan contra el consumo ya medido, con una concurrencia máxima conjunta de cuatro procesos. El resultado final incluye los tiempos reales y los costos auxiliares por separado.

El T1 aritmético original se archivó tras detectar una diferencia en la huella de archivos. La repetición con código congelado volvió a producir exactamente los mismos estados contabilizados, bancos de DAG y mejores programas. Los checkpoints originales y la muestra usada para el contraste offline se conservan como evidencia histórica. El benchmark online parte de copias del snapshot T1.
