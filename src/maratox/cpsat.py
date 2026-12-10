"""Planificador principal con CP-SAT (OR-Tools).

Modelo
------
* Tiempo en *slots* globales: ``t = día_natural * slots_por_día + minuto // slot``.
  Al usar días naturales (no laborables), los desfases de protocolo en días son
  restricciones lineales; los días cerrados simplemente no están en el dominio.
* Por cada (participante, prueba): ``present`` (bool), ``start`` (dominio =
  huecos precalculados en :mod:`windows`), ``start = day * slots_por_día + clock``
  y un booleano por día candidato. Las restricciones intradía usan ``clock``
  (dominio de un solo día), lo que da relajaciones LP mucho más ajustadas que
  usar ``start`` (dominio de todo el horizonte). Intervalos opcionales: *core* (lo que ocupa recursos) y *busy*
  (lo que ocupa al participante: captación/observación + traslado).
* Recursos: ``NoOverlap`` si capacidad 1, ``Cumulative`` si mayor.
* Por (participante, día): visita (bool), primer inicio y último fin ocupado
  (tiempo en el hospital), carga diaria, invasivas por día.

Objetivo lexicográfico en dos etapas
-----------------------------------
1. Maximizar las pruebas planificadas (ponderadas por prioridad).
2. Fijado ese óptimo, minimizar en minutos-equivalentes: viajes, tiempo en el
   hospital, días hasta completar, reglas blandas incumplidas, equidad y, al
   replanificar, coste de los cambios. La etapa 2 arranca con la solución de la
   etapa 1 como pista completa. Opcionalmente (``lns_fraction`` > 0, experimental)
   se reserva parte del tiempo para un LNS propio por participante; medido en
   instancias sintéticas baja el objetivo pero no los viajes, así que está
   desactivado por defecto.
"""
from __future__ import annotations

import os
import random
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from ortools.sat.python import cp_model

from .instance import Idx
from .schema import (
    MINUTES_PER_DAY, Appointment, Instance, Participant, Schedule, TestType, Unscheduled, parse_window,
)
from .windows import StartDomain, start_domain

GENERIC_REASON = ("No cabe en el horizonte con la capacidad y las reglas actuales "
                  "(recursos ocupados, ventanas o precedencias).")
_OK = (cp_model.OPTIMAL, cp_model.FEASIBLE)


@dataclass
class SolveOptions:
    time_limit_s: float = 20.0
    workers: int = field(default_factory=lambda: min(8, os.cpu_count() or 4))
    seed: int = 0
    log: bool = False
    stage1_fraction: float = 0.4
    warm_start_fraction: float = 0.25  # parte del tiempo para el arranque secuencial
    lns_fraction: float = 0.0          # experimental: parte de la etapa 2 para el LNS por participante (ver README)
    lns_participants: int = 3          # participantes liberados en cada iteración
    lns_step_s: float = 0.5            # tiempo por iteración del LNS


@dataclass
class ReplanContext:
    """Plan anterior y estado actual para replanificar con estabilidad."""

    previous: Schedule
    now: datetime
    done: set[tuple[str, str]] = field(default_factory=set)  # citas ya realizadas: se fijan
    frozen_hours: float = 48.0
    max_affected: int | None = None  # presupuesto de participantes a los que llamar
    stable: bool = True  # False = "replanificar desde cero" (solo para comparar)


@dataclass
class _Task:
    p: Participant
    t: TestType
    dur_min: int
    dur: int      # slots
    before: int   # slots
    after: int    # slots
    domain: StartDomain
    fixed: bool = False
    present: cp_model.IntVar | None = None
    start: cp_model.IntVar | None = None
    day: cp_model.IntVar | None = None
    clock: cp_model.IntVar | None = None  # slot dentro del día
    b: dict[int, cp_model.IntVar] = field(default_factory=dict)

    @property
    def key(self) -> tuple[str, str]:
        return self.p.id, self.t.id

    @property
    def possible(self) -> bool:
        return self.present is not None


