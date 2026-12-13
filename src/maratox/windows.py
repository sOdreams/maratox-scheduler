"""Huecos posibles de inicio para cada (participante, prueba).

Antes de tocar el solver se calcula, para cada día, el conjunto de minutos en
que la prueba podría empezar si estuviera sola: disponibilidad del participante
(incluido el tiempo ocupado antes/después), de su acompañante, calendario de
cada recurso, franja obligatoria de inicio y ventana del participante.

Ese conjunto se usa como *dominio* de la variable de inicio en CP-SAT (mucho más
eficiente que imponerlo con restricciones) y, si sale vacío, permite explicar
por qué la prueba no se puede planificar sin llamar al solver.
"""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field

from .instance import Idx
from .intervals import Span, align_closed, intersect_closed, starts_within
from .schema import MINUTES_PER_DAY, Participant, TestType, parse_window


@dataclass
class StartDomain:
    """Minutos de inicio permitidos por día (cerrados, minuto del día, alineados al slot)."""

    per_day: dict[int, list[Span]] = field(default_factory=dict)
    reason: str | None = None

    @property
    def empty(self) -> bool:
        return not self.per_day


def _fmt_day(idx: Idx, di: int) -> str:
    d = idx.inst.start_date.fromordinal(idx.inst.start_date.toordinal() + di)
    return d.strftime("%d/%m")


def start_domain(idx: Idx, p: Participant, t: TestType, *, not_before_min: int | None = None) -> StartDomain:
    """Calcula el dominio de inicio. ``not_before_min`` (minutos desde el inicio
    del horizonte) se usa al replanificar: nada puede empezar antes de «ahora»."""
    dur = idx.duration(p, t)
    before, after = t.busy_before_min, t.busy_after_min
    first, last = idx.day_range(p)
    proto = idx.protocol_of(p)

    if t.requires_companion and not p.companion:
        return StartDomain(reason=f"«{t.label}» requiere acompañante y «{p.id}» no tiene ninguno asignado.")
    if proto.max_daily_minutes is not None and dur > proto.max_daily_minutes:
        return StartDomain(reason=f"«{t.label}» dura {dur} min para «{p.id}», más que la carga máxima "
                                  f"diaria del protocolo ({proto.max_daily_minutes} min).")
    if proto.max_visit_span_min is not None and before + dur + after > proto.max_visit_span_min:
        return StartDomain(reason=f"«{t.label}» ocupa {before + dur + after} min, más que el tiempo máximo "
                                  f"en el hospital por día ({proto.max_visit_span_min} min).")

    comp = idx.companions.get(p.companion) if (t.requires_companion and p.companion) else None
    names = ["participant"] + (["companion"] if comp else []) + [f"res:{r}" for r in t.resources]
    if t.start_window:
        names.append("start_window")
    if not_before_min is not None:
        names.append("now")
    reached = [False] * len(names)

    def layers(di: int) -> Iterator[list[Span]]:
        d = idx.dates[di]
        yield starts_within(p.calendar.windows_on(d), before, dur + after)
        if comp:
            yield starts_within(comp.calendar.windows_on(d), 0, dur)
        for rid in t.resources:
            yield starts_within(idx.resources[rid].calendar.windows_on(d), 0, dur)
        if t.start_window:
            ws, we = parse_window(t.start_window)
            yield [(ws, we)]
        if not_before_min is not None:
            lo = not_before_min - di * MINUTES_PER_DAY
            yield [(max(lo, 0), MINUTES_PER_DAY)] if lo < MINUTES_PER_DAY else []

    per_day: dict[int, list[Span]] = {}
    any_day = False
    for di in range(first, last + 1):
        if idx.dates[di] in idx.closed:
            continue
        any_day = True
        cur: list[Span] | None = None
        for k, spans in enumerate(layers(di)):
            cur = spans if cur is None else intersect_closed(cur, spans)
            if not cur:
                break
            reached[k] = True
        if cur:
            aligned = align_closed(cur, idx.slot)
            if aligned:
                per_day[di] = aligned

    if per_day:
        return StartDomain(per_day)

    # --- explicación: primera capa que vacía el conjunto en todos los días ---
    if not any_day:
        if first > last:
            return StartDomain(reason=f"La ventana de «{p.id}» queda fuera del horizonte de planificación.")
        return StartDomain(reason=f"La ventana de «{p.id}» ({_fmt_day(idx, first)}–{_fmt_day(idx, last)}) "
                                  "no tiene ningún día hábil.")
    k = next((i for i, ok in enumerate(reached) if not ok), len(names) - 1)
    name = names[k]
    need = before + dur + after
    with_comp = " y de su acompañante" if comp else ""
    if name == "participant":
        msg = (f"«{p.id}» no tiene ninguna franja libre de {need} min entre el "
               f"{_fmt_day(idx, first)} y el {_fmt_day(idx, last)} para «{t.label}».")
    elif name == "companion":
        msg = (f"La disponibilidad de «{p.id}» y la de su acompañante «{comp.id}» no coinciden "  # type: ignore[union-attr]
               f"en ninguna franja de {dur} min para «{t.label}».")
    elif name.startswith("res:"):
        res = idx.resources[name[4:]]
        msg = (f"Ningún horario de «{res.label}» coincide con la disponibilidad de «{p.id}»{with_comp} "
               f"para «{t.label}» ({_fmt_day(idx, first)}–{_fmt_day(idx, last)}).")
    elif name == "start_window":
        msg = (f"«{t.label}» debe empezar en la franja {t.start_window} y ese horario no es compatible "
               f"con la disponibilidad de «{p.id}»{with_comp} y de los recursos.")
    else:
        msg = f"Ya no queda ningún hueco posible para «{t.label}» antes de que cierre la ventana de «{p.id}»."
    return StartDomain(reason=msg)
