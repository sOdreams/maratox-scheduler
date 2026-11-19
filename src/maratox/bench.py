"""Benchmark reproducible: CP-SAT frente a la línea base greedy.

Todas las métricas las calcula el verificador independiente, igual para ambos
métodos. Se reporta la mediana sobre semillas.
"""
from __future__ import annotations

import statistics
from collections import Counter
from datetime import datetime, time

from .cpsat import SolveOptions, solve
from .generator import generate
from .greedy import greedy
from .replan import ReplanRequest, ResourceDown, replan
from .report import markdown_table
from .verifier import verify
from .warmstart import solo_trip_lower_bound

COLUMNS = [
    ("method", "Método"),
    ("pct_scheduled", "% pruebas planificadas"),
    ("pct_complete", "% participantes completos"),
    ("trips_total", "Viajes (total)"),
    ("trips_mean", "Viajes/participante"),
    ("span_mean", "Min en hospital/viaje"),
    ("wait_mean", "Espera/viaje (min)"),
    ("days_to_complete_mean", "Días hasta completar"),
    ("soft_violations", "Reglas blandas incumplidas"),
    ("hard_violations", "Violaciones duras"),
    ("time_s", "Tiempo (s)"),
]


def _median_row(rows: list[dict], method: str) -> dict:
    out = {"method": method}
    for key, _ in COLUMNS[1:]:
        vals = [r[key] for r in rows if isinstance(r.get(key), (int, float))]
        if vals:
            m = statistics.median(vals)
            out[key] = round(m, 2) if isinstance(m, float) else m
    return out


REPLAN_COLUMNS = [
    ("method", "Replanificación tras avería de la RM"),
    ("changes", "Citas cambiadas"),
    ("affected", "Participantes a llamar"),
    ("pct_scheduled", "% pruebas planificadas"),
    ("hard_violations", "Violaciones duras"),
    ("time_s", "Tiempo (s)"),
]


def _replan_rows(inst, plan, opts: SolveOptions) -> list[dict]:
    """Escenario fijo: la RM no funciona el día en que más RM había planificadas."""
    mri = Counter(a.start.date() for a in plan.appointments if a.test == "mri")
    if not mri:
        return []
    req = ReplanRequest(now=datetime.combine(inst.start_date, time(0, 0)),
                        events=[ResourceDown(resource="mri", dates=[mri.most_common(1)[0][0]])])
    rows = []
    for stable, label in ((True, "Estable (mínimo de cambios)"), (False, "Desde cero")):
        res = replan(inst, plan, req, opts, stable=stable)
        rep = verify(res.instance, res.schedule)
        rows.append({"method": label, "changes": len(res.changes),
                     "affected": len({c.participant for c in res.changes}),
                     "pct_scheduled": rep.metrics["pct_scheduled"], "hard_violations": len(rep.violations),
                     "time_s": res.schedule.meta.get("time_s", 0.0)})
    return rows


def run(sizes: list[int], seeds: list[int], time_limit: float = 20.0, workers: int | None = None,
        lower_bound: bool = True, replan_scenario: bool = True, progress=print) -> str:
    opts = SolveOptions(time_limit_s=time_limit, **({"workers": workers} if workers else {}))
    sections = []
    for n in sizes:
        per_method: dict[str, list[dict]] = {"greedy": [], "cpsat": []}
        replans: dict[str, list[dict]] = {}
        lbs = []
        for seed in seeds:
            inst = generate(n, seed=seed)
            for method in per_method:
                sched = greedy(inst) if method == "greedy" else solve(inst, opts)
                if method == "cpsat" and replan_scenario:
                    ropts = SolveOptions(time_limit_s=max(5.0, time_limit / 2), workers=opts.workers)
                    for row in _replan_rows(inst, sched, ropts):
                        replans.setdefault(row["method"], []).append(row)
                rep = verify(inst, sched)
                row = dict(rep.metrics)
                row["trips_total"] = round(rep.metrics["trips_mean"] * n)
                row["time_s"] = sched.meta.get("time_s", 0.0)
                per_method[method].append(row)
                progress(f"  n={n} seed={seed} {method}: {row['pct_scheduled']}% planificado, "
                         f"{row['trips_total']} viajes, {row['hard_violations']} violaciones, {row['time_s']} s")
            if lower_bound:
                lbs.append(solo_trip_lower_bound(inst, time_per_participant=1.0, workers=opts.workers))
        rows = [_median_row(per_method["greedy"], "Greedy (primer hueco)"),
                _median_row(per_method["cpsat"], f"CP-SAT ({time_limit:g} s)")]
        title = f"### {n} participantes · {len(seeds)} semilla(s) · mediana"
        extra = ""
        if lbs:
            extra = (f"\n\nReferencia: mínimo de viajes si cada participante estuviera solo "
                     f"(sin competir por recursos) = {statistics.median(lbs):g} viajes en total.")
        if replans:
            rrows = []
            for label, items in replans.items():
                row = {"method": label}
                for key, _ in REPLAN_COLUMNS[1:]:
                    row[key] = statistics.median(r[key] for r in items)
                rrows.append(row)
            extra += "\n\n" + markdown_table(rrows, REPLAN_COLUMNS)
        sections.append(f"{title}\n\n{markdown_table(rows, COLUMNS)}{extra}")
    return "\n\n".join(sections)
