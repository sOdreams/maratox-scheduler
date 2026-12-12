# Hilván

**Planificación de ensayos clínicos con verificación del protocolo y validación humana.**

Hilván coordina visitas, pruebas y recursos compartidos. Si se avería un equipo,
alguien no puede asistir o se retrasa un informe, propone cambios en la agenda
vigente y muestra qué citas se moverían, cuántos días de hospital supondría y
cuánto cambiarían las esperas. Coordinación decide qué alternativa aplicar.

El proyecto responde al reto **Plan Better, Research Better** del Hospital de
Sant Pau en **bitsxLaMarató 2026**. La demo incluye el conjunto de datos sintéticos
**NEURO-RUTA 02** y un segundo estudio ficticio que comparte recursos con el primero.
[Descripción del reto](https://www.fib.upc.edu/ca/la-marato)

![Imprevisto E03 en Hilván. La pantalla compara dos alternativas tras un bloqueo de PET y muestra las citas afectadas.](docs/hilvan-demo.png)

## Probar la demo

**Sin instalar nada.** Descarga o clona esta rama y abre
`neuro_ruta/out/app.html` en el navegador. El archivo incluye la agenda inicial,
los seis imprevistos precalculados y el simulador de capacidad.

**Con recálculo en vivo.** Ejecuta estos comandos desde la raíz del repositorio
con Python 3.11 o superior.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python neuro_ruta/serve.py
```

- [Abrir Hilván](http://127.0.0.1:8765/)
- [Abrir la presentación](http://127.0.0.1:8765/slides)
- [Restablecer la demo al plan inicial](http://127.0.0.1:8765/?reset)

En Windows, usa `py -3` para crear el entorno y `.\.venv\Scripts\python.exe`
para ejecutar los dos comandos siguientes.

## Recorrido de tres minutos

1. **Compara alternativas.** En **Imprevistos → E03**, un PET queda fuera de
   servicio. **Mover lo mínimo** modifica 9 citas y suma 4 días de hospital.
   **Menos días en el hospital** modifica 51 citas y ahorra 1 día. Ambas
   diferencias se miden frente a la agenda inicial del caso.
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

| Indicador | Resultado | Referencia |
| --- | --- | --- |
| Cobertura de la agenda incluida | 554 citas de 14 participantes en 2 estudios | [Plan y verificación](neuro_ruta/out/plan.json) |
| Infracciones detectadas en la agenda inicial | 0 | [Resultado del verificador](neuro_ruta/out/plan.json) |
| Frente a reservar en el primer hueco libre | 221 → 167 días en el hospital (−24 %) y 112,0 → 76,6 h de espera, con las mismas 554 citas y 0 infracciones en ambas agendas | [Línea base](neuro_ruta/baseline.py), verificada con el mismo verificador y las mismas métricas |
| Espera acumulada entre pruebas | De 81,0 a 76,6 horas | Comparación con el primer plan del propio motor, antes y después de las rondas de mejora |
| Capacidad para 20 participantes adicionales | De 13 a 15 agendas completas al abrir el PET también los lunes | [Simulación precalculada](neuro_ruta/out/extras.json) sobre la agenda inicial |

Los resultados corresponden a los escenarios sintéticos incluidos en el
repositorio. El tiempo de cálculo y la búsqueda del optimizador pueden
cambiar el resultado de una nueva ejecución.

## Cómo funciona

- **Protocolos como datos.** Los CSV y `protocol.json` describen las actividades,
  ventanas de visita, precedencias, disponibilidad y recursos de cada estudio.
  [Ejemplo de segundo estudio](neuro_ruta/data/estudis/NEURO-PREV-03/)
- **Motor CP-SAT.** El planificador asigna citas que encajan con las
  restricciones y compara alternativas con distintos costes de replanificación.
  [Motor](neuro_ruta/engine.py)
- **Verificación independiente.** El verificador revisa la agenda y comprueba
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
