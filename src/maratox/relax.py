"""Qué relajar para que una prueba sin hueco pueda planificarse.

Para cada elemento que interviene (participante, acompañante, cada equipo, franja obligatoria, ventana del
participante) se imagina que no limita y se mira si aparecería algún hueco. Es un análisis de «una sola
causa»: si ninguna relajación aislada basta, lo dice.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .instance import Idx
from .replan import fmt_dt
from .schema import MINUTES_PER_DAY, WEEKDAYS, Appointment, Calendar, Instance, Schedule
from .local import OCCUPIED, REASONS, LocalCheck
from .windows import start_domain

_OPEN = Calendar(weekly={d: ["00:00-24:00"] for d in WEEKDAYS})


@dataclass
class Slot:
    first: str | None          # primer inicio posible solo por disponibilidad
    free: str | None           # primer inicio que además encaja en el plan
    blockers: set[str]         # por qué no encajan los que se probaron (códigos del verificador)
    complete: bool             # False si se cortó la búsqueda antes de mirar todos los inicios
    occupied_only: bool = False  # algún hueco solo falla porque otra cita lo ocupa


def _first_slot(inst: Instance, pid: str, test: str, sched: Schedule | None = None,
                not_before_min: int | None = None, max_tries: int = 2000) -> Slot:
    """Primer inicio posible con la relajación aplicada y, si hay plan, el primero que encaja en él."""
    idx = Idx(inst)
    p, t = idx.participants[pid], idx.tests[test]
    cut = None if not_before_min is None else not_before_min + t.busy_before_min  # la llegada, no la prueba
    dom = start_domain(idx, p, t, not_before_min=cut)
    if dom.empty:
        return Slot(None, None, set(), True)
    day = min(dom.per_day)
    first = fmt_dt(idx.to_dt(day * MINUTES_PER_DAY + dom.per_day[day][0][0]))
    if sched is None:
        return Slot(first, first, set(), True)
    check = LocalCheck(inst, sched, pid, test)
    dur = idx.duration(p, t)
    blockers: set[str] = set()
    occupied_only = False
    tries = 0
    for d, spans in sorted(dom.per_day.items()):
        for lo, hi in spans:
            for m in range(lo, hi + 1, inst.slot_min):
                start = idx.to_dt(d * MINUTES_PER_DAY + m)
                pr = check.probe(Appointment(participant=pid, test=test, start=start,
                                             end=start + timedelta(minutes=dur), resources=list(t.resources)))
                if not pr.blockers:
                    return Slot(first, fmt_dt(start), blockers, True)
                blockers.update(pr.blockers)
                occupied_only = occupied_only or set(pr.blockers) <= OCCUPIED
                tries += 1
                if tries >= max_tries:
                    return Slot(first, None, blockers, False, occupied_only)
    return Slot(first, None, blockers, True, occupied_only)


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
    # Antes de pedir a nadie que cambie su disponibilidad: ¿ya hay hueco libre con el plan tal cual?
    if sched is not None:
        now_slot = _first_slot(inst, pid, test, sched, now_min)
        if now_slot.free:
            return [f"Ya hay un hueco libre en el plan (p. ej. {now_slot.free}): se le puede dar cita "
                    "sin cambiar nada."]
    found = []
    for text, apply in options:
        copy = inst.model_copy(deep=True)
        apply(copy)
        sl = _first_slot(copy, pid, test, sched, now_min)
        if sl.free:
            found.append(f"Si {text}, habría hueco libre en el plan (p. ej. {sl.free}).")
        elif sl.first:
            if not sl.complete:
                found.append(f"Si {text}, coincidiría la disponibilidad (p. ej. {sl.first}); no se han podido "
                             "revisar todos los huecos en el plan, así que no se sabe si alguno está libre.")
            elif sl.occupied_only:
                found.append(f"Si {text}, coincidiría la disponibilidad (p. ej. {sl.first}), pero esos huecos ya "
                             "están ocupados en el plan: habría que mover otras citas.")
            else:
                why_not = "; ".join(sorted({REASONS.get(c, c) for c in sl.blockers})) or "otras reglas"
                found.append(f"Si {text}, coincidiría la disponibilidad (p. ej. {sl.first}), pero las reglas del "
                             f"protocolo no lo permiten ({why_not}).")
    if not found:
        found.append("Ninguna relajación aislada basta: hacen falta varios cambios a la vez "
                     "(por ejemplo, coincidencia de participante, acompañante y equipo).")
    return found
