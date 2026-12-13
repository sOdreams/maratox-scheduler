"""Planifica NEURO-RUTA 02, verifica R01–R12, ejecuta E01–E06 y genera out/informe.html.

uso:  python run.py [segundos_por_participante]
"""
import datetime as dt
import html
import json
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path

import engine as e
from engine import DAY, MARGIN, Ctx, dnum, fmt, hm

OUT = Path(__file__).parent / "out"


# ------------------------------------------------------ verificador
# El verificador lee las reglas del centro directamente de los datos, no de las constantes del motor.
RULES = json.loads((e.DATA / "centre.json").read_text(encoding="utf-8"))
V_START = dnum(RULES["inici_planificacio"]) * DAY
V_MARGIN = RULES["marge_recurs_min"]
V_TRANSFER = RULES["trasllat_min"]
V_REPORT_AT = hm(RULES["hora_informes"])


def verify(D, plan, free0=None, avail=None, report_extra=None, blocked=(), since=None):
    """Comprobación independiente del solver. Devuelve lista de violaciones (texto)."""
    free0 = D.free if free0 is None else free0
    avail = D.avail if avail is None else avail
    report_extra = report_extra or {}
    errs = []
    use = defaultdict(list)
    confirmed = {b.appt: b for bs in e.initial_fixed(D).values() for b in bs}
    for pid, bs in plan.items():
        if pid not in D.parts:
            errs.append(f"{pid}: participante desconocido")
            continue
        p = D.parts[pid]
        by = {(b.visit, b.act): b for b in bs}
        if len(by) != len(bs):
            errs.append(f"{pid}: hay actividades duplicadas")
        req = set(e.required(D, pid))
        if set(by) != req:
            errs.append(f"{pid}: faltan {sorted(req - set(by))} / sobran {sorted(set(by) - req)}")
        SD = e.proto(D, pid)
        cfg = SD["cfg"]
        d0v, d0a = cfg["d0"]["visita"], cfg["d0"]["activitat"]
        anchor = by.get((d0v, d0a))
        d0 = anchor.start // DAY if anchor else None
        if d0 is None:
            errs.append(f"{pid}: falta la actividad que fija D0 (R02)")
        elif not dnum(p["d0_min"]) <= d0 <= dnum(p["d0_max"]):
            errs.append(f"{pid}: D0 fuera de rango (R02)")
        win = {v: (lo, hi) for v, lo, hi in SD["visits"]}
        for b in bs:
            if b.pid != pid:
                errs.append(f"{pid} {b.visit}/{b.act}: la cita pertenece a {b.pid}")
            if (b.visit, b.act) not in req:
                continue
            d = b.start // DAY
            lo, hi = win[b.visit]
            active = since is None or b.end > since
            if d0 is not None and not d0 + lo <= d <= d0 + hi:
                errs.append(f"{pid} {b.visit}/{b.act}: fuera de ventana (R02)")
            if b.end - b.start != D.acts[b.act]["dur"]:
                errs.append(f"{pid} {b.act}: duración incorrecta")
            if b.start < V_START and not b.appt:
                errs.append(f"{pid} {b.act}: antes del punto de partida")
            w = e.ddate(d).isoweekday()
            calendar = avail if active else D.avail
            av = calendar.get(pid, D.avail[pid]).get(w)
            if not av or not (d * DAY + av[0] <= b.start and b.end <= d * DAY + av[1]):
                errs.append(f"{pid} {b.visit}/{b.act} {fmt(b.start)}: fuera de disponibilidad (R09)")
            if d in D.closed:
                errs.append(f"{pid} {b.act}: día de cierre")
            groups = D.acts[b.act]["groups"]
            if len(groups) != len(b.res) or len(set(b.res)) != len(b.res):
                errs.append(f"{pid} {b.visit}/{b.act}: número de recursos incorrecto (R07)")
            is_confirmed = bool(b.appt and confirmed.get(b.appt) == b)
            if b.fixed != bool(b.appt) or (b.appt and not is_confirmed):
                errs.append(f"{pid} {b.visit}/{b.act}: la reserva confirmada no coincide con el calendario (R10)")
            for g, r in zip(groups, b.res):
                if r not in D.groups[g]:
                    errs.append(f"{pid} {b.act}: recurso {r} no es del grupo {g}")
                use[r].append((b.start, b.end + V_MARGIN, f"{pid}/{b.visit}/{b.act}"))
                if not is_confirmed and not any(s <= b.start and b.end + V_MARGIN <= en
                                               for s, en in free0.get(r, {}).get(d, [])):
                    errs.append(f"{pid} {b.visit}/{b.act} {fmt(b.start)}: {r} no está FREE (R07)")
                for (rr, s, en) in blocked:
                    if active and rr == r and b.start < en and s < b.end + V_MARGIN:
                        errs.append(f"{pid} {b.act}: usa {r} bloqueado")
        # precedencias
        for v, *_ in SD["visits"]:
            va = {a: b for (vv, a), b in by.items() if vv == v and (v, a) in req}
            if not va:
                continue
            def before(x, y):
                if x in va and y in va and not va[x].end <= va[y].start:
                    errs.append(f"{pid} {v}: {x} debe ir antes que {y}")
            for a in va:
                if a != cfg["primera"]: before(cfg["primera"], a)
                if a != cfg["ultima"]: before(a, cfg["ultima"])
            for x, y in cfg.get("ordre", []):
                before(x, y)
            rb = cfg.get("informes_abans", {}).get(v)
            if rb and rb["activitat"] in va:
                for a in rb["requereix"]:
                    if a in va:
                        ready = (va[a].start // DAY + cfg["dies_informe"][a]
                                 + report_extra.get((pid, v, a), 0)) * DAY + V_REPORT_AT
                        if va[rb["activitat"]].start < ready:
                            errs.append(f"{pid} {v}: {rb['activitat']} antes del informe de {a} (R04/R05/R09)")
            for x, y in cfg.get("dies_diferents", []):
                if x in va and y in va and va[x].start // DAY == va[y].start // DAY:
                    errs.append(f"{pid}: {x} y {y} el mismo día (R06)")
        # R12, solapes del participante con gap R08, máximo diario
        vorder = [v for v, *_ in SD["visits"]]
        bs_sorted = sorted((b for b in bs if (b.visit, b.act) in req), key=lambda b: b.start)
        for x, y in zip(bs_sorted, bs_sorted[1:]):
            if vorder.index(y.visit) < vorder.index(x.visit):
                errs.append(f"{pid}: visitas fuera de orden (R12)")
            if x.start // DAY == y.start // DAY:
                same = {D.building.get(r) for r in x.res} == {D.building.get(r) for r in y.res}
                move = V_TRANSFER["mateix_edifici" if same else "altre_edifici"]
                g = max(cfg.get("descans_posterior", {}).get(x.act, 0), move)
                if y.start < x.end + g:
                    errs.append(f"{pid} {fmt(x.start)}: {x.act}->{y.act} sin descanso/traslado (R08)")
        per_day = defaultdict(int)
        for b in bs:
            per_day[b.start // DAY] += b.end - b.start
        for d, mins in per_day.items():
            if mins > int(p["max_min_actius_dia"]):
                errs.append(f"{pid} {e.ddate(d)}: {mins} min activos > máximo (R08)")
    for r, iv in use.items():
        iv.sort()
        for (_, e1, n1), (s2, _, n2) in zip(iv, iv[1:]):
            if s2 < e1:
                errs.append(f"{r}: solape {n1} / {n2} (R07)")
    return errs


def metrics(D, plan):
    days = waits = 0
    for bs in plan.values():
        per = defaultdict(list)
        for b in bs:
            per[b.start // DAY].append(b)
        days += len(per)
        for d, l in per.items():
            l.sort(key=lambda b: b.start)
            waits += l[-1].end - l[0].start - sum(b.end - b.start for b in l)
    n = sum(len(bs) for bs in plan.values())
    return dict(participants=len(plan), activities=n, presential_days=days,
                avg_days=round(days / max(1, len(plan)), 1), wait_hours=round(waits / 60, 1))


# --------------------------------------------------------- escenarios
@dataclass
class IncidentContext:
    solver: Ctx
    available: dict
    participant_availability: dict
    blocked: list[tuple[str, int, int]]
    affected: set[str]
    released: set[str]
    notice: int


def incident_context(D, plan, inc, prior=None):
    typ, tgt = inc["type"], inc["target_id"]
    now = dt.datetime.fromisoformat(inc["trigger_at"])
    now_m = (now.date() - e.Y0).days * DAY + now.hour * 60 + now.minute
    if prior:
        now_m = max(now_m, prior.notice)
    ctx = Ctx(not_before=max(e.START, now_m))
    blocked, affected = [], set()
    avail = dict(prior.participant_availability if prior else D.avail)
    if prior:
        ctx.report_extra = dict(prior.solver.report_extra)
        ctx.forbid = {key: set(days) for key, days in prior.solver.forbid.items()}
    uday = None
    if typ in ("BLOCK_RESOURCE", "BLOCK_GROUP"):
        res = D.groups[tgt] if typ == "BLOCK_GROUP" else [tgt]
        per = inc["data_o_periode"].split("/")
        d1, d2 = dnum(per[0]), dnum(per[-1])
        for r in res:
            for d in range(d1, d2 + 1):
                s, en = d * DAY + hm(inc["inici"]), d * DAY + hm(inc["fi"])
                blocked.append((r, s, en))
    elif typ == "CANCEL_APPOINTMENT":
        affected.add(tgt)
    elif typ == "RESULT_DELAY":
        key = tgt, inc.get("visit") or "S", inc["reference"] or "A05"
        ctx.report_extra[key] = max(ctx.report_extra.get(key, 0), int(inc.get("dies") or 3))
        affected.add(tgt)
    elif typ == "PARTICIPANT_UNAVAILABLE":   # el participante avisa de que no puede venir un día
        uday = dnum(inc["data_o_periode"])
        affected.add(tgt)
        for b in plan[tgt]:
            ctx.forbid.setdefault((tgt, b.visit, b.act), set()).add(uday)
    elif typ == "LIMIT_AVAILABILITY":
        avail[tgt] = {2: (480, 720), 5: (480, 720)}
        affected.add(tgt)
    ctx.avail = avail
    released = set(prior.released) if prior else set()
    free = e.copy_free(prior.available if prior else D.free)
    for pid, bookings in plan.items():
        for b in bookings:
            if b.end <= now_m:
                continue
            hit = any(r in b.res and b.start < en and s < b.end + MARGIN for r, s, en in blocked)
            canceled = (typ in {"BLOCK_RESOURCE", "BLOCK_GROUP", "CANCEL_APPOINTMENT"}
                        and b.appt == inc.get("reference"))
            unavailable = pid == tgt and uday == b.start // DAY
            if hit or unavailable or (b.appt and canceled):
                affected.add(pid)
                if b.appt:
                    released.add(b.appt)
                    for r in b.res:
                        e.add_free(free, r, b.start, b.end + MARGIN)
            if b.appt and canceled and typ == "CANCEL_APPOINTMENT":
                ctx.forbid.setdefault((pid, b.visit, b.act), set()).add(b.start // DAY)
    if prior:
        blocked = prior.blocked + blocked
    return IncidentContext(ctx, free, avail, blocked, affected, released, now_m)


def is_hit(b, blocked):
    return any(r in b.res and b.start < en and s < b.end + MARGIN for r, s, en in blocked)


def locked(b, context):
    """R10: no se mueve lo ya hecho, lo que está en curso al llegar el aviso (salvo que el propio
    imprevisto lo impida) ni las citas confirmadas que el imprevisto no libera."""
    if b.end <= context.notice or (b.appt and b.appt not in context.released):
        return True
    if b.start < context.notice:
        forbidden = context.solver.forbid.get((b.pid, b.visit, b.act), ())
        return not is_hit(b, context.blocked) and b.start // DAY not in forbidden
    return False


def verify_incident(D, base, plan, context):
    errs = verify(D, plan, free0=context.available, avail=context.participant_availability,
                  report_extra=context.solver.report_extra, blocked=context.blocked, since=context.notice)
    for pid, bookings in plan.items():
        by = {(b.visit, b.act): b for b in bookings}
        for b in base[pid]:
            replacement = by.get((b.visit, b.act))
            keep = locked(b, context)
            if replacement != b and (keep or replacement and replacement.start < context.solver.not_before):
                errs.append(f"{pid} {b.visit}/{b.act}: se ha movido una cita protegida (R10)")
        for b in bookings:
            forbidden = context.solver.forbid.get((pid, b.visit, b.act), ())
            if b.appt in context.released or (b.end > context.notice and b.start // DAY in forbidden):
                errs.append(f"{pid} {b.visit}/{b.act}: la cita no respeta el imprevisto")
    return errs


def plan_changes(before, after):
    """Incluye cambios de sala o profesional aunque se conserve la hora."""
    changes = []
    for pid in sorted(after):
        old = {(b.visit, b.act): b for b in before[pid]}
        for b in after[pid]:
            o = old[(b.visit, b.act)]
            if o != b:
                changes.append(dict(pid=pid, visit=b.visit, act=b.act, old=fmt(o.start),
                                    new=fmt(b.start), new_end=fmt(b.end), confirmed=o.fixed,
                                    old_res=list(o.res), old_appt=o.appt, res=list(b.res), appt=b.appt))
    return changes


def apply_saved_changes(D, base, changes, *, check_source=False):
    """Reconstruye una alternativa guardada, incluidos los artefactos de la demo anteriores."""
    by = {pid: {(b.visit, b.act): b for b in bs} for pid, bs in base.items()}
    seen = set()
    for c in changes:
        key = c["visit"], c["act"]
        b = by[c["pid"]][key]
        booking_id = (b.pid, *key)
        if check_source and (booking_id in seen or c["old"] != fmt(b.start) or tuple(c["old_res"]) != b.res
                             or c.get("old_appt", b.appt) != b.appt):
            raise ValueError(f"{b.pid} {b.visit}/{b.act}: la cita original ha cambiado")
        seen.add(booking_id)
        start = dnum(c["new"][:10]) * DAY + hm(c["new"][11:])
        appt = c.get("appt", "")
        by[b.pid][key] = replace(b, start=start, end=start + D.acts[b.act]["dur"],
                                res=tuple(c["res"]), fixed=bool(appt), appt=appt)
    return {pid: list(bs.values()) for pid, bs in by.items()}


def run_incident(D, base, inc, time_limit, *, prior=None, allow_cascade=True, budget=None):
    """budget: segundos para calcular la alternativa compacta (solo en vivo).

    Sin budget el cálculo es el de siempre. Con budget, la propuesta «mover lo mínimo» (incluida la
    cascada) se calcula entera; la alternativa compacta reparte el tiempo entre los participantes
    y se descarta si no termina.
    """
    plan = {p: list(bs) for p, bs in base.items()}
    context = incident_context(D, plan, inc, prior)
    ctx, affected, released = context.solver, context.affected, context.released
    free = e.copy_free(context.available)
    for r, s, en in context.blocked:
        e.subtract(free, r, s, en)
    deadline = None
    timed_out = []

    def still_fits(fr, p, bookings, protected):
        """La agenda actual de un participante no afectado sigue siendo válida si cada reserva
        pendiente cabe en los recursos libres (ya sin bloqueos ni lo reservado por otros)."""
        for b in bookings:
            if (b.visit, b.act) in protected:
                continue
            if b.start < ctx.not_before or b.start // DAY in ctx.forbid.get((p, b.visit, b.act), ()):
                return False
            if not booking_fits(fr, b):
                return False
        return True

    def booking_fits(fr, b):
        return all(any(s <= b.start and b.end + MARGIN <= en for s, en in fr[r].get(b.start // DAY, []))
                   for r in b.res)

    def attempt(group, stable=True, base=None, tag=None, explain=True):
        bp = base or plan
        fr = e.copy_free(free)
        for p, bs in bp.items():
            if p not in group:
                e.book(fr, bs)
        res, notes = {}, []
        order = sorted(group, key=lambda p: (p not in affected, p))  # afectados primero
        budgeted = tag is not None and deadline is not None
        tl = time_limit
        for i, p in enumerate(order):
            if budgeted:   # el tiempo que queda se reparte entre los participantes pendientes
                left = deadline - time.monotonic()
                if left <= 0.5:   # sin tiempo: se descarta este intento entero
                    timed_out.append(tag)
                    notes += [dict(pid=q, cause="Sin tiempo de cálculo") for q in order[i:]]
                    break
                tl = min(time_limit, max(0.5, left / (len(order) - i)))
            old = bp[p]
            # R10: se conservan las completadas y las confirmadas que el imprevisto no toca
            protected = {(b.visit, b.act): b for b in plan[p] if locked(b, context)}
            fixed = list(protected.values())
            prev = {(b.visit, b.act): (b.start, b.res) for b in old if b.appt not in released}
            if stable and p not in affected and still_fits(fr, p, old, protected):
                # cascada: a quien no le afecta el imprevisto y aún cabe, no se le mueve nada
                e.book(fr, old)
                res[p] = list(old)
                continue
            if stable:
                new = None
                if p in affected and inc["type"] in {"BLOCK_RESOURCE", "BLOCK_GROUP"}:
                    quick = dict(protected)
                    for b in old:   # solo lo que sigue libre: otro afectado ya resuelto puede haberlo ocupado
                        if not is_hit(b, context.blocked) and b.appt not in released and booking_fits(fr, b):
                            quick[b.visit, b.act] = b
                    new, _ = e.solve_participant(D, fr, p, ctx, list(quick.values()), prev,
                                                 time_limit=min(tl, 1.0))
                if new is None:
                    new, info = e.solve_participant(D, fr, p, ctx, fixed, prev, time_limit=tl)
            else:   # alternativa: reoptimizar libremente (menos días), partiendo del plan actual
                new, info = e.solve_participant(D, fr, p, ctx, fixed, None, time_limit=tl,
                                                hint={k: v[0] for k, v in prev.items()})
            if new is None:
                if budgeted:   # con el tiempo repartido, un fallo se debe al tiempo: se descarta el intento
                    timed_out.append(tag)
                    notes += [dict(pid=q, cause="Sin tiempo de cálculo") for q in order[i:]]
                    break
                if info == "tiempo agotado sin solución":   # sin tiempo no es lo mismo que imposible (R11)
                    hint = {k: v[0] for k, v in prev.items()} if not stable else None
                    new, info = e.solve_participant(D, fr, p, ctx, fixed, prev if stable else None,
                                                    time_limit=2 * tl, hint=hint)
            if new is None:
                if info == "tiempo agotado sin solución":
                    notes.append(dict(pid=p, timeout=True, cause=(
                        "El motor no terminó en el tiempo de cálculo: no se ha demostrado que sea imposible. "
                        "Recalcular puede encontrar una agenda.")))
                else:
                    cause = e.diagnose(D, fr, p, ctx, fixed, prev) if explain else "sin agenda"
                    notes.append(dict(pid=p, cause=cause, timeout=cause.startswith(("tiempo agotado", "Con más"))))
                continue
            e.book(fr, new)
            res[p] = new
        return res, notes

    def errors(newp, notes):
        failed = {n["pid"] for n in notes}
        return verify_incident(D, plan, {p: bs for p, bs in {**plan, **newp}.items() if p not in failed}, context)

    # 1) mover solo a los afectados; 2) si no cabe o no pasa el verificador, recolocar a todos (cascada)
    newp, notes = attempt(set(affected))
    if allow_cascade and len(affected) < len(plan) and (notes or errors(newp, notes)):
        newp2, notes2 = attempt(set(plan))
        if (len(notes2), len(errors(newp2, notes2))) < (len(notes), len(errors(newp, notes))):
            newp, notes = newp2, notes2
    ndays = lambda bs: len({b.start // DAY for b in bs})
    failed = {n["pid"] for n in notes}
    baseline = metrics(D, plan)

    def option(key, label, newp):
        pl = {**plan, **newp}
        ch = plan_changes(plan, newp)
        moved = sorted({c["pid"] for c in ch})
        errs = verify_incident(D, plan, {p: bs for p, bs in pl.items() if p not in failed}, context)
        total = metrics(D, pl)
        return dict(key=key, label=label, changes=ch, moved=moved, violations=errs,
                    ok=not failed and not errs,
                    days_delta=sum(ndays(newp[p]) - ndays(plan[p]) for p in moved),
                    wait_delta=round(total["wait_hours"] - baseline["wait_hours"], 1),
                    days_after={p: ndays(newp[p]) for p in moved}, metrics=total)

    opts = [option("estable", "Mover lo mínimo", newp)]
    if opts[0]["ok"] and opts[0]["moved"]:   # R10 / P01
        # solo se reoptimiza a quien ya se movía; el resto queda como en la opción A
        # explain=False: si la alternativa no sale se descarta, no hace falta diagnosticarla
        # en modo determinista no se usa reloj: el resultado no dependería de la máquina
        deadline = None if budget is None or e.DETERMINISTIC else time.monotonic() + budget
        newpB, notesB = attempt(set(opts[0]["moved"]), stable=False, base={**plan, **newp},
                                tag="compacta", explain=False)
        if not notesB:
            b = option("compacta", "Menos días en el hospital", {**newp, **newpB})
            if b["ok"] and b["days_delta"] < opts[0]["days_delta"]:
                opts.append(b)
    A = opts[0]
    new_blocks = context.blocked[len(prior.blocked):] if prior else context.blocked
    return dict(id=inc["scenario_id"], type=inc["type"], action=inc["accio"], trigger=inc["trigger_at"],
                affected=sorted(affected), blocked=[(r, fmt(s), fmt(en)) for r, s, en in new_blocks],
                cutoff=fmt(context.notice),
                moved=A["moved"], changes=A["changes"], infeasible=notes, ok=A["ok"], violations=A["violations"],
                metrics=A["metrics"], options=opts, timed_out=sorted(set(timed_out)))


def capacity_alerts(D, plan):
    """E09: ocupación de recursos únicos (RM, PET) en las ventanas de selección."""
    out = []
    for g in ("PET", "RM"):
        r = D.groups[g][0]
        tot = sum(en - s for days in [D.free[r]] for d, iv in days.items()
                  if 31 <= d <= 90 for s, en in iv)
        used = sum(b.end - b.start + MARGIN for bs in plan.values() for b in bs
                   if r in b.res and 31 <= b.start // DAY <= 90)
        out.append(dict(group=g, resource=r, free_h=round(tot / 60, 1), used_h=round(used / 60, 1),
                        pct=round(100 * used / max(1, tot))))
    return out


# ------------------------------------------------------------ informe
def main():
    tl = float(sys.argv[1]) if len(sys.argv) > 1 else 15
    OUT.mkdir(exist_ok=True)
    D = e.load()
    print("Plan base")
    plan, infos, fails = e.plan_all(D, time_limit=tl)
    print("Mejora conjunta")
    m0 = metrics(D, plan)
    plan, infos = e.improve(D, plan, infos, time_limit=tl)
    print("  antes", m0, "\n  después", metrics(D, plan))
    errs = verify(D, plan)
    print(f"  verificador: {len(errs)} violaciones")
    for x in errs[:10]:
        print("   ", x)
    met = metrics(D, plan)
    incs = []
    for inc in D.incidents:
        print("Escenario", inc["scenario_id"])
        r = run_incident(D, plan, inc, tl)
        print(f"  afectados {r['affected']} · {len(r['changes'])} cambios · "
              f"{'OK' if r['ok'] else 'INVIABLE'} · {len(r['violations'])} violaciones")
        for n in r["infeasible"]:
            print(f"    {n['pid']}: {n['cause']}")
        incs.append(r)
    data = dict(metrics=met, metrics_before=m0,
                acts={a: dict(name=v["name"], dur=v["dur"], groups=v["groups"]) for a, v in D.acts.items()},
                studies={k: dict(nom=s["cfg"]["nom"], versio=s["cfg"]["versio"], descripcio=s["cfg"]["descripcio"],
                                 visits=[v for v, *_ in s["visits"]]) for k, s in D.studies.items()},
                parts={p: {k: r.get(k, "") for k in ("study_id", "d0_preferit", "d0_min", "d0_max", "accepta_tau", "elegible_tau",
                                              "max_min_actius_dia", "acompanyant_nps")}
                       for p, r in D.parts.items()},
                avail={p: {w: [fmt(a)[11:] if False else f"{a // 60:02d}:{a % 60:02d}",
                               f"{b // 60:02d}:{b % 60:02d}"] for w, (a, b) in av.items()}
                       for p, av in D.avail.items()},
                resources={g: rs for g, rs in D.groups.items()},
                clinic=e.rd("registre_clinic_demo.csv"),
                soa={f"{a}|{v}": x for (a, v), x in D.soa.items()},
                visits=[v for v, *_ in D.visits], infos=infos, fails=fails, violations=errs,
                capacity=capacity_alerts(D, plan),
                plan={p: [b.as_dict() for b in sorted(bs, key=lambda b: b.start)] for p, bs in plan.items()},
                incidents=incs)
    (OUT / "plan.json").write_text(json.dumps(data, ensure_ascii=False, indent=1))
    with open(OUT / "agenda.csv", "w", encoding="utf-8") as f:
        f.write("participant_id,visit_id,activity_id,activitat,data,inici,fi,resource_ids,status\n")
        for p, bs in sorted(plan.items()):
            for b in sorted(bs, key=lambda b: b.start):
                f.write(f"{p},{b.visit},{b.act},{D.acts[b.act]['name']},{fmt(b.start)[:10]},"
                        f"{fmt(b.start)[11:]},{fmt(b.end)[11:]},{';'.join(b.res)},"
                        f"{'CONFIRMED' if b.appt else 'PROPOSED'}\n")
    (OUT / "informe.html").write_text(render(D, data))
    print("→ out/informe.html, out/plan.json, out/agenda.csv · build.py genera la web")


WD = "dl dt dc dj dv ds dg".split()


def render(D, data):
    esc = html.escape
    names = {a: v["name"] for a, v in D.acts.items()}
    color = {"NEU": "#2f6f8f", "ENF": "#4f8a5b", "NPS": "#8a5fa8", "RM": "#b5651d", "PET": "#b23a48"}

    def dlabel(s):
        d = dt.date.fromisoformat(s[:10])
        return f"{WD[d.weekday()]} {d.day:02d}/{d.month:02d}"

    m = data["metrics"]
    rows = []
    for p, bs in sorted(data["plan"].items()):
        info = data["infos"][p]
        byv = defaultdict(list)
        for b in bs:
            byv[b["visit"]].append(b)
        cells = []
        for v, *_ in D.visits:
            l = byv.get(v, [])
            if not l:
                continue
            days = sorted({b["start"][:10] for b in l})
            chips = "".join(
                f'<span class="chip" style="--c:{color[D.acts[b["act"]]["groups"][0]]}" '
                f'title="{esc(names[b["act"]])} · {b["start"]}–{b["end"][11:]} · {"/".join(b["res"])}">'
                f'{b["act"]}</span>' for b in l)
            cells.append(f'<td><b>{v}</b> <small>{", ".join(dlabel(d) for d in days)}</small><div>{chips}</div></td>')
        rows.append(f'<tr><th>{p}<small>D0 {dlabel(info["D0"])} · {info["days"]} días</small></th>{"".join(cells)}</tr>')

    def inc_block(r):
        st = "ok" if r["ok"] else "bad"
        head = (f'<h3><span class="tag {st}">{"Replanificado" if r["ok"] else "Sin agenda válida"}</span> '
                f'{r["id"]} · {esc(r["action"])}</h3>'
                f'<p class="muted">Aviso: {r["trigger"].replace("T", " ")} · afectados: '
                f'{", ".join(r["affected"]) or "ninguno"} · {len(r["changes"])} citas cambian · '
                f'{len(r["violations"])} violaciones en la verificación</p>')
        ch = "".join(f'<tr><td>{c["pid"]}</td><td>{c["visit"]} {c["act"]} {esc(names[c["act"]])}</td>'
                     f'<td><s>{c["old"]}</s></td><td>{c["new"]}</td>'
                     f'<td>{"cita confirmada" if c["confirmed"] else ""}</td></tr>' for c in r["changes"][:30])
        more = f'<p class="muted">… y {len(r["changes"]) - 30} más</p>' if len(r["changes"]) > 30 else ""
        inf = "".join(f'<li><b>{n["pid"]}</b>: {esc(n["cause"])}</li>' for n in r["infeasible"])
        return (head + (f'<table class="t"><tr><th>Participante</th><th>Actividad</th><th>Antes</th>'
                        f'<th>Ahora</th><th></th></tr>{ch}</table>{more}' if ch else "")
                + (f'<div class="alert"><b>Alerta crítica (R11) — escalar a coordinación.</b> No se amplían '
                   f'ventanas ni se omiten pruebas obligatorias.<ul>{inf}</ul></div>' if inf else ""))

    cap = "".join(f'<li><b>{c["group"]}</b> ({c["resource"]}): {c["used_h"]} h usadas de {c["free_h"]} h '
                  f'libres en feb–mar → <b>{c["pct"]} %</b></li>' for c in data["capacity"])
    return f"""<!doctype html><html lang="ca"><meta charset="utf-8"><title>NEURO-RUTA 02 · planificació</title>
<style>
body{{font:15px/1.45 system-ui,sans-serif;margin:0;background:#f4f6f5;color:#1c2b33}}
main{{max-width:1300px;margin:auto;padding:28px}} h1{{margin:0 0 4px;font-size:26px}}
.muted,small{{color:#5b6b73}} small{{display:block;font-weight:400;font-size:12px}}
.kpis{{display:flex;gap:12px;flex-wrap:wrap;margin:18px 0}}
.kpi{{background:#fff;border-radius:10px;padding:12px 16px;min-width:150px;box-shadow:0 1px 2px #0001}}
.kpi b{{font-size:24px;display:block}}
section{{background:#fff;border-radius:12px;padding:18px 20px;margin:16px 0;box-shadow:0 1px 2px #0001;overflow-x:auto}}
table.grid td,table.grid th{{border-top:1px solid #e3e8e6;padding:8px;vertical-align:top;text-align:left;font-size:13px}}
.chip{{display:inline-block;border-radius:4px;padding:1px 5px;margin:2px 2px 0 0;font-size:11px;color:#fff;background:var(--c)}}
.t td,.t th{{padding:4px 10px;border-bottom:1px solid #eee;font-size:13px;text-align:left}}
.tag{{font-size:12px;padding:2px 8px;border-radius:99px;color:#fff;vertical-align:middle}}
.ok{{background:#2e7d4f}} .bad{{background:#b23a48}}
.alert{{background:#fbecee;border-left:4px solid #b23a48;padding:10px 14px;margin-top:8px}}
h3{{font-size:16px;margin:18px 0 2px}}
</style><main>
<h1>NEURO-RUTA 02 — agenda propuesta 2027</h1>
<p class="muted">Datos sintéticos del reto. Motor CP-SAT por participante sobre los calendarios reales (FREE + 10 min de margen) y
verificador independiente de R01–R12. Las citas propuestas requieren validación humana antes de confirmarse (R10).</p>
<div class="kpis">
<div class="kpi"><b>{m["participants"]}/10</b>participantes con agenda completa</div>
<div class="kpi"><b>{m["activities"]}</b>actividades programadas</div>
<div class="kpi"><b>{m["avg_days"]}</b>días presenciales por participante</div>
<div class="kpi"><b>{m["wait_hours"]} h</b>espera total entre pruebas del mismo día</div>
<div class="kpi"><b>{len(data["violations"])}</b>violaciones de reglas duras</div>
</div>
<section><h2>Agenda por participante y visita</h2>
<p class="muted">Pasa el ratón por cada prueba para ver hora y recursos. Colores: neurología, enfermería, neuropsicología, RM, PET.</p>
<table class="grid">{"".join(rows)}</table></section>
<section><h2>Capacidad (alerta preventiva E09)</h2><ul>{cap}</ul>
<p class="muted">RM y PET tienen un único equipo: son el cuello de botella de la selección.</p></section>
<section><h2>Imprevistos E01–E06 (cada uno sobre la base)</h2>
{"".join(inc_block(r) for r in data["incidents"])}</section>
</main></html>"""


if __name__ == "__main__":
    main()
