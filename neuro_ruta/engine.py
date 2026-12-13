"""NEURO-RUTA 02: planificador y replanificador sobre los datos oficiales del reto.

Todo el protocolo (visitas, SoA, actividades, recursos, reglas de informes) se lee de
los CSV de `data/`; el código solo conoce la semántica de las columnas.
Tiempo: minutos desde 2027-01-01 00:00 (día d = d*1440).
"""
from __future__ import annotations

import csv
import json
import os
import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ortools.sat.python import cp_model

DATA = Path(__file__).parent / "data"
Y0 = dt.date(2027, 1, 1)
DAY = 1440


def rd(name):
    with open(name if isinstance(name, Path) else DATA / name, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def dnum(s): return (dt.date.fromisoformat(s) - Y0).days
def hm(s): h, m = s.split(":"); return int(h) * 60 + int(m)
def ddate(d): return Y0 + dt.timedelta(days=d)
def fmt(t): return f"{ddate(t // DAY).isoformat()} {t % DAY // 60:02d}:{t % 60:02d}"


# Reglas del centre, comunes a todos los estudios: data/centre.json
CENTRE = json.loads((DATA / "centre.json").read_text(encoding="utf-8"))
START = dnum(CENTRE["inici_planificacio"]) * DAY   # nada nuevo antes de este momento
MARGIN = CENTRE["marge_recurs_min"]                # R07: minutos tras cada actividad en cada recurso
TRANSFER = CENTRE["trasllat_min"]                  # R08: traslado en el mismo edificio o entre edificios
REPORT_AT = hm(CENTRE["hora_informes"])            # R09: hora a la que están listos los informes
VISIT_GAP = CENTRE["pausa_entre_visites_min"]      # R12: entre el cierre de una visita y la siguiente
WEIGHTS = CENTRE["pesos_objectiu"]                 # P01

# CP-SAT. Por defecto usa varios hilos con un límite de tiempo real: rápido, pero el resultado puede
# variar entre ejecuciones y máquinas. HILVAN_DETERMINISTIC=1 usa un hilo y tiempo determinista:
# mismo resultado en cualquier máquina, unas 8 veces más lento. Para regenerar resultados publicados.
DETERMINISTIC = os.environ.get("HILVAN_DETERMINISTIC") == "1"
SEED = 20270131


def _cpus():
    if hasattr(os, "process_cpu_count"):
        return os.process_cpu_count() or 1
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0))
    return os.cpu_count() or 1


WORKERS = int(os.environ.get("HILVAN_WORKERS") or min(8, _cpus()))


def new_solver(time_limit):
    sol = cp_model.CpSolver()
    sol.parameters.random_seed = SEED
    if DETERMINISTIC:
        sol.parameters.num_workers = 1
        sol.parameters.max_deterministic_time = time_limit
    else:
        sol.parameters.num_workers = WORKERS
        sol.parameters.max_time_in_seconds = time_limit
    return sol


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
    studies: dict = field(default_factory=dict)   # study_id -> dict(cfg, visits, soa)
    default: str = ""                             # estudio por defecto (participantes sin study_id)


def load() -> Data:
    groups, building = defaultdict(list), {}
    for r in rd("recursos.csv"):
        groups[r["group_id"]].append(r["resource_id"])
        building[r["resource_id"]] = r["edifici"]
    acts = {r["activity_id"]: dict(dur=int(r["durada_min"]), groups=r["grups_simultanis"].split(";"),
                                   name=r["nom"]) for r in rd("activitats.csv")}
    for a, act in acts.items():   # R08 necesita saber en qué edificio se hace cada prueba
        sites = {building[r] for g in act["groups"] for r in groups[g]}
        if len(sites) != 1:
            raise ValueError(f"{a}: sus recursos están en varios edificios ({', '.join(sorted(sites))}); "
                             "cada prueba debe hacerse en un único edificio")
        act["site"] = sites.pop()
    visits = [(r["visit_id"], int(r["dia_min"]), int(r["dia_max"])) for r in rd("visites.csv")]
    soa = {(r["activity_id"], v): r[v] for r in rd("schedule_of_activities.csv") for v, *_ in visits}
    parts = {r["participant_id"]: r for r in rd("participants.csv")}
    avail = defaultdict(dict)
    for r in rd("disponibilitat_participants.csv"):
        avail[r["participant_id"]][int(r["dia_setmana_iso"])] = (hm(r["inici"]), hm(r["fi"]))
    # cada estudio = protocolo como datos: visitas, SoA y reglas del motor (protocol.json)
    cfg = json.loads((DATA / "protocol.json").read_text())
    studies = {cfg["study_id"]: dict(cfg=cfg, visits=visits, soa=soa)}
    for pj in sorted((DATA / "estudis").glob("*/protocol.json")):
        c, base = json.loads(pj.read_text()), pj.parent
        vv = [(r["visit_id"], int(r["dia_min"]), int(r["dia_max"])) for r in rd(base / "visites.csv")]
        so = {(r["activity_id"], v): r[v] for r in rd(base / "schedule_of_activities.csv") for v, *_ in vv}
        studies[c["study_id"]] = dict(cfg=c, visits=vv, soa=so)
        parts.update({r["participant_id"]: r for r in rd(base / "participants.csv")})
        for r in rd(base / "disponibilitat_participants.csv"):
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
                rd("cites_inicials.csv"), rd("incidencies.csv"), studies, cfg["study_id"])


