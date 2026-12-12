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
