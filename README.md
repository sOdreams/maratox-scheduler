# Hilván

**Planificación de ensayos clínicos con verificación del protocolo y validación humana.**

Hilván coordina visitas, pruebas y recursos compartidos. Si se avería un equipo,
alguien no puede asistir o se retrasa un informe, propone cambios en la agenda
vigente y muestra qué citas se moverían, cuántos días tendría que acudir cada
participante y cuánto esperaría entre pruebas. Coordinación decide qué alternativa aplicar.

El proyecto responde al reto **Plan Better, Research Better** del Hospital de
Sant Pau en **bitsxLaMarató 2026**. La demo incluye el conjunto de datos sintéticos
**NEURO-RUTA 02** y un segundo estudio ficticio que comparte recursos con el primero.
[Descripción del reto](https://www.fib.upc.edu/ca/la-marato)

![Imprevisto E03 en Hilván. La pantalla compara dos alternativas tras un bloqueo de PET y muestra las citas afectadas.](docs/hilvan-demo.png)

## Probar la demo

**Sin instalar nada.** [Descarga la demo en ZIP](https://github.com/sOdreams/maratox-scheduler/archive/refs/heads/main.zip),
descomprímela y entra en la carpeta `maratox-scheduler-main`. Dentro, abre
`neuro_ruta/out/app.html` en tu navegador. El archivo incluye
la agenda inicial, los seis imprevistos precalculados y el simulador de capacidad.
Puedes seguir todo el [recorrido de tres minutos](#recorrido-de-tres-minutos) desde ese archivo.

**En el móvil.** Abre [sodreams.github.io/maratox-scheduler](https://sodreams.github.io/maratox-scheduler/)
y elige «Añadir a pantalla de inicio» (Safari) o «Instalar app» (Chrome). Es la
misma versión que el archivo anterior: funciona sin conexión, pero no recalcula
imprevistos nuevos. `neuro_ruta/build.py` la genera en `docs/` a partir de
`neuro_ruta/app.html` y `neuro_ruta/pwa/`.

**Con recálculo en vivo.** Ejecuta estos comandos desde la raíz del repositorio
con Python 3.11 o superior.

macOS o Linux

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python neuro_ruta/serve.py
```

Windows (PowerShell)

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe neuro_ruta\serve.py
```

Con el servidor en marcha, abre en tu navegador una de estas páginas locales.

- [Abrir Hilván](http://127.0.0.1:8765/)
- [Abrir la presentación](http://127.0.0.1:8765/slides)
- [Restablecer la demo al plan inicial](http://127.0.0.1:8765/?reset)

## Recorrido de tres minutos

1. **Compara alternativas.** En **Imprevistos → E03**, un PET queda fuera de
   servicio. Compara las dos propuestas con la agenda que había antes de la avería.
   **Mover lo mínimo** modifica 9 citas y añade 4 días de asistencia
   entre todos los participantes. **Menos días en el hospital** modifica 51 citas
   y ahorra 1 día de asistencia.
2. **Aplica una propuesta.** Pulsa **Validar y actualizar agenda** y después
   **Ver agenda actualizada**. Comprueba los cambios en el itinerario y en salas.
   En **Horarios y recursos por cita** también aparecen los cambios de sala que
   conservan la hora.
3. **Revisa un caso inviable.** Abre **E05** y lee por qué el protocolo y la nueva
   disponibilidad de P003 impiden programar su visita.

Con el servidor activo, crea un imprevisto desde **Salas y equipos** o usa
**Recalcular sobre agenda** en el asistente. El cálculo incorpora las citas
movidas, los bloqueos y las indisponibilidades ya aprobadas. Si la versión cambia
mientras se calcula, Hilván pide actualizar la propuesta antes de aprobarla.
[Guion de la presentación](GUION_DEMO.md)

## Resultados de la demo

En los dos estudios sintéticos, ambas agendas programan las mismas **554 citas
para 14 participantes**. El verificador detecta **0 infracciones** en ambas.

| Indicador | Primer hueco libre | Hilván tras las rondas de mejora | Diferencia |
| --- | ---: | ---: | ---: |
| Días de asistencia acumulados | 221 | 167 | 54 días menos (−24 %) |
| Espera acumulada entre pruebas del mismo día | 112,0 h | 76,6 h | 35,4 h menos (−32 %) |

Si una persona acude a tres pruebas el mismo día, cuenta como un día de asistencia.
La espera suma los intervalos entre sus pruebas de ese día. Ambas medidas se
suman para los 14 participantes. [Agenda del primer hueco libre](neuro_ruta/out/baseline.json) · [Agenda de Hilván y verificación](neuro_ruta/out/plan.json)

- **Mejora dentro de Hilván.** El primer plan del propio motor acumula 81,0 h
  de espera. Tras las rondas de mejora queda en 76,6 h, un ahorro de 4,4 h.
  [Resultados antes y después](neuro_ruta/out/plan.json)
- **Capacidad del PET.** De 20 participantes adicionales simulados, 13 obtienen
  una agenda completa con el horario actual y 15 si el PET abre también los lunes.
  [Simulación de capacidad](neuro_ruta/out/extras.json)

Estas cifras corresponden a las agendas guardadas. Por defecto el optimizador
usa varios hilos con un límite de tiempo real, así que si se recalculan desde los
CSV puede salir otra agenda válida. Con `HILVAN_DETERMINISTIC=1` sale siempre la
misma, a cambio de tardar unas 8 veces más.

## Cómo funciona

- **Protocolos como datos.** Los CSV y `protocol.json` describen las actividades,
  ventanas de visita, precedencias, disponibilidad y recursos de cada estudio.
  [Ejemplo de segundo estudio](neuro_ruta/data/estudis/NEURO-PREV-03/)
- **Motor CP-SAT.** El planificador asigna citas que encajan con las
  restricciones y compara alternativas con distintos costes de replanificación.
  [Motor](neuro_ruta/engine.py)
- **Verificación separada del optimizador.** El verificador no usa el modelo
  CP-SAT. Revisa la agenda y comprueba
  las citas protegidas, los solapes y las disponibilidades tras cada imprevisto.
  Las propuestas con incumplimientos quedan bloqueadas.
  [Verificador](neuro_ruta/run.py)
- **Aprobación y trazabilidad.** Cada aprobación genera una versión de agenda
  que comparten las vistas de coordinación, participantes y salas.
  [Servidor y reconstrucción del historial](neuro_ruta/serve.py)

## Desarrollo

```bash
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python -m pytest -q
.venv/bin/python neuro_ruta/build.py
```

El último comando verifica los resultados guardados y regenera el HTML de la
demo y la presentación. La guía técnica explica cómo recalcular las agendas
desde los CSV y cómo añadir un estudio. [Guía técnica de Hilván](neuro_ruta/README.md)

El repositorio incluye también la CLI general `maratox` para cargar escenarios,
generar planes, verificar agendas y exportar itinerarios.
[Guía del planificador general](docs/planificador-general.md) · [Benchmark de la CLI](docs/benchmark.md)

## Ámbito del prototipo

El servidor escucha en el equipo local y las aprobaciones se guardan en el
navegador. El selector de roles, las llamadas y los mensajes forman parte de
la simulación. Esta rama contiene el prototipo de referencia del proyecto.
[Bases de bitsxLaMarató](https://bitsxlamarato.fib.upc.edu/mybits/terms_and_conditions/)
