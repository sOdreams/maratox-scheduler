"""Línea base ingenua: "coordinador con agenda", primer hueco libre.

Simula cómo se planifica a mano: participantes por orden de llegada y, para
cada uno, sus pruebas en orden de protocolo, cada una en el primer hueco que
cumpla las reglas obligatorias con lo ya reservado. Ignora preferencias y no
intenta agrupar viajes. Sirve para medir cuánto aporta la optimización.
"""
from __future__ import annotations

import time
from collections import defaultdict

from .instance import Idx
from .schema import MINUTES_PER_DAY, Appointment, Instance, Schedule, Unscheduled
from .windows import start_domain

_SKIP_DAY = -1


def _topo(tests: list[str], rels) -> list[str]:
    order = {t: i for i, t in enumerate(tests)}
    preds: dict[str, set[str]] = {t: set() for t in tests}
    for r in rels:
        if r.kind == "precedence":
            preds[r.b].add(r.a)
    out: list[str] = []
    ready = sorted((t for t in tests if not preds[t]), key=order.get)
    while ready:
        u = ready.pop(0)
        out.append(u)
        for v in tests:
            if u in preds[v]:
                preds[v].discard(u)
                if not preds[v] and v not in out and v not in ready:
                    ready.append(v)
                    ready.sort(key=order.get)
    return out + [t for t in tests if t not in out]


def _peak(intervals: list[tuple[int, int]], s: int, e: int) -> int:
    """Máximo de citas simultáneas dentro de [s, e) (no basta con contar las que se cruzan)."""
    marks = sorted([(max(a, s), 1) for a, b in intervals] + [(min(b, e), -1) for a, b in intervals],
                   key=lambda x: (x[0], x[1]))
    cur = peak = 0
    for _, d in marks:
        cur += d
        peak = max(peak, cur)
    return peak


