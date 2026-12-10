"""Qué relajar para que una prueba sin hueco pueda planificarse.

Para cada elemento que interviene (participante, acompañante, cada equipo, franja obligatoria, ventana del
participante) se imagina que no limita y se mira si aparecería algún hueco. Es un análisis de «una sola
causa»: si ninguna relajación aislada basta, lo dice.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .instance import Idx
from .replan import fmt_dt
from .schema import MINUTES_PER_DAY, WEEKDAYS, Appointment, Calendar, Instance, Schedule
from .verifier import verify
from .windows import start_domain

_OPEN = Calendar(weekly={d: ["00:00-24:00"] for d in WEEKDAYS})


def _first_slot(inst: Instance, pid: str, test: str, sched: Schedule | None = None,
                not_before_min: int | None = None, max_tries: int = 300) -> tuple[str | None, bool]:
    """Primer inicio posible con la relajación aplicada: (hora, ¿encaja también en el plan?).

    Con plan, cada candidato se añade al plan y se pasa por el verificador (recursos ocupados por otros,
    solapes, reglas entre pruebas...). Si ninguno encaja, se devuelve el primero por disponibilidad y False.
    """
    idx = Idx(inst)
    p, t = idx.participants[pid], idx.tests[test]
    dom = start_domain(idx, p, t, not_before_min=not_before_min)
    if dom.empty:
        return None, False
    day = min(dom.per_day)
    first = fmt_dt(idx.to_dt(day * MINUTES_PER_DAY + dom.per_day[day][0][0]))
    if sched is None:
        return first, True
    others = [a for a in sched.appointments if not (a.participant == pid and a.test == test)]
    dur = idx.duration(p, t)
    tries = 0
    for d, spans in sorted(dom.per_day.items()):
        for lo, hi in spans:
            for m in range(lo, hi + 1, inst.slot_min):
                start = idx.to_dt(d * MINUTES_PER_DAY + m)
                trial = sched.model_copy(update={"appointments": others + [Appointment(
                    participant=pid, test=test, start=start, end=start + timedelta(minutes=dur),
                    resources=list(t.resources))]})
                if verify(inst, trial).ok:
                    return fmt_dt(start), True
                tries += 1
                if tries >= max_tries:
                    return first, False
    return first, False


def suggestions(inst: Instance, pid: str, test: str, sched: Schedule | None = None) -> list[str]:
    """Una línea por relajación que, por sí sola, haría posible la prueba (de más a menos barata de pedir)."""
    idx = Idx(inst)
    if pid not in idx.participants or test not in idx.tests:
        raise ValueError(f"No existe el participante «{pid}» o la prueba «{test}».")
    p, t = idx.participants[pid], idx.tests[test]
    options: list[tuple[str, callable]] = []

    def on(copy: Instance):
        return next(x for x in copy.participants if x.id == pid), next(x for x in copy.tests if x.id == test)

    if p.companion and t.requires_companion:
        def free_companion(c: Instance):
            next(x for x in c.companions if x.id == p.companion).calendar = _OPEN.model_copy(deep=True)
        options.append((f"el acompañante {p.companion} pudiera venir cualquier día", free_companion))
    def free_participant(c: Instance):
        on(c)[0].calendar = _OPEN.model_copy(deep=True)
    options.append((f"{pid} pudiera venir cualquier día", free_participant))
    for rid in t.resources:
        def free_resource(c: Instance, rid=rid):
            next(x for x in c.resources if x.id == rid).calendar = _OPEN.model_copy(deep=True)
        options.append((f"«{idx.resources[rid].label}» estuviera abierto cualquier día", free_resource))
    if t.start_window:
        def free_window(c: Instance):
            on(c)[1].start_window = None
        options.append((f"«{t.label}» no tuviera franja obligatoria de inicio ({t.start_window})", free_window))
    if p.release or p.deadline:
        def free_dates(c: Instance):
            x = on(c)[0]
            x.release = x.deadline = None
        options.append((f"se ampliara la ventana de fechas de {pid}", free_dates))

    now = sched.meta.get("now") if sched is not None else None
    now_min = idx.to_min(datetime.fromisoformat(now)) if now else None
    found = []
    for text, apply in options:
        copy = inst.model_copy(deep=True)
        apply(copy)
        slot, fits = _first_slot(copy, pid, test, sched, now_min)
        if slot and fits:
            found.append(f"Si {text}, habría hueco libre en el plan (p. ej. {slot}).")
        elif slot:
            found.append(f"Si {text}, coincidiría la disponibilidad (p. ej. {slot}), pero esos huecos ya están "
                         "ocupados en el plan: habría que mover otras citas.")
    if not found:
        found.append("Ninguna relajación aislada basta: hacen falta varios cambios a la vez "
                     "(por ejemplo, coincidencia de participante, acompañante y equipo).")
    return found
