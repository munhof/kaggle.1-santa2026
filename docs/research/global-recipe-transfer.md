# Transferencia global de regiones aritméticas

El banco de 1.200 programas aportó 15 coincidencias adicionales frente al de 200. El mejor programa físico de cada receptor siguió siendo el de entrada. Las dos bibliotecas encontraron pocas coincidencias en las regiones con varias salidas. De 209 regiones dirigidas por costo, 189 requerían dos o tres salidas. [Resultados R1](../../reports/global_regions_kc68m1o3/pilot_a9setgrd/R1/results.csv)

## Fuentes y biblioteca

Se validaron por ID y replay la cartera de práctica de 31.656 y la cartera puntuable local de 128.182. La extracción usa los registros reales de cada instrucción. Una sobrescritura crea una definición nueva. La procedencia de una ocurrencia identifica el programa por hash canónico, el dataset, el ID y los índices de sus instrucciones. La base SQLite reside en los artefactos locales. [Manifiesto de extracción](../../reports/global_regions_kc68m1o3/manifest.json) · [Biblioteca](../../reports/global_regions_kc68m1o3/recipes.sqlite)

| Fuente | Ocurrencias incorporadas | Recetas distintas acumuladas | Firmas de forma acumuladas | Recetas con varias salidas acumuladas | CPU incremental de validación e indexación |
|---|---:|---:|---:|---:|---:|
| 200 de práctica | 41.306 | 35.182 | 3.390 | 7.420 | 3,608 s |
| 1.000 puntuables | 162.365 | 190.474 | 10.985 | 40.394 | 19,780 s |

El banco contiene 39.552 recetas con múltiples entradas y salidas, 4.447 con algún productor usado por dos instrucciones internas distintas y 5.446 valores de salida que admiten más de una receta de un solo paso. La identidad incluye contrato, operaciones concretas y referencias a productores. La firma de forma reemplaza valores por posiciones de entradas y nodos, conserva las salidas y ordena las referencias de sumas y productos. Mide diversidad bajo esa codificación, sensible al orden topológico.

La tabla `recipe` guarda operaciones en orden, entradas, salidas, costo, firma y número de auxiliares compartidos. Los operandos externos constituyen las dependencias de entrada. La tabla `source` guarda las ocurrencias, metas cubiertas, aristas hacia consumidores externos y valores disponibles al entrar que se necesitan fuera del corte. Estos últimos indican presión potencial. La longitud y los registros físicos se determinan sobre el programa completo. Hay índices por contrato de entrada o salida, costo, aridad, firma, operadores, auxiliares y diferencias entre las salidas y la menor entrada. Por ejemplo, esta consulta recupera productores alternativos desde el índice de salidas.

```sql
SELECT r.id, r.ops, s.dataset, s.puzzle, s.nodes
FROM recipe AS r JOIN source AS s ON s.recipe = r.id
WHERE r.outputs = '[6]' AND r.cost = 1;
```

## Protocolo apareado

Se reutilizaron los 20 IDs del manifiesto histórico. Cada brazo parte del mismo programa de 31.656 y toma como máximo 12 regiones por ID. El banco de práctica excluye al propio receptor como donante, al igual que el banco global. Se excluye también el hash del programa receptor. La métrica mide optimización de instancias conocidas, con transferencia entre IDs. El banco sintético se entrena exclusivamente en los otros 180 IDs de práctica. La procedencia permite excluir derivados directos generados en este ensayo. El historial de entrenamiento de los programas descargados queda fuera de lo que certifican estos hashes.

Una consulta exige todas las salidas solicitadas en el contrato del donante y entradas contenidas en las de la región receptora. Se conserva un origen elegible por receta. Para cada modo se aplicó el mismo tope cooperativo de 120 ms de CPU por región. Los horarios tardíos se descartan. La preparación del índice se mide aparte. Cada fila de `results.csv` corresponde a un receptor y un brazo. Cada sustitución vuelve al mismo original, sin encadenar mejoras.

El parche conserva productores externos, resuelve productores internos, comprueba el cierre global y entrega los candidatos competitivos a S0/S1/S3 mediante el comparador existente. Este hace replay del código emitido y comprueba su correspondencia con los productores. Un caso sintético con entradas 2 y 3 y metas 5 y 10 verifica de punta a punta la sustitución de tres instrucciones por dos. Los empates conservan la entrada. [Pruebas](../../tests/test_global_regions.py)

