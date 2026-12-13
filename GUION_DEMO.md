# Guion de la presentación · Hilván

Este guion documenta también un prototipo local de referencia. Para el jurado,
usad la versión desarrollada por el equipo y demostrad únicamente la
funcionalidad que hayáis incorporado conforme a las
[bases de bitsxLaMarató](https://bitsxlamarato.fib.upc.edu/mybits/terms_and_conditions/).

Duración objetivo: **8 minutos** (presentación + demo) y **3 minutos de preguntas**.
Si os dan solo 5 minutos, usad la versión corta del final.

| Quién | Parte | Slides | Tiempo |
|---|---|---|---|
| **Persona 1** | Apertura y problema | 1–3 | 1:30 |
| **Persona 2** | Cómo lo resolvemos (flujo y tecnología) | 4–8 | 2:00 |
| **Persona 3** | Demo en vivo | 9 + web, 10–11 | 3:00 |
| **Persona 4** | Adaptabilidad, impacto y cierre; dirige las preguntas | 12–15 | 1:30 |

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
5. Si el servidor falla, abrid `neuro_ruta/out/app.html` con doble clic. El recorrido principal (E03, E05 y asistente) funciona con el archivo local.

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
> «El motor busca una agenda, el verificador la comprueba y coordinación decide si se aplica.»
>
> → «Un **motor de restricciones**, CP-SAT de Google OR-Tools, busca agendas que encajen con el protocolo y los recursos.»
>
> → «Un **verificador independiente**, escrito aparte, que revisa cita a cita las reglas R01 a R12. Si el motor se equivocase, lo detectaría.»
>
> → «Si una propuesta tiene infracciones, queda bloqueada. Cuando coordinación aprueba una alternativa verificada, el itinerario y las salas muestran la misma agenda actualizada.»

**Slide 5 · El flujo de trabajo** (→ para cada paso; los nodos se pueden pulsar)
> «Este es el mapa de todo. Arriba, lo que se hace una vez por estudio: entran los datos, el motor hilvana la agenda, el verificador la revisa y coordinación la ve.»
>
> → «Abajo, el bucle que se repite con cada imprevisto: llega un cambio, el motor recalcula con dos alternativas, coordinación cose y se avisa a los participantes.»
>
> *Frase clave:* «Verde lo hace la máquina; ocre lo decide una persona.»

**Slide 6 · Arquitectura** (→ para cada caja)
> «Entran los CSV del hospital y el protocolo como fichero. El motor planifica, replanifica y diagnostica. El verificador comprueba. Y la web lo muestra a cada rol. Todo en local: ningún dato sale del hospital.»

**Slide 7 · Cómo piensa el motor** (pulsad R02, R04 y R07)
> «Cada regla es una restricción. R02: la administración cae exactamente el día D0. R04: la validación espera al informe, a las 8 del día siguiente. R07: cada sala y cada profesional, una prueba a la vez, con 10 minutos de preparación.»
>
> «El motor pondera los días en el hospital, la fecha de D0 y la duración de las visitas. Al replanificar penaliza los cambios de hora y de recursos.»

**Slide 8 · Resultado**
> «Comparamos dos agendas para las mismas 554 citas de 14 participantes. Si reservamos cada prueba en el primer hueco libre que cumple el protocolo, las personas tienen que acudir al hospital un total de 221 días. Hilván agrupa las pruebas en 167. Son 54 días de asistencia menos, y la espera entre pruebas baja de 112 a 76,6 horas. El verificador revisó ambas agendas y detectó cero infracciones en las dos.»

*Paso de turno:* «Pero lo interesante es cuando algo se rompe. [Persona 3].»

---

## Persona 3 · Demo en vivo (3:00)

**Slide 9** → pulsad **«Abrir la demo»** (o tecla **D**).

1. **Coordinación (0:00–0:30)**
   > «Esto es lo que ve coordinación al entrar: participantes programados, reglas incumplidas y asuntos pendientes. La carga de la unidad semana a semana (*pasad el ratón por una barra*). El recorrido de cada participante a lo largo del año. Y lo que necesita una decisión.»
2. **Un participante (0:30–1:00)**: pulsad la fila de **P003**.
   > «Su selección, hora a hora.» *Pasad el ratón por la RM:* «Cada prueba explica dónde es, con qué profesional y sala, y por qué está a esa hora: aquí, porque el informe tiene que estar antes de la validación.»
3. **Avería y decisión (1:00–2:00)**: pestaña **Imprevistos** → **E03 (PET fuera de servicio)**. Mostrad las dos tarjetas y desplegad **Horarios y recursos por cita**.
   > «Con el PET bloqueado, podemos tocar 9 citas y sumar 4 días de hospital, o cambiar 51 citas y ahorrar un día frente al plan inicial. También vemos cuánto cambia la espera. Las dos opciones pasaron el verificador. En este caso elegimos la de 9 cambios para limitar las llamadas.»
   >
   > Pulsad **Mover lo mínimo** → **Validar y actualizar agenda** → mostrad el guion de llamada → **Ver agenda actualizada**.
4. **Una decisión que el sistema no toma (2:00–2:30)**: **Imprevistos → E05**.
   > «P003 solo puede venir dos mañanas. El sistema muestra qué visita falla y por qué. Coordinación puede contactar con la persona o buscar una franja adicional.»
5. **Impacto (2:30–3:00)**: **Capacidad** → **Abrir también los lunes**.
   > «Para 20 personas nuevas, el escenario precalculado pasa de 13 a 15 agendas completas al abrir el PET otro día. La resonancia de seguimiento sigue limitando el reclutamiento. Esta es la decisión que puede tomar el equipo antes de invitar a más personas.»

**Si el jurado quiere probar otro flujo:**

- **Avería en directo:** Salas y equipos → Imagen → 27 de abril → Equipo RM, de 08:00 a 14:00. El caso afecta a dos estudios. Mostrad las cifras que devuelva el motor.
- **Asistente.** Tras validar **Mover lo mínimo** en E03, elegid **P003** y escribid **«No puedo el 18 de febrero»**. Para enseñar el recorrido sin conexión, usad la alternativa precalculada, pulsad **Aprobar y avisar** y preguntad **«¿Cuándo es mi próxima cita?»**. Contrastad el resultado con Participantes. El chat y los avisos se simulan dentro de la demo.
- **Recálculo en vivo.** Con el servidor activo, podéis pulsar **Recalcular sobre agenda** antes de aprobar. Si el motor pide repetir el cálculo, la agenda sigue vigente. Un intento que agota su tiempo de búsqueda no demuestra que la visita sea imposible.

Volved a la presentación → **slides 10 y 11**, solo si queda tiempo o como resumen:
> «Cuatro de los seis imprevistos tienen al menos una propuesta verificada. En E05 y E06 mostramos qué impide ofrecer una agenda.»

*Para una demostración de 30 segundos:* pestaña **Imprevistos** → **E01** → **Validar y actualizar agenda** → **Ver agenda actualizada**.

---

## Persona 4 · Adaptabilidad, impacto y cierre (1:30)

**Slide 12 · El protocolo es un dato**
> «Sant Pau nos pidió un sistema que crezca con los ensayos. Para demostrarlo, añadimos un segundo estudio, NEURO-PREV 03, que comparte resonancia y consultas. Solo hicieron falta sus CSV y este fichero. Cero líneas de motor.»
>
> → «El siguiente paso natural es que un modelo de lenguaje lea el PDF del protocolo y proponga este fichero, y que una persona lo revise.»

**Slide 13 · Participante y visita**
> «El participante entra en el circuito: consulta, pide cambios y recibe confirmación. Las dudas médicas siempre pasan a una persona. Y para la vía 03, la plantilla de visita sale del Schedule of Activities: recupera el efecto adverso activo y genera el borrador del curso clínico para que el profesional lo valide.»

**Slide 14 · Impacto**
> «Concentrar las pruebas y anticipar los cuellos de botella reduce la carga del equipo y de los participantes. La demo conserva las decisiones dentro del navegador y permite ver el efecto antes de implantar el flujo en un hospital.»

**Slide 15 · Cierre** (todos delante)
> «Menos gestiones. Más tiempo para los pacientes. Gracias.»

---

## Preguntas probables (quién responde)

| Pregunta | Quién | Respuesta corta |
|---|---|---|
| ¿Por qué CP-SAT? | P2 | Permite expresar requisitos explícitos y buscar una asignación factible. Una segunda implementación comprueba las citas antes de aprobarlas. |
| ¿Qué habéis medido? | P2 | Días en el hospital, espera entre pruebas, desviación del D0 y citas modificadas. Frente a reservar en el primer hueco libre (`baseline.py`, mismo verificador): 221 → 167 días y 112 → 76,6 h. La mejora de 4,4 horas compara dos ejecuciones del propio planificador. |
| ¿Escala a 12 ensayos? | P2 | La demo prueba dos protocolos que comparten recursos. Para estimar 12 mediríamos tiempo y porcentaje de agendas completas con datos representativos. |
| ¿Cómo se añade un estudio nuevo? | P4 | Con una carpeta: visitas, Schedule of Activities, participantes y `protocol.json`. Lo hicimos con NEURO-PREV 03. |
| ¿Qué pasa si no hay solución? | P3 | No relaja nada (R11). Dice qué visita es imposible y qué recurso o regla lo bloquea, y propone opciones a coordinación. |
| ¿Cómo sabéis que cumple las reglas? | P2 | Por el verificador independiente y los tests automáticos. El resultado actual es 0 reglas incumplidas. |
| ¿Privacidad? | P4 | Todo corre en local. Los datos son sintéticos; en producción irían con login por roles y auditoría. |
| ¿Integración con Outlook o REDCap? | P4 | Hoy entra por CSV/Excel. Los conectores son el siguiente paso; el motor no cambia. |
| ¿Quién puede cambiar qué? | P3 | Hay roles: coordinación valida; el responsable de sección marca indisponibilidades; el profesional consulta; el participante solo ve lo suyo. Se enseña con el selector «Ver como». |

---

## Versión corta (5 minutos)

- **P1** · slides 1 y 3 (1 min).
- **P2** · slides 5 y 8 (1 min).
- **P3** · demo: E03, agenda actualizada y E05 (2 min).
- **P4** · slides 12 y 15 (1 min).

## Ensayo con la versión del equipo

1. **E03**. Enseñad las dos alternativas precalculadas y preguntad al jurado cuál
   elegiría. Son 9 citas modificadas y 4 días adicionales o 51 cambios y un día
   menos frente al plan inicial. Mostrad el guion de llamada que prepara la
   aplicación después de validar.
2. **E05**. Mostrad la causa de la inviabilidad de P003. Explicad qué cambio
   podría solicitar coordinación y qué restricciones se mantendrían.
3. **Capacidad**. Comparad 13 y 15 agendas completas de 20 personas al ampliar el
   horario de PET. Es un resultado de simulación, con la misma agenda inicial.
4. **Aprendizaje técnico**. Explicad con un ejemplo cómo se cruza la
   disponibilidad con los informes y cómo comprobáis la propuesta resultante.
   Reservad el resto de la presentación para las preguntas del jurado.

Para validar una implementación propia del flujo de aprobación, comprobad que
una cita nueva aparece en el itinerario y en salas tras recargar, que un cambio
de sala cuenta aunque conserve la hora, y que dos propuestas que usan el mismo
PET a la misma hora no se pueden aprobar juntas.
