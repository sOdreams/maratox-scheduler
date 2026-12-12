"""Línea base «primer hueco libre»: cómo se haría la agenda a mano, sin optimizar.

Imita a una persona de coordinación con la agenda delante:
- atiende a los participantes por orden de D0 mínimo (como el plan de Hilván);
- prueba primero el D0 preferido y, si no cabe, el día más cercano dentro del rango;
- reserva cada prueba en el primer hueco libre que cumple el protocolo (ventanas R02,
  orden y precedencias R01/R03, informes R04/R05/R09, días distintos R06, recursos con
  margen R07, descansos, traslados y máximo diario R08, disponibilidad R09,
  citas confirmadas R10, orden de visitas R12), sin volver atrás para recolocar.

Usa los mismos datos, el mismo verificador independiente (run.verify) y las mismas
métricas (run.metrics) que Hilván, así que las cifras son comparables.

uso:  python baseline.py      → out/baseline.json
"""
import json
from collections import defaultdict
from pathlib import Path

import engine as e
import run
from engine import DAY, MARGIN, Booking, Ctx, dnum

OUT = Path(__file__).parent / "out"


def sequence(acts, cfg):
    """Orden de reserva dentro de una visita: respeta primera, orden, informes y última."""
    edges = set()
    first, last = cfg["primera"], cfg["ultima"]
    for a in acts:
        if first in acts and a != first:
            edges.add((first, a))
        if last in acts and a != last:
            edges.add((a, last))
    edges |= {(x, y) for x, y in cfg.get("ordre", []) if x in acts and y in acts}
    for rb in cfg.get("informes_abans", {}).values():
        edges |= {(x, rb["activitat"]) for x in rb["requereix"] if x in acts and rb["activitat"] in acts}
    out, pending = [], sorted(acts)
    while pending:
        a = next(a for a in pending if not any((x, a) in edges for x in pending if x != a))
        out.append(a)
        pending.remove(a)
    return out


def gap(D, cfg, x, x_res, y_res):
    """R08: descanso tras x o traslado entre edificios (el mayor de los dos)."""
    bx = "B" if any(D.building.get(r) == "B" for r in x_res) else "A"
    by = "B" if any(D.building.get(r) == "B" for r in y_res) else "A"
    return max(cfg.get("descans_posterior", {}).get(x, 0), 5 if bx == by else 15)


