"""Mete out/plan.json, out/extras.json y el calendario de los días con citas en app.html → out/app.html."""
import json
from collections import defaultdict
from pathlib import Path

import engine as e

H = Path(__file__).parent
OUT = H / "out"
data = json.loads((OUT / "plan.json").read_text())
ex = OUT / "extras.json"
data["extras"] = json.loads(ex.read_text()) if ex.exists() else None
days = {b["start"][:10] for bs in data["plan"].values() for b in bs}
cal = defaultdict(lambda: defaultdict(list))
free_month = defaultdict(lambda: defaultdict(float))
for r in e.rd("calendaris_2027.csv"):
    s, t = e.hm(r["inici"]), e.hm(r["fi"])
    if r["status"] == "FREE" and r["resource_id"] in ("PET01", "RM01"):
        free_month[r["resource_id"]][r["data"][:7]] += (t - s) / 60
    if r["data"] in days:
        cal[r["data"]][r["resource_id"]].append([s, t, r["status"][0]])
data["cal"] = cal
data["free_month"] = free_month
data["resnames"] = {r["resource_id"]: r["nom"] for r in e.rd("recursos.csv")}
html = (H / "app.html").read_text().replace("/*__DATA__*/null", json.dumps(data, ensure_ascii=False))
(OUT / "app.html").write_text(html)
print(f"→ out/app.html ({len(html) // 1024} KB)")


# ---------------------------------------------------------------- presentación (cifras reales)
def summary():
    import math
    D = e.load()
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
        incs.append(dict(id=r["id"], ok=r["ok"], cause=(r["infeasible"][0]["cause"] if r["infeasible"] else ""),
                         options=[dict(changes=len(o["changes"]), moved=len(o["moved"]), days=o.get("days_delta", 0))
                                  for o in opts]))
    cap = {k: [x["ok"] for x in v["rows"]] for k, v in (data["extras"] or {}).get("capacity", {}).items()}
    return dict(visits=8, acts_pp=round(sum(len(e.required(D, p)) for p in p2) / len(p2)), space=round(space),
                violations=len(data["violations"]), sched=m["participants"], npart=len(D.parts),
                nstudies=len(D.studies), activities=m["activities"],
                avg_days=round(sum(len({x["start"][:10] for x in data["plan"][p]}) for p in p2) / len(p2), 1),
                funnel=[len(rm), len(rm2), len(rm3), 1], incidents=incs, capacity=cap)


P = H.parent / "presentacion"
if (P / "template.html").exists():
    (P / "index.html").write_text((P / "template.html").read_text().replace(
        "/*__SUM__*/null", json.dumps(summary(), ensure_ascii=False)))
    print("→ presentacion/index.html")