def greedy(inst: Instance, keep: list[Appointment] | None = None, not_before_min: int | None = None,
           only: set[tuple[str, str]] | None = None) -> Schedule:
    """Primer hueco libre. ``keep`` son citas que se mantienen tal cual (replanificación por parche)
    y ``not_before_min`` impide colocar nada antes de «ahora». Con ``only`` se colocan solo esas
    (participante, prueba); el resto se deja como está."""
    t0 = time.perf_counter()
    idx = Idx(inst)
    slot = inst.slot_min
    res_book: dict[str, list[tuple[int, int]]] = defaultdict(list)
    part_book: dict[str, list[tuple[int, int]]] = defaultdict(list)  # incluye traslado al final
    comp_book: dict[str, list[tuple[int, int]]] = defaultdict(list)
    apps: list[Appointment] = list(keep or [])
    uns: list[Unscheduled] = []
    kept: dict[str, list[Appointment]] = defaultdict(list)
    for a in apps:
        kept[a.participant].append(a)
        for rid in a.resources:
            res_book[rid].append((idx.to_min(a.start), idx.to_min(a.end)))
        p_ = idx.participants[a.participant]
        if idx.tests[a.test].requires_companion and p_.companion:
            comp_book[p_.companion].append((idx.to_min(a.start), idx.to_min(a.end)))

    for p in sorted(inst.participants, key=lambda x: (x.release or inst.start_date, x.id)):
        proto = idx.protocol_of(p)
        rels = [r for r in idx.relations_of(p) if r.hard]
        placed: dict[str, tuple[int, int]] = {}
        day_load: dict[int, int] = defaultdict(int)
        day_inv: dict[int, int] = defaultdict(int)
        day_span: dict[int, tuple[int, int]] = {}
        for a in kept.get(p.id, []):
            kt = idx.tests[a.test]
            ks, ke = idx.to_min(a.start), idx.to_min(a.end)
            kday = ks // MINUTES_PER_DAY
            placed[a.test] = (ks, ke)
            part_book[p.id].append((ks - kt.busy_before_min, ke + kt.busy_after_min + proto.buffer_min))
            day_load[kday] += ke - ks
            day_inv[kday] += int(kt.invasive)
            f, l = day_span.get(kday, (ks - kt.busy_before_min, ke + kt.busy_after_min))
            day_span[kday] = (min(f, ks - kt.busy_before_min), max(l, ke + kt.busy_after_min))

        for tid in _topo(idx.tests_of(p.id), rels):
            if tid in placed or (only is not None and (p.id, tid) not in only):
                continue
            t = idx.tests[tid]
            missing = [r.a for r in rels if r.kind == "precedence" and r.requires and r.b == tid and r.a not in placed]
            if missing:
                uns.append(Unscheduled(participant=p.id, test=tid,
                                       reason=f"Requiere «{idx.tests[missing[0]].label}», que no se ha podido planificar."))
                continue
            # «Ahora» limita la llegada del participante, no solo el inicio de la prueba.
            dom = start_domain(idx, p, t, not_before_min=None if not_before_min is None
                               else not_before_min + t.busy_before_min)
            if dom.empty:
                uns.append(Unscheduled(participant=p.id, test=tid, reason=dom.reason or "Sin hueco."))
                continue
            dur = idx.duration(p, t)
            before, after = t.busy_before_min, t.busy_after_min

            lb, ub = 0, 10**9
            day_lb, day_ub = 0, inst.horizon_days - 1
            fixed_days: set[int] | None = None
            banned: set[int] = set()
            for r in rels:
                other = r.a if r.b == tid else r.b if r.a == tid else None
                if other is None or other not in placed:
                    continue
                os_, oe = placed[other]
                oday = os_ // MINUTES_PER_DAY
                if r.kind == "precedence" and r.b == tid:
                    lb = max(lb, oe + (r.min_gap_min or 0))
                    if r.max_gap_min is not None:
                        ub = min(ub, oe + r.max_gap_min)
                    if r.min_days is not None:
                        day_lb = max(day_lb, oday + r.min_days)
                    if r.max_days is not None:
                        day_ub = min(day_ub, oday + r.max_days)
                elif r.kind == "precedence" and r.a == tid:
                    # La sucesora ya está fijada (cita conservada en un parche): esta debe ir antes.
                    ub = min(ub, os_ - (r.min_gap_min or 0) - dur)
                    if r.max_gap_min is not None:
                        lb = max(lb, os_ - r.max_gap_min - dur)
                    if r.min_days is not None:
                        day_ub = min(day_ub, oday - r.min_days)
                    if r.max_days is not None:
                        day_lb = max(day_lb, oday - r.max_days)
                elif r.kind == "same_day":
                    fixed_days = {oday} if fixed_days is None else fixed_days & {oday}
                elif r.kind == "different_day":
                    banned.add(oday)

            def conflict(s: int, e: int, day: int) -> int | None:
                """None si cabe; si no, el siguiente inicio a probar (o _SKIP_DAY)."""
                if s < lb:
                    return lb
                bs, be = s - before, e + after
                for os_, oe in part_book[p.id]:
                    if bs < oe and os_ < be + proto.buffer_min:
                        return oe + before
                for rid in t.resources:
                    cap = idx.resources[rid].capacity
                    over = [(os_, oe) for os_, oe in res_book[rid] if s < oe and os_ < e]
                    if len(over) >= cap and _peak(over, s, e) >= cap:
                        return min(oe for _, oe in over)
                if t.requires_companion and p.companion:
                    for os_, oe in comp_book[p.companion]:
                        if s < oe and os_ < e:
                            return oe
                if proto.max_daily_minutes is not None and day_load[day] + dur > proto.max_daily_minutes:
                    return _SKIP_DAY
                if (proto.max_invasive_per_day is not None and t.invasive
                        and day_inv[day] + 1 > proto.max_invasive_per_day):
                    return _SKIP_DAY
                if proto.max_visit_span_min is not None and day in day_span:
                    f, l = day_span[day]
                    if max(l, be) - min(f, bs) > proto.max_visit_span_min:
                        if bs < f:
                            # Demasiado pronto: más tarde puede caber; se salta al primer inicio que entra.
                            return max(s + slot, l - proto.max_visit_span_min + before)
                        return _SKIP_DAY
                return None

            found = None
            for day in sorted(dom.per_day):
                if day < day_lb or day > day_ub or day in banned or (fixed_days is not None and day not in fixed_days):
                    continue
                base = day * MINUTES_PER_DAY
                skip_day = False
                for lo, hi in dom.per_day[day]:
                    s = base + lo
                    while s <= base + hi and s <= ub:
                        nxt = conflict(s, s + dur, day)
                        if nxt is None:
                            found = s
                            break
                        if nxt == _SKIP_DAY:
                            skip_day = True
                            break
                        s = max(s + slot, -(-nxt // slot) * slot)
                    if found is not None or skip_day:
                        break
                if found is not None:
                    break

            if found is None:
                uns.append(Unscheduled(participant=p.id, test=tid,
                                       reason="Sin hueco libre compatible (planificación por primer hueco)."))
                continue
            s, e, day = found, found + dur, found // MINUTES_PER_DAY
            placed[tid] = (s, e)
            for rid in t.resources:
                res_book[rid].append((s, e))
            part_book[p.id].append((s - before, e + after + proto.buffer_min))
            if t.requires_companion and p.companion:
                comp_book[p.companion].append((s, e))
            day_load[day] += dur
            day_inv[day] += int(t.invasive)
            f, l = day_span.get(day, (s - before, e + after))
            day_span[day] = (min(f, s - before), max(l, e + after))
            apps.append(Appointment(participant=p.id, test=tid, start=idx.to_dt(s), end=idx.to_dt(e),
                                    resources=list(t.resources)))

    apps.sort(key=lambda a: (a.start, a.participant))
    return Schedule(instance=inst.name, method="greedy", appointments=apps, unscheduled=uns,
                    meta={"method": "greedy", "time_s": round(time.perf_counter() - t0, 3)})
