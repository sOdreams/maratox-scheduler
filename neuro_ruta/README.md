# NEURO-RUTA 02 — planificador sobre los datos del reto

```
.venv/bin/python neuro_ruta/run.py 10   # segundos por participante
```

- `data/`: CSV oficiales (más recursos, SoA e incidencias exportados del Excel). El protocolo es dato, no código.
- `engine.py`: modelo CP-SAT por participante (D0 variable, ventanas, SoA, precedencias, informes 08:00 D+1/D+2,
  10 min de margen por recurso dentro de FREE, descanso/traslado R08, máximo diario, R12). Objetivo P01:
  días presenciales > desviación D0 > espera; en replanificación, mínimo de citas movidas.
- `app.html` → `out/app.html`: web de un solo archivo (coordinación, participante, recursos, imprevistos con validación y llamadas, plantilla de visita). Ábrela con doble clic.
- `run.py`: plan base, mejora conjunta por rondas, verificador independiente R01–R12, escenarios E01–E06 (mover solo al afectado y, si no cabe,
  recolocar a todos), diagnóstico R11 y `out/informe.html`, `out/agenda.csv`, `out/plan.json`.
- `extras.py` → `out/extras.json`: alternativas del asistente del paciente (para cada día de S y B, la agenda si el participante no puede venir) y simulador de capacidad (participantes nuevos con el PET actual o abriendo los lunes).
- `build.py` → `out/app.html`: mete plan, extras y calendario en la web. Orden: `run.py`, `extras.py`, `build.py`.
