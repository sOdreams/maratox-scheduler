# Guion de la presentación · Hilván

Duración objetivo: **8 minutos** (presentación + demo) y **3 minutos de preguntas**.
Si os dan solo 5 minutos, usad la versión corta del final.

| Quién | Parte | Slides | Tiempo |
|---|---|---|---|
| **Persona 1** | Apertura y problema | 1–3 | 1:30 |
| **Persona 2** | Cómo lo resolvemos (tecnología) | 4–7 | 2:00 |
| **Persona 3** | Demo en vivo | 8 + web, 9–10 | 3:00 |
| **Persona 4** | Adaptabilidad, impacto y cierre; dirige las preguntas | 11–14 | 1:30 |

Las notas de cada slide salen pulsando **N** en la presentación. El nombre de quien habla aparece arriba a la derecha.

---

## Antes de empezar (5 minutos antes)

1. En un terminal, desde `neuro_ruta/`:

   ```bash
   ../.venv/bin/python serve.py
   ```

2. Abrid dos pestañas:
   - Presentación: `http://127.0.0.1:8765/slides`
   - Demo, empezando limpia: `http://127.0.0.1:8765/?reset`
3. En la demo, arriba a la derecha, comprobad que pone **«Ver como: Coordinación»**.
4. Pantalla completa en la presentación con **F**. Se avanza con **→** y se retrocede con **←**.
5. **Plan B:** si el servidor falla, abrid `neuro_ruta/out/app.html` con doble clic. Todo funciona menos «Nuevo imprevisto»; usad entonces E01 y E03, que ya están calculados.

---

## Persona 1 · Apertura y problema (1:30)

**Slide 1 · Portada**
> «Somos [nombres] y esto es **Hilván**. Un hilván es la puntada provisional que se da antes de coser. Nuestro motor hilvana la agenda de los ensayos clínicos sin romper nunca el protocolo, y coordinación la cose. Cuando algo es imposible, explica por qué.»

**Slide 2 · El problema**
> «La Unidad tiene unos doce ensayos, cada uno con menos de diez participantes y sus propias reglas. La información está repartida entre Outlook, Excel, REDCap, SAP y papel.»
>
> → «Un solo participante de NEURO-RUTA 02 son 8 visitas y unas 48 pruebas en seis servicios. Hoy esto se cuadra a mano, y cada imprevisto obliga a rehacer el puzle.»

**Slide 3 · Un hueco libre no basta** (pulsad → para bajar el embudo)
> «Ejemplo real con sus datos: la resonancia de selección de P002. En 2027 hay unos cien días con la RM libre. P002 solo puede venir en la mitad. Dentro de su ventana de selección quedan tres. Y solo uno deja el informe listo a tiempo, sin solaparse y sin pasar de cuatro horas al día.»
>
> → «Esto es una prueba. Para todo el estudio hay del orden de diez elevado a mil setecientas combinaciones. Por eso no basta con buscar el primer hueco.»

*Paso de turno:* «[Persona 2] os cuenta cómo lo resolvemos.»

---

## Persona 2 · Tecnología (2:00)

**Slide 4 · Nuestra respuesta**
> «Tres ideas: válido primero, óptimo después, y una persona cose.»
>
> → «Un **motor de restricciones**, CP-SAT de Google OR-Tools, que solo propone agendas que cumplen todas las reglas.»
>
> → «Un **verificador independiente**, escrito aparte, que revisa cita a cita las reglas R01 a R12. Si el motor se equivocase, lo detectaría.»
>
> → «Y **una persona en el bucle**: nada cambia sin que coordinación lo valide.»
>
> *Frase clave:* «No usamos IA generativa para planificar porque puede inventarse una cita que rompe el protocolo. Un optimizador lo garantiza, y además demuestra cuándo algo es imposible.»

