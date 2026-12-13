"""Imprevistos y replanificación estable.

Flujo: plan anterior + «ahora» + lista de eventos -> instancia actualizada ->
CP-SAT con coste por cambio (las citas ya realizadas se fijan) -> nuevo plan,
lista de cambios y lista de llamadas.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Annotated, Literal, Union

from pydantic import Field

from .cpsat import ReplanContext, SolveOptions, solve
from .instance import Idx
from .schema import MINUTES_PER_DAY, DatedWindow, Instance, Schedule, _Model

DAY_ABBR = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")


class ParticipantUnavailable(_Model):
    type: Literal["participant_unavailable"] = "participant_unavailable"
    participant: str
    dates: list[date]
    window: str | None = None  # None = todo el día


class CompanionUnavailable(_Model):
    type: Literal["companion_unavailable"] = "companion_unavailable"
    companion: str
    dates: list[date]
    window: str | None = None


class ResourceDown(_Model):
    type: Literal["resource_down"] = "resource_down"
    resource: str
    dates: list[date]
    window: str | None = None


class NoShow(_Model):
    """El participante no se presentó ese día: sus citas de ese día hay que rehacerlas."""

    type: Literal["no_show"] = "no_show"
    participant: str
    day: date


Event = Annotated[Union[ParticipantUnavailable, CompanionUnavailable, ResourceDown, NoShow],
                  Field(discriminator="type")]


class ReplanRequest(_Model):
    now: datetime
    events: list[Event] = Field(default_factory=list)
    frozen_hours: float = 48.0
    max_affected: int | None = None


@dataclass
class Change:
    participant: str
    test: str
    kind: Literal["moved_time", "moved_day", "new", "dropped"]
    old_start: datetime | None
    new_start: datetime | None


@dataclass
class ReplanResult:
    instance: Instance
    schedule: Schedule
    changes: list[Change]


def apply_events(inst: Instance, events: list) -> Instance:
    """Devuelve una copia de la instancia con los imprevistos aplicados a los calendarios."""
    new = inst.model_copy(deep=True)
    parts = {p.id: p for p in new.participants}
    comps = {c.id: c for c in new.companions}
    res = {r.id: r for r in new.resources}

    def target(kind: str, key: str, table: dict):
        if key not in table:
            raise ValueError(f"Evento {kind}: «{key}» no existe.")
        return table[key]

    for ev in events:
        if isinstance(ev, ParticipantUnavailable):
            cal = target(ev.type, ev.participant, parts).calendar
        elif isinstance(ev, CompanionUnavailable):
            cal = target(ev.type, ev.companion, comps).calendar
        elif isinstance(ev, ResourceDown):
            cal = target(ev.type, ev.resource, res).calendar
        elif isinstance(ev, NoShow):
            target(ev.type, ev.participant, parts).calendar.blocked.append(DatedWindow(day=ev.day))
            continue
        else:  # pragma: no cover
            raise TypeError(ev)
        cal.blocked.extend(DatedWindow(day=d, window=ev.window) for d in ev.dates)
    return new


def _same_day_groups(idx: Idx, pid: str, tests: set[str]) -> list[set[str]]:
    """Grupos de pruebas (de ``tests``) unidas por reglas obligatorias «el mismo día»."""
    p = idx.participants[pid]
    groups = [{t} for t in sorted(tests)]
    for r in idx.relations_of(p):
        if r.hard and r.kind == "same_day" and r.a in tests and r.b in tests:
            ga = next(g for g in groups if r.a in g)
            gb = next(g for g in groups if r.b in g)
            if ga is not gb:
                ga |= gb
                groups.remove(gb)
    return [g for g in groups if len(g) > 1]


def _done(previous: Schedule, idx: Idx, now_min: int, no_show: set) -> set[tuple[str, str]]:
    """Hecho = ya pasó o ya estaba registrado como hecho (un «ahora» antiguo no borra la historia);
    solo un «no se presentó» de ese día lo anula."""
    return {(a.participant, a.test) for a in previous.appointments
            if (idx.to_min(a.start) < now_min or a.status == "done")
            and (a.participant, a.start.date()) not in no_show}


def replan(inst: Instance, previous: Schedule, request: ReplanRequest,
           options: SolveOptions | None = None, stable: bool = True) -> ReplanResult:
    """``stable=False`` replanifica desde cero (sin coste por cambio); sirve de comparación."""
    new_inst = apply_events(inst, request.events)
    idx = Idx(new_inst)
    now_min = idx.to_min(request.now)
    no_show = {(ev.participant, ev.day) for ev in request.events if isinstance(ev, NoShow)}
    done = _done(previous, idx, now_min, no_show)
    ctx = ReplanContext(previous=previous, now=request.now, done=done,
                        frozen_hours=request.frozen_hours, max_affected=request.max_affected, stable=stable)
    sched = solve(new_inst, options, replan=ctx)
    sched.method = "replan"
    sched.meta["method"] = "replan"
    sched.meta["events"] = [ev.model_dump(mode="json") for ev in request.events]
    sched.meta["now"] = request.now.isoformat()
    return ReplanResult(new_inst, sched, diff_schedules(previous, sched, done))


def patch_replan(inst: Instance, previous: Schedule, request: ReplanRequest) -> ReplanResult:
    """Línea base «parche manual»: lo que hace un coordinador. Solo se mueven las citas que el
    imprevisto invalida (y las que dependen de ellas), cada una al primer hueco libre."""
    from .greedy import greedy
    from .verifier import verify

    new_inst = apply_events(inst, request.events)
    idx = Idx(new_inst)
    now_min = idx.to_min(request.now)
    no_show = {(ev.participant, ev.day) for ev in request.events if isinstance(ev, NoShow)}
    done = _done(previous, idx, now_min, no_show)
    broken = {(v.participant, v.test) for v in verify(new_inst, previous).violations if v.test}
    broken |= {(a.participant, a.test) for a in previous.appointments
               if (a.participant, a.start.date()) in no_show and (a.participant, a.test) not in done}
    broken -= done
    # Si se mueve una prueba, las que dependen de ella (precedencias obligatorias) se recolocan también.
    booked = {(a.participant, a.test) for a in previous.appointments}  # lo que estaba sin cita sigue así

    def closure(seed: set, with_same_day: bool) -> set:
        moved = set(seed)
        grew = True
        while grew:
            grew = False
            for p in new_inst.participants:
                for r in idx.relations_of(p):
                    if not r.hard:
                        continue
                    pairs = [(r.a, r.b)] if r.kind == "precedence" else \
                        [(r.a, r.b), (r.b, r.a)] if (r.kind == "same_day" and with_same_day) else []
                    for x, y in pairs:
                        if (p.id, x) in moved and (p.id, y) not in moved and (p.id, y) not in done \
                                and (p.id, y) in booked:
                            moved.add((p.id, y))
                            grew = True
        return moved

    def attempt(moved: set) -> Schedule:
        # Lo que ya pasó queda fijado como hecho (igual que en la replanificación estable).
        keep = [a.model_copy(update={"status": "done"}) if (a.participant, a.test) in done else a
                for a in previous.appointments if (a.participant, a.test) not in moved]
        # Solo se recoloca lo que el imprevisto rompe: lo que ya estaba sin planificar sigue igual
        # (si no, el parche daría citas nuevas a gente no afectada y habría llamadas de más).
        out = greedy(new_inst, keep=keep, not_before_min=now_min, only=moved)
        out.unscheduled += [u for u in previous.unscheduled if (u.participant, u.test) not in moved]
        return out

    # Primero se intenta dejar quietas las pruebas «el mismo día» que no están afectadas; si así se
    # pierde alguna cita, se prueba a moverlas juntas a otro día y se queda la opción que planifica más.
    sched = attempt(closure(broken, with_same_day=False))
    if sched.unscheduled:
        moved = closure(broken, with_same_day=True)
        together = attempt(moved)
        if len(together.appointments) > len(sched.appointments):
            sched = together
        # El primer hueco de cada prueba por separado puede separar a dos que deben ir el mismo día:
        # se prueba cada día solo para ese grupo «mismo día»; el resto de pruebas movidas del participante
        # (p. ej. una que debe ir días después) se coloca luego con su calendario normal.
        for pid in sorted({p for p, _ in moved}):
            mine = {t for q, t in moved if q == pid}
            for group in _same_day_groups(idx, pid, mine):
                if not any(u.participant == pid and u.test in group for u in sched.unscheduled):
                    continue
                rest = {(pid, t) for t in mine - group}
                base_keep = [a for a in sched.appointments if not (a.participant == pid and a.test in mine)]
                for day in range(max(0, now_min // MINUTES_PER_DAY), new_inst.horizon_days):
                    forced = new_inst.model_copy(deep=True)
                    next(x for x in forced.participants if x.id == pid).calendar.closed_dates += [
                        new_inst.start_date + timedelta(days=k) for k in range(new_inst.horizon_days) if k != day]
                    first = greedy(forced, keep=base_keep, not_before_min=now_min, only={(pid, t) for t in group})
                    if any(u.participant == pid for u in first.unscheduled):
                        continue
                    trial = greedy(new_inst, keep=first.appointments, not_before_min=now_min, only=rest)
                    trial.unscheduled = [u for u in sched.unscheduled
                                         if not (u.participant == pid and u.test in mine)] + trial.unscheduled
                    if len(trial.appointments) > len(sched.appointments) and verify(new_inst, trial).ok:
                        sched = trial
                        break
    sched.method = "patch"
    sched.meta["method"] = "patch"
    sched.meta["now"] = request.now.isoformat()
    sched.meta["replan"] = {"done_fixed": len(done)}
    # El parche no repara conflictos con citas ya realizadas (p. ej. falta una prueba previa a otra ya
    # hecha). Si el resultado no pasa el verificador, se marca como fallido y no se publica.
    rep = verify(new_inst, sched)
    if not rep.ok:
        sched.meta["failed"] = True
        sched.meta.setdefault("warnings", []).append(
            "El parche no puede resolver este imprevisto sin incumplir reglas obligatorias "
            f"({rep.violations[0]}). Hace falta resolverlo a mano o con la replanificación completa.")
    return ReplanResult(new_inst, sched, diff_schedules(previous, sched, done))


def diff_schedules(prev: Schedule, new: Schedule, done: set[tuple[str, str]] | frozenset = frozenset()) -> list[Change]:
    old = {(a.participant, a.test): a for a in prev.appointments}
    cur = {(a.participant, a.test): a for a in new.appointments}
    changes: list[Change] = []
    for key in sorted(set(old) | set(cur)):
        if key in done:
            continue
        o, c = old.get(key), cur.get(key)
        if o and c:
            if o.start == c.start:
                continue
            kind = "moved_time" if o.start.date() == c.start.date() else "moved_day"
        elif c:
            kind = "new"
        else:
            kind = "dropped"
        changes.append(Change(key[0], key[1], kind, o.start if o else None, c.start if c else None))
    return changes


def fmt_dt(dt: datetime | None) -> str:
    return "—" if dt is None else f"{DAY_ABBR[dt.weekday()]} {dt:%d/%m %H:%M}"


def call_list(inst: Instance, changes: list[Change]) -> list[str]:
    """Una entrada por participante afectado, lista para llamar."""
    idx = Idx(inst)
    by_p: dict[str, list[Change]] = defaultdict(list)
    for ch in changes:
        by_p[ch.participant].append(ch)
    lines = []
    for pid in sorted(by_p):
        p = idx.participants[pid]
        who = f"{pid}" + (f" (acompañante {p.companion})" if p.companion else "")
        items = []
        for ch in sorted(by_p[pid], key=lambda c: c.new_start or c.old_start or datetime.min):
            name = idx.tests[ch.test].label
            if ch.kind == "dropped":
                items.append(f"    - {name}: se anula la cita del {fmt_dt(ch.old_start)} (no hay hueco; ver motivo)")
            elif ch.kind == "new":
                items.append(f"    - {name}: nueva cita {fmt_dt(ch.new_start)}")
            else:
                items.append(f"    - {name}: {fmt_dt(ch.old_start)} -> {fmt_dt(ch.new_start)}")
        lines.append(f"{who}\n" + "\n".join(items))
    return lines
