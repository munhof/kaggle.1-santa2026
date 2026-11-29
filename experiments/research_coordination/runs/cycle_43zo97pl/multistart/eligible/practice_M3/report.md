# Reporte Multi-Start DAG-LNS (practice_M3 · M3)

- **Dataset:** `practice_puzzles.csv` (20 puzzles) | **Arm:** `M3` (`mode=random`, `lambda=1.0`, `delta=5`, `plateau=True`, `restarts=4`)
- **Cartera:** 31366 → **31365** (**ahorro físico: 1** en **1/20** puzzles)
- **Diversidad (banco):** `20/20` puzzles con alternativas (`20` físicamente válidas) | `561` DAGs en banco (`193` físicos válidos) | `676` únicos
- **Distancias al incumbente:** media=`0.3551`, mediana=`0.2895`, máx=`1.0`
- **Productores / hubs nuevos en banco:** `2705` productores exclusivos, `594` hubs nuevos
- **Movimientos exploratorios:** estados=`921`, mesetas=`569`, uphill=`268`, tabu=`3322`
- **Cómputo:** asignada=`20.0s` | C++=`18.56s` | compilación=`3.42s` | pared=`24.48s` | RSS hijos=`51024` KiB
- **Validación independiente:** `OK` (200 programas válidos, 31365 instrucciones)

