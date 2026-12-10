"""Interfaz web del coordinador, solo con la biblioteca estándar.

`maratox serve instancia.json [--plan plan.json]` abre http://127.0.0.1:8000 con la agenda por equipo,
el itinerario de cada participante, «¿por qué aquí?», el calendario .ics y el panel de imprevistos.
Toda la lógica está en `App.handle`, que no depende de la red y se prueba directamente.
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import parse_qs, urlparse

from pydantic import ValidationError

from .cpsat import SolveOptions, solve
from .explain import why
from .greedy import greedy
from .itinerary import to_ics
from .replan import Change, ReplanRequest, call_list, patch_replan, replan
from .schema import Instance, Schedule
from .verifier import verify

KPIS = ("pct_scheduled", "trips_mean", "span_mean", "days_to_complete_mean", "soft_violations")


def _iso(dt: datetime | None) -> str | None:
    return None if dt is None else dt.isoformat(timespec="minutes")


@dataclass
class App:
    inst: Instance
    plan: Schedule | None = None
    time_limit: float = 10.0
    baseline: dict = field(default_factory=dict)       # KPIs del primer hueco libre, para comparar
    changes: list[Change] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        m = verify(self.inst, greedy(self.inst)).metrics
        self.baseline = {k: m[k] for k in KPIS}

    # ---- vistas -------------------------------------------------------------------------------
    def state(self) -> dict:
        inst, plan = self.inst, self.plan
        out = {
            "name": inst.name,
            "resources": [{"id": r.id, "label": r.label} for r in inst.resources],
            "tests": {t.id: t.label for t in inst.tests},
            "participants": [{"id": p.id, "companion": p.companion} for p in inst.participants],
            "companions": [c.id for c in inst.companions],
            "baseline": self.baseline,
            "plan": None,
        }
        if plan is not None:
            rep = verify(inst, plan)
            out["plan"] = {
                "method": plan.method,
                "appointments": [{"p": a.participant, "t": a.test, "s": _iso(a.start), "e": _iso(a.end),
                                  "r": a.resources, "done": a.status == "done"} for a in plan.appointments],
                "unscheduled": [{"p": u.participant, "t": u.test, "reason": u.reason} for u in plan.unscheduled],
                "kpi": {k: rep.metrics[k] for k in KPIS},
                "violations": [str(v) for v in rep.violations[:20]],
            }
        out["changes"] = [{"p": c.participant, "t": c.test, "kind": c.kind, "old": _iso(c.old_start),
                           "new": _iso(c.new_start)} for c in self.changes]
        out["calls"] = self.calls
        out["events"] = self.events
        return out

    # ---- acciones -----------------------------------------------------------------------------
    def do_solve(self, body: dict) -> dict:
        method = body.get("method", "cpsat")
        if method == "greedy":
            self.plan = greedy(self.inst)
        else:
            limit = float(body.get("time_limit", self.time_limit))
            self.plan = solve(self.inst, SolveOptions(time_limit_s=max(1.0, min(limit, 120.0))))
        self.changes, self.calls, self.events = [], [], []
        return self.state()

    def do_replan(self, body: dict) -> dict:
        if self.plan is None:
            raise ValueError("Primero hay que planificar.")
        req = ReplanRequest.model_validate({"now": body.get("now"), "events": body.get("events", [])})
        if not req.events:
            raise ValueError("Añade al menos un imprevisto.")
        if body.get("method") == "patch":
            res = patch_replan(self.inst, self.plan, req)
        else:
            res = replan(self.inst, self.plan, req, SolveOptions(time_limit_s=float(body.get("time_limit", self.time_limit))))
        self.inst, self.plan = res.instance, res.schedule
        self.changes = res.changes
        self.calls = call_list(res.instance, res.changes)
        self.events = [ev.model_dump(mode="json") for ev in req.events]
        return self.state()

    # ---- enrutado -----------------------------------------------------------------------------
    def handle(self, method: str, path: str, body: bytes = b"") -> tuple[int, str, bytes]:
        url = urlparse(path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            with self.lock:
                if method == "GET" and url.path in ("/", "/index.html"):
                    page = resources.files("maratox").joinpath("static/index.html").read_bytes()
                    return 200, "text/html; charset=utf-8", page
                if method == "GET" and url.path == "/api/state":
                    return self._json(self.state())
                if method == "GET" and url.path == "/api/why":
                    self._need_plan()
                    return 200, "text/plain; charset=utf-8", why(self.inst, self.plan, q.get("p", ""), q.get("t", "")).encode()
                if method == "GET" and url.path == "/api/ics":
                    self._need_plan()
                    pid = q.get("p", "")
                    return 200, "text/calendar; charset=utf-8", to_ics(self.inst, self.plan, pid).encode()
                if method == "POST" and url.path in ("/api/solve", "/api/replan"):
                    data = json.loads(body or b"{}")
                    if not isinstance(data, dict):
                        raise ValueError("El cuerpo debe ser un objeto JSON.")
                    return self._json(self.do_solve(data) if url.path == "/api/solve" else self.do_replan(data))
            return self._json({"error": "No encontrado."}, 404)
        except ValidationError as exc:
            return self._json({"error": "Datos no válidos: " + "; ".join(e["msg"] for e in exc.errors()[:3])}, 400)
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            return self._json({"error": str(exc)}, 400)

    def _need_plan(self) -> None:
        if self.plan is None:
            raise ValueError("Primero hay que planificar.")

    @staticmethod
    def _json(data: dict, status: int = 200) -> tuple[int, str, bytes]:
        return status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode()


def make_server(app: App, host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, method: str) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            if size > 1_000_000:
                status, ctype, data = App._json({"error": "Petición demasiado grande."}, 413)
            else:
                status, ctype, data = app.handle(method, self.path, self.rfile.read(size) if size else b"")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            self._send("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._send("POST")

        def log_message(self, fmt: str, *args) -> None:  # silencio: la consola es para el coordinador
            pass

    return ThreadingHTTPServer((host, port), Handler)
