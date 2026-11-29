# Experimento de transferencia de recetas en práctica

## Protocolo

Se seleccionan cuatro IDs por familia ordenando por el hash SHA-256 de la cadena UTF-8 `santa-r1-v1/` seguida del ID. Los otros 180 IDs aportan las cuatro variantes locales E1–E4 de `four_backward_practice`. El control fuerte tiene 31.830 instrucciones. El manifiesto registra IDs y hashes antes de la primera evaluación. Para reproducir la muestra sin buscar:

```bash
python - <<'PY'
import csv
from scripts.recipe_transfer_pilot import DATA, select
with DATA.open() as f:
    print(select({r['id']:r['family'] for r in csv.DictReader(f)}))
PY
```

Para ejecutar una nueva corrida, desde la raíz, en Linux con Python 3 y la biblioteca estándar:

```bash
PYTHONHASHSEED=0 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python -m scripts.recipe_transfer_pilot --seconds 10
```

Cada ejecución crea un directorio nuevo bajo `reports/parameterized_recipes/runs`. Requiere las cuatro carteras donantes, `reports/shared_factors_practice/portfolio.csv` y `practice_puzzles.csv`. Las rutas de los archivos locales ignorados por Git se resuelven desde la raíz del proyecto.

### Unidad de comparación

Cada brazo busca sobre el mismo programa original. Se consideran hasta 16 raíces alternando dos rankings: número de consumidores y tamaño de la parte exclusiva del cono de una meta. Las anclas incluyen las semillas y hasta diez valores presentes en el mayor número de conos de metas. Se desempatan los rankings por valor. En los tres brazos se selecciona a lo sumo un parche de hasta seis productores. Se prueban por separado la instalación y la reutilización de productores intermedios existentes.

| Brazo | Dominio efectivamente explorado |
|---|---|
| E0 | Para cada donante que contenga la raíz exacta, importar con el cierre histórico hasta las anclas comunes. Descartar hojas sin productor y cierres de más de seis operaciones. Es un control exacto individual con frontera igualada y sin encadenar rondas. |
| E1 | Extraer hasta las primeras 16 raíces de cada grafo donante por usos y valor. Deduplicar firmas. Por receptor seleccionar sistemáticamente hasta 32 formas compatibles por tamaño 2, 3 y 4. En caminos invertibles buscar la entrada deducida en la tabla de adaptadores. En caminos ramificados ensayar hasta 64 entradas en orden de generación. |
| E2 | Enumerar operaciones entre anclas y después extender el último nodo con un valor disponible (incluido él mismo). Probar cierre inverso hacia cualquiera de las mismas raíces. Conservar hasta 32 prefijos por capa según distancia del último valor a la meta más próxima y firma. Pueden converger distintas recetas al mismo valor; la deduplicación se hace por productores. |

Un proceso y un hilo ejecutan los brazos en orden rotado. Cada brazo dispone de hasta diez segundos de tiempo de proceso por ID, con instantáneas de longitud a 1, 3 y 10 s. Se cobra el coste total de preparar los grafos tanto a E0 como a E1, y el adicional de las plantillas a E1; para cada brazo se divide ese coste por 20. Generación, matching, compilación, replay y registro durante la búsqueda consumen su presupuesto. Los dominios agotados antes del plazo terminan en ese punto. El verificador de las exportaciones se ejecuta aparte. Los plazos son cooperativos; se descarta un resultado que termine de evaluarse fuera de plazo. La velocidad de la máquina puede cambiar la última propuesta examinada.

### Lectura de la instrumentación

- `results.csv` contiene una fila por ID y brazo, raíces, anclas, primer ahorro, instantáneas, coste y motivos. El máximo RSS es la marca máxima acumulada del proceso Linux en KiB. La memoria virtual se limita a 1 GiB o al límite heredado si fuese menor.
- `events.jsonl.gz` contiene los intentos de enlace evaluados y los parches concretos únicos. Cada evento tiene un motivo terminal; un candidato aceptable lleva motivo nulo. Los filtros anteriores al intento (frontera incompatible, más de seis nodos, truncamientos y duplicados) se cuentan aparte. Una comprobación sin ejecutar se registra como nula.
- El orden de decisión pasa por enlace, legalidad aritmética, salida requerida, cierre completo y acíclico, longitud del cierre, asignación, replay y ahorro físico. Para un rechazo estructural con adaptador se calcula el contrafactual de entrada gratuita. El tiempo agotado se registra explícitamente. `unique` cuenta parches, `events` incluye descartes de matching, y `saved` conserva sólo el mayor ahorro válido por ID.
- `bank.json` registra tiempos y truncamientos del banco. El archivo `summary.json` agrega las diferencias con signo, el rendimiento en pasos por minuto y la contribución exclusiva de E1 sobre el mejor control por ID. `portfolio.csv` es la selección combinada completa.

