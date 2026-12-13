# Hilván · planificador verificable de ensayos clínicos

> El motor hilvana la agenda; coordinación la cose. Un hilván es la puntada provisional antes de la costura definitiva: el sistema propone y una persona valida.

Solución al reto de Sant Pau (bitsxLaMarató 2026, «Plan Better, Research Better») sobre los datos oficiales de NEURO-RUTA 02.

## Demo en 1 minuto

```bash
cd neuro_ruta
../.venv/bin/python serve.py          # http://127.0.0.1:8765  ·  presentación en /slides
```

Sin servidor también funciona: abre `out/app.html` con doble clic. Lo único que no estará disponible es crear imprevistos nuevos en vivo.

Para enseñar el recorrido completo, abre **Imprevistos → E03**. Compara 9 citas
modificadas y 4 días adicionales con 51 cambios y 1 día menos. Elige una opción,
pulsa **Validar y actualizar agenda** y abre **Ver agenda actualizada**.
El cambio queda guardado en el navegador y se refleja en las vistas, la citación
y la exportación de calendario. `?reset` vuelve a la agenda inicial.

Los imprevistos en vivo se calculan sobre la agenda vigente, incluidas las
citas movidas, los bloqueos y las indisponibilidades aprobadas. En el asistente,
coordinación puede usar **Recalcular sobre agenda** para buscar una alternativa
sin mover citas de otros participantes. Si cambia la versión durante el cálculo,
hay que actualizar la propuesta antes de aprobarla.

En la cascada, quien no está afectado conserva su agenda si sigue cabiendo, sin
volver a resolverla. En vivo, la alternativa «Menos días en el hospital» tiene un
máximo de 30 segundos (`HILVAN_BUDGET`, ver `serve.py`); si no termina, la web muestra solo
la propuesta que mueve lo mínimo y lo indica.

El simulador de capacidad y los casos precalculados parten de la agenda
inicial. Los casos precalculados se pueden recalcular con el servidor cuando
ya hay cambios activos. El selector de roles simula la experiencia de cada perfil.

## Qué hay

| Pieza | Qué hace |
|---|---|
| `data/` | CSV oficiales del reto, más recursos, SoA e incidencias exportados del Excel. `protocol.json` contiene las reglas del motor para NEURO-RUTA 02. |
| `data/estudis/NEURO-PREV-03/` | Segundo estudio ficticio (E11): solo CSV y `protocol.json`, sin código. Comparte recursos con NEURO-RUTA 02. |
| `engine.py` | Modelo CP-SAT por participante: D0 variable, ventanas, SoA, precedencias, informes, recursos con margen dentro de FREE, descansos y traslados, máximo diario y orden de visitas. Las reglas salen de `protocol.json`. Incluye el diagnóstico de inviabilidad (R11). |
| `run.py` | Plan base y mejora conjunta por rondas. Verificador de R01–R12, que no usa el modelo CP-SAT. Escenarios E01–E06 con dos alternativas: «mover lo mínimo» y «menos días en el hospital». |
| `baseline.py` | Línea base «primer hueco libre»: D0 preferido o el más cercano y cada prueba en el primer hueco que cumple el protocolo, sin recolocar. `build.py` la compara con Hilván usando el mismo verificador y las mismas métricas. |
| `extras.py` | Alternativas para el asistente del paciente y simulador de capacidad con el PET actual o abriéndolo también los lunes. |
| `build.py` | Reconstruye y verifica las propuestas guardadas antes de generar la web y la presentación. |
| `serve.py` | Servidor local, solo en 127.0.0.1. Sirve la web y la presentación, y recalcula imprevistos nuevos en vivo. |
| `app.html` | Web de un solo archivo con seis vistas: coordinación, participantes, salas y equipos, imprevistos, capacidad y asistente del paciente. Tiene roles: coordinación, responsable de sección, profesional y participante. |
| `test_neuro.py` | Tests: protocolo leído de los datos, verificador, diagnóstico de E05 y E06, y segundo estudio. |

## Regenerar todo

Para regenerar la web y la presentación con los resultados incluidos:

```bash
.venv/bin/python neuro_ruta/build.py
.venv/bin/python -m pytest -q tests neuro_ruta/test_neuro.py
```

Las reglas del centro que comparten todos los estudios (margen de los recursos,
traslados, hora de los informes, pausa entre visitas y pesos del objetivo) están
en `data/centre.json`. El motor, el verificador y la línea base las leen de ahí.

Para volver a calcular agendas y simulaciones desde los CSV (unos 30 minutos):

```bash
cd neuro_ruta
../.venv/bin/python run.py 10 && ../.venv/bin/python extras.py 5 && ../.venv/bin/python baseline.py && ../.venv/bin/python build.py
```

Por defecto CP-SAT usa varios hilos y un límite de tiempo real, así que dos
ejecuciones pueden dar agendas distintas, todas válidas. Para obtener siempre
el mismo resultado, en cualquier máquina, antepón `HILVAN_DETERMINISTIC=1`. Usa
un solo hilo y un límite de tiempo determinista, y tarda unas 8 veces más.
`HILVAN_WORKERS` fija el número de hilos del modo normal (por defecto, las CPU
disponibles hasta un máximo de 8).

## Añadir un estudio

Crea `data/estudis/<ID>/` con estos ficheros: `visites.csv`, `schedule_of_activities.csv`, `participants.csv`, `disponibilitat_participants.csv` y `protocol.json`. Toma como modelo los de `NEURO-PREV-03`. Después regenera el plan.
