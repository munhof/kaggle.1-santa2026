# Protocolo del ciclo de investigación

## Entradas y exclusiones

El manifiesto inicial fija las dos carteras congeladas y el orden exacto de las muestras históricas. Calibration20 parte de 2653 instrucciones dentro de una cartera de 200 programas y 31366 instrucciones. S1 parte de 12958 instrucciones en 100 IDs dentro de una referencia histórica de 128182.

La atribución local del frontier identifica 36 programas asociados con una filtración. Tres pertenecen a S1. El manifiesto elegible excluye esos tres IDs y apunta a dos CSV físicamente limitados a los otros 97, que suman 12372 instrucciones. Los programas excluidos se omiten de la búsqueda, los bancos y las carteras exportadas. Los hashes del manifiesto inicial permiten verificar las referencias históricas sin usar sus instrucciones como candidatos.

Los agentes escribieron en directorios exclusivos. Cada búsqueda usó un trabajador y un presupuesto nominal de hasta dos segundos de CPU por puzzle para la comparación inicial. Los límites de estados, cantidad de candidatos y criterios de parada dependen del método. El tiempo efectivamente consumido es el que mide cada informe, con su alcance indicado. Las corridas preliminares y las réplicas conservan sus propios artefactos.

## Criterios

El ahorro por línea se mide sobre su entrada congelada. El ahorro combinado escoge por ID el programa válido más corto y conserva el original si el candidato lo iguala. Los ahorros por línea pueden solaparse. Sólo las carteras completas resultantes se consideran listas para su replay de exportación. La cartera de práctica incluye los 200 IDs y la puntuable experimental cubre los 97 evaluables.

Los donantes de práctica archivados sirven como control de novedad. La comparación histórica vuelve a validar las carteras que coinciden con los mismos IDs y el hash de la base. El costo de generar donantes históricos no está incluido en el costo de recombinarlos. Sus contribuciones se identifican mediante la ablación con donantes individuales.

El modelo entero acota únicamente el número de productores del banco seleccionado. La aritmética, la presión de registros, los límites de formato y la cobertura de objetivos se verifican sobre el programa físico. El validador independiente aplica replay también a las carteras exportadas.

## Pruebas del repositorio

El registro de pruebas conserva 134 casos del repositorio, con 131 aprobados y 3 omitidos. Al lanzar inicialmente la suite completa, la prueba histórica de dos IDs ajenos a S1 falló al crear los procesos de trabajo por un error de permisos del entorno. El lanzamiento falló antes de ejecutar la búsqueda. La verificación posterior excluyó expresamente ese caso. Cada línea conserva sus pruebas específicas y el manifiesto de su corrida.

## Reproducción

El manifiesto elegible es la entrada común de los runners. Los comandos de cada línea están en su informe técnico. La recombinación usó SciPy 1.18.1 y NumPy 2.5.5 instalados en un directorio temporal. Las réplicas eligen un directorio de salida nuevo. El directorio del validador conserva los hashes de las entradas y salidas aceptadas.
