"""Cálculos extra sobre out/plan.json (no rehace el plan base):

- alternativas: para cada participante y cada día de sus visitas S y B, la agenda alternativa si nos
  dice «no puedo ese día» (asistente del paciente, escenario E10). Mínimo de cambios; no se aplica nada
  hasta que coordinación lo valida (R10).
- capacidad: simulador «¿y si…?» — cuántos participantes nuevos (D0 a partir del 12/04) caben uno a
  uno sobre el plan actual, con el calendario real y con un día más de PET por semana.

uso: python extras.py [segundos_por_cálculo]   → out/extras.json
"""
import datetime as dt
import json
import sys
from dataclasses import replace

import engine as e
from engine import DAY, Ctx, dnum, hm
from run import incident_context, plan_changes, verify_incident

OUT = e.Path(__file__).parent / "out"


def parse(s):
    return dnum(s[:10]) * DAY + hm(s[11:16])


def load_plan(data=None):
    if data is None:
        data = json.loads((OUT / "plan.json").read_text())
    return {p: [e.Booking(p, b["visit"], b["act"], parse(b["start"]), parse(b["end"]), tuple(b["res"]),
                          b["confirmed"], b["appt"]) for b in bs] for p, bs in data["plan"].items()}


def alternatives(D, plan, tl):
    out = {}
    for p in sorted(plan):
        free = e.copy_free(D.free)
        for q, bs in plan.items():
            if q != p:
                e.book(free, bs)
        out[p] = {}
        first2 = [v for v, *_ in e.proto(D, p)["visits"]][:2]
        for d in sorted({b.start // DAY for b in plan[p] if b.visit in first2}):
            fr = e.copy_free(free)
            on_day = [b for b in plan[p] if b.appt and b.start // DAY == d]
            for b in on_day:  # una cita confirmada de ese día se libera
                for r in b.res:
                    e.add_free(fr, r, b.start, b.end + e.MARGIN)
            ctx = Ctx(forbid={(p, b.visit, b.act): {d} for b in plan[p]})
            fixed = [b for b in plan[p] if b.appt and b not in on_day]
            prev = {(b.visit, b.act): (b.start, b.res) for b in plan[p] if b not in on_day}
            new, info = e.solve_participant(D, fr, p, ctx, fixed, prev, time_limit=tl)
            key = e.ddate(d).isoformat()
            if new is None:
                out[p][key] = dict(ok=False, cause=info)
                continue
            candidate = {**plan, p: new}
            incident = unavailable(p, key)
            errs = verify_incident(D, plan, candidate, incident_context(D, plan, incident))
            out[p][key] = (dict(ok=False, cause="; ".join(errs)) if errs
                           else dict(ok=True, changes=plan_changes(plan, {p: new})))
        print("alternativas", p, len(out[p]), flush=True)
    return out


def unavailable(pid, day):
    return dict(type="PARTICIPANT_UNAVAILABLE", target_id=pid, data_o_periode=day,
                trigger_at="2027-01-31T08:00")


def hours(free, r, d1, d2):
    return sum(b - a for d in range(d1, d2 + 1) for a, b in free[r].get(d, [])) / 60


def capacity(D, plan, n=30, tl=5.0):
    base = e.copy_free(D.free)
    for bs in plan.values():
        e.book(base, bs)
    days, d = [], dt.date(2027, 4, 12)
    while len(days) < n:
        if d.isoweekday() <= 5 and (d - e.Y0).days not in D.closed:
            days.append(d)
        d += dt.timedelta(days=1)
    w1, w2 = dnum("2027-03-15"), dnum("2027-05-31")   # ventanas de selección de los nuevos
    res = {}
    for variant in ("actual", "pet_lunes"):
        free = e.copy_free(base)
        if variant == "pet_lunes":
            for dd in range(dnum("2027-02-01"), dnum("2027-12-31")):
                if e.ddate(dd).isoweekday() == 1 and dd not in D.closed:
                    for r in D.groups["PET"] + D.groups["SALA_PET"]:
                        e.add_free(free, r, dd * DAY + 480, dd * DAY + 840)
        pet0 = hours(free, "PET01", w1, w2)
        parts, avail = dict(D.parts), dict(D.avail)
        DD = replace(D, parts=parts, avail=avail)
        rows, diagnosed = [], 0
        for i, d0 in enumerate(days):
            pid = f"N{i + 1:02d}"
            parts[pid] = dict(d0_preferit=d0.isoformat(), d0_min=(d0 - dt.timedelta(2)).isoformat(),
                              d0_max=(d0 + dt.timedelta(3)).isoformat(),
                              accepta_tau="YES" if i % 3 == 0 else "NO", elegible_tau="YES",
                              max_min_actius_dia="240")
            avail[pid] = {w: (480, 900) for w in range(1, 6)}
            bs, info = e.solve_participant(DD, free, pid, Ctx(), time_limit=tl)
            if bs is None:
                cause = info
                if diagnosed < 2:
                    cause = e.diagnose(DD, free, pid, Ctx(), [], None)
                    diagnosed += 1
                rows.append(dict(pid=pid, d0=d0.isoformat(), ok=False, tau=i % 3 == 0, cause=cause))
            else:
                e.book(free, bs)
                rows.append(dict(pid=pid, d0=info["D0"], ok=True, tau=i % 3 == 0, days=info["days"],
                                 pet=round(hours(free, "PET01", w1, w2), 1)))
            print(variant, pid, rows[-1]["ok"], flush=True)
        res[variant] = dict(rows=rows, pet_free_h=round(pet0, 1),
                            pet_left_h=round(hours(free, "PET01", w1, w2), 1))
    return res


if __name__ == "__main__":
    tl = float(sys.argv[1]) if len(sys.argv) > 1 else 5
    D = e.load()
    plan = load_plan()
    out = dict(capacity=capacity(D, plan, tl=tl), alternatives=alternatives(D, plan, tl))
    (OUT / "extras.json").write_text(json.dumps(out, ensure_ascii=False))
    print("→ out/extras.json")