**Slide 5 · Arquitectura** (→ para cada caja)
> «Entran los CSV del hospital y el protocolo como fichero. El motor planifica, replanifica y diagnostica. El verificador comprueba. Y la web lo muestra a cada rol. Todo en local: ningún dato sale del hospital.»

**Slide 6 · Cómo piensa el motor** (pulsad R02, R04 y R07)
> «Cada regla es una restricción. R02: la administración cae exactamente el día D0. R04: la validación espera al informe, a las 8 del día siguiente. R07: cada sala y cada profesional, una prueba a la vez, con 10 minutos de preparación.»
>
> «El objetivo va por prioridades: primero, menos días en el hospital; después, el D0 que prefiere el participante; después, menos esperas. Y al replanificar, mover lo mínimo.»

**Slide 7 · Resultado**
> «Con sus datos: los 14 participantes de los dos estudios tienen todas sus visitas, 554 citas, y cero reglas incumplidas. Cada participante de NEURO-RUTA 02 viene unos 15 días; el mínimo teórico ronda los 12, por la espera de los informes.»

*Paso de turno:* «Pero lo interesante es cuando algo se rompe. [Persona 3].»

---

## Persona 3 · Demo en vivo (3:00)

**Slide 8** → pulsad **«Abrir la demo»** (o tecla **D**).

1. **Coordinación (0:00–0:30)**
   > «Esto es lo que ve coordinación al entrar: participantes programados, reglas incumplidas y asuntos pendientes. La carga de la unidad semana a semana (*pasad el ratón por una barra*). El recorrido de cada participante a lo largo del año. Y lo que necesita una decisión.»
2. **Un participante (0:30–1:00)**: pulsad la fila de **P003**.
   > «Su selección, hora a hora.» *Pasad el ratón por la RM:* «Cada prueba explica dónde es, con qué profesional y sala, y por qué está a esa hora: aquí, porque el informe tiene que estar antes de la validación.»
3. **Avería en directo (1:00–2:15)**: pestaña **Salas y equipos** → filtro **Imagen (RM y PET)** → en el calendario, **martes 27 de abril** → pulsad en la fila **Equipo RM** → en el formulario poned **Desde 08:00, Hasta 14:00**. *(Caso probado: afecta a P006 y a Q004, uno de cada estudio; tarda unos 3–5 s y da dos alternativas: 7 citas y +2 días, o unas 30 citas y ningún día más. La segunda cifra puede variar un poco entre ejecuciones.)*
   > «Simulamos que la resonancia se estropea todo el día. Antes de calcular nada, ya vemos qué citas se ven afectadas: una de cada estudio.» → **Recalcular con el motor**.
   >
   > *Mientras calcula (unos segundos):* «Ahora está cruzando ventanas, orden de pruebas, informes, salas y profesionales de todo el estudio.»
   >
   > *Al acabar:* «Dos alternativas: mover 7 citas, aunque los participantes vengan 2 días más, o mover unas 30 y que no vengan ni un día más. No hay una respuesta única: coordinación elige.» → elegid una → **Validar** → aparece la lista de llamadas con el guion → marcad un participante.
4. **El paciente (2:15–2:45)**: pestaña **Asistente** → seleccionad **P002** → escribid **«no puedo el miércoles»**.
   > «El asistente entiende la petición; el motor encuentra una alternativa válida; coordinación la aprueba aquí al lado.» → **Aprobar y avisar** → el paciente recibe la confirmación.
5. **Capacidad (2:45–3:00)**: pestaña **Capacidad** (empieza con 20 participantes nuevos) → pulsad **«Abrir también los lunes»** una sola vez.
   > «Si reclutamos 20 participantes nuevos, caben 13. La intuición dice que falta PET, pero abriéndolo un día más solo ganamos dos: el límite real es la resonancia de seguimiento, que ahora comparten dos estudios. Coordinación lo sabe antes de reclutar, y no invierte en el equipo equivocado.»

