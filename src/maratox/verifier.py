"""Verificador independiente y métricas.

Comprueba un :class:`Schedule` contra la especificación de la instancia sin usar
nada del modelo CP-SAT (solo el esquema y los calendarios). Es el juez único:
las métricas de todos los métodos (CP-SAT, greedy, planificación manual) se
calculan aquí, con el mismo criterio.

Las citas con ``status="done"`` son historia: no se les exige disponibilidad,
pero sí cuentan para capacidad, solapes y reglas.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass, field

from .instance import Idx
from .intervals import contained
from .schema import MINUTES_PER_DAY, Appointment, Instance, Schedule, parse_window


@dataclass
class Violation:
    code: str
    message: str
    participant: str | None = None
    test: str | None = None
    weight: int = 0

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"


@dataclass
class Report:
    violations: list[Violation] = field(default_factory=list)
    soft: list[Violation] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.violations


def _pctl(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = min(len(s) - 1, max(0, round(q * (len(s) - 1))))
    return float(s[k])


def verify(inst: Instance, sched: Schedule, *, light: bool = False, idx: Idx | None = None) -> Report:
    """``light`` omite la cobertura y las métricas (para sondear muchos huecos de una cita);
    ``idx`` permite reutilizar los índices de la instancia entre llamadas."""
    idx = idx or Idx(inst)
    rep = Report()
    bad = rep.violations.append
    start_date = inst.start_date

    def tmin(dt) -> int:
        return idx.to_min(dt)

    # --- citas individuales ------------------------------------------------
    by_key: dict[tuple[str, str], Appointment] = {}
    valid: list[Appointment] = []
    for a in sched.appointments:
        key = (a.participant, a.test)
        p, t = idx.participants.get(a.participant), idx.tests.get(a.test)
        if p is None or t is None:
            bad(Violation("unknown", f"Cita con participante o prueba desconocidos: {key}", *key))
            continue
        if a.test not in idx.tests_of(p.id):
            bad(Violation("not_required", f"«{a.test}» no forma parte del circuito de «{p.id}».", *key))
            continue
        if key in by_key:
            bad(Violation("duplicate", f"«{p.id}» tiene «{a.test}» planificada dos veces.", *key))
            continue
        by_key[key] = a
        valid.append(a)

        s, e = tmin(a.start), tmin(a.end)
        dur = idx.duration(p, t)
        if e - s != dur:
            bad(Violation("duration", f"{key}: dura {e - s} min y debería durar {dur}.", *key))
        if a.start.date() != a.end.date():
            bad(Violation("midnight", f"{key}: cruza la medianoche.", *key))
        di = (a.start.date() - start_date).days
        if not 0 <= di < inst.horizon_days:
            bad(Violation("horizon", f"{key}: fuera del horizonte de planificación.", *key))
        if sorted(a.resources) != sorted(t.resources):
            bad(Violation("resources", f"{key}: usa {a.resources} y la prueba requiere {t.resources}.", *key))
        if a.status == "done":
            continue

        d = a.start.date()
        cs, ce = s - di * MINUTES_PER_DAY, e - di * MINUTES_PER_DAY
        if d in idx.closed:
            bad(Violation("closed_date", f"{key}: el {d} es festivo/cerrado.", *key))
        if p.release and d < p.release:
            bad(Violation("window", f"{key}: antes del inicio de la ventana de «{p.id}» ({p.release}).", *key))
        if p.deadline and d > p.deadline:
            bad(Violation("window", f"{key}: después de la fecha límite de «{p.id}» ({p.deadline}).", *key))
        if not contained(cs - t.busy_before_min, ce + t.busy_after_min, p.calendar.windows_on(d)):
            bad(Violation("participant_availability", f"{key}: «{p.id}» no está disponible "
                          f"{a.start:%d/%m %H:%M} (incluido el tiempo ocupado antes/después).", *key))
        if t.requires_companion:
            comp = idx.companions.get(p.companion) if p.companion else None
            if comp is None:
                bad(Violation("companion_missing", f"{key}: requiere acompañante y no hay.", *key))
            elif not contained(cs, ce, comp.calendar.windows_on(d)):
                bad(Violation("companion_availability", f"{key}: el acompañante «{comp.id}» no está "
                              f"disponible {a.start:%d/%m %H:%M}.", *key))
        for rid in t.resources:
            res = idx.resources.get(rid)
            if res and not contained(cs, ce, res.calendar.windows_on(d)):
                bad(Violation("resource_calendar", f"{key}: «{res.label}» no está abierto "
                              f"{a.start:%d/%m %H:%M}.", *key))
        if t.start_window:
            ws, we = parse_window(t.start_window)
            if not ws <= cs <= we:
                bad(Violation("start_window", f"{key}: debe empezar entre {t.start_window}.", *key))
        if t.preferred_start_window and t.preferred_weight:
            ws, we = parse_window(t.preferred_start_window)
            if not ws <= cs <= we:
                rep.soft.append(Violation("preferred_window", f"{key}: fuera de la franja preferida "
                                          f"{t.preferred_start_window}.", *key, weight=t.preferred_weight))

    # --- solapes del participante (con traslado) ---------------------------
    per_p: dict[str, list[Appointment]] = defaultdict(list)
    for a in valid:
        per_p[a.participant].append(a)

    def busy(a: Appointment) -> tuple[int, int]:
        t = idx.tests[a.test]
        return tmin(a.start) - t.busy_before_min, tmin(a.end) + t.busy_after_min

    for pid, apps in per_p.items():
        buffer = idx.protocol_of(idx.participants[pid]).buffer_min
        prev_end, prev_test = None, None
        for a in sorted(apps, key=lambda x: busy(x)[0]):
            bs, be = busy(a)
            if prev_end is not None and bs < prev_end:
                bad(Violation("participant_overlap", f"«{pid}»: «{a.test}» se solapa con «{prev_test}» "
                              f"(o no deja {buffer} min de traslado).", pid, a.test))
            if prev_end is None or be + buffer > prev_end:
                prev_end, prev_test = be + buffer, a.test

    # --- acompañante compartido -------------------------------------------
    per_c: dict[str, list[Appointment]] = defaultdict(list)
    for a in valid:
        p = idx.participants[a.participant]
        if idx.tests[a.test].requires_companion and p.companion:
            per_c[p.companion].append(a)
    for cid, apps in per_c.items():
        apps = sorted(apps, key=lambda x: x.start)
        for x, y in zip(apps, apps[1:]):
            if y.start < x.end:
                bad(Violation("companion_overlap", f"El acompañante «{cid}» estaría en dos citas a la vez "
                              f"({x.participant}/{x.test} y {y.participant}/{y.test}).", y.participant, y.test))

    # --- capacidad de recursos ----------------------------------------------
    per_r: dict[str, list[tuple[int, int, Appointment]]] = defaultdict(list)
    for a in valid:
        for rid in idx.tests[a.test].resources:
            per_r[rid].append((tmin(a.start), tmin(a.end), a))
    for rid, items in per_r.items():
        cap = idx.resources[rid].capacity if rid in idx.resources else 1
        events = sorted([(s, 1, a) for s, _, a in items] + [(e, -1, a) for _, e, a in items],
                        key=lambda x: (x[0], x[1]))
        load = 0
        for when, delta, a in events:
            load += delta
            if load > cap:
                bad(Violation("resource_capacity", f"«{idx.resources[rid].label}» supera su capacidad ({cap}) "
                              f"en {idx.to_dt(when):%d/%m %H:%M}.", a.participant, a.test))

    # --- reglas entre pruebas ----------------------------------------------
    for p in inst.participants:
        for rel in idx.relations_of(p):
            A, B = by_key.get((p.id, rel.a)), by_key.get((p.id, rel.b))
            problems: list[str] = []
            if rel.kind == "precedence" and rel.requires and B and not A:
                problems.append(f"«{rel.b}» planificada sin su requisito «{rel.a}»")
            if A and B:
                da, db = A.start.date(), B.start.date()
                gap = tmin(B.start) - tmin(A.end)
                if rel.kind == "precedence":
                    if gap < (rel.min_gap_min or 0):
                        problems.append(f"«{rel.b}» empieza {gap} min después del fin de «{rel.a}» "
                                        f"(mínimo {rel.min_gap_min or 0})")
                    if rel.max_gap_min is not None and gap > rel.max_gap_min:
                        problems.append(f"«{rel.b}» empieza {gap} min después de «{rel.a}» (máximo {rel.max_gap_min})")
                    ddays = (db - da).days
                    if rel.min_days is not None and ddays < rel.min_days:
                        problems.append(f"{ddays} días entre «{rel.a}» y «{rel.b}» (mínimo {rel.min_days})")
                    if rel.max_days is not None and ddays > rel.max_days:
                        problems.append(f"{ddays} días entre «{rel.a}» y «{rel.b}» (máximo {rel.max_days})")
                elif rel.kind == "same_day" and da != db:
                    problems.append(f"«{rel.a}» y «{rel.b}» deberían ser el mismo día")
                elif rel.kind == "different_day" and da == db:
                    problems.append(f"«{rel.a}» y «{rel.b}» no pueden ser el mismo día")
            for msg in problems:
                v = Violation("relation", f"«{p.id}»: {msg}.", p.id, rel.b, weight=rel.weight)
                (bad if rel.hard else rep.soft.append)(v)

    # --- límites diarios ------------------------------------------------------
    trips: dict[str, set] = defaultdict(set)
    spans, waits = [], []
    for pid, apps in per_p.items():
        proto = idx.protocol_of(idx.participants[pid])
        by_day: dict = defaultdict(list)
        for a in apps:
            by_day[a.start.date()].append(a)
        for d, items in by_day.items():
            trips[pid].add(d)
            load = sum(tmin(a.end) - tmin(a.start) for a in items)
            invasive = sum(1 for a in items if idx.tests[a.test].invasive)
            b = [busy(a) for a in items]
            span = max(e for _, e in b) - min(s for s, _ in b)
            active = sum(e - s for s, e in b)
            spans.append(span)
            waits.append(max(0, span - active))
            if all(a.status == "done" for a in items):
                continue
            if proto.max_daily_minutes is not None and load > proto.max_daily_minutes:
                bad(Violation("daily_load", f"«{pid}» tiene {load} min de pruebas el {d:%d/%m} "
                              f"(máximo {proto.max_daily_minutes}).", pid))
            if proto.max_invasive_per_day is not None and invasive > proto.max_invasive_per_day:
                bad(Violation("daily_invasive", f"«{pid}» tiene {invasive} pruebas invasivas el {d:%d/%m}.", pid))
            if proto.max_visit_span_min is not None and span > proto.max_visit_span_min:
                bad(Violation("visit_span", f"«{pid}» pasaría {span} min en el hospital el {d:%d/%m} "
                              f"(máximo {proto.max_visit_span_min}).", pid))

    if light:
        return rep

    # --- cobertura ------------------------------------------------------------
    required = {(p.id, t) for p in inst.participants for t in idx.tests_of(p.id)}
    justified = {(u.participant, u.test) for u in sched.unscheduled}
    for key in sorted(required - set(by_key) - justified):
        bad(Violation("missing", f"{key} no está planificada ni justificada.", *key))

    rep.metrics = _metrics(inst, idx, by_key, required, trips, spans, waits, rep)
    return rep


def _metrics(inst, idx: Idx, by_key, required, trips, spans, waits, rep: Report) -> dict:
    scheduled = required & set(by_key)
    complete, days_to_complete = [], []
    for p in inst.participants:
        tests = idx.tests_of(p.id)
        if tests and all((p.id, t) in by_key for t in tests):
            complete.append(p.id)
            last = max(by_key[(p.id, t)].start.date() for t in tests)
            days_to_complete.append((last - (p.release or inst.start_date)).days)
    trip_counts = [len(trips.get(p.id, ())) for p in inst.participants if idx.tests_of(p.id)]

    # Equidad: % de participantes completos según su disponibilidad
    avail = {}
    for p in inst.participants:
        lo, hi = idx.day_range(p)
        avail[p.id] = sum(e - s for di in range(lo, hi + 1) if idx.dates[di] not in idx.closed
                          for s, e in p.calendar.windows_on(idx.dates[di]))
    ranked = sorted(inst.participants, key=lambda p: avail[p.id])
    third = max(1, len(ranked) // 3)
    low, high = ranked[:third], ranked[-third:]
    done_set = set(complete)

    # Ocupación de recursos
    util = {}
    for r in inst.resources:
        open_min = sum(e - s for d in idx.dates if d not in idx.closed for s, e in r.calendar.windows_on(d))
        used = sum(idx.to_min(a.end) - idx.to_min(a.start) for a in by_key.values()
                   if r.id in idx.tests[a.test].resources)
        util[r.id] = round(100 * used / (open_min * r.capacity), 1) if open_min else 0.0

    return {
        "tasks": len(required),
        "scheduled": len(scheduled),
        "pct_scheduled": round(100 * len(scheduled) / len(required), 1) if required else 100.0,
        "participants": len(inst.participants),
        "pct_complete": round(100 * len(complete) / len(inst.participants), 1) if inst.participants else 100.0,
        "trips_mean": round(statistics.mean(trip_counts), 2) if trip_counts else 0.0,
        "trips_max": max(trip_counts, default=0),
        "span_mean": round(statistics.mean(spans), 1) if spans else 0.0,
        "span_p90": _pctl(spans, 0.9),
        "wait_mean": round(statistics.mean(waits), 1) if waits else 0.0,
        "wait_p90": _pctl(waits, 0.9),
        "days_to_complete_mean": round(statistics.mean(days_to_complete), 1) if days_to_complete else 0.0,
        "days_to_complete_p90": _pctl(days_to_complete, 0.9),
        "soft_violations": len(rep.soft),
        "soft_cost": sum(v.weight for v in rep.soft),
        "hard_violations": len(rep.violations),
        "pct_complete_low_availability": round(100 * sum(p.id in done_set for p in low) / len(low), 1) if low else 0.0,
        "pct_complete_high_availability": round(100 * sum(p.id in done_set for p in high) / len(high), 1) if high else 0.0,
        "resource_utilization_pct": util,
        "bottleneck_utilization_pct": max(util.values(), default=0.0),
    }
