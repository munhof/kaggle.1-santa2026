# A2 · Síntesis regional exacta mediante clausura de salidas

G9 usa el buscador C++20 de G8 como base. El parche de este directorio satura al comienzo de cada visita las salidas exigidas que admiten una operación con el conjunto de valores ya disponibles. La búsqueda ramifica después por un auxiliar. El banco completo de G8 y su representación de estados permanecen en los archivos históricos. Los motores se construyen en este directorio con las mismas banderas y el mismo watchdog de CPU, que incluye la inicialización nativa. G8 conserva su algoritmo de búsqueda.

## Argumento de completitud

Un estado consta de todos los valores disponibles en una región. Cada operación agrega un valor y puede leer también cualquier valor previo. Para una salida faltante que se puede producir en un paso desde este estado, cualquier terminación factible ya debe pagar una operación para producirla. Podemos adelantar esa operación y omitir la operación que después la hubiera generado por primera vez. La reordenación conserva todos los operandos antes de sus usos, el costo y los valores observados. Por inducción, se puede saturar el conjunto de salidas exigidas antes de elegir otro auxiliar.

Si la capacidad restante iguala la cantidad de salidas todavía faltantes después de la saturación, la rama es infactible. No hay transición que produzca ahora una salida y no queda capacidad para producir primero un auxiliar. Si sobra capacidad, el motor enumera todos los valores nuevos alcanzables con una operación exacta. El costo se apoya en profundización iterativa, la cota por cantidad de salidas y la cota por crecimiento máximo heredada de G8. El orden elegido para las salidas factibles afecta el testigo, aunque no la existencia de un reemplazo en el contrato.

El argumento se refiere al costo lógico del contrato y a la disponibilidad monotónica. El testigo usa temporales dedicados en la búsqueda nativa y el programa físicamente integrado vuelve a pasar por el selector de registros y el replay. Si un contrato excede la capacidad nativa de 48 valores simultáneos o el rango positivo de 64 bits, el adaptador declara `UNKNOWN` para la parte no cubierta. Una prueba regional sólo vale para las entradas fijadas y el presupuesto informado.

## Interfaz y reanudación

`solve(inputs, outputs, limit, strict_max_ops, seconds)` recibe como `strict_max_ops` el máximo inclusivo permitido, por ejemplo (k-1) para mejorar una región de costo original (k). `solve_g8` comparte la interfaz. Ambos devuelven estados `SAT`, `UNSAT`, `UNKNOWN` o `TIME_LIMIT`, productores `[v, op, a, b]` al encontrar un testigo, cotas y mediciones nativas y de proceso. El adaptador valida por replay todo SAT antes de retornar los productores.

Un `checkpoint` de salida preserva el menor presupuesto de operaciones pendiente. Se vincula por SHA-256 al contrato exacto, la versión del adaptador y el código nativo. Al reanudar desde una evidencia confiable del mismo experimento, se retoman las profundidades pendientes. La tabla de transposiciones y la visita en curso se reconstruyen. El hash sirve para comprobar compatibilidad y no certifica por sí mismo la autenticidad de una cota suministrada por terceros.

## Correctitud y observaciones sintéticas

Pasaron ocho pruebas A2 y cinco regresiones sintéticas heredadas de G8. Dos métodos se cotejaron con enumeración independiente sobre 12 contratos pequeños cada uno. La prueba de presupuesto comprueba ambos controles con el mismo reloj y frecuencia de comprobación.

| Instancia | G9 | G8 con reloj CPU | Cota |
|---|---|---|---:|
| Salidas conectadas mediante otros objetivos, costo 4 | SAT, 1 visita ramificada | SAT, 4 visitas | 4 |
| Ocho salidas y permiso de ocho productores | UNSAT, 1 visita ramificada y 7 salidas saturadas | UNSAT, 449 visitas | 9 |
| Tres salidas lejanas, 0,08 s CPU | TIME_LIMIT, 111232 visitas | TIME_LIMIT, 472256 visitas | 7 |

Las visitas nativas de G9 se cuentan una vez por clausura saturada. Los siete pasos forzados de la segunda instancia se registran aparte. Ambos brazos consumieron aproximadamente 0,08 s de CPU nativa en el control de plazo. En ese caso las comprobaciones adicionales de clausura no encontraron ninguna salida temprana y redujeron las visitas por segundo. Estos controles miden la corrección y el efecto de la poda bajo contratos construidos para examinarla. Las tasas medidas de recuperación, el desempeño competitivo y las carteras se informan en la evaluación coordinada.

## Reproducción

Desde la raíz del repositorio.

```bash
G9=experiments/research_coordination/runs/cycle_g9_regional01/regional_synthesis
python -B -m unittest discover -s "$G9"
```

Los insumos y binarios tienen hashes en [manifest.json](manifest.json). Los registros medidos y testigos del laboratorio están en [synthetic_results.json](synthetic_results.json).