Volved a la presentación → **slides 9 y 10**, solo si queda tiempo o como resumen:
> «Los seis imprevistos del reto: los cuatro que tienen solución se resuelven moviendo pocas citas. Los dos imposibles (E05 y E06) se detectan y se explica la causa, sin hacer trampas.»

*Si algo falla en la demo:* pestaña **Imprevistos** → **E01** (precalculado) → comparar → validar. Seguid con el guion.

---

## Persona 4 · Adaptabilidad, impacto y cierre (1:30)

**Slide 11 · El protocolo es un dato**
> «Sant Pau nos pidió un sistema que crezca con los ensayos. Para demostrarlo, añadimos un segundo estudio, NEURO-PREV 03, que comparte resonancia y consultas. Solo hicieron falta sus CSV y este fichero. Cero líneas de motor.»
>
> → «El siguiente paso natural es que un modelo de lenguaje lea el PDF del protocolo y proponga este fichero, y que una persona lo revise.»

**Slide 12 · Participante y visita**
> «El participante entra en el circuito: consulta, pide cambios y recibe confirmación. Las dudas médicas siempre pasan a una persona. Y para la vía 03, la plantilla de visita sale del Schedule of Activities: recupera el efecto adverso activo y genera el borrador del curso clínico para que el profesional lo valide.»

**Slide 13 · Impacto**
> «Con los antiamiloides aprobados, estos circuitos llegarán a la práctica asistencial, a mayor escala. Lo que hoy resuelve un ensayo, mañana puede servir a la consulta.»
>
> *Honestidad:* «En la demo, el asistente usa reglas sencillas, y no hemos demostrado el óptimo global. Lo que sí garantizamos es que todas las citas cumplen el protocolo.»

**Slide 14 · Cierre** (todos delante)
> «Menos gestiones. Más tiempo para los pacientes. Gracias.»

---

## Preguntas probables (quién responde)

| Pregunta | Quién | Respuesta corta |
|---|---|---|
| ¿Por qué no IA o machine learning? | P2 | Un modelo de IA no garantiza las reglas y puede inventar citas. CP-SAT sí las garantiza y demuestra la inviabilidad. La IA tiene sentido alrededor: leer protocolos y entender mensajes. |
| ¿Es la solución óptima? | P2 | Óptima por participante y mejorada en rondas conjuntas. No hemos demostrado el óptimo global, pero el resultado queda a unos 2–3 días del mínimo teórico. |
| ¿Escala a 12 ensayos? | P2 | 12 ensayos con menos de 10 participantes es un tamaño pequeño para CP-SAT. El plan completo tarda minutos y un imprevisto, segundos. |
| ¿Cómo se añade un estudio nuevo? | P4 | Con una carpeta: visitas, Schedule of Activities, participantes y `protocol.json`. Lo hicimos con NEURO-PREV 03. |
| ¿Qué pasa si no hay solución? | P3 | No relaja nada (R11). Dice qué visita es imposible y qué recurso o regla lo bloquea, y propone opciones a coordinación. |
| ¿Cómo sabéis que cumple las reglas? | P2 | Por el verificador independiente y los tests automáticos. El resultado actual es 0 reglas incumplidas. |
| ¿Privacidad? | P4 | Todo corre en local. Los datos son sintéticos; en producción irían con login por roles y auditoría. |
| ¿Integración con Outlook o REDCap? | P4 | Hoy entra por CSV/Excel. Los conectores son el siguiente paso; el motor no cambia. |
| ¿Quién puede cambiar qué? | P3 | Hay roles: coordinación valida; el responsable de sección marca indisponibilidades; el profesional consulta; el participante solo ve lo suyo. Se enseña con el selector «Ver como». |

---

## Versión corta (5 minutos)

- **P1** · slides 1 y 3 (1 min).
- **P2** · slides 4 y 7 (1 min).
- **P3** · demo: pasos 1, 3 y 5 (2 min).
- **P4** · slides 11 y 14 (1 min).
