"""Qué relajar para que una prueba sin hueco pueda planificarse.

Para cada elemento que interviene (participante, acompañante, cada equipo, franja obligatoria, ventana del
participante) se imagina que no limita y se mira si aparecería algún hueco. Es un análisis de «una sola
causa»: si ninguna relajación aislada basta, lo dice.
"""
from __future__ import annotations

from .instance import Idx
from .replan import fmt_dt
from .schema import WEEKDAYS, Calendar, Instance
from .windows import start_domain

_OPEN = Calendar(weekly={d: ["00:00-24:00"] for d in WEEKDAYS})


def _first_slot(inst: Instance, pid: str, test: str) -> str | None:
    idx = Idx(inst)
    dom = start_domain(idx, idx.participants[pid], idx.tests[test])
    if dom.empty:
        return None
    day = min(dom.per_day)
    return fmt_dt(idx.to_dt(day * 1440 + dom.per_day[day][0][0]))


def suggestions(inst: Instance, pid: str, test: str) -> list[str]:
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

    found = []
    for text, apply in options:
        copy = inst.model_copy(deep=True)
        apply(copy)
        slot = _first_slot(copy, pid, test)
        if slot:
            found.append(f"Si {text}, habría hueco (p. ej. {slot}).")
    if not found:
        found.append("Ninguna relajación aislada basta: hacen falta varios cambios a la vez "
                     "(por ejemplo, coincidencia de participante, acompañante y equipo).")
    return found