| Experimento y brazo | Regiones con coincidencia | Candidatos compatibles | Descartados por cota del DAG | Compilados | Total físico | CPU en receptores |
|---|---:|---:|---:|---:|---:|---:|
| R1 práctica | 8 | 10 | 10 | 0 | 31.656 | 0,160 s |
| R1 global | 10 | 25 | 25 | 0 | 31.656 | 0,160 s |
| R3 transferencia global | 10 | 25 | 25 | 0 | 31.656 | 0,164 s |
| R3 síntesis local BFS | — | 0 alternativas más cortas | 0 | 0 | 31.656 | 0,165 s |
| R3 transferencia global más banco sintético | 10 | 25 | 25 | 0 | 31.656 | 0,169 s |

R3 incorporó una receta sintetizada, que redujo de tres operaciones a dos una región de entrenamiento de `practice_0074`. Preparar ese banco consumió 1,770 s en 1.030 intentos de búsqueda, con posible solapamiento entre políticas. Ninguna consulta del piloto recuperó esa receta. El ahorro y el rendimiento en instrucciones por minuto fueron cero en todos los brazos. Se verificaron las nueve carteras de R1, R2 y R3, cada una con los mismos 200 programas que la entrada. [Resultados R3](../../reports/global_regions_kc68m1o3/pilot_a9setgrd/R3/summary.json) · [Receta sintetizada](../../reports/global_regions_kc68m1o3/pilot_a9setgrd/synthesis_training.jsonl)

## Auditoría de podas

| Condición | Tipo y alcance | Evidencia |
|---|---|---|
| Operación ilegal, intermedio fuera de rango o ciclo alcanzable | Segura para esos productores fijos. Un ciclo desconectado de las metas no interviene. | En el piloto anterior sobre 31.656, por modo, E2 descartó 340.744 ciclos. En R1 no hubo rechazos aritméticos ni ciclos entre las 25 coincidencias globales. |
| Productores distintos alcanzables ≥ longitud física inicial | Segura para una recompilación que respete esos productores. Cada valor producido requiere al menos una emisión. Se toma la unión del cierre de todas las metas. | Abarcó los 25 candidatos globales, incluidos los 15 aportados por puntuables. En E2 anterior abarcó los restantes 121.296. |
| Costos sumados por meta | La suma puede contar un auxiliar varias veces. El piloto solo suma salidas distintas aún ausentes como cota local. | Un auxiliar compartido se cuenta una vez en el cierre. La etiqueta histórica sobre adaptadores caros era un diagnóstico contrafactual tras la cota estructural. |
| Coincidencia exacta de salidas, entradas en la frontera y productores inequívocos | Restricción del espacio de transferencia. Una receta con salidas adicionales o con otra frontera puede quedar fuera. | 199 de las 209 regiones dirigidas quedaron sin coincidencia global, frente a 201 con práctica. |
| Recorte de regiones y recursos | Operativo. No prueba optimalidad. | De 808 regiones elegibles en los 20 programas se ensayaron 209 dirigidas. No se alcanzó el plazo por región. |

Los mecanismos anteriores de una hoja también limitan raíces, plantillas, enlaces y beam. En el recorrido previo E1 descartó 330.989 enlaces por salida incorrecta. Esta medición corresponde a otra gramática y a un denominador distinto del número de recetas recuperadas en R1. [Auditoría previa](../../reports/recipe_reassessment/runs/reassessment_sct41p25/report.md)

## Decisión y reproducción

Recomiendo conservar el índice y medir una ampliación de la frontera de entrada con valores que estén vivos al insertar la región. Primero conviene verificar si esa ampliación crea contratos con una alternativa local estrictamente más corta. La coincidencia exacta de múltiples salidas está implementada. La adaptación de una entrada puede reutilizar el generador anterior después de medir el costo de obtener el valor. Varias entradas requieren enumerar combinaciones y cobrar sus auxiliares compartidos en el cierre completo.

Desde la raíz del repositorio se puede reproducir el piloto con estos comandos. El extractor imprime el directorio nuevo que recibe el segundo comando. Cada benchmark crea un subdirectorio nuevo con sus tres manifiestos, eventos, resultados, resúmenes y carteras.

```sh
python -m unittest tests.test_global_regions
python -m scripts.global_region_pilot --min-ops 3 --max-ops 8 --max-inputs 3 --max-outputs 3
python -m scripts.global_region_benchmark reports/global_regions_kc68m1o3
```

[Informe R1](../../reports/global_regions_kc68m1o3/pilot_a9setgrd/R1/report.md) · [Informe R2](synthetic-intermediate-puzzles.md) · [Informe R3](../../reports/global_regions_kc68m1o3/pilot_a9setgrd/R3/report.md)
