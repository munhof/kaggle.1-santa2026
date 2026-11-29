# A3 · Integración regional y compilación

En la prueba P0 se reemplazaron cinco productores por cuatro conservando el valor `21`, que exige un consumidor externo. Se redujo de seis a cinco tanto el número de productores del DAG entero como la longitud física. Los planificadores S0, S1 y S3 emitieron cinco instrucciones y el replay confirmó las dos metas. Puesto que el mejor plan ya alcanzó el costo estructural, S4 quedó fuera de esa compilación. [Programa, contrato y registros de replay](p0_smoke.json)

## Selección y validez

Se usa la representación existente de primeros productores por valor y el cierre vivo de las metas. El selector toma expansiones por dependencias hacia atrás e intervalos topológicos, con cuotas intercaladas por tamaño. Se priorizan fronteras chicas, valores compartidos y productores multiplicativos. Cada entrada es una semilla o un productor superviviente con cierre ajeno a la región. Las salidas incluyen todas las metas del corte y cada valor del corte usado por un consumidor superviviente.

El integrador vuelve a derivar el contrato del incumbente antes de aceptar un reemplazo. Verifica cada operación del testigo ordenado con el verificador aritmético común. El testigo debe cubrir las salidas declaradas y su cierre local debe ser estrictamente menor que el corte. En las colisiones por igualdad numérica se conserva el productor del superviviente y se revalida el DAG global desde las semillas. Si esa política induce un ciclo, se descarta el testigo. Un programa permanece en cartera únicamente si pasa replay y corresponde a un ahorro estricto.

S4 se habilita cuando el constructor de registros aún puede reducir la longitud, con el presupuesto que fija el caller. La formulación G8 M2 queda disponible como recombinación opcional de injertos ya verificados. Cualquier certificado de M2 se limita a ese banco de productores y a su corte.

## Prueba P0

| Camino | Estado | Estados explorados | CPU del motor |
|---|---|---:|---:|
| G9 regional | SAT | 18 | 5,66 ms |
| G8 B&B bajo el mismo contrato | SAT | 19 | 5,47 ms |
| M2 sobre el incumbente y el injerto G9 | OPTIMAL | — | 2,02 ms |

M2 seleccionó cinco productores en un banco finito de diez reglas. La compilación S0/S1/S3 de la salida directa consumió 0,33 ms. Pasaron cuatro regresiones específicas y doce pruebas del selector físico y del integrador F1. [Manifiesto de la prueba](manifest.json)

## Reproducción

Desde la raíz del repositorio:

```bash
R=experiments/research_coordination/runs/cycle_g9_regional01/integration
PYTHONPATH=.:$R python -B -m unittest discover -s "$R" -v
PYTHONPATH=. python -B -m unittest discover -s tests -p test_schedule_select.py
PYTHONPATH=. python -B -m unittest discover -s tests -p test_context_synthesis.py
```

La consola de benchmarking de G9 invoca `select_regions` o `make_region` y luego `evaluate`. Si se activa M2, se llama `recombine` sobre los DAG cerrados de las alternativas. El backend SciPy/HiGHS del repositorio está disponible en el entorno de ensayo y se consulta únicamente al usar M2.