def proto(D: Data, pid):
    """Protocolo (visitas, SoA, reglas) del estudio del participante."""
    return D.studies[D.parts[pid].get("study_id") or D.default]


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
    s = proto(D, pid)
    out = []
    for v, *_ in s["visits"]:
        for a in D.acts:
            m = s["soa"].get((a, v), "-")
            if m == "X" or (m == "O" and tau):
                out.append((v, a))
    return out


def transfer_gap(D, cfg, a, b):
    """R08: el mayor entre el descanso tras a y el traslado de a a b (no se suman)."""
    move = TRANSFER["mateix_edifici" if D.acts[a]["site"] == D.acts[b]["site"] else "altre_edifici"]
    return max(cfg.get("descans_posterior", {}).get(a, 0), move)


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
                      time_limit=20.0, daily_cap=True, upto=None, hint=None):
    """Planifica todas las visitas de un participante sobre `free` (ya sin lo ocupado por otros).

    fixed: reservas que no se pueden mover (completadas o confirmadas).
    previous: {(visit, act): (start, recursos)} para penalizar cambios (R10).
    Devuelve (bookings, info) o (None, causa).
    """
    p = D.parts[pid]
    d0lo, d0hi, d0pref = dnum(p["d0_min"]), dnum(p["d0_max"]), dnum(p["d0_preferit"])
    req = required(D, pid)
    SD = proto(D, pid)
    cfg, VIS = SD["cfg"], SD["visits"]
    FIRST, LAST = cfg["primera"], cfg["ultima"]
    if upto is not None:   # diagnóstico: solo las primeras `upto` visitas
        keep = [v for v, *_ in VIS][:upto]
        req = [(v, a) for v, a in req if v in keep]
    fixed_by = {(b.visit, b.act): b for b in fixed}
    m = cp_model.CpModel()
    D0 = m.NewIntVar(d0lo, d0hi, "D0")
    H = 366 * DAY
    S, E, DAYX, CANDS = {}, {}, {}, {}
    res_iv = defaultdict(list)
    on_day = defaultdict(list)       # d -> [(lit, dur)]
    vwin = {v: (lo, hi) for v, lo, hi in VIS}
    for v, a in req:
        key = v, a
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
            for r in b.res:
                res_iv[r].append(m.NewFixedSizeIntervalVar(b.start, dur + MARGIN, ""))
            continue
        cs = candidates(D, free, pid, v, a, d0lo + vwin[v][0], d0hi + vwin[v][1], ctx)
        if not cs:
            g = "+".join(D.acts[a]["groups"])
            return None, (f"{a} ({D.acts[a]['name']}) de la visita {v}: no hay ninguna franja libre de "
                          f"{g} compatible con la disponibilidad de {pid} dentro de la ventana "
                          f"{fmt((d0lo + vwin[v][0]) * DAY)[:10]} – {fmt((d0hi + vwin[v][1]) * DAY)[:10]}")
        lo_start, hi_start = min(c[2] for c in cs), max(c[3] for c in cs)
        st = m.NewIntVar(lo_start, hi_start, f"s{v}{a}")
        S[v, a], E[v, a] = st, st + dur
        preferred_start, preferred_resources = (previous or {}).get(key, (None, ()))
        preferred_start = (hint or {}).get(key, preferred_start)
        if preferred_start is not None and lo_start <= preferred_start <= hi_start:
            m.AddHint(st, preferred_start)
        candidate_hint = next((i for i, (_, rs, lo, hi) in enumerate(cs)
                               if rs == preferred_resources and preferred_start is not None
                               and lo <= preferred_start <= hi), None)
        lits = []
        for i, (d, rs, lo, hi) in enumerate(cs):
            x = m.NewBoolVar("")
            lits.append(x)
            if candidate_hint is not None:
                m.AddHint(x, int(i == candidate_hint))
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
    def bgap(a, b):
        return transfer_gap(D, cfg, a, b)

    def report(v, a):
        extra = ctx.report_extra.get((pid, v, a), 0)
        return (DAYX[v, a] + cfg["dies_informe"][a] + extra) * DAY + REPORT_AT

    for v, *_ in VIS:
        va = [a for vv, a in req if vv == v]
        if not va:
            continue
        def has(x): return x in va
        order = []  # pares (a, b) con a antes que b (protocol.json: primera, ordre, ultima)
        if has(FIRST):
            order += [(FIRST, b) for b in va if b != FIRST]
        order += [(x, y) for x, y in cfg.get("ordre", []) if has(x) and has(y)]
        if has(LAST):
            order += [(b, LAST) for b in va if b != LAST]
        order = list(dict.fromkeys(order))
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
        # informes que deben estar listos antes de una actividad (R04 / R05 / R09)
        rb = cfg.get("informes_abans", {}).get(v)
        if rb and has(rb["activitat"]):
            for a in rb["requereix"]:
                if has(a):
                    m.Add(S[v, rb["activitat"]] >= report(v, a))
        for x, y in cfg.get("dies_diferents", []):   # R06: días distintos
            if has(x) and has(y):
                m.Add(DAYX[v, x] != DAYX[v, y])
        if v == cfg["d0"]["visita"] and has(cfg["d0"]["activitat"]):   # R02: la actividad ancla es el D0
            m.Add(DAYX[v, cfg["d0"]["activitat"]] == D0)
    # R12: visitas en orden; ninguna empieza antes del cierre de la anterior
    vs = [v for v, *_ in VIS if any(vv == v for vv, _ in req)]
    for v1, v2 in zip(vs, vs[1:]):
        for vv, a in req:
            if vv == v2:
                m.Add(S[v2, a] >= E[v1, LAST] + VISIT_GAP)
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
        span.append(E[v, LAST] - first)
    changes, reswap = [], []
    if previous:
        for k, (old, ores) in previous.items():
            if k in S and k not in fixed_by:
                c = m.NewBoolVar("")
                m.Add(S[k] == old).OnlyEnforceIf(c.Not())
                changes.append(c)
                reswap += [x for x, d, rs in CANDS[k] if tuple(rs) != tuple(ores)]
    w = WEIGHTS
    m.Minimize(w["dia_presencial"] * sum(present) + w["dia_desviacio_d0"] * dev
               + w["minut_durada_visita"] * sum(span) + w["cita_moguda"] * sum(changes)
               + w["canvi_recurs"] * sum(reswap))
    sol = new_solver(time_limit)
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
                changes=sum(sol.Value(c) for c in changes), obj=sol.ObjectiveValue())
    return out, info


