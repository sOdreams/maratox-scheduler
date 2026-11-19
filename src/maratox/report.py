"""Salidas de texto: agenda por participante y por recurso, tablas de métricas."""
from __future__ import annotations

from collections import defaultdict

from .instance import Idx
from .replan import fmt_dt
from .schema import Instance, Schedule


def agenda_by_participant(inst: Instance, sched: Schedule, only: str | None = None) -> str:
    idx = Idx(inst)
    per: dict[str, list] = defaultdict(list)
    for a in sched.appointments:
        per[a.participant].append(a)
    missing: dict[str, list] = defaultdict(list)
    for u in sched.unscheduled:
        missing[u.participant].append(u)
    out = []
    for p in inst.participants:
        if only and p.id != only:
            continue
        apps = sorted(per.get(p.id, []), key=lambda a: a.start)
        days = len({a.start.date() for a in apps})
        out.append(f"{p.id} · {idx.protocol_of(p).label} · perfil {p.profile} · {days} viaje(s)")
        for a in apps:
            t = idx.tests[a.test]
            extra = []
            if t.busy_before_min:
                extra.append(f"llegar {t.busy_before_min} min antes")
            if t.busy_after_min:
                extra.append(f"+{t.busy_after_min} min después")
            if t.requires_companion:
                extra.append("con acompañante")
            done = " [hecha]" if a.status == "done" else ""
            note = f"  ({'; '.join(extra)})" if extra else ""
            out.append(f"   {fmt_dt(a.start)}-{a.end:%H:%M}  {t.label}{done}{note}")
        for u in missing.get(p.id, []):
            out.append(f"   SIN PLANIFICAR  {idx.tests[u.test].label}: {u.reason}")
        out.append("")
    return "\n".join(out)


def agenda_by_resource(inst: Instance, sched: Schedule) -> str:
    idx = Idx(inst)
    per: dict[str, list] = defaultdict(list)
    for a in sched.appointments:
        for rid in a.resources:
            per[rid].append(a)
    out = []
    for r in inst.resources:
        apps = sorted(per.get(r.id, []), key=lambda a: a.start)
        out.append(f"{r.label} (capacidad {r.capacity}) · {len(apps)} citas")
        for a in apps:
            out.append(f"   {fmt_dt(a.start)}-{a.end:%H:%M}  {a.participant}  {idx.tests[a.test].label}")
        out.append("")
    return "\n".join(out)


def markdown_table(rows: list[dict], columns: list[tuple[str, str]]) -> str:
    head = "| " + " | ".join(label for _, label in columns) + " |"
    sep = "|" + "|".join("---" for _ in columns) + "|"
    body = ["| " + " | ".join(str(r.get(k, "")) for k, _ in columns) + " |" for r in rows]
    return "\n".join([head, sep, *body])
