# Reporte Multi-Start DAG-LNS (practice_M0 · M0)

- **Dataset:** `practice_puzzles.csv` (20 puzzles) | **Arm:** `M0` (`mode=none`, `lambda=0.0`, `delta=0`, `plateau=False`, `restarts=1`)
- **Cartera:** 31366 → **31365** (**ahorro físico: 1** en **1/20** puzzles)
- **Diversidad (banco):** `5/20` puzzles con alternativas (`5` físicamente válidas) | `8` DAGs en banco (`8` físicos válidos) | `8` únicos
- **Distancias al incumbente:** media=`0.1961`, mediana=`0.1798`, máx=`0.5`
- **Productores / hubs nuevos en banco:** `112` productores exclusivos, `39` hubs nuevos
- **Movimientos exploratorios:** estados=`28`, mesetas=`0`, uphill=`0`, tabu=`0`
- **Cómputo:** asignada=`20.0s` | C++=`15.23s` | compilación=`0.29s` | pared=`15.59s` | RSS hijos=`32644` KiB
- **Validación independiente:** `OK` (200 programas válidos, 31365 instrucciones)

