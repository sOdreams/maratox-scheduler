# maratox-scheduler

Planificador de itinerarios para participantes de estudios de investigación en
Alzheimer y otras enfermedades neurodegenerativas. Proyecto para el reto 3
(*Plan Better, Research Better*, Hospital de Sant Pau) de **bitsxLaMarató 2026**.

Dado un conjunto de participantes, pruebas, recursos y reglas de protocolo,
genera un plan que minimiza viajes y tiempo en el hospital, respeta todas las
reglas obligatorias y, cuando hay imprevistos, **replanifica cambiando lo mínimo**
y genera la lista de llamadas.

## Demo del reto

**Hilván** usa los datos sintéticos de Sant Pau y un segundo estudio de ejemplo.
La demo incluye la agenda de 554 citas, los seis imprevistos del reto y el flujo
de validación que actualiza la agenda de coordinación, salas y participantes.

```bash
python -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python neuro_ruta/serve.py
```

Abre [la demo](http://127.0.0.1:8765/?reset) o [la presentación](http://127.0.0.1:8765/slides).
También puedes abrir `neuro_ruta/out/app.html` directamente para usar los casos precalculados.
El [guion del jurado](GUION_DEMO.md) recoge el recorrido corto y las cifras que se pueden comprobar.

## Uso rápido del planificador general

```bash
python -m venv .venv && source .venv/bin/activate
```

```bash
pip install -e ".[dev]"
```

```bash
maratox generate -n 30 --seed 1 -o out/inst.json
```

```bash
maratox import-template datos/            # plantilla de tablas + mapping.yaml
maratox import datos/mapping.yaml -o out/inst.json   # CSV o Excel -> esquema interno
```

```bash
maratox solve out/inst.json -o out/plan.json --time-limit 20
```

```bash
maratox show out/inst.json out/plan.json --participant P001
```

```bash
maratox replan out/inst.json out/plan.json examples/events.yaml -o out/plan2.json
```

```bash
maratox bench --sizes 10,30 --seeds 0,1,2 --time-limit 20 -o docs/benchmark.md
```

```bash
maratox itinerary out/inst.json out/plan.json --participant P001 --ics out/P001.ics
```

```bash
maratox why out/inst.json out/plan.json --participant P001 --test mri
```

```bash
maratox serve out/inst.json --plan out/plan.json   # interfaz web en http://127.0.0.1:8000
```

```bash
pytest -q
```

Otras órdenes: `maratox check <instancia>` (validación con mensajes legibles),
`maratox verify <instancia> <plan>` (verificador independiente, sirve también
para auditar un plan hecho a mano), `maratox solve --method greedy` (línea base).

## Qué hay

| Módulo | Qué hace |
|---|---|
| `schema.py` | Esquema interno (pydantic): calendarios con excepciones, recursos, pruebas, reglas, protocolos, participantes, acompañantes, pesos, plan. |
| `instance.py` | Índices, conversiones de tiempo, validación con mensajes en castellano (referencias rotas, ciclos de precedencias...), lectura/escritura JSON/YAML. |
| `windows.py` | Huecos de inicio posibles por (participante, prueba) y, si no hay ninguno, **el motivo** ("la disponibilidad de P07 y la de su acompañante no coinciden..."). |
| `cpsat.py` | Modelo CP-SAT en dos etapas lexicográficas y replanificación estable. |
| `verifier.py` | Verificador independiente del modelo + métricas (juez único para todos los métodos). |
| `greedy.py` | Línea base "coordinador con agenda": primer hueco libre. |
| `replan.py` | Imprevistos (participante/acompañante no disponible, recurso caído, no presentado), diff y lista de llamadas. |
| `warmstart.py` | Planificación secuencial por participante y cota inferior de viajes ("si cada uno estuviera solo"). |
| `generator.py` | Instancias sintéticas inspiradas en una unidad de memoria (parámetros **supuestos**, ver abajo). |
| `explain.py` | «¿Por qué esta cita aquí?»: prueba otras horas de la prueba y, con el verificador, dice cuáles valdrían, cuáles mejorarían el plan y por qué se descartan las demás. |
| `relax.py` | Para una prueba sin hueco, dice qué elemento (participante, acompañante, equipo, franja) habría que liberar para que quepa; `maratox why` lo muestra. |
| `web.py`, `static/index.html` | Interfaz web del coordinador (solo biblioteca estándar): agenda por equipo, itinerario, «¿por qué aquí?», .ics e imprevistos con lista de llamadas. |
| `importer.py` | Importa tablas CSV/Excel (.xlsx) con un `mapping.yaml` de correspondencias; entiende fechas, días, franjas y duraciones en castellano/catalán y junta todos los errores con fichero, fila y columna. Sin dependencias. |
| `itinerary.py` | Itinerario del participante en lectura fácil y calendario `.ics` (sin dependencias). |
| `bench.py`, `report.py`, `cli.py` | Benchmark reproducible, agendas en texto, línea de comandos. |

## Decisiones de modelado

- **Tiempo en días naturales.** `inicio = día_natural · slots_por_día + reloj`.
  Los desfases de protocolo ("PET como mucho 21 días después de la RM") son
  restricciones lineales; los festivos y fines de semana no están en el dominio.
- **Disponibilidad como dominio, no como restricciones.** Antes del solver se
  intersectan participante, acompañante, calendario de cada recurso, franja
  obligatoria y ventana del participante. Si el resultado es vacío, la prueba
  se marca como no planificable con un motivo legible sin llamar al solver.
- **Las restricciones intradía usan `reloj`** (dominio de un día) y no `inicio`
  (dominio de todo el horizonte). Con `inicio`, las restricciones condicionales
  tenían una big-M de ~10 000 slots y la relajación LP era inútil: un solo
  participante no se demostraba óptimo en 10 s. Con `reloj` y la cota
  redundante "tiempo en el hospital ≥ suma de lo ocupado", se demuestra en 1–8 s.
- **Ocupación separada de recursos y participante.** La captación del PET o la
  observación tras la punción ocupan al participante pero no al equipo
  (`busy_before_min` / `busy_after_min`).
- **Objetivo lexicográfico.** Etapa 1: máximo de pruebas planificadas
  (ponderadas por prioridad). Etapa 2, sin perder cobertura: viajes + tiempo en
  el hospital + días hasta completar + reglas blandas incumplidas (+ equidad
  opcional), todo en **minutos-equivalentes** para que los pesos se lean como
  tipos de cambio ("1 viaje evitado = 120 min de espera").
- **Reglas duras y blandas con procedencia.** Cada regla lleva `source`
  (`dataset` / `mentor` / `hypothesis`). Las hipótesis nuestras van como
  blandas: nunca vuelven infactible un plan.
- **Replanificación estable.** Las citas pasadas se fijan; nada se mueve antes
  de "ahora"; cada cambio cuesta (otra hora < otro día), avisar a un participante
  cuesta más, y las citas de las próximas 48 h casi no se tocan. Presupuesto
  opcional de participantes a llamar. Los pesos de cambio dominan a las mejoras
  de calidad a propósito: si no, un imprevisto se aprovecha para "mejorar" el
  plan de otros y cada cambio es una llamada (lo detectó un test).

## Benchmark (instancias sintéticas)

Generado con `maratox bench --sizes 10,30 --seeds 0,1,2 --time-limit 20 --workers 4`
(4 núcleos). Mediana de 3 semillas; todas las métricas las calcula el verificador.
Detalle completo en [`docs/benchmark.md`](docs/benchmark.md).

| 30 participantes | Greedy (primer hueco) | CP-SAT (20 s) |
|---|---|---|
| % pruebas planificadas | 100 | 100 |
| Viajes en total (cota inferior: 68) | 111 | 72 |
| Viajes por participante | 3,7 | 2,4 |
| Días hasta completar el circuito | 7,2 | 5,0 |
| Reglas blandas incumplidas | 23 | 12 |
| Tiempo en el hospital por viaje (min) | 146 | 218 |
| Violaciones de reglas obligatorias | 0 | 0 |

| Avería de la RM (30 participantes) | Citas cambiadas | Participantes a llamar |
|---|---|---|
| Replanificación estable | 12 | 8 |
| Replanificar desde cero | 189 | 30 |

Lectura honesta:

- Menos viajes implica más tiempo por viaje (218 frente a 146 min): es el
  intercambio que fijan los pesos (`trip=120`); hay que validarlo con clínicos.
- Con 4 hilos y 20 s, CP-SAT no es determinista: en una de las 3 semillas de 30
  participantes se quedó en 105 viajes (la misma instancia da 72–75 en otras
  ejecuciones). Probado sin éxito: arranque secuencial por participante, LNS
  puro y un LNS propio por participante (baja el objetivo pero no los viajes;
  queda como opción experimental `lns_fraction`). Pendiente: más núcleos/tiempo
  en el evento, multiarranque y vecindarios por recurso-día saturado.
- La "cota inferior" suma el mínimo de viajes de cada participante si estuviera
  solo: sirve de referencia de lo cerca que está el plan del ideal.

## Avisos importantes

- **Los parámetros clínico-logísticos del generador son suposiciones** para
  probar el software (duraciones, franjas de RM/PET, reglas entre pruebas,
  multiplicadores por perfil, patrones de disponibilidad). No son datos
  clínicos; deben sustituirse por el dataset oficial y validarse con Sant Pau.
- Sin datos personales: los identificadores son seudónimos y el planificador
  solo necesita disponibilidad y requisitos logísticos, no diagnósticos.

## Próximos pasos

1. Dataset oficial: rellenar `mapping.yaml` con sus columnas (`maratox import`); si trae algo
   que el importador no cubra, ampliarlo ahí.
2. Explicación de infactibilidad con núcleo mínimo (asunciones de CP-SAT) para
   casos con varias causas a la vez ("¿por qué esta cita aquí?" y "qué relajar"
   con una sola causa ya están: `maratox why`).
3. Interfaz web: hecha sin dependencias (`maratox serve`); falta pulirla con
   coordinadores reales.
4. Validez de prerrequisitos con repetición automática (el itinerario en lectura
   fácil y el `.ics` ya están hechos).
5. Comparar el parche manual (`maratox replan --method patch`, ya disponible) con
   el replanificador estable en más escenarios: en una avería de la RM (30 participantes, semilla 1) empatan en
   cambios; falta ver cuánto empeora la calidad del plan (viajes, días).