def solve(inst: Instance, options: SolveOptions | None = None, replan: ReplanContext | None = None,
          hint: Schedule | None = None, warm_start: bool | str = True) -> Schedule:
    """Planifica (o replanifica, si se pasa ``replan``) y devuelve un :class:`Schedule`.

    ``hint``: plan de partida (p. ej. uno manual). Si no se da y ``warm_start``
    está activo, se genera con :func:`warmstart.sequential` usando una parte
    del tiempo disponible. Al replanificar, la pista es el plan anterior.
    """
    opts = options or SolveOptions()
    warm_meta = None
    if hint is None and warm_start and (replan is None or not replan.stable) and len(inst.participants) > 1:
        t0 = time.perf_counter()
        mode = "greedy" if warm_start is True else str(warm_start)
        if mode == "sequential":
            from .warmstart import sequential

            budget = opts.time_limit_s * opts.warm_start_fraction
            per = min(1.0, max(0.2, 2 * budget / len(inst.participants)))
            hint = sequential(inst, time_per_participant=per, workers=opts.workers, deadline=t0 + budget)
        else:
            from .greedy import greedy

            hint = greedy(inst)
        spent = time.perf_counter() - t0
        warm_meta = {"mode": mode, "time_s": round(spent, 3), "scheduled": len(hint.appointments)}
        opts = SolveOptions(**{**opts.__dict__, "time_limit_s": max(2.0, opts.time_limit_s - spent)})
    sched = _Builder(inst, opts, replan, hint).run()
    if warm_meta:
        sched.meta["warm_start"] = warm_meta
        sched.meta["time_s"] = round(sched.meta.get("time_s", 0) + warm_meta["time_s"], 3)
    if replan is None and hint is not None:
        sched = _not_worse_than(inst, sched, hint)
    return sched


def _not_worse_than(inst: Instance, sched: Schedule, hint: Schedule) -> Schedule:
    """Red de seguridad: con poco tiempo y muchos participantes, CP-SAT puede devolver un plan peor que
    el de partida (en pruebas: 58 % planificadas frente al 100 % del voraz con 60 participantes y 8 s).
    Se devuelve el mejor de los dos: más pruebas planificadas, luego menos viajes y menos reglas blandas."""
    from .verifier import verify

    def key(plan: Schedule):
        rep = verify(inst, plan)
        m = rep.metrics
        return (rep.ok, m["pct_scheduled"], -m["trips_mean"], -m["soft_violations"])

    if sched.meta.get("failed") or key(hint) > key(sched):
        best = hint.model_copy(deep=True)
        best.method = "cpsat"
        best.meta = {**sched.meta, "failed": False, "fallback": "warm_start",
                     "warnings": [*sched.meta.get("warnings", []),
                                  "CP-SAT no mejoró el plan de partida en el tiempo dado; se usa el plan de partida. "
                                  "Con más tiempo (--time-limit) suele mejorar."]}
        best.meta.pop("failed")
        return best
    return sched


