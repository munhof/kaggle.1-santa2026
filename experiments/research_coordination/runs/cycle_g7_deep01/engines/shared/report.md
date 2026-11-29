# A2 · Búsqueda persistente de circuitos compartidos

El adaptador llama a los contratos de frontera flexible F0–F3 y a la síntesis multiobjetivo con hubs de G6-B. Explora cortes de 2 a 12 metas y conserva hasta seis DAG completos como estados exploratorios, con hasta dos reconstrucciones sucesivas por rama. Los estados exploratorios admiten hasta seis productores más que el DAG inicial. El incumbente físico se sigue evaluando en el administrador del portfolio.

La síntesis heredada hace búsqueda directa e inversa, evalúa residuos y divisiones exactas y combina varios hubs consecutivos. El costo regional se vuelve global al injertar la clausura del superviviente y cobrar sus productores. El adaptador deduplica DAG completos por hash de productores canónicos. Cada nuevo circuito sale como filas `[valor, operación, operando A, operando B]` para compilación central con replay. Los bloques de una sola meta cierran como agotados.

## Reanudación

El estado JSON conserva los DAG de cada rama, sus contratos pendientes, el número de visitas y los DAG ya emitidos. Aproximadamente una visita de cada cuatro corresponde a una rama cuando las hay; las demás recorren la frontera raíz. Las semillas por contrato se derivan del ID del DAG, la estrategia, el bloque y la semilla inicial. Los checkpoints se toman entre contratos. Al reanudar se continúa con el siguiente contrato pendiente. El motor heredado no persiste su búsqueda interna de un contrato parcialmente explorado. El límite por llamada a síntesis es cooperativo y la preparación de un contrato puede sobrepasar el saldo cercano al cierre de una tanda. La telemetría reporta la CPU efectiva a través del runner central.

Cada visita cuenta un contrato intentado. `circuits_tested` conserva la cuenta interna que devuelve G6-B y `dags` contiene sólo DAG nuevos validables dentro de la frontera persistida. Un estado agotado quiere decir que se acabaron los contratos del haz acotado. El conjunto finito queda determinado por los tamaños de bloque admitidos, las estrategias y los seis DAG exploratorios que se incorporaron primero.

## Pruebas y reproducción

Pasaron tres pruebas específicas y 17 regresiones heredadas. Se verificó que todos los circuitos de una instancia sintética con cuatro metas se podían compilar y reproducir, que dos tandas separadas por serialización JSON visitaban contratos disjuntos y que un solo objetivo cerraba sin ejecutar síntesis compartida. En la comprobación sintética con semilla 42, la mejor longitud física pasó de 10 a 6 instrucciones. La búsqueda generó 93 DAG distintos en 82 contratos con 0,483 s de CPU. La selección física se efectuó con S0/S1/S3. [Métricas sintéticas](smoke.json)

Desde la raíz del repositorio, ejecutar la prueba específica con

```bash
PYTHONPATH=. python -B -m unittest discover \
  -s experiments/research_coordination/runs/cycle_g7_deep01/engines/shared -v
```

Los resultados puntuables se miden en el benchmark coordinado. [Manifiesto de A2](manifest.json)
