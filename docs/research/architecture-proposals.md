# Interfaces experimentales para Santa 2026

El primer piloto cabe en un controlador de investigación local. Necesita dos formas de plantear una sustitución: cambiar productores en un grafo de valores completo o cambiar instrucciones bajo un contrato de ventana. Esta diferencia determina qué significa que una hoja esté disponible y cómo se mide el ahorro.

## 1. Puntos de apoyo actuales

| Componente | Entrada → salida | Decisión de integración |
|---|---|---|
| `Puzzle.from_dict`, `validate` | Fila → instancia; instancia y código → pasos/cobertura o error | Cargar sólo IDs del lote. Reproducir incumbent y candidatos físicos. |
| `elf_partial.recipes` y `ordered` | Programa → primer productor por valor; semillas, metas, productores → orden o ciclo | Útiles para extraer cierres. Conservar el programa original aparte para comparar longitud real y reconstruir otras ocurrencias. |
| `elf_partial.allocate`, `tail_cross.compile_graph` | DAG y orden, o entrada física y metas → instrucciones | Ensayar asignación fija y luego órdenes con desalojo y recomputación. Medir el coste que agrega cada horario. |
| `elf_a4._state`, `elf_nested`, `tail_cross.cuts` | Programa → estados, tratamiento de usos vivos y cortes por objetivos | Reutilizar la semántica de replay y la lógica de fronteras, verificando coincidencia con el simulador. Las funciones privadas pueden cambiar entre versiones. |
| `compare_four.inverse`, `elf_recipe_synthesis`, `cross_puzzle_segments` | Ancla y meta → operandos posibles; banco → selección; cierres → parche concreto | Mantener los mismos controles, distinguir origen de cada receta y contar causas de descarte por etapa. |
| `practice_plateau.search`, A4, `scripts.validate_submission.verify` | Estados, mutación y firma → mejor programa; cartera exportada → IDs y longitud | Usar política estricta y exploratoria en brazos independientes, aplicar igual pulido y verificación final. |

## 2. Sustitución global para R1 y R4

**Entrada propuesta.** Instancia receptora, programa validado, raíces a reemplazar, banco de fragmentos de otros IDs y presupuesto. Un fragmento contiene operadores y referencias topológicas, hojas ordenadas, raíces, mapa de usos compartidos, guardas por nodo y procedencia local. El patrón de igualdad entre variables forma parte de la firma. La orientación de resta y división se conserva. Mantener fuera de la firma los valores numéricos que se decidió parametrizar; las constantes fijas forman parte de ella.

**Salida de generación.** Cada candidato describe sustitución de hojas, productores alternativos por valor, coste de obtención de cada hoja y motivos de rechazo. Las opciones compiten hasta la selección de un productor concreto por valor; acumularlas en una tabla auxiliar del experimento evita sobrescribir prematuramente una opción mejor. Verificar operandos, resultado y límite receptor antes de insertar una receta.

**Evaluación.** Materializar sobre copia del grafo receptor. Detectar hojas sin productor antes de llamar a `ordered`, que espera entradas completas. Recorrer desde **todas** las metas, registrar ciclos alcanzables y comparar conjunto de nodos antes/después. La longitud del cierre es una cota inferior del código para ejecutar ese cierre elegido una vez por nodo. Si sólo se busca mejora inmediata, descartar cierres que alcanzan la longitud del incumbent. Si se busca una transición de R5, comparar en cambio contra el umbral exploratorio. Compilar los restantes, reproducir y guardar la longitud física. Una raíz sin usos alcanzables no genera ahorro por el mero hecho de modificar su receta.

## 3. Sustitución por ventanas para R2 y R3

**Entrada propuesta.** Intervalo semiabierto, estado de 48 registros con posiciones indefinidas explícitas, límite de valor, mapa de índice físico vivo a valor exigido, metas pendientes que sólo se presencian dentro de la ventana, longitud máxima y presupuesto. Conservar el contexto del prefijo y sufijo por hash del programa e índices. Dos apariciones del mismo valor en distintos índices pueden implicar dos obligaciones físicas distintas.