def diagnose(D, free, pid, ctx, fixed, previous):
    """R11: explicar por qué no hay agenda, con la visita y la regla que lo impiden.

    Nunca relaja nada en el plan propuesto: las pruebas relajadas solo sirven para explicar.
    """
    r, why = solve_participant(D, free, pid, ctx, fixed, previous, time_limit=5)
    if r is None and why != "sin solución":
        return why
    if r is not None:
        return "Con más tiempo de cálculo sí hay agenda: repetir el cálculo."
    SD = proto(D, pid)
    d0v, d0a = SD["cfg"]["d0"]["visita"], SD["cfg"]["d0"]["activitat"]
    names = [v for v, *_ in SD["visits"]]
    p = D.parts[pid]
    bad = None
    for k in range(1, len(names) + 1):
        r, _ = solve_participant(D, free, pid, ctx, fixed, None, time_limit=5, upto=k)
        if r is None:
            bad = names[k - 1]
            break
    if bad is None:
        return "No se encontró agenda en el tiempo disponible (no se ha demostrado inviable)."
    lo, hi = next((lo, hi) for v, lo, hi in SD["visits"] if v == bad)
    d0lo, d0hi = dnum(p["d0_min"]), dnum(p["d0_max"])
    av = (ctx.avail or {}).get(pid, D.avail[pid])
    wd = "lun mar mié jue vie sáb dom".split()
    dias_part = ", ".join(wd[w - 1] for w in sorted(av))
    acts = [a for v, a in required(D, pid) if v == bad]
    detail = []
    for a in acts:
        cs = candidates(D, free, pid, bad, a, d0lo + lo, d0hi + hi, ctx)
        ndays = len({c[0] for c in cs})
        if ndays <= 3:
            detail.append(f"{a} {D.acts[a]['name']}: solo {ndays} día(s) posibles")
    extra = ""
    r, _ = solve_participant(D, free, pid, ctx, fixed, None, time_limit=5, upto=names.index(bad) + 1,
                             daily_cap=False)
    if r is not None:
        extra = (f" Cabría si se superase el máximo diario de {p['max_min_actius_dia']} min (R08), "
                 "pero no hay días suficientes para repartir las pruebas.")
    if bad == d0v:
        dd = [ddate(d) for d in range(d0lo, d0hi + 1)]
        ok = [x for x in dd if x.isoweekday() in av and (x - Y0).days not in D.closed]
        if not ok:
            return (f"La visita {bad} es imposible: {D.acts[d0a]['name']} ({d0a}) debe ser exactamente el D0, "
                    f"el D0 debe caer entre {ddate(d0lo)} y {ddate(d0hi)}, y {pid} solo puede venir "
                    f"{dias_part}. Ningún día del rango coincide.")
    alldays = sorted({c[0] for a in acts for c in candidates(D, free, pid, bad, a, d0lo + lo, d0hi + hi, ctx)})
    if bad == d0v:   # la actividad ancla fija el D0; el resto de la visita va en su ventana alrededor
        d0s = sorted({c[0] for c in candidates(D, free, pid, bad, d0a, d0lo, d0hi, ctx)})
        alldays = sorted({d for d in alldays if any(x + lo <= d <= x + hi for x in d0s)})
    for x, y in SD["cfg"].get("dies_diferents", []):   # R06: dos pruebas que deben ir en días distintos
        if x in acts and y in acts:
            dd = ({c[0] for c in candidates(D, free, pid, bad, x, d0lo + lo, d0hi + hi, ctx)}
                  | {c[0] for c in candidates(D, free, pid, bad, y, d0lo + lo, d0hi + hi, ctx)})
            if len(dd) < 2:
                quedan = f"solo queda el {ddate(min(dd)).strftime('%d/%m/%Y')}" if dd else "no queda ningún día"
                return (f"La visita {bad} es imposible para {pid}: {D.acts[x]['name']} y {D.acts[y]['name']} deben "
                        f"hacerse en días distintos (R06), pero con su disponibilidad ({dias_part}) y las franjas "
                        f"libres del equipo {quedan} para las dos. Opciones para coordinación: ampliar la "
                        "disponibilidad del participante o habilitar una franja extraordinaria del equipo. "
                        "No se omiten pruebas ni se amplía la ventana (R11).")
    need = sum(D.acts[a]["dur"] for a in acts)
    if len(alldays) == 1:
        d = alldays[0]
        w = av[ddate(d).isoweekday()]
        return (f"La visita {bad} solo puede hacerse el {ddate(d).strftime('%d/%m/%Y')} (único día que encaja "
                f"con la ventana R02 y con la disponibilidad {dias_part} de {pid}). Ese día necesita {need} min "
                f"de pruebas más descansos/traslados, pero {pid} solo tiene {w[1] - w[0]} min disponibles y un "
                f"máximo de {p['max_min_actius_dia']} min activos (R08). "
                "Opciones para coordinación: ampliar la franja del participante ese día o que traiga "
                "disponibilidad otro día de la ventana. No se omiten pruebas ni se amplía la ventana (R11).")
    return (f"La visita {bad} no cabe dentro de su ventana (R02) con la disponibilidad de {pid} "
            f"({dias_part}) y las franjas libres de los recursos."
            + (" Cuellos de botella: " + "; ".join(detail) + "." if detail else "") + extra
            + " Opciones para coordinación: ampliar la disponibilidad del participante o habilitar franjas "
              "extraordinarias del recurso limitante.")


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


def improve(D, plan, infos, rounds=2, time_limit=8.0, log=print):
    """Optimización conjunta por vecindarios: replanifica a cada participante con los demás fijos
    y acepta el cambio si mejora su objetivo. Deshace el sesgo de «el primero elige»."""
    fixed0 = initial_fixed(D)
    for rnd in range(rounds):
        gained = 0
        for pid in sorted(plan, key=lambda p: -infos[p]["obj"]):
            free = copy_free(D.free)
            for q, bs in plan.items():
                if q != pid:
                    book(free, bs)
            hint = {(b.visit, b.act): b.start for b in plan[pid]}
            bs, info = solve_participant(D, free, pid, Ctx(), fixed0.get(pid, []), time_limit=time_limit,
                                         hint=hint)
            if bs is not None and info["obj"] < infos[pid]["obj"] - 0.5:
                gained += infos[pid]["obj"] - info["obj"]
                plan[pid], infos[pid] = bs, info
        log(f"  ronda {rnd + 1}: mejora {gained:.0f} puntos")
        if not gained:
            break
    return plan, infos
