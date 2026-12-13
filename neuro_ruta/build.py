"""Mete out/plan.json, out/extras.json y el calendario de los días con citas en app.html → out/app.html.

También deja en docs/ la versión instalable (PWA) que publica GitHub Pages: la misma app sin motor en vivo,
con manifiesto, iconos y un service worker para abrirla sin conexión."""
import hashlib
import json
import shutil
from collections import defaultdict
from pathlib import Path

import baseline
import engine as e
import extras
import run

H = Path(__file__).parent
OUT = H / "out"


def verify_presets(D, data):
    """Vuelve a verificar las alternativas precalculadas antes de empaquetar la web."""
    plan = extras.load_plan(data)
    data["violations"] = run.verify(D, plan)
    for sid, study in data["studies"].items():
        anchor = D.studies[sid]["cfg"]["d0"]
        study["d0"] = dict(visit=anchor["visita"], act=anchor["activitat"])
    definitions = {inc["scenario_id"]: inc for inc in D.incidents}
    for r in data["incidents"]:
        context = run.incident_context(D, plan, definitions[r["id"]])
        r["blocked"] = [(res, e.fmt(s), e.fmt(en)) for res, s, en in context.blocked]
        r["affected"] = sorted(context.affected)
        r["cutoff"] = e.fmt(context.notice)
        for option in r["options"]:
            if r["infeasible"]:
                option["ok"] = False
                continue
            proposed = run.apply_saved_changes(D, plan, option["changes"])
            option["changes"] = run.plan_changes(plan, proposed)
            option["moved"] = sorted({c["pid"] for c in option["changes"]})
            option["violations"] = run.verify_incident(D, plan, proposed, context)
            option["ok"] = not option["violations"]
            metrics = run.metrics(D, proposed)
            option["wait_delta"] = round(metrics["wait_hours"] - data["metrics"]["wait_hours"], 1)
        first = r["options"][0]
        r.update(ok=first["ok"], changes=first["changes"], moved=first["moved"], violations=first["violations"])
    for pid, available in (data["extras"] or {}).get("alternatives", {}).items():
        for day, option in available.items():
            if not option["ok"]:
                continue
            changes = [dict(c, pid=pid) for c in option["changes"]]
            proposed = run.apply_saved_changes(D, plan, changes)
            context = run.incident_context(D, plan, extras.unavailable(pid, day))
            violations = run.verify_incident(D, plan, proposed, context)
            if violations:
                available[day] = dict(ok=False, cause="; ".join(violations))
            else:
                option["changes"] = run.plan_changes(plan, proposed)


