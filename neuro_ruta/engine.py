"""NEURO-RUTA 02: planificador y replanificador sobre los datos reales del reto.

Todo el protocolo (visitas, SoA, actividades, recursos, reglas de informes) se lee de
los CSV de `data/`; el código solo conoce la semántica de las columnas.
Tiempo: minutos desde 2027-01-01 00:00 (día d = d*1440).
"""
from __future__ import annotations

import csv
import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ortools.sat.python import cp_model

DATA = Path(__file__).parent / "data"
Y0 = dt.date(2027, 1, 1)
DAY = 1440
MARGIN = 10                      # R07: 10 min post-actividad en cada recurso
START = 30 * DAY                 # punto de partida 2027-01-31 00:00
BUILDING_B_GROUPS = {"RM", "PET", "SALA_RM", "SALA_PET"}
# informes: (actividad, días naturales hasta las 08:00) — nota de activitats.csv / R09
REPORT_DAYS = {"A03": 2, "A05": 1, "A06": 1}


def rd(name):
    with open(DATA / name, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def dnum(s): return (dt.date.fromisoformat(s) - Y0).days
def hm(s): h, m = s.split(":"); return int(h) * 60 + int(m)
def ddate(d): return Y0 + dt.timedelta(days=d)
def fmt(t): return f"{ddate(t // DAY).isoformat()} {t % DAY // 60:02d}:{t % 60:02d}"


# ---------------------------------------------------------------- datos
@dataclass
class Data:
    groups: dict            # group -> [resource]
    building: dict          # resource -> A/B
    acts: dict              # id -> dict(dur, groups, name)
    visits: list            # [(id, min, max)] en orden SoA
    soa: dict               # (act, visit) -> X/O/-
    parts: dict             # pid -> row
    avail: dict             # pid -> {iso_weekday: (s, e)}
    free: dict              # res -> {day: [(s, e)]}  (minutos absolutos)
    closed: set
    initial: list           # cites_inicials
    incidents: list


def load() -> Data:
    groups, building = defaultdict(list), {}
    for r in rd("recursos.csv"):
        groups[r["group_id"]].append(r["resource_id"])
        building[r["resource_id"]] = r["edifici"]
    acts = {r["activity_id"]: dict(dur=int(r["durada_min"]), groups=r["grups_simultanis"].split(";"),
                                   name=r["nom"]) for r in rd("activitats.csv")}
    visits = [(r["visit_id"], int(r["dia_min"]), int(r["dia_max"])) for r in rd("visites.csv")]
    soa = {(r["activity_id"], v): r[v] for r in rd("schedule_of_activities.csv") for v, *_ in visits}
    parts = {r["participant_id"]: r for r in rd("participants.csv")}
    avail = defaultdict(dict)
    for r in rd("disponibilitat_participants.csv"):
        avail[r["participant_id"]][int(r["dia_setmana_iso"])] = (hm(r["inici"]), hm(r["fi"]))
    closed = {dnum(r["data"]) for r in rd("tancaments.csv")}
    free = defaultdict(lambda: defaultdict(list))
    for r in rd("calendaris_2027.csv"):
        if r["status"] != "FREE":
            continue
        d = dnum(r["data"])
        if d in closed:
            continue
        iv = free[r["resource_id"]][d]
        s, e = d * DAY + hm(r["inici"]), d * DAY + hm(r["fi"])
        if iv and iv[-1][1] == s:
            iv[-1] = (iv[-1][0], e)
        else:
            iv.append((s, e))
    return Data(dict(groups), building, acts, visits, soa, parts, dict(avail), free, closed,
                rd("cites_inicials.csv"), rd("incidencies.csv"))


# ------------------------------------------------- ocupación de recursos
def subtract(free, res, s, e):
    for d in range(s // DAY, (e - 1) // DAY + 1):
        out = []
        for a, b in free[res].get(d, []):
            if b <= s or a >= e:
                out.append((a, b))
            else:
                if a < s: out.append((a, s))
                if b > e: out.append((e, b))
        free[res][d] = out


def add_free(free, res, s, e):
    d = s // DAY
    iv = sorted(free[res].get(d, []) + [(s, e)])
    merged = []
    for a, b in iv:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    free[res][d] = merged


def copy_free(free):
    out = defaultdict(lambda: defaultdict(list))
    for r, days in free.items():
        for d, iv in days.items():
            out[r][d] = list(iv)
    return out


# ------------------------------------------------------------ el plan
@dataclass
class Booking:
    pid: str
    visit: str
    act: str
    start: int
    end: int
    res: tuple
    fixed: bool = False       # cita confirmada (no se mueve salvo incidencia)
    appt: str = ""

    def as_dict(self):
        return dict(pid=self.pid, visit=self.visit, act=self.act, start=fmt(self.start),
                    end=fmt(self.end), res=list(self.res), confirmed=self.fixed, appt=self.appt)


def required(D: Data, pid):
    p = D.parts[pid]
    tau = p["accepta_tau"] == "YES" and p["elegible_tau"] == "YES"
    out = []
    for v, *_ in D.visits:
        for a in D.acts:
            m = D.soa[(a, v)]
            if m == "X" or (m == "O" and tau):
                out.append((v, a))
    return out


def gap(D, a, b, ra, rb):
    """R08: máximo entre descanso tras a y traslado entre edificios (no se suman)."""
    rest = 15 if a == "A04" else 0
    ba = "B" if any(D.building[r] == "B" for r in ra) else "A"
    bb = "B" if any(D.building[r] == "B" for r in rb) else "A"
    return max(rest, 5 if ba == bb else 15)


@dataclass
class Ctx:
    """Modificaciones de un escenario sobre la base."""
    avail: dict | None = None            # pid -> override
    report_extra: dict = field(default_factory=dict)  # (pid, visit, act) -> días extra
    forbid: dict = field(default_factory=dict)        # (pid, visit, act) -> set(días)
    not_before: int = START


def candidates(D, free, pid, v, a, dlo, dhi, ctx: Ctx):
    av = (ctx.avail or {}).get(pid, D.avail[pid])
    dur = D.acts[a]["dur"]
    g1, g2 = D.acts[a]["groups"]
    out = []
    for d in range(dlo, dhi + 1):
        if d in D.closed or d in ctx.forbid.get((pid, v, a), ()):
            continue
        w = ddate(d).isoweekday()
        if w not in av:
            continue
        ps, pe = d * DAY + av[w][0], d * DAY + av[w][1]
        for r1 in D.groups[g1]:
            for s1, e1 in free[r1].get(d, []):
                for r2 in D.groups[g2]:
                    for s2, e2 in free[r2].get(d, []):
                        lo = max(s1, s2, ps, ctx.not_before)
                        hi = min(e1 - MARGIN, e2 - MARGIN, pe) - dur
                        if hi >= lo:
                            out.append((d, (r1, r2), lo, hi))
    return out


# ------------------------------------------------------------ CP-SAT
def solve_participant(D, free, pid, ctx: Ctx, fixed: list[Booking] = (), previous: dict | None = None,
                      time_limit=20.0, daily_cap=True):
    """Planifica todas las visitas de un participante sobre `free` (ya sin lo ocupado por otros).

    fixed: reservas que no se pueden mover (completadas o confirmadas).
    previous: {(visit, act): start} para penalizar cambios (replanificación estable, R10).
    Devuelve (bookings, info) o (None, causa).
    """
    p = D.parts[pid]
    d0lo, d0hi, d0pref = dnum(p["d0_min"]), dnum(p["d0_max"]), dnum(p["d0_preferit"])
    req = required(D, pid)
    fixed_by = {(b.visit, b.act): b for b in fixed}
    m = cp_model.CpModel()
    D0 = m.NewIntVar(d0lo, d0hi, "D0")
    H = 366 * DAY
    S, E, DAYX, CANDS = {}, {}, {}, {}
    res_iv = defaultdict(list)
    on_day = defaultdict(list)       # d -> [(lit, dur)]
    vwin = {v: (lo, hi) for v, lo, hi in D.visits}
    for v, a in req:
        dur = D.acts[a]["dur"]
        if (v, a) in fixed_by:
            b = fixed_by[(v, a)]
            S[v, a] = m.NewConstant(b.start)
            E[v, a] = m.NewConstant(b.end)
            d = b.start // DAY
            DAYX[v, a] = d
            m.Add(D0 >= d - vwin[v][1]); m.Add(D0 <= d - vwin[v][0])
            CANDS[v, a] = [(None, d, b.res)]
            on_day[d].append((1, dur))
            continue
        cs = candidates(D, free, pid, v, a, d0lo + vwin[v][0], d0hi + vwin[v][1], ctx)
        if not cs:
            g = "+".join(D.acts[a]["groups"])
            return None, (f"{a} ({D.acts[a]['name']}) de la visita {v}: no hay ninguna franja libre de "
                          f"{g} compatible con la disponibilidad de {pid} dentro de la ventana "
                          f"{fmt((d0lo + vwin[v][0]) * DAY)[:10]} – {fmt((d0hi + vwin[v][1]) * DAY)[:10]}")
        st = m.NewIntVar(min(c[2] for c in cs), max(c[3] for c in cs), f"s{v}{a}")
        S[v, a], E[v, a] = st, st + dur
        lits = []
        for d, rs, lo, hi in cs:
            x = m.NewBoolVar("")
            lits.append(x)
            m.Add(st >= lo).OnlyEnforceIf(x); m.Add(st <= hi).OnlyEnforceIf(x)
            m.Add(D0 >= d - vwin[v][1]).OnlyEnforceIf(x); m.Add(D0 <= d - vwin[v][0]).OnlyEnforceIf(x)
            for r in rs:
                res_iv[r].append(m.NewOptionalFixedSizeIntervalVar(st, dur + MARGIN, x, ""))
            on_day[d].append((x, dur))
        m.AddExactlyOne(lits)
        DAYX[v, a] = sum(x * c[0] for x, c in zip(lits, cs))
        CANDS[v, a] = list(zip(lits, [c[0] for c in cs], [c[1] for c in cs]))
    for ivs in res_iv.values():
        m.AddNoOverlap(ivs)

    # precedencias dentro de la visita (R01, R03, R04, R05, R06) y gap R08
    def rs_of(k):  # recursos posibles (para el edificio basta el grupo)
        return D.acts[k[1]]["groups"]

    def bgap(a, b):
        ga, gb = D.acts[a]["groups"], D.acts[b]["groups"]
        ba = "B" if set(ga) & BUILDING_B_GROUPS else "A"
        bb = "B" if set(gb) & BUILDING_B_GROUPS else "A"
        return max(15 if a == "A04" else 0, 5 if ba == bb else 15)

    def report(v, a):
        extra = ctx.report_extra.get((pid, v, a), 0)
        return (DAYX[v, a] + REPORT_DAYS[a] + extra) * DAY + 8 * 60

    order = []  # pares (a, b) con a antes que b
    for v, *_ in D.visits:
        va = [a for vv, a in req if vv == v]
        if not va:
            continue
        def has(x): return x in va
        if has("A01"):
            order += [("A01", b) for b in va if b != "A01"]
        if has("A03") and has("A02"): order.append(("A03", "A02"))
        if has("A08"):
            if has("A02"): order.append(("A02", "A08"))
            if has("A03") and v != "S": order.append(("A03", "A08"))
        if has("A09") and has("A08"): order.append(("A08", "A09"))
        if has("A10"):
            order += [(b, "A10") for b in va if b != "A10"]
        for x, y in order:
            if x in va and y in va:
                m.Add(S[v, y] >= E[v, x] + bgap(x, y))
        linked = {(x, y) for x, y in order} | {(y, x) for x, y in order}
        for i, x in enumerate(va):
            for y in va[i + 1:]:
                if (x, y) in linked:
                    continue
                o = m.NewBoolVar("")
                m.Add(S[v, y] >= E[v, x] + bgap(x, y)).OnlyEnforceIf(o)
                m.Add(S[v, x] >= E[v, y] + bgap(y, x)).OnlyEnforceIf(o.Not())
        order = []
        # informes (R04 / R05 / R09)
        if v == "S" and has("A08"):
            for a in ("A03", "A05", "A06"):
                if has(a):
                    m.Add(S[v, "A08"] >= report(v, a))
        if v in ("W8", "W16") and has("A05") and has("A08"):
            m.Add(S[v, "A08"] >= report(v, "A05"))
        if has("A06") and has("A07"):  # R06: días distintos
            m.Add(DAYX[v, "A06"] != DAYX[v, "A07"])
        if has("A09") and v == "B":   # R02: A09 exactamente D0
            m.Add(DAYX[v, "A09"] == D0)
    # R12: visitas en orden; ninguna empieza antes del cierre (A10) de la anterior
    vs = [v for v, *_ in D.visits if any(vv == v for vv, _ in req)]
    for v1, v2 in zip(vs, vs[1:]):
        for vv, a in req:
            if vv == v2:
                m.Add(S[v2, a] >= E[v1, "A10"] + 5)
    # R08: máximo de minutos activos por día
    cap = int(p["max_min_actius_dia"])
    present = []
    for d, items in on_day.items():
        if daily_cap:
            m.Add(sum(x * du for x, du in items) <= cap)
        y = m.NewBoolVar("")
        for x, _ in items:
            if isinstance(x, int):
                m.Add(y == 1)
            else:
                m.AddImplication(x, y)
        present.append(y)
    # objetivo P01: días presenciales, desviación D0, espera (amplitud de visita), cambios
    dev = m.NewIntVar(0, 400, "dev")
    m.AddAbsEquality(dev, D0 - d0pref)
    span = []
    for v in vs:
        first = m.NewIntVar(0, H, "")
        for vv, a in req:
            if vv == v:
                m.Add(first <= S[v, a])
        span.append(E[v, "A10"] - first)
    changes, reswap = [], []
    if previous:
        for k, (old, ores) in previous.items():
            if k in S and k not in fixed_by:
                c = m.NewBoolVar("")
                m.Add(S[k] == old).OnlyEnforceIf(c.Not())
                changes.append(c)
                reswap += [x for x, d, rs in CANDS[k] if tuple(rs) != tuple(ores)]
    m.Minimize(4000 * sum(present) + 600 * dev + sum(span) + 20000 * sum(changes) + 200 * sum(reswap))
    for k, (old, _) in (previous or {}).items():   # pista: el plan anterior
        if k in S and k not in fixed_by:
            m.AddHint(S[k], old)
    sol = cp_model.CpSolver()
    sol.parameters.max_time_in_seconds = time_limit
    sol.parameters.num_workers = 8
    st = sol.Solve(m)
    if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None, ("sin solución" if st == cp_model.INFEASIBLE else "tiempo agotado sin solución")
    out = []
    for v, a in req:
        if (v, a) in fixed_by:
            out.append(fixed_by[(v, a)])
            continue
        lit, d, rs = next((x, d, rs) for x, d, rs in CANDS[v, a] if sol.Value(x))
        s = sol.Value(S[v, a])
        out.append(Booking(pid, v, a, s, s + D.acts[a]["dur"], rs))
    info = dict(D0=ddate(sol.Value(D0)).isoformat(), d0_dev=sol.Value(dev),
                days=sum(sol.Value(y) for y in present), optimal=st == cp_model.OPTIMAL,
                changes=sum(sol.Value(c) for c in changes))
    return out, info


def diagnose(D, free, pid, ctx, fixed, previous):
    """R11: explicar por qué no hay agenda (sin relajar nada en el plan propuesto)."""
    r, why = solve_participant(D, free, pid, ctx, fixed, previous, time_limit=5)
    if r is None and why != "sin solución":
        return why
    r, _ = solve_participant(D, free, pid, ctx, fixed, previous, time_limit=10, daily_cap=False)
    if r is not None:
        return (f"Solo cabría superando el máximo diario de {D.parts[pid]['max_min_actius_dia']} min "
                "activos (R08): hay que repartir pruebas en más días con franjas que no existen.")
    return ("Las franjas libres existen por separado, pero no hay combinación que respete a la vez "
            "ventanas, orden de pruebas, plazos de informe y disponibilidad (R02–R06, R09).")


# ---------------------------------------------------------- plan base
def initial_fixed(D):
    out = defaultdict(list)
    for r in D.initial:
        d = dnum(r["data"])
        out[r["participant_id"]].append(Booking(r["participant_id"], r["visit_id"], r["activity_id"],
                                                d * DAY + hm(r["inici"]), d * DAY + hm(r["fi"]),
                                                tuple(r["resource_ids"].split(";")), True,
                                                r["appointment_id"]))
    return out


def book(free, bookings):
    for b in bookings:
        if b.appt:      # las confirmadas ya figuran como RESERVED en el calendario
            continue
        for r in b.res:
            subtract(free, r, b.start, b.end + MARGIN)


def plan_all(D, time_limit=20.0, log=print):
    free = copy_free(D.free)
    fixed = initial_fixed(D)
    plan, infos, fails = {}, {}, {}
    order = sorted(D.parts, key=lambda p: (dnum(D.parts[p]["d0_min"]), p))
    for pid in order:
        bs, info = solve_participant(D, free, pid, Ctx(), fixed.get(pid, []), time_limit=time_limit)
        if bs is None:
            fails[pid] = diagnose(D, free, pid, Ctx(), fixed.get(pid, []), None)
            log(f"  {pid}: SIN AGENDA — {fails[pid]}")
            continue
        book(free, bs)
        plan[pid], infos[pid] = bs, info
        log(f"  {pid}: D0 {info['D0']} (desv {info['d0_dev']} d), {info['days']} días presenciales"
            f"{'' if info['optimal'] else ' (factible)'}")
    return plan, infos, fails
