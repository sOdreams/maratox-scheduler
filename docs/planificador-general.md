# Planificador general `maratox`

La CLI de [`src/maratox/`](../src/maratox/) trabaja con instancias genéricas de
planificación. La [demo de Hilván](../neuro_ruta/README.md) utiliza los datos y
el modelo específico de NEURO-RUTA 02.

## Primer plan

Ejecuta estos comandos desde la raíz del repositorio con el paquete instalado en
el entorno virtual.

```bash
.venv/bin/maratox generate -n 30 --seed 1 -o out/inst.json
.venv/bin/maratox solve out/inst.json -o out/plan.json --time-limit 20
.venv/bin/maratox verify out/inst.json out/plan.json
.venv/bin/maratox show out/inst.json out/plan.json --participant P001
```

| Tarea | Comando |
| --- | --- |
| Crear una plantilla para importar tablas | `maratox import-template datos/` |
| Importar CSV o Excel con el mapeo de columnas | `maratox import datos/mapping.yaml -o out/inst.json` |
| Validar la instancia y sus referencias | `maratox check out/inst.json` |
| Ejecutar la línea base de primer hueco libre | `maratox solve out/inst.json -o out/greedy.json --method greedy` |
| Explicar la asignación de una prueba | `maratox why out/inst.json out/plan.json --participant P001 --test mri` |
| Exportar el itinerario y su calendario | `maratox itinerary out/inst.json out/plan.json --participant P001 --ics out/P001.ics` |
| Abrir la interfaz de la CLI | `maratox serve out/inst.json --plan out/plan.json` |
| Replanificar con un fichero de eventos | `maratox replan out/inst.json out/plan.json examples/events.yaml -o out/plan2.json` |

La interfaz de la CLI escucha en `http://127.0.0.1:8000`. Adapta el fichero
de [eventos de ejemplo](../examples/events.yaml) a las fechas, participantes
y recursos de tu instancia antes de replanificar.

## Modelo

- Las fechas se expresan en días naturales. Las ventanas posibles se calculan
  intersectando las disponibilidades antes de resolver el modelo. Cuando no
  queda un hueco, se explica qué restricción dejó vacía la ventana.
- El modelo separa el inicio absoluto de la hora intradía. Los tiempos de
  ocupación del participante y del recurso también pueden diferir mediante
  `busy_before_min` y `busy_after_min`.
- El objetivo lexicográfico maximiza primero la cobertura ponderada. Después
  optimiza viajes, tiempo en el hospital, duración del circuito y reglas
  blandas. Los pesos se expresan en minutos equivalentes. Por ejemplo,
  `trip=120` valora un viaje evitado en 120 minutos de espera.
- Las reglas conservan su procedencia en `source` (`dataset`, `mentor` o
  `hypothesis`). Al replanificar se protegen las citas pasadas y se penalizan
  los cambios de hora, día y participante avisado.

## Benchmark sintético

```bash
.venv/bin/maratox bench --sizes 10,30 --seeds 0,1,2 --time-limit 20 --workers 4
```

En la mediana de tres instancias de 30 personas, CP-SAT pasó de 111 a 72
viajes respecto a la línea base de primer hueco, con el 100 % de las pruebas
planificadas en ambos casos. El tiempo en el hospital por viaje aumentó de 146
a 218 minutos. Tras la avería simulada de la RM, la replanificación estable
cambió 12 citas y la replanificación desde cero cambió 189.
[Resultados completos](benchmark.md)

El generador usa parámetros logísticos supuestos. Las cifras dependen de la
semilla y del presupuesto de búsqueda. La cota inferior de viajes suma los
mínimos individuales si los participantes no tuvieran que competir por recursos.
