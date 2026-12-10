"""«¿Por qué esta cita aquí?»: compara la cita con otros inicios posibles usando el verificador como juez."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .instance import Idx
from .replan import fmt_dt
from .relax import suggestions
from .schema import MINUTES_PER_DAY, Instance, Schedule
from .verifier import verify
from .windows import start_domain


REASONS = {
    "relation": "rompe una regla entre pruebas (orden o plazo respecto a otra prueba)",
    "resource_capacity": "el equipo ya está ocupado por otro participante",
    "participant_overlap": "se solapa con otra prueba del mismo participante",
    "companion_overlap": "el acompañante ya está en otra prueba",
    "daily_load": "supera la carga máxima de minutos del día",
    "daily_invasive": "supera el máximo de pruebas invasivas del día",
    "visit_span": "alarga demasiado el tiempo en el hospital ese día",
    "participant_availability": "el participante no está disponible",
    "companion_availability": "el acompañante no está disponible",
    "resource_calendar": "el equipo no está abierto",
    "closed_date": "el hospital está cerrado",
    "start_window": "queda fuera de la franja obligatoria de inicio",
    "window": "queda fuera de la ventana del participante",
}


@dataclass
class Alternative:
    start_min: int
    blockers: list[str]      # reglas obligatorias que se romperían (vacío = también sería válido)
    extra_trips: int         # viajes de más (+) o de menos (-) para este participante
    soft_delta: int          # reglas blandas incumplidas de más (+) o de menos (-)


def _trips(sched: Schedule, pid: str) -> int:
    return len({a.start.date() for a in sched.appointments if a.participant == pid})


def alternatives(inst: Instance, sched: Schedule, pid: str, test: str, *, per_day_limit: int | None = None) -> list[Alternative]:
    """Prueba mover la cita a otros inicios y mira qué diría el verificador.

    Solo se consideran inicios dentro del dominio de la prueba (disponibilidad propia, del acompañante y de
    los recursos); lo que rompe el resto del plan (otro participante en el recurso, orden entre pruebas,
    carga diaria...) lo detecta el verificador.
    """
    idx = Idx(inst)
    p = idx.participants[pid]
    t = idx.tests[test]
    cur = next((a for a in sched.appointments if a.participant == pid and a.test == test), None)
    if cur is None:
        raise ValueError(f"«{pid}» no tiene «{test}» planificada.")
    base = verify(inst, sched)
    base_soft, base_trips = len(base.soft), _trips(sched, pid)
    if cur.status == "done":
        return []  # ya realizada: es historia, no se mueve
    # Tras una replanificación nada puede empezar antes de «ahora».
    now = sched.meta.get("now")
    dom = start_domain(idx, p, t, not_before_min=idx.to_min(datetime.fromisoformat(now)) if now else None)
    dur = (cur.end - cur.start)
    out: list[Alternative] = []
    for day, spans in sorted(dom.per_day.items()):
        taken = 0
        for lo, hi in spans:
            for m in range(lo, hi + 1, inst.slot_min):
                start = idx.to_dt(day * MINUTES_PER_DAY + m)
                if start == cur.start:
                    continue
                trial = sched.model_copy(deep=True)
                a = next(x for x in trial.appointments if x.participant == pid and x.test == test)
                a.start, a.end = start, start + dur
                rep = verify(inst, trial)
                out.append(Alternative(day * MINUTES_PER_DAY + m, sorted({v.code for v in rep.violations}),
                                       _trips(trial, pid) - base_trips, len(rep.soft) - base_soft))
                taken += 1
                if per_day_limit and taken >= per_day_limit:
                    break
            if per_day_limit and taken >= per_day_limit:
                break
    return out


def why(inst: Instance, sched: Schedule, pid: str, test: str, *, top: int = 3) -> str:
    idx = Idx(inst)
    if pid not in idx.participants or test not in idx.tests:
        raise ValueError(f"No existe el participante «{pid}» o la prueba «{test}».")
    cur = next((a for a in sched.appointments if a.participant == pid and a.test == test), None)
    label = idx.tests[test].label
    if cur is None:
        miss = next((u for u in sched.unscheduled if u.participant == pid and u.test == test), None)
        text = f"«{label}» de {pid} no está planificada: {miss.reason if miss else 'no forma parte del plan.'}\n"
        if miss and not miss.reason.startswith("Requiere"):
            text += "".join(f"  - {line}\n" for line in suggestions(inst, pid, test, sched))
        return text
    if cur.status == "done":
        return f"{label} de {pid}: {fmt_dt(cur.start)} (ya realizada; no se puede mover).\n"
    alts = alternatives(inst, sched, pid, test)
    valid = [a for a in alts if not a.blockers]
    blocked = [a for a in alts if a.blockers]
    out = [f"{label} de {pid}: {fmt_dt(cur.start)}"]
    # Mejora solo si no empeora nada: menos viajes a costa de más reglas blandas no cuenta.
    better = [a for a in valid if a.extra_trips <= 0 and a.soft_delta <= 0 and (a.extra_trips, a.soft_delta) != (0, 0)]
    if better:
        out.append("  Ojo: hay una alternativa válida que mejora el plan para este participante:")
        for a in sorted(better, key=lambda a: (a.extra_trips, a.soft_delta))[:top]:
            out.append(f"    - {fmt_dt(idx.to_dt(a.start_min))}: {a.extra_trips:+d} viaje(s), {a.soft_delta:+d} reglas blandas")
    else:
        out.append("  Ninguna otra hora válida mejora el plan para este participante (viajes y reglas blandas).")
    worse = [a for a in valid if a not in better]
    if worse:
        out.append(f"  También serían válidas otras {len(worse)} horas, pero no mejoran el plan.")
    if blocked:
        from collections import Counter
        why_not = Counter(code for a in blocked for code in a.blockers)
        out.append("  Otras horas posibles de la prueba se descartan por (nº de horas probadas):")
        for code, n in why_not.most_common(5):
            out.append(f"    - {REASONS.get(code, code)}: {n}")
    return "\n".join(out) + "\n"