**Salida.** Secuencia de cuádruplas candidata con testigos de metas y estado final, o uno de los estados «agotado en dominio completo», «agotado en banco restringido», «límite de CPU», «límite de memoria» o «ningún candidato aceptado». Registrar dominio y límites junto con cualquier certificado. Una secuencia vacía es un candidato válido cuando el contrato ya está satisfecho.

**Integración.** Calcular obligaciones leyendo la traza original. Un compilador global que sólo recibe metas puede dejar la salida en cualquier posición. Para una ventana, exigir al emisor los registros fijados o verificar explícitamente esos índices al terminar. El ISA carece de movimiento gratuito; cualquier instrucción para materializar un valor en otro registro cuenta. Computar la cobertura durante la ejecución, concatenar prefijo + reemplazo + sufijo y usar `validate` sobre esa lista completa. Aplicar una sustitución por vez y recalcular contratos antes de la siguiente; dos ventanas con testigos intercambiables podrían eliminar cada una la única aparición que justificaba la otra.

## 4. Observación y control de presupuesto

Un registro por candidato único puede contener ID receptor, etapa, ID/firma del donante, raíces, valores de enlace, cantidad de nodos retirados/añadidos/reactivados, ciclo, primer fallo y banderas secundarias, orden de compilación, longitud física, tiempo y motivo de parada. Agregar contadores baratos por filtro para candidatos no materializados y muestrear trazas completas con semilla fija. Comparar contadores entre brazos usando la unidad correcta (raíz, pareja, parche, DAG o programa). En R6, las cotas llevan su dominio y testigo de cálculo. Una puntuación de prioridad se guarda en un campo distinto de una cota certificada.

El manifiesto local debe identificar datasets, carteras y donantes por SHA-256, versión del repositorio, hash de scripts locales, opciones de solver, CPU, hilos, semillas y orden de iteración. Los límites de intentos hacen más reproducible una corrida que el reloj por sí solo. Los directorios de reportes históricos contienen archivos ignorados por Git; las rutas del traspaso permiten localizarlos en este workspace. Algunos scripts históricos escriben directamente el notebook o usan carpetas fijas. El controlador debería invocar funciones puras de búsqueda y escribir en un directorio nuevo por corrida. Los CSV y los programas de terceros quedan en el workspace.

## 5. Implantación incremental propuesta

| Etapa futura | Riesgo de regresión | Prueba previa y aceptación |
|---|---|---|
| Observador sobre búsqueda exacta | La instrumentación cambia orden o deduplicación | Sintético con duplicados y ciclo. Repetir con observador activado/desactivado y comparar candidatos y ganador. |
| Generador con una variable | Confundir igualdad algebraica con legalidad de los intermedios | División exacta que falla tras traslado, límite receptor menor y hueco repetido. Comparar con evaluación explícita de todos los nodos. |
| Contrato de ventana | Perder un testigo anterior a una sobreescritura o un registro vivo duplicado | Casos de lecturas antes de escritura con destino idéntico a fuente, meta efímera, ventana vacía y sufijo que consume dos copias. Replay del programa entero. |
| Selección de centros y reparación | Cobrar dos veces lo compartido o retirar una dependencia externa | Grupo con auxiliar usado por una meta fuera del grupo, ciclo tras fusionar dos productores y un grafo que exige recomputación bajo el orden ensayado. |
| Exploración y priorización | Promover un estado más largo, etiquetar timeout como óptimo o sesgar el lote | Guardar mejor programa por separado, estados de parada tipados y evaluación reservada. Verificar que cada fila conservada iguala o mejora al control. |

Para cada cambio de implementación futuro, escribir primero el test específico, observar su fallo y ejecutar después ese test y los existentes. Los prototipos pueden consumir copias de datos y módulos opcionales en un entorno separado. Sólo un resultado replicado que supere al control fuerte justifica plantear al responsable la incorporación de una nueva opción al pipeline.