def compare_baseline(D, data):
    """Hilván frente al primer hueco libre (out/baseline.json), con el mismo verificador y métricas."""
    path = OUT / "baseline.json"
    if not path.exists():
        return None
    saved = json.loads(path.read_text())
    plans = dict(hilvan=extras.load_plan(data), base=extras.load_plan(saved))
    out = {k: baseline.summary(D, plan) for k, plan in plans.items()}
    for k, plan in plans.items():
        out[k]["days_by_pid"] = {p: len({b.start // e.DAY for b in bs}) for p, bs in plan.items()}
        sub = [p for p in plan if e.proto(D, p)["cfg"]["study_id"] == "NEURO-RUTA-02"]
        out[k]["avg_days_02"] = round(sum(out[k]["days_by_pid"][p] for p in sub) / max(1, len(sub)), 1)
    out["fails"] = saved.get("fails", {})
    out["fewer_days"] = sum(out["hilvan"]["days_by_pid"][p] < out["base"]["days_by_pid"].get(p, 10 ** 6)
                            for p in out["hilvan"]["days_by_pid"])
    return out


# ---------------------------------------------------------------- presentación (cifras reales)
def summary(D, data):
    import math
    m = data["metrics"]
    p2 = [p for p in D.parts if D.parts[p].get("study_id") == "NEURO-RUTA-02"]
    pid, lo = "P002", None
    rm = [d for d in range(365) if D.free["RM01"].get(d) and D.free["RM_SALA"].get(d)]
    rm2 = [d for d in rm if e.ddate(d).isoweekday() in D.avail[pid]]
    lo, hi = e.dnum(D.parts[pid]["d0_min"]) - 28, e.dnum(D.parts[pid]["d0_max"]) - 1
    rm3 = [d for d in rm2 if lo <= d <= hi and d >= 30]
    space = 0.0
    for q in D.parts:
        pp, vw = D.parts[q], {v: (a, b) for v, a, b in e.proto(D, q)["visits"]}
        for v, a in e.required(D, q):
            c = e.candidates(D, D.free, q, v, a, e.dnum(pp["d0_min"]) + vw[v][0], e.dnum(pp["d0_max"]) + vw[v][1], e.Ctx())
            space += math.log10(max(1, sum((h - l) // 5 + 1 for _, _, l, h in c)))
    incs = []
    for r in data["incidents"]:
        opts = r.get("options") or [dict(changes=r["changes"], moved=r["moved"], days_delta=0)]
        cause = r["infeasible"][0]["cause"] if r["infeasible"] else (r["violations"] or [""])[0]
        incs.append(dict(id=r["id"], ok=any(o["ok"] for o in opts), cause=cause,
                         options=[dict(changes=len(o["changes"]), moved=len(o["moved"]), days=o.get("days_delta", 0))
                                  for o in opts if o["ok"]]))
    cap = {k: [x["ok"] for x in v["rows"]] for k, v in (data["extras"] or {}).get("capacity", {}).items()}
    cmp_ = data.get("baseline") or {}
    base, hil = cmp_.get("base", {}), cmp_.get("hilvan", {})
    return dict(visits=8, acts_pp=round(sum(len(e.required(D, p)) for p in p2) / len(p2)), space=round(space),
                violations=len(data["violations"]), sched=m["participants"], npart=len(D.parts),
                nstudies=len(D.studies), activities=m["activities"],
                avg_days=round(sum(len({x["start"][:10] for x in data["plan"].get(p, [])}) for p in p2) / len(p2), 1),
                wait_before=data["metrics_before"]["wait_hours"], wait_after=m["wait_hours"],
                wait_saved=round(data["metrics_before"]["wait_hours"] - m["wait_hours"], 1),
                funnel=[len(rm), len(rm2), len(rm3), 1], incidents=incs, capacity=cap,
                base_days=base.get("days"), hil_days=hil.get("days"),
                base_days_saved=(base["days"] - hil["days"]) if base else None,
                base_days_pct=round(100 * (base["days"] - hil["days"]) / base["days"]) if base else None,
                base_wait=base.get("wait_hours"),
                base_wait_saved=round(base["wait_hours"] - hil["wait_hours"], 1) if base else None,
                base_avg_02=base.get("avg_days_02"), base_violations=base.get("violations"))


def embed(template, placeholder, data):
    payload = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    return template.read_text().replace(placeholder, payload)


PWA_HEAD = """<link rel="manifest" href="manifest.webmanifest">
<link rel="icon" href="icons/icon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="icons/apple-touch-icon.png">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Hilván">
<meta name="apple-mobile-web-app-status-bar-style" content="black">
"""
PWA_SW = """<script>if('serviceWorker' in navigator)addEventListener('load',()=>navigator.serviceWorker.register('sw.js').catch(()=>{}))</script>
"""


def build_pwa(html, site):
    """La demo de GitHub Pages, instalable en el móvil. Fuera de localhost la app ya no intenta recalcular."""
    head = '<meta name="theme-color" content="#18262E">\n'
    assert head in html and "</html>" in html, "app.html ha cambiado: revisa build_pwa"
    html = html.replace(head, head + PWA_HEAD).replace("</html>", PWA_SW + "</html>")
    src = H / "pwa"
    (site / "icons").mkdir(parents=True, exist_ok=True)
    for icon in (src / "icons").iterdir():
        shutil.copyfile(icon, site / "icons" / icon.name)
    shutil.copyfile(src / "manifest.webmanifest", site / "manifest.webmanifest")
    sw = (src / "sw.js").read_text()
    version = hashlib.sha256((html + sw).encode()).hexdigest()[:12]
    (site / "sw.js").write_text(sw.replace("__VERSION__", version))
    (site / "index.html").write_text(html)
    print(f"→ docs/index.html (PWA, versión {version})")


def main():
    D = e.load()
    data = json.loads((OUT / "plan.json").read_text())
    ex = OUT / "extras.json"
    data["extras"] = json.loads(ex.read_text()) if ex.exists() else None
    verify_presets(D, data)
    data["baseline"] = compare_baseline(D, data)
    cal = defaultdict(lambda: defaultdict(list))
    free_month = defaultdict(lambda: defaultdict(float))
    for r in e.rd("calendaris_2027.csv"):
        s, t = e.hm(r["inici"]), e.hm(r["fi"])
        if r["status"] == "FREE" and r["resource_id"] in ("PET01", "RM01"):
            free_month[r["resource_id"]][r["data"][:7]] += (t - s) / 60
        cal[r["data"]][r["resource_id"]].append([s, t, r["status"][0]])
    data["cal"] = cal
    data["free_month"] = free_month
    data["resnames"] = {r["resource_id"]: r["nom"] for r in e.rd("recursos.csv")}
    html = embed(H / "app.html", "/*__DATA__*/null", data)
    (OUT / "app.html").write_text(html)
    print(f"→ out/app.html ({len(html) // 1024} KB)")

    P = H.parent / "presentacion"
    if (P / "template.html").exists():
        (P / "index.html").write_text(embed(P / "template.html", "/*__SUM__*/null", summary(D, data)))
        print("→ presentacion/index.html")

    # web publicada con GitHub Pages (rama main, carpeta /docs): la demo y la presentación, sin servidor
    site = H.parent / "docs"
    (site / "slides").mkdir(parents=True, exist_ok=True)
    build_pwa(html, site)
    (site / "slides" / "index.html").write_text((P / "index.html").read_text())
    (site / ".nojekyll").write_text("")
    print("→ docs/ (GitHub Pages)")


if __name__ == "__main__":
    main()