def first_fit(D, free, pid, d0, fixed):
    """Agenda de un participante con D0 fijo, prueba a prueba en el primer hueco. None si se atasca."""
    SD = e.proto(D, pid)
    cfg, p = SD["cfg"], D.parts[pid]
    req = e.required(D, pid)
    window = {v: (lo, hi) for v, lo, hi in SD["visits"]}
    d0v, d0a = cfg["d0"]["visita"], cfg["d0"]["activitat"]
    cap = int(p["max_min_actius_dia"])
    fixed_by = {(b.visit, b.act): b for b in fixed}
    fr = e.copy_free(free)
    ctx = Ctx()
    placed = list(fixed)                 # todo lo que ocupa al participante (para solapes y descansos)
    out, last = [], None
    for v, lo, hi in SD["visits"]:
        acts = [a for vv, a in req if vv == v]
        if not acts:
            continue
        dlo, dhi = d0 + lo, d0 + hi
        here = {}
        for a in sequence(acts, cfg):
            if (v, a) in fixed_by:       # R10: la cita confirmada se queda donde está
                b = fixed_by[(v, a)]
                if not dlo <= b.start // DAY <= dhi:
                    return None, f"la cita confirmada {b.appt} queda fuera de la ventana de {v}"
                out.append(b)
                here[a] = b
                last = b if last is None or b.end > last.end else last
                continue
            dur = D.acts[a]["dur"]
            ready = 0
            rb = cfg.get("informes_abans", {}).get(v)
            if rb and a == rb["activitat"]:
                ready = max([(here[x].start // DAY + cfg["dies_informe"][x]) * DAY + 480
                             for x in rb["requereix"] if x in here] or [0])
            other_day = {here[x].start // DAY for x, y in cfg.get("dies_diferents", []) if y == a and x in here}
            other_day |= {here[y].start // DAY for x, y in cfg.get("dies_diferents", []) if x == a and y in here}
            best = None
            start_day = max(dlo, last.start // DAY) if last else dlo
            for d, rs, s_lo, s_hi in e.candidates(D, fr, pid, v, a, start_day, dhi, ctx):
                if (v, a) == (d0v, d0a) and d != d0:
                    continue
                if d in other_day:
                    continue
                t = max(s_lo, ready)
                if last and d == last.start // DAY:
                    t = max(t, last.end + gap(D, cfg, last.act, last.res, rs))
                # ni solapes ni descansos rotos con lo que ya tiene ese día (incluidas las confirmadas)
                moved = True
                while moved and t <= s_hi:
                    moved = False
                    for b in placed:
                        if b.start // DAY != d:
                            continue
                        if t < b.end + gap(D, cfg, b.act, b.res, rs) and b.start < t + dur + gap(D, cfg, a, rs, b.res):
                            t, moved = b.end + gap(D, cfg, b.act, b.res, rs), True
                if t > s_hi:
                    continue
                busy = sum(b.end - b.start for b in placed if b.start // DAY == d)
                if busy + dur > cap:
                    continue
                if best is None or t < best[0]:
                    best = (t, rs)
            if best is None:
                return None, f"{a} ({D.acts[a]['name']}) de la visita {v}: no queda ningún hueco"
            t, rs = best
            b = Booking(pid, v, a, t, t + dur, rs)
            for r in rs:
                e.subtract(fr, r, t, t + dur + MARGIN)
            out.append(b)
            placed.append(b)
            here[a] = b
            last = b if last is None or b.end > last.end else last
    return out, ""


def plan_first_fit(D):
    free = e.copy_free(D.free)
    fixed = e.initial_fixed(D)
    plan, fails, d0s = {}, {}, {}
    for pid in sorted(D.parts, key=lambda p: (dnum(D.parts[p]["d0_min"]), p)):
        p = D.parts[pid]
        lo, hi, pref = dnum(p["d0_min"]), dnum(p["d0_max"]), dnum(p["d0_preferit"])
        why = ""
        for d0 in sorted(range(lo, hi + 1), key=lambda d: (abs(d - pref), d)):
            bs, why = first_fit(D, free, pid, d0, fixed.get(pid, []))
            if bs is not None:
                e.book(free, bs)
                plan[pid], d0s[pid] = bs, d0
                break
        else:
            fails[pid] = why
    return plan, fails, d0s


def summary(D, plan, d0s=None):
    """Cifras comparables de una agenda: las mismas para Hilván y para la línea base."""
    m = run.metrics(D, plan)
    anchor = {sid: (s["cfg"]["d0"]["visita"], s["cfg"]["d0"]["activitat"]) for sid, s in D.studies.items()}
    dev = 0
    for pid, bs in plan.items():
        v, a = anchor[e.proto(D, pid)["cfg"]["study_id"]]
        d0 = next(b.start // DAY for b in bs if (b.visit, b.act) == (v, a))
        dev += abs(d0 - dnum(D.parts[pid]["d0_preferit"]))
    return dict(participants=len(plan), activities=m["activities"], days=m["presential_days"],
                wait_hours=m["wait_hours"], d0_dev=dev, violations=len(run.verify(D, plan)))


def main():
    D = e.load()
    plan, fails, _ = plan_first_fit(D)
    errs = run.verify(D, plan)
    s = summary(D, plan)
    print(f"Primer hueco libre: {s['participants']}/{len(D.parts)} agendas completas · {s['days']} días · "
          f"{s['wait_hours']} h de espera · {s['d0_dev']} días de desviación del D0 · {len(errs)} infracciones")
    for pid, why in fails.items():
        print(f"  {pid}: sin agenda — {why}")
    for x in errs[:10]:
        print("   ", x)
    OUT.mkdir(exist_ok=True)
    data = dict(plan={p: [b.as_dict() for b in sorted(bs, key=lambda b: b.start)] for p, bs in plan.items()},
                fails=fails)
    (OUT / "baseline.json").write_text(json.dumps(data, ensure_ascii=False, indent=1))
    print("→ out/baseline.json")


if __name__ == "__main__":
    main()
