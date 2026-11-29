# A1 · Búsqueda aritmética inversa profunda

A1 abre un corte por productor. Prioriza metas con conos privados grandes y usa la semilla del experimento para reproducir desempates. Los operandos disponibles incluyen semillas originales y productores supervivientes ajenos a los descendientes de la raíz. El corte retira sólo productores sin consumidores exteriores. La raíz y sus descendientes quedan excluidos aunque también sean metas. Los auxiliares que se aprovechan se contabilizan en el cierre global del DAG.

Cada estado conserva la operación pendiente, la cadena inversa elegida y su profundidad. Se despeja un operando mediante suma, resta positiva, multiplicación, división exacta o repetición de operandos. El despeje de un producto prueba factores disponibles mediante divisibilidad exacta. El estado se puede cerrar al alcanzar un operando ya disponible o al coincidir con una expansión hacia delante de una operación. El mismo estado puede seguir retrocediendo después de un encuentro. La búsqueda visita hasta 4096 estados por raíz, con una frontera de 192, nueve ramas por expansión y doce productores de profundidad máxima. La profundidad se acota también por el costo del cono retirado más uno. Son límites heurísticos y los estados agotados corresponden a esa configuración. Cada DAG emitido incluye todos los objetivos y conserva los productores externos.

La frontera completa del haz, la raíz actual, el orden de las raíces, los valores visitados por profundidad, los contadores y los hashes de candidatos viajan en el checkpoint JSON. La reanudación vuelve a construir índices de operandos a partir del incumbente. No vuelve a expandir estados ya consumidos. El costo de esos índices se carga al presupuesto de cada llamada. El presupuesto de CPU se comprueba entre expansiones. Una expansión o la preparación de un índice pueden llevar el consumo real levemente por encima del límite de una llamada. El adaptador valida la versión del estado, el ID, la semilla y el hash del programa inicial. El coordinador fija además los hashes de la entrada de puzzle y del código.

El conjunto de testigos se deduplica por productores, normalizando el orden de los operandos conmutativos. A1 emite una cuota por raíz que persiste al reanudar. Una cadena local más corta puede entrar después de llenar esa cuota. Se admiten DAG globales de hasta un productor adicional, útiles para contrastar costo estructural y costo de compilación. La selección física y su replay pertenecen al coordinador.

## Resultado sintético y pruebas

En la prueba de integración, A1 expandió 69 estados y emitió 19 DAG completos. S0 compiló el mejor DAG en dos instrucciones frente a tres del incumbente. El replay independiente verificó las metas 5 y 12 mediante `5 = 2 + 3` y `12 = 5 + 7`. La llamada incluyó compilación y replay de los candidatos en aproximadamente 0,004 s de CPU. El pico RSS fue de 25 064 KiB. El caso sintético solo describe la integración. Las métricas puntuables se contabilizan en el benchmark central.

Pasaron cinco pruebas nuevas y catorce regresiones previas. Las pruebas nuevas cubren protección de descendientes, aritmética y cierre global, checkpoint JSON con reanudación idéntica, rechazo de otra semilla y exploración de una rama inversa de seis productores.

Desde la raíz

```bash
d=experiments/research_coordination/runs/cycle_g7_deep01/engines/deep
PYTHONDONTWRITEBYTECODE=1 python -B -m unittest discover -s "$d" -v
PYTHONDONTWRITEBYTECODE=1 python -B -m unittest discover -s tests -p 'test_experimental_recipe_transfer.py' -v
PYTHONDONTWRITEBYTECODE=1 python -B -m unittest discover -s experiments/research_coordination/runs/cycle_43zo97pl/synthesis -v
```

[Resultado sintético](synthetic_result.json) · [Manifiesto](manifest.json) · [Pruebas A1](tests.log) · [Regresiones](regressions.log)
