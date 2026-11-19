"""Índices sobre una instancia, validación legible y lectura/escritura."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal, TypeVar

import yaml
from pydantic import BaseModel, ValidationError

from .schema import MINUTES_PER_DAY, Instance, Participant, Protocol, Relation, Schedule, TestType


class Idx:
    """Accesos rápidos y conversiones de tiempo sobre una :class:`Instance`."""

    def __init__(self, inst: Instance):
        self.inst = inst
        self.resources = {r.id: r for r in inst.resources}
        self.tests = {t.id: t for t in inst.tests}
        self.protocols = {p.id: p for p in inst.protocols}
        self.profiles = {p.id: p for p in inst.profiles}
        self.companions = {c.id: c for c in inst.companions}
        self.participants = {p.id: p for p in inst.participants}
        self.slot = inst.slot_min
        self.day_slots = MINUTES_PER_DAY // inst.slot_min
        self.closed = set(inst.closed_dates)
        self.dates = [inst.start_date + timedelta(days=i) for i in range(inst.horizon_days)]
        self._tests_of = {
            p.id: list(p.tests if p.tests is not None else self.protocols[p.protocol].tests)
            for p in inst.participants
        }

    # --- participantes -------------------------------------------------
    def tests_of(self, pid: str) -> list[str]:
        return self._tests_of[pid]

    def protocol_of(self, p: Participant) -> Protocol:
        return self.protocols[p.protocol]

    def relations_of(self, p: Participant) -> list[Relation]:
        tests = set(self._tests_of[p.id])
        return [r for r in self.protocol_of(p).relations if r.a in tests and r.b in tests]

    def multiplier(self, p: Participant) -> float:
        prof = self.profiles.get(p.profile)
        return prof.duration_multiplier if prof else 1.0

    def duration(self, p: Participant, t: TestType) -> int:
        """Duración efectiva en minutos, redondeada hacia arriba al slot."""
        base = t.duration_min * (self.multiplier(p) if t.scales_with_profile else 1.0)
        return math.ceil(base / self.slot - 1e-9) * self.slot

    def day_range(self, p: Participant) -> tuple[int, int]:
        """Primer y último índice de día (inclusive) en que puede tener citas."""
        start = self.inst.start_date
        lo = max(0, (p.release - start).days) if p.release else 0
        hi = self.inst.horizon_days - 1
        if p.deadline:
            hi = min(hi, (p.deadline - start).days)
        return lo, hi

    # --- tiempo ----------------------------------------------------------
    def day_index(self, d: date) -> int:
        return (d - self.inst.start_date).days

    def to_min(self, dt: datetime) -> int:
        """Minutos desde las 00:00 del primer día del horizonte."""
        return self.day_index(dt.date()) * MINUTES_PER_DAY + dt.hour * 60 + dt.minute

    def to_dt(self, minutes: int) -> datetime:
        day, rest = divmod(minutes, MINUTES_PER_DAY)
        d = self.inst.start_date + timedelta(days=day)
        return datetime(d.year, d.month, d.day, rest // 60, rest % 60)


# --------------------------------------------------------------------------
# Validación con mensajes legibles
# --------------------------------------------------------------------------
@dataclass
class Issue:
    level: Literal["error", "warning"]
    message: str

    def __str__(self) -> str:
        tag = "ERROR" if self.level == "error" else "Aviso"
        return f"[{tag}] {self.message}"


class InstanceError(ValueError):
    def __init__(self, issues: list[Issue]):
        self.issues = issues
        super().__init__("La instancia tiene errores:\n" + "\n".join(f"  {i}" for i in issues))


def _dupes(ids: list[str]) -> set[str]:
    seen: set[str] = set()
    return {i for i in ids if i in seen or seen.add(i)}  # type: ignore[func-returns-value]


def check_instance(inst: Instance) -> list[Issue]:
    """Comprueba coherencia referencial y de reglas. No lanza excepciones."""
    issues: list[Issue] = []
    err = lambda m: issues.append(Issue("error", m))  # noqa: E731
    warn = lambda m: issues.append(Issue("warning", m))  # noqa: E731

    if MINUTES_PER_DAY % inst.slot_min:
        err(f"slot_min={inst.slot_min} no divide un día (1440 min).")
    for what, items in (
        ("recurso", inst.resources), ("prueba", inst.tests), ("protocolo", inst.protocols),
        ("perfil", inst.profiles), ("acompañante", inst.companions), ("participante", inst.participants),
    ):
        for d in sorted(_dupes([x.id for x in items])):
            err(f"Hay dos {what}s con el id «{d}».")

    resources = {r.id for r in inst.resources}
    tests = {t.id: t for t in inst.tests}
    protocols = {p.id: p for p in inst.protocols}
    companions = {c.id for c in inst.companions}
    profiles = {p.id for p in inst.profiles}

    for t in inst.tests:
        for r in t.resources:
            if r not in resources:
                err(f"La prueba «{t.id}» usa el recurso «{r}», que no existe.")

    for proto in inst.protocols:
        for tid in proto.tests:
            if tid not in tests:
                err(f"El protocolo «{proto.id}» incluye la prueba «{tid}», que no existe.")
        in_proto = set(proto.tests)
        for rel in proto.relations:
            for x in (rel.a, rel.b):
                if x not in in_proto:
                    err(f"Protocolo «{proto.id}»: la regla {rel.kind} {rel.a}->{rel.b} usa «{x}», "
                        "que no está en la lista de pruebas del protocolo.")
            if rel.a == rel.b:
                err(f"Protocolo «{proto.id}»: regla {rel.kind} de «{rel.a}» consigo misma.")
            if rel.kind != "precedence" and any(
                v is not None for v in (rel.min_gap_min, rel.max_gap_min, rel.min_days, rel.max_days)
            ):
                warn(f"Protocolo «{proto.id}»: los desfases solo se aplican a reglas de precedencia "
                     f"({rel.kind} {rel.a}-{rel.b} los ignora).")
            if (rel.min_days is not None and rel.max_days is not None and rel.min_days > rel.max_days) or (
                rel.min_gap_min is not None and rel.max_gap_min is not None and rel.min_gap_min > rel.max_gap_min
            ):
                err(f"Protocolo «{proto.id}»: la regla {rel.a}->{rel.b} tiene mínimo mayor que máximo.")
        cycle = _hard_cycle(proto)
        if cycle:
            err(f"Protocolo «{proto.id}»: las precedencias obligatorias forman un ciclo: {' -> '.join(cycle)}.")

    for p in inst.participants:
        if p.protocol not in protocols:
            err(f"El participante «{p.id}» sigue el protocolo «{p.protocol}», que no existe.")
            continue
        if p.companion is not None and p.companion not in companions:
            err(f"El participante «{p.id}» tiene el acompañante «{p.companion}», que no existe.")
        if p.profile != "default" and p.profile not in profiles:
            warn(f"El participante «{p.id}» tiene el perfil «{p.profile}», que no está definido (se usa 1,0).")
        for tid in p.tests or []:
            if tid not in tests:
                err(f"El participante «{p.id}» tiene asignada la prueba «{tid}», que no existe.")
        ptests = p.tests if p.tests is not None else protocols[p.protocol].tests
        if p.companion is None and any(tests[t].requires_companion for t in ptests if t in tests):
            warn(f"«{p.id}» no tiene acompañante y alguna de sus pruebas lo requiere.")
        if p.release and p.deadline and p.release > p.deadline:
            err(f"«{p.id}»: la fecha de inicio es posterior a la fecha límite.")
    return issues


def _hard_cycle(proto: Protocol) -> list[str] | None:
    graph: dict[str, list[str]] = {t: [] for t in proto.tests}
    for r in proto.relations:
        if r.kind == "precedence" and r.hard and r.a in graph and r.b in graph:
            graph[r.a].append(r.b)
    state: dict[str, int] = {}
    stack: list[str] = []

    def dfs(u: str) -> list[str] | None:
        state[u] = 1
        stack.append(u)
        for v in graph[u]:
            if state.get(v) == 1:
                return stack[stack.index(v):] + [v]
            if v not in state:
                found = dfs(v)
                if found:
                    return found
        stack.pop()
        state[u] = 2
        return None

    for node in graph:
        if node not in state:
            found = dfs(node)
            if found:
                return found
    return None


# --------------------------------------------------------------------------
# Lectura / escritura
# --------------------------------------------------------------------------
M = TypeVar("M", bound=BaseModel)


def _read(path: str | Path) -> object:
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in (".yaml", ".yml"):
        return yaml.safe_load(text)
    return json.loads(text)


def _load(model: type[M], path: str | Path) -> M:
    try:
        return model.model_validate(_read(path))
    except ValidationError as exc:
        lines = [f"  - {'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()]
        raise ValueError(f"{path}: formato no válido\n" + "\n".join(lines)) from None


def load_instance(path: str | Path, strict: bool = True) -> Instance:
    inst = _load(Instance, path)
    errors = [i for i in check_instance(inst) if i.level == "error"]
    if strict and errors:
        raise InstanceError(errors)
    return inst


def load_schedule(path: str | Path) -> Schedule:
    return _load(Schedule, path)


def save(model: BaseModel, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() in (".yaml", ".yml"):
        data = model.model_dump(mode="json", exclude_defaults=True)
        path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    else:
        path.write_text(model.model_dump_json(indent=2), encoding="utf-8")