**Regla fijada antes de ejecutar.** E1 debe ganar a E0 en al menos dos IDs, a ambos controles en al menos uno, y alcanzar el rendimiento por minuto de E2. Antes de ampliar también deben pasar los replays y completarse los brazos sin errores. Un piloto con exposición limitada sirve para decidir la inversión siguiente; sus deltas no se extrapolan a puntuables.

## Resultado del piloto

La corrida `pilot_sj750l7s` completó 60 comparaciones. Los 20 receptores sumaban 2.705 instrucciones iniciales. Cada brazo terminó con ese mismo total. Al restaurar las otras 180 filas, tanto las tres carteras por brazo como la combinada reprodujeron 31.830 instrucciones en 200 IDs. También se comprobó igualdad de los programas por ID con el baseline. [Manifiesto](../../reports/parameterized_recipes/runs/pilot_sj750l7s/manifest.json) · [Resultados por puzzle, incluidos 1, 3 y 10 s](../../reports/parameterized_recipes/runs/pilot_sj750l7s/results.csv) · [Resumen y validaciones](../../reports/parameterized_recipes/runs/pilot_sj750l7s/summary.json)

| Brazo | Parches únicos | Menos nodos que el DAG original | Replay válido | Ahorro físico conservado | CPU cobrada (s) | IDs al límite |
|---|---:|---:|---:|---:|---:|---:|
| E0 | 327 | 0 | 28 | 0 | 0,694 | 0 |
| E1 | 16.782 | 2 | 2.351 | 0 | 19,814 | 0 |
| E2 | 328.499 | 0 | 10.480 | 0 | 59,969 | 4 |

El contador de replay incluye cuatro evaluaciones de E2 que terminaron de compilar y validar al cruzar el plazo. Se descartaron por presupuesto. La ventaja exclusiva de E1, sus diferencias firmadas frente a E0 y E2 y los tres rendimientos por minuto fueron cero. No hubo tiempo a la primera mejora en ningún ID. La marca máxima del proceso fue 85.860 KiB. Se verificaron los hashes de las entradas tras la ejecución.

**Dónde se perdieron las mejoras.** E1 registró 414.809 eventos en total. Hubo 330.925 descartes por salida incorrecta, 54.610 por rango, 8.208 por división inexacta y 4.284 por ausencia de adaptador. Entre sus 16.782 parches distintos hubo 8.831 ciclos, 4.882 rechazos estructurales directos, 718 donde regalar la entrada adaptada permitiría pasar el umbral y 2.351 replays válidos. El mejor de estos programas necesitó 5 instrucciones adicionales y la mediana fue de 99 pasos adicionales. De los parches únicos, 16.408 cambiaron realmente el valor de la hoja; entre los reproducidos, lo hicieron 2.331. El coste bruto medio de adaptación fue 23.747/16.782 = 1,42 operaciones. Estos denominadores describen distintas etapas.

Los dos parches que redujeron el DAG correspondieron al mismo receptor y raíz, `practice_0005` y 8. Ambos sustituyeron 3 por 48 con adaptador de un paso. El cierre pasó de 200 a 199 nodos. El compilador produjo 288 instrucciones frente a 202 iniciales, con 89 emisiones adicionales respecto al cierre y un pico de 48 registros vivos. Son dos alternativas de dependencias para la misma oportunidad. El replay confirma la legalidad. La diferencia entre las longitudes no establece que cualquier horario del DAG tenga ese coste.

En E0 predominaron el filtro estructural (196) y los ciclos (97). En E2 hubo 248.430 ciclos, 69.589 rechazos estructurales, 10.476 rechazos por longitud física y cuatro cierres por tiempo. La huella de preparación consistió en 720 grafos y 19.346 firmas de plantilla. Se cobraron 0,277 s a E0 y 0,904 s a E1 por los bancos. E1 terminó su vecindario acotado en los 20 IDs. La exposición depende de los cortes: el banco dejó fuera 127.464 raíces donantes (ocurrencias entre variantes), y E1 truncó 31.646 plantillas compatibles sumando receptores. Los resultados describen esa política de selección. [Banco](../../reports/parameterized_recipes/runs/pilot_sj750l7s/bank.json) · [Eventos comprimidos](../../reports/parameterized_recipes/runs/pilot_sj750l7s/events.jsonl.gz)

**Decisión: REFORMULAR.** E1 ganó a E0 en 0 de los 2 IDs exigidos y a ambos controles en 0 del mínimo de 1. Empató con E2 en rendimiento por minuto. La muestra sí contiene miles de sustituciones legales y muestra dos pérdidas concretas entre cierre y programa físico. El siguiente ensayo recomendado es replanificar únicamente esos dos DAG de práctica con el orden de aparición de metas del programa base y los órdenes ya disponibles, midiendo recomputaciones y longitud final. Serviría para separar una limitación del horario de una limitación de la propuesta aritmética. La búsqueda de 200 receptores y las plantillas de dos hojas quedan fuera de esta corrida.
