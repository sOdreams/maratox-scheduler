"""Arranque en caliente: planificación secuencial participante a participante.

Cada participante se optimiza con un CP-SAT pequeño (solo sus pruebas), viendo
como ocupado lo que ya reservaron los anteriores. El resultado es un plan
factible y razonable en pocos segundos que se pasa como pista al modelo
completo, que luego mejora la coordinación entre participantes.

También da una referencia útil para el benchmark: el mínimo de viajes de cada
participante "si estuviera solo" (cota inferior del total de viajes).
"""
from __future__ import annotations

import time
from collections import defaultdict
from datetime import timedelta

from .instance import Idx
from .schema import MINUTES_PER_DAY, Calendar, DatedWindow, Instance, Schedule, Unscheduled, fmt_window


def _saturated(intervals: list[tuple[int, int]], capacity: int) -> list[tuple[int, int]]:
    """Tramos donde el número de reservas simultáneas alcanza la capacidad."""
    events = sorted([(s, 1) for s, _ in intervals] + [(e, -1) for _, e in intervals], key=lambda x: (x[0], x[1]))
    out, load, since = [], 0, None
    for when, delta in events:
        before = load
        load += delta
        if before < capacity <= load:
            since = when
        elif before >= capacity > load and since is not None:
            if when > since:
                out.append((since, when))
            since = None
    return out


def _block(cal: Calendar, spans: list[tuple[int, int]], start_date) -> Calendar:
    extra = []
    for s, e in spans:
        d = s // MINUTES_PER_DAY
        lo, hi = s - d * MINUTES_PER_DAY, min(e - d * MINUTES_PER_DAY, MINUTES_PER_DAY)
        if hi > lo:
            extra.append(DatedWindow(day=start_date + timedelta(days=d), window=fmt_window((lo, hi))))
    return cal.model_copy(update={"blocked": list(cal.blocked) + extra}) if extra else cal


def sequential(inst: Instance, time_per_participant: float = 1.0, workers: int = 4,
               deadline: float | None = None) -> Schedule:
    """Plan secuencial (orden: inicio de ventana, prioridad, id)."""
    from .cpsat import SolveOptions, solve  # import tardío para evitar ciclo

    t0 = time.perf_counter()
    idx = Idx(inst)
    res_book: dict[str, list[tuple[int, int]]] = defaultdict(list)
    comp_book: dict[str, list[tuple[int, int]]] = defaultdict(list)
    apps, uns = [], []
    order = sorted(inst.participants, key=lambda p: (p.release or inst.start_date, -p.priority, p.id))
    for p in order:
        if deadline is not None and time.perf_counter() > deadline:
            for tid in idx.tests_of(p.id):
                uns.append(Unscheduled(participant=p.id, test=tid, reason="Sin tiempo en el arranque en caliente."))
            continue
        resources = [r.model_copy(update={"calendar": _block(r.calendar, _saturated(res_book[r.id], r.capacity),
                                                             inst.start_date)})
                     if res_book[r.id] else r for r in inst.resources]
        companions = []
        if p.companion and p.companion in idx.companions:
            c = idx.companions[p.companion]
            companions = [c.model_copy(update={"calendar": _block(c.calendar, comp_book[c.id], inst.start_date)})
                          if comp_book[c.id] else c]
        sub = inst.model_copy(update={"resources": resources, "participants": [p], "companions": companions})
        s = solve(sub, SolveOptions(time_limit_s=time_per_participant, workers=workers), warm_start=False)
        apps.extend(s.appointments)
        uns.extend(s.unscheduled)
        for a in s.appointments:
            t = idx.tests[a.test]
            span = (idx.to_min(a.start), idx.to_min(a.end))
            for rid in t.resources:
                res_book[rid].append(span)
            if t.requires_companion and p.companion:
                comp_book[p.companion].append(span)
    apps.sort(key=lambda a: (a.start, a.participant))
    return Schedule(instance=inst.name, method="sequential", appointments=apps, unscheduled=uns,
                    meta={"method": "sequential", "time_s": round(time.perf_counter() - t0, 3)})


def solo_trip_lower_bound(inst: Instance, time_per_participant: float = 2.0, workers: int = 4) -> int:
    """Suma del mínimo de viajes de cada participante si no compitiera por recursos.

    Es una cota inferior del total de viajes *para la misma cobertura* solo si
    cada subproblema se resuelve al óptimo; se usa como referencia en el benchmark.
    """
    from .cpsat import SolveOptions, solve

    w = inst.weights.model_copy(update={"wait_per_min": 0, "completion_per_day": 0, "soft_multiplier": 0})
    total = 0
    for p in inst.participants:
        sub = inst.model_copy(update={"participants": [p], "weights": w})
        total += solve(sub, SolveOptions(time_limit_s=time_per_participant, workers=workers),
                       warm_start=False).meta.get("cost", {}).get("trips", 0)
    return total