class _Builder:
    def __init__(self, inst: Instance, options: SolveOptions, replan: ReplanContext | None,
                 hint: Schedule | None = None):
        self.inst = inst
        self.hint = hint
        self.idx = Idx(inst)
        self.opt = options
        self.replan = replan
        self.m = cp_model.CpModel()
        self.slot = inst.slot_min
        self.DS = self.idx.day_slots
        self.tasks: list[_Task] = []
        self.by_key: dict[tuple[str, str], _Task] = {}
        self.by_participant: dict[str, list[_Task]] = defaultdict(list)
        # (peso, literal que vale 1 si se incumple, descripción)
        self.penalties: list[tuple[int, cp_model.IntVar, str]] = []
        self.visits: dict[tuple[str, int], cp_model.IntVar] = {}
        self.spans: dict[tuple[str, int], tuple[cp_model.IntVar, cp_model.IntVar]] = {}
        self.last_day: dict[str, tuple[cp_model.IntVar, int]] = {}
        self.moves: list[tuple[_Task, cp_model.IntVar, cp_model.IntVar, bool]] = []
        self.affected: dict[str, cp_model.IntVar] = {}
        self.budget_lit: cp_model.IntVar | None = None
        self.prev = {(a.participant, a.test): a for a in replan.previous.appointments} if replan else {}
        self.now_min = None
        if replan:
            raw = self.idx.to_min(replan.now)
            self.now_min = -(-raw // self.slot) * self.slot

    # ------------------------------------------------------------------
    def _up(self, minutes: int) -> int:
        return -(-minutes // self.slot)

    def run(self) -> Schedule:
        t0 = time.perf_counter()
        self._build_tasks()
        self._resources_and_overlaps()
        self._daily()
        self._relations()
        self._preferences()
        self._completion()
        self._replan_terms()
        self._apply_hint()
        m = self.m
        possible = [t for t in self.tasks if t.possible]
        meta: dict = {"method": "cpsat", "variables": len(m.proto.variables),
                      "constraints": len(m.proto.constraints), "warnings": []}
        if not possible:
            meta["time_s"] = round(time.perf_counter() - t0, 3)
            return self._extract(None, meta)

        # Etapa 1: máximo de pruebas planificadas
        coverage = sum(t.p.priority * t.present for t in possible)
        m.maximize(coverage)
        s1 = self._solver(self.opt.time_limit_s * self.opt.stage1_fraction)
        st1 = s1.solve(m)
        meta["stage1"] = {"status": s1.status_name(st1), "time_s": round(s1.wall_time, 3)}
        if st1 not in _OK:
            meta["warnings"].append("El solver no encontró solución en la etapa 1.")
            meta["failed"] = True  # el plan devuelto está vacío: quien llame no debe usarlo como agenda
            meta["time_s"] = round(time.perf_counter() - t0, 3)
            return self._extract(None, meta)
        best = round(s1.objective_value)
        meta["stage1"].update(coverage=best, bound=round(s1.best_objective_bound))

        # Con plan de partida que ya cubre lo mismo que la etapa 1, se mejora ese plan por vecindarios
        # (LNS por participante). En pruebas, con 60 participantes la etapa 2 completa no mejoraba al voraz
        # en 20 s; el LNS desde el voraz le quita más de un viaje por participante en el mismo tiempo.
        start = self._hint_solution() if self.hint is not None and len(self.inst.participants) > 1 else None
        if start is not None and round(start.value(coverage)) >= best:
            best = round(start.value(coverage))  # nunca planificar menos de lo que ya planifica el plan de partida
            meta["stage1"]["coverage"] = best
            m.add(coverage >= best)
            m.clear_objective()
            m.minimize(self._stage2_cost())
            start = self._hint_solution()  # misma solución, ahora con el objetivo de calidad
        if start is not None and m.has_objective() and round(start.value(coverage)) >= best and self.budget_lit is None:
            # Primero el solver completo partiendo del plan (va mejor con pocos participantes), luego LNS
            # sobre la mejor de las dos soluciones (va mejor con muchos).
            left = t0 + self.opt.time_limit_s - time.perf_counter()
            self._hint_all(start)
            full = self._solver(max(0.5, left * 0.4))
            st = full.solve(m)
            final = full if st in _OK and full.objective_value <= start.objective_value else start
            meta["stage2"] = {"status": "HINT+LNS", "full": full.status_name(st)}
            final, lns = self._participant_lns(final, t0 + self.opt.time_limit_s)
            meta["lns"] = lns
            meta["stage2"].update(objective=round(final.objective_value), bound=round(full.best_objective_bound))
            meta["time_s"] = round(time.perf_counter() - t0, 3)
            return self._extract(final, meta)

        # Etapa 2: calidad del plan sin perder cobertura
        self._hint_all(s1)
        m.add(coverage >= best)
        m.clear_objective()
        m.minimize(self._stage2_cost())
        floor = 0.2 * self.opt.time_limit_s
        remaining = max(floor, self.opt.time_limit_s - (time.perf_counter() - t0))
        if self.budget_lit is not None:
            m.add_assumptions([self.budget_lit])
        lns_time = remaining * self.opt.lns_fraction if len(self.inst.participants) > 1 else 0.0
        s2 = self._solver(remaining - lns_time)
        st2 = s2.solve(m)
        if st2 not in _OK and self.budget_lit is not None:
            meta["warnings"].append(
                f"Con un máximo de {self.replan.max_affected} participantes afectados no se puede mantener "  # type: ignore[union-attr]
                "todo lo planificable; se muestra el plan con el mínimo de cambios sin ese límite.")
            m.clear_assumptions()
            s2 = self._solver(max(floor, self.opt.time_limit_s - (time.perf_counter() - t0)))
            st2 = s2.solve(m)
        meta["stage2"] = {"status": s2.status_name(st2), "time_s": round(s2.wall_time, 3)}
        final = s2 if st2 in _OK else s1
        if st2 in _OK:
            meta["stage2"].update(objective=round(s2.objective_value), bound=round(s2.best_objective_bound))
            if lns_time > 0:
                final, lns = self._participant_lns(s2, time.perf_counter() + lns_time)
                meta["lns"] = lns
                meta["stage2"]["objective"] = round(final.objective_value)
        meta["time_s"] = round(time.perf_counter() - t0, 3)
        return self._extract(final, meta)

    def _participant_lns(self, best: cp_model.CpSolver, deadline: float) -> tuple[cp_model.CpSolver, dict]:
        """LNS por participante: libera todas las citas de k participantes, fija el
        resto y resuelve el submodelo. Acepta solo mejoras (monótono)."""
        rng = random.Random(self.opt.seed)
        n_vars = len(self.m.proto.variables)
        get = self.m.get_int_var_from_proto_index
        values = [best.value(get(i)) for i in range(n_vars)]
        best_obj = best.objective_value
        movable = [p.id for p in self.inst.participants
                   if any(t.possible and not t.fixed for t in self.by_participant[p.id])]
        stats = {"iterations": 0, "improvements": 0, "start_objective": round(best_obj)}
        if len(movable) < 2:
            return best, stats
        k = max(1, min(self.opt.lns_participants, len(movable) - 1))
        while (left := deadline - time.perf_counter()) > 0.05:
            stats["iterations"] += 1
            trips = {pid: 1 + sum(values[v.index] for (q, _), v in self.visits.items() if q == pid) for pid in movable}
            chosen: set[str] = set()
            while len(chosen) < k:
                chosen.add(rng.choices(movable, weights=[trips[q] for q in movable])[0])
            sub = self.m.clone()
            sub.clear_hints()
            for task in self.tasks:
                if task.possible and task.p.id not in chosen:
                    for var in (task.present, task.start):
                        sub.add(sub.get_int_var_from_proto_index(var.index) == values[var.index])
            for i in range(n_vars):
                sub.add_hint(sub.get_int_var_from_proto_index(i), values[i])
            solver = self._solver(min(self.opt.lns_step_s, left))
            if solver.solve(sub) in _OK and solver.objective_value < best_obj - 0.5:
                best, best_obj = solver, solver.objective_value
                values = [solver.value(get(i)) for i in range(n_vars)]
                stats["improvements"] += 1
        stats["end_objective"] = round(best_obj)
        return best, stats

    def _solver(self, limit: float) -> cp_model.CpSolver:
        s = cp_model.CpSolver()
        s.parameters.max_time_in_seconds = float(limit)
        s.parameters.num_workers = self.opt.workers
        s.parameters.random_seed = self.opt.seed
        s.parameters.log_search_progress = self.opt.log
        return s

    def _hint_solution(self) -> cp_model.CpSolver | None:
        """Solución completa (con variables auxiliares) que reproduce exactamente el plan de partida."""
        sub = self.m.clone()
        sub.clear_hints()
        var = sub.get_int_var_from_proto_index
        given = {(a.participant, a.test): a for a in self.hint.appointments}  # type: ignore[union-attr]
        for task in self.tasks:
            if not task.possible or task.fixed:
                continue
            a = given.get(task.key)
            s = self.idx.to_min(a.start) // self.slot if a else None
            if s is None or s // self.DS not in task.b:
                sub.add(var(task.present.index) == 0)
            else:
                sub.add(var(task.present.index) == 1)
                sub.add(var(task.start.index) == s)
        solver = self._solver(min(5.0, self.opt.time_limit_s))
        return solver if solver.solve(sub) in _OK else None

    def _hint_all(self, solver: cp_model.CpSolver) -> None:
        self.m.clear_hints()
        for i in range(len(self.m.proto.variables)):
            var = self.m.get_int_var_from_proto_index(i)
            self.m.add_hint(var, solver.value(var))

    def _apply_hint(self) -> None:
        if self.hint is None or (self.replan is not None and self.replan.stable):
            return
        given = {(a.participant, a.test): a for a in self.hint.appointments}
        for task in self.tasks:
            if not task.possible or task.fixed:
                continue
            a = given.get(task.key)
            s = self.idx.to_min(a.start) // self.slot if a else None
            day = s // self.DS if s is not None else None
            if day is None or day not in task.b:
                self.m.add_hint(task.present, 0)
                continue
            self.m.add_hint(task.present, 1)
            self.m.add_hint(task.start, s)
            self.m.add_hint(task.day, day)
            self.m.add_hint(task.clock, s - day * self.DS)
            for d, bd in task.b.items():
                self.m.add_hint(bd, int(d == day))

    # ------------------------------------------------------------------
    # Variables
    # ------------------------------------------------------------------
    def _build_tasks(self) -> None:
        idx = self.idx
        for p in self.inst.participants:
            for tid in idx.tests_of(p.id):
                t = idx.tests[tid]
                dur_min = idx.duration(p, t)
                key = (p.id, tid)
                fixed = bool(self.replan and key in self.replan.done and key in self.prev)
                if fixed:
                    s = idx.to_min(self.prev[key].start)
                    dom = StartDomain({s // MINUTES_PER_DAY: [(s % MINUTES_PER_DAY,) * 2]})
                else:
                    dom = start_domain(idx, p, t, not_before_min=self.now_min)
                task = _Task(p, t, dur_min, dur_min // self.slot, self._up(t.busy_before_min),
                             self._up(t.busy_after_min), dom, fixed)
                if not dom.empty:
                    self._make_vars(task)
                self.tasks.append(task)
                self.by_key[key] = task
                self.by_participant[p.id].append(task)

    def _make_vars(self, task: _Task) -> None:
        m, DS, slot = self.m, self.DS, self.slot
        name = f"{task.p.id}_{task.t.id}"
        days = sorted(task.domain.per_day)
        per_day = task.domain.per_day
        ivals = [[d * DS + lo // slot, d * DS + hi // slot] for d in days for lo, hi in per_day[d]]
        clock_ivals = sorted({(lo // slot, hi // slot) for d in days for lo, hi in per_day[d]})
        task.start = m.new_int_var_from_domain(cp_model.Domain.from_intervals(ivals), f"s_{name}")
        task.clock = m.new_int_var_from_domain(
            cp_model.Domain.from_intervals([list(x) for x in clock_ivals]), f"c_{name}")
        task.day = m.new_int_var_from_domain(cp_model.Domain.from_values(days), f"d_{name}")
        m.add(task.start == DS * task.day + task.clock)
        task.present = m.new_bool_var(f"x_{name}")
        task.b = {d: m.new_bool_var(f"b_{name}_{d}") for d in days}
        m.add(sum(task.b.values()) == task.present)
        if len(days) > 1:
            for d, bd in task.b.items():
                m.add(task.day == d).only_enforce_if(bd)
        if task.fixed:
            m.add(task.present == 1)

    # ------------------------------------------------------------------
    # Restricciones
    # ------------------------------------------------------------------
    def _resources_and_overlaps(self) -> None:
        m = self.m
        res_iv: dict[str, list] = defaultdict(list)
        part_iv: dict[str, list] = defaultdict(list)
        comp_iv: dict[str, list] = defaultdict(list)
        for task in self.tasks:
            if not task.possible:
                continue
            name = f"{task.p.id}_{task.t.id}"
            buffer = self._up(self.idx.protocol_of(task.p).buffer_min)
            core = m.new_optional_fixed_size_interval_var(task.start, task.dur, task.present, f"core_{name}")
            busy = m.new_optional_fixed_size_interval_var(
                task.start - task.before, task.before + task.dur + task.after + buffer, task.present, f"busy_{name}")
            for rid in task.t.resources:
                res_iv[rid].append(core)
            part_iv[task.p.id].append(busy)
            if task.t.requires_companion and task.p.companion:
                comp_iv[task.p.companion].append((task.p.id, core))
        for rid, ivs in res_iv.items():
            cap = self.idx.resources[rid].capacity
            if cap == 1:
                m.add_no_overlap(ivs)
            else:
                m.add_cumulative(ivs, [1] * len(ivs), cap)
        for ivs in part_iv.values():
            if len(ivs) > 1:
                m.add_no_overlap(ivs)
        for items in comp_iv.values():
            if len({pid for pid, _ in items}) > 1:
                m.add_no_overlap([iv for _, iv in items])

    def _daily(self) -> None:
        m, DS, slot = self.m, self.DS, self.slot
        for p in self.inst.participants:
            proto = self.idx.protocol_of(p)
            ptasks = [t for t in self.by_participant[p.id] if t.possible]
            for d in sorted({d for t in ptasks for d in t.b}):
                items = [(t, t.b[d]) for t in ptasks if d in t.b]
                v = m.new_bool_var(f"v_{p.id}_{d}")
                for _, bd in items:
                    m.add_implication(bd, v)
                m.add(sum(bd for _, bd in items) >= v)
                if proto.max_daily_minutes is not None:
                    m.add(sum(t.dur * bd for t, bd in items) <= proto.max_daily_minutes // slot)
                if proto.max_invasive_per_day is not None:
                    inv = [bd for t, bd in items if t.t.invasive]
                    if len(inv) > proto.max_invasive_per_day:
                        m.add(sum(inv) <= proto.max_invasive_per_day)
                # primer inicio / último fin ocupado del día, en slots del día
                first = m.new_int_var(-DS, 2 * DS, f"first_{p.id}_{d}")
                last = m.new_int_var(-DS, 2 * DS, f"last_{p.id}_{d}")
                for t, bd in items:
                    m.add(first <= t.clock - t.before).only_enforce_if(bd)
                    m.add(last >= t.clock + t.dur + t.after).only_enforce_if(bd)
                m.add(first == 0).only_enforce_if(~v)
                m.add(last == 0).only_enforce_if(~v)
                # redundante: el tiempo en el hospital es al menos la suma de lo ocupado
                m.add(last - first >= sum((t.before + t.dur + t.after) * bd for t, bd in items))
                if proto.max_visit_span_min is not None:
                    m.add(last - first <= proto.max_visit_span_min // slot)
                self.visits[(p.id, d)] = v
                self.spans[(p.id, d)] = (first, last)

    def _relations(self) -> None:
        m = self.m
        for p in self.inst.participants:
            for rel in self.idx.relations_of(p):
                ta, tb = self.by_key[(p.id, rel.a)], self.by_key[(p.id, rel.b)]
                hard_requires = rel.kind == "precedence" and rel.requires and rel.hard
                if not (ta.possible and tb.possible):
                    if hard_requires and not ta.possible and tb.possible:
                        m.add(tb.present == 0)
                    continue
                enf = [ta.present, tb.present]
                if not rel.hard:
                    ok = m.new_bool_var(f"ok_{p.id}_{rel.kind}_{rel.a}_{rel.b}")
                    enf.append(ok)
                    self.penalties.append((rel.weight, ~ok, f"{p.id}: {_rel_text(rel, self.idx)}"))
                if rel.kind == "precedence":
                    if hard_requires:
                        m.add_implication(tb.present, ta.present)
                    gap = self._up(rel.min_gap_min or 0)
                    m.add(tb.start >= ta.start + ta.dur + gap).only_enforce_if(enf)
                    if rel.max_gap_min is not None:
                        m.add(tb.start <= ta.start + ta.dur + rel.max_gap_min // self.slot).only_enforce_if(enf)
                    if rel.min_days is not None:
                        m.add(tb.day - ta.day >= rel.min_days).only_enforce_if(enf)
                    if rel.max_days is not None:
                        m.add(tb.day - ta.day <= rel.max_days).only_enforce_if(enf)
                elif rel.kind == "same_day":
                    m.add(ta.day == tb.day).only_enforce_if(enf)
                else:
                    m.add(ta.day != tb.day).only_enforce_if(enf)

    def _preferences(self) -> None:
        m, DS, slot = self.m, self.DS, self.slot
        for task in self.tasks:
            pref = task.t.preferred_start_window
            if not (task.possible and pref and task.t.preferred_weight):
                continue
            ws, we = parse_window(pref)
            if all(ws <= lo and hi <= we for spans in task.domain.per_day.values() for lo, hi in spans):
                continue  # siempre se cumple
            ok = m.new_bool_var(f"pref_{task.p.id}_{task.t.id}")
            m.add(task.clock >= -(-ws // slot)).only_enforce_if([task.present, ok])
            m.add(task.clock <= we // slot).only_enforce_if([task.present, ok])
            self.penalties.append((task.t.preferred_weight, ~ok,
                                   f"{task.p.id}: «{task.t.label}» fuera de su franja preferida {pref}"))

    def _completion(self) -> None:
        horizon = self.inst.horizon_days
        for p in self.inst.participants:
            ptasks = [t for t in self.by_participant[p.id] if t.possible]
            if not ptasks:
                continue
            first_day, _ = self.idx.day_range(p)
            lo = min([first_day] + [min(t.b) for t in ptasks])  # citas ya hechas pueden ser anteriores
            ld = self.m.new_int_var(lo, max(lo, horizon - 1), f"ld_{p.id}")
            for t in ptasks:
                self.m.add(ld >= t.day).only_enforce_if(t.present)
            self.last_day[p.id] = (ld, lo)

    def _affect(self, pid: str, lit: cp_model.IntVar) -> None:
        if pid not in self.affected:
            self.affected[pid] = self.m.new_bool_var(f"aff_{pid}")
        self.m.add_implication(lit, self.affected[pid])

    def _replan_terms(self) -> None:
        if not self.replan or not self.replan.stable:
            return
        m, idx = self.m, self.idx
        frozen_until = self.now_min + int(self.replan.frozen_hours * 60)  # type: ignore[operator]
        for task in self.tasks:
            if not task.possible or task.fixed:
                continue
            a = self.prev.get(task.key)
            if a is None:
                self._affect(task.p.id, task.present)  # cita nueva: también hay que avisar
                continue
            prev_min = idx.to_min(a.start)
            ps, pd = prev_min // self.slot, prev_min // MINUTES_PER_DAY
            moved = m.new_bool_var(f"mv_{task.p.id}_{task.t.id}")
            mday = m.new_bool_var(f"mvd_{task.p.id}_{task.t.id}")
            m.add(task.start == ps).only_enforce_if(~moved)
            m.add(task.present == 1).only_enforce_if(~moved)
            m.add(task.day == pd).only_enforce_if(~mday)
            m.add(task.present == 1).only_enforce_if(~mday)
            m.add_implication(mday, moved)
            m.add_hint(task.start, ps)
            m.add_hint(task.present, 1)
            self.moves.append((task, moved, mday, prev_min < frozen_until))
            self._affect(task.p.id, moved)
        if self.replan.max_affected is not None and self.affected:
            self.budget_lit = m.new_bool_var("budget")
            m.add(sum(self.affected.values()) <= self.replan.max_affected).only_enforce_if(self.budget_lit)

    # ------------------------------------------------------------------
    # Objetivo
    # ------------------------------------------------------------------
    def _stage2_cost(self):
        w, slot, m = self.inst.weights, self.slot, self.m
        terms = [w.trip * v for v in self.visits.values()]
        terms += [w.wait_per_min * slot * (last - first) for first, last in self.spans.values()]
        terms += [w.completion_per_day * (ld - lo) for ld, lo in self.last_day.values()]
        terms += [w.soft_multiplier * weight * lit for weight, lit, _ in self.penalties]
        if w.fairness:
            worst = m.new_int_var(0, 10**9, "max_burden")
            per_p: dict[str, list] = defaultdict(list)
            for (pid, d), v in self.visits.items():
                first, last = self.spans[(pid, d)]
                per_p[pid].append(w.trip * v + slot * (last - first))
            for items in per_p.values():
                m.add(worst >= sum(items))
            terms.append(w.fairness * worst)
        for _, moved, mday, frozen in self.moves:
            terms += [w.move * moved, w.move_day * mday]
            if frozen:
                terms.append(w.frozen * moved)
        terms += [w.affected * a for a in self.affected.values()]
        return sum(terms)

    # ------------------------------------------------------------------
    # Extracción
    # ------------------------------------------------------------------
    def _extract(self, solver: cp_model.CpSolver | None, meta: dict) -> Schedule:
        idx, slot = self.idx, self.slot
        apps: list[Appointment] = []
        scheduled: set[tuple[str, str]] = set()
        if solver is not None:
            for task in self.tasks:
                if task.possible and solver.boolean_value(task.present):
                    s = solver.value(task.start) * slot
                    apps.append(Appointment(
                        participant=task.p.id, test=task.t.id, start=idx.to_dt(s), end=idx.to_dt(s + task.dur_min),
                        resources=list(task.t.resources), status="done" if task.fixed else "planned"))
                    scheduled.add(task.key)
        uns = [Unscheduled(participant=t.p.id, test=t.t.id, reason=self._reason(t, scheduled))
               for t in self.tasks if t.key not in scheduled]
        apps.sort(key=lambda a: (a.start, a.participant))
        if solver is not None:
            meta["cost"] = {
                "trips": sum(solver.value(v) for v in self.visits.values()),
                "in_hospital_min": sum(solver.value(b - a) for a, b in self.spans.values()) * slot,
                "completion_days": sum(solver.value(ld) - lo for ld, lo in self.last_day.values()),
                "soft_violated": [desc for _, lit, desc in self.penalties if solver.boolean_value(lit)],
            }
            if self.replan:
                meta["replan"] = {
                    "moved": sum(solver.boolean_value(mv) for _, mv, _, _ in self.moves),
                    "moved_day": sum(solver.boolean_value(md) for _, _, md, _ in self.moves),
                    "affected": sorted(pid for pid, a in self.affected.items() if solver.boolean_value(a)),
                    "done_fixed": sum(1 for t in self.tasks if t.fixed),
                }
        return Schedule(instance=self.inst.name, method="cpsat", appointments=apps, unscheduled=uns, meta=meta)

    def _reason(self, task: _Task, scheduled: set[tuple[str, str]]) -> str:
        if not task.possible:
            return task.domain.reason or GENERIC_REASON
        for rel in self.idx.relations_of(task.p):
            if (rel.kind == "precedence" and rel.requires and rel.hard and rel.b == task.t.id
                    and (task.p.id, rel.a) not in scheduled):
                return f"Requiere «{self.idx.tests[rel.a].label}», que no se ha podido planificar."
        return GENERIC_REASON


def _rel_text(rel, idx: Idx) -> str:
    a, b = idx.tests[rel.a].label, idx.tests[rel.b].label
    if rel.kind == "precedence":
        return f"«{a}» antes de «{b}»" + (f" ({rel.note})" if rel.note else "")
    if rel.kind == "same_day":
        return f"«{a}» y «{b}» el mismo día"
    return f"«{a}» y «{b}» en días distintos"
