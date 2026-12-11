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

LOOPBACK = {"127.0.0.1", "localhost"}  # IPv4: el servidor estándar de Python no escucha en IPv6


class Conflict(ValueError):
    """La acción necesita confirmación explícita (HTTP 409)."""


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
    warnings: list[str] = field(default_factory=list)
    pending: dict | None = None                         # simulación de imprevistos aún sin aplicar
    lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        manual = greedy(self.inst)
        m = verify(self.inst, manual).metrics
        self.baseline = {k: m[k] for k in KPIS}
        # Viajes de cada participante con la agenda a mano, para enseñar cuántos se ahorra cada uno.
        days: dict[str, set] = {p.id: set() for p in self.inst.participants}
        for a in manual.appointments:
            days[a.participant].add(a.start.date())
        self.baseline["trips"] = {pid: len(d) for pid, d in days.items()}

    # ---- vistas -------------------------------------------------------------------------------
    def state(self) -> dict:
        inst, plan = self.inst, self.plan
        out = {
            "name": inst.name,
            "resources": [{"id": r.id, "label": r.label} for r in inst.resources],
            "tests": {t.id: t.label for t in inst.tests},
            "testinfo": {t.id: {"before": t.busy_before_min, "after": t.busy_after_min,
                                "instructions": t.instructions, "fasting": t.fasting} for t in inst.tests},
            "participants": [{"id": p.id, "companion": p.companion} for p in inst.participants],
            "companions": [c.id for c in inst.companions],
            "baseline": self.baseline,
            "plan": None,
        }
        if plan is not None:
            out["plan"] = self._plan_view(inst, plan)
        out["changes"] = self._changes_view(self.changes)
        out["calls"] = self.calls
        out["events"] = self.events
        out["warnings"] = self.warnings
        out["time_limit"] = self.time_limit
        out["preview"] = None
        if self.pending is not None:
            pend = self.pending
            changes = self._merge(pend["changes"])
            out["preview"] = {
                "plan": self._plan_view(pend["inst"], pend["plan"]),
                "changes": self._changes_view(changes),
                "calls": call_list(pend["inst"], changes),
                "events": pend["events"],
                "now": pend["now"],
                "method": pend["method"],
                "warnings": pend["warnings"],
            }
        return out

    @staticmethod
    def _plan_view(inst: Instance, plan: Schedule) -> dict:
        rep = verify(inst, plan)
        return {
            "method": plan.method,
            "appointments": [{"p": a.participant, "t": a.test, "s": _iso(a.start), "e": _iso(a.end),
                              "r": a.resources, "done": a.status == "done"} for a in plan.appointments],
            "unscheduled": [{"p": u.participant, "t": u.test, "reason": u.reason} for u in plan.unscheduled],
            "kpi": {k: rep.metrics[k] for k in KPIS},
            "violations": [str(v) for v in rep.violations[:20]],
        }

    @staticmethod
    def _changes_view(changes: list[Change]) -> list[dict]:
        return [{"p": c.participant, "t": c.test, "kind": c.kind, "old": _iso(c.old_start),
                 "new": _iso(c.new_start)} for c in changes]

    # ---- acciones -----------------------------------------------------------------------------
    def do_solve(self, body: dict) -> dict:
        # Planificar desde cero ignora la historia: tras una replanificación hay citas ya realizadas que
        # se volverían a reservar y citas confirmadas que se moverían sin avisar. Solo con confirmación.
        if not body.get("confirm_reset"):
            if self.plan is not None and any(a.status == "done" for a in self.plan.appointments):
                raise Conflict("El plan actual tiene citas ya realizadas. Planificar desde cero las ignoraría y "
                               "movería citas confirmadas sin generar llamadas. Confirma para empezar de nuevo.")
            if self.changes or self.calls:
                raise Conflict("Hay una replanificación con llamadas pendientes. Planificar desde cero las "
                               "descartaría y cambiaría citas sin avisar. Confirma para empezar de nuevo.")
        method = body.get("method", "cpsat")
        if method == "greedy":
            plan = greedy(self.inst)
            self._check(plan)
            self.plan = plan
        else:
            plan = solve(self.inst, SolveOptions(time_limit_s=self._limit(body)))
            if plan.meta.get("failed"):
                raise ValueError("El solver no encontró un plan en el tiempo dado; la agenda no se ha cambiado. "
                                 "Prueba con más tiempo.")
            self._check(plan)
            self.plan = plan
        self.changes, self.calls, self.events = [], [], []
        self.pending = None
        self.warnings = list(self.plan.meta.get("warnings", []))
        return self.state()

    def _check(self, plan: Schedule, inst: Instance | None = None) -> None:
        """Ningún plan sustituye a la agenda si incumple reglas obligatorias (las llamadas serían erróneas)."""
        rep = verify(inst or self.inst, plan)
        if not rep.ok:
            raise ValueError(f"El plan propuesto incumple {len(rep.violations)} regla(s) obligatoria(s) "
                             f"({rep.violations[0]}); la agenda no se ha cambiado.")

    def _limit(self, body: dict) -> float:
        return max(1.0, min(float(body.get("time_limit", self.time_limit)), 120.0))

    def do_replan(self, body: dict) -> dict:
        if self.plan is None:
            raise ValueError("Primero hay que planificar.")
        if not body.get("now"):
            raise ValueError("Indica la fecha y hora actuales («Ahora»): lo anterior se da por realizado.")
        req = ReplanRequest.model_validate({"now": body.get("now"), "events": body.get("events", [])})
        if not req.events:
            raise ValueError("Añade al menos un imprevisto.")
        if body.get("method") == "patch":
            res = patch_replan(self.inst, self.plan, req)
        else:
            res = replan(self.inst, self.plan, req, SolveOptions(time_limit_s=self._limit(body)))
        if res.schedule.meta.get("failed"):
            # Nunca se sustituye la agenda por un plan vacío: generaría llamadas de anulación falsas.
            detail = " ".join(res.schedule.meta.get("warnings", [])) or "Prueba con más tiempo o con el parche manual."
            raise ValueError(f"No se pudo replanificar; la agenda y las citas siguen como estaban. {detail}")
        self._check(res.schedule, res.instance)
        pending = {"inst": res.instance, "plan": res.schedule, "changes": res.changes,
                   "events": [ev.model_dump(mode="json") for ev in req.events],
                   "now": _iso(req.now), "method": body.get("method") or "stable",
                   "warnings": list(res.schedule.meta.get("warnings", []))}
        if body.get("preview"):
            # Simulación: se enseña el plan propuesto y sus llamadas sin tocar la agenda vigente.
            self.pending = pending
            return self.state()
        self.pending = pending
        return self.apply_pending()

    def apply_pending(self) -> dict:
        if self.pending is None:
            raise ValueError("No hay ninguna simulación pendiente de aplicar.")
        pend, self.pending = self.pending, None
        self.inst, self.plan = pend["inst"], pend["plan"]
        self.warnings = pend["warnings"]
        self.changes = self._merge(pend["changes"])
        self.calls = call_list(self.inst, self.changes)
        self.events = pend["events"]
        return self.state()

    def _merge(self, new_changes: list[Change]) -> list[Change]:
        """Junta los cambios nuevos con las llamadas aún pendientes.

        Las llamadas pendientes se acumulan hasta que el coordinador las marque como hechas: un segundo
        imprevisto no debe borrar los avisos del primero. Por cita se guarda la hora que conoce el
        participante (la de antes del primer cambio) y la última propuesta.
        """
        merged = {(c.participant, c.test): c for c in self.changes}
        for c in new_changes:
            key = (c.participant, c.test)
            if key in merged:
                first = merged[key]
                c = Change(c.participant, c.test, c.kind, first.old_start, c.new_start)
                if c.old_start == c.new_start:  # vuelve a la hora que ya conocía: no hay que llamar
                    del merged[key]
                    continue
                if c.old_start and c.new_start:
                    c.kind = "moved_time" if c.old_start.date() == c.new_start.date() else "moved_day"
            merged[key] = c
        return list(merged.values())

    def calls_done(self, body: dict) -> dict:
        """Marca como avisado a un participante (``{"p": id}``) o, sin ``p``, a todos."""
        pid = body.get("p")
        if pid:
            self.changes = [c for c in self.changes if c.participant != pid]
            self.calls = call_list(self.inst, self.changes)
        else:
            self.changes, self.calls = [], []
        return self.state()

    # ---- enrutado -----------------------------------------------------------------------------
    def handle(self, method: str, path: str, body: bytes = b"") -> tuple[int, str, bytes]:
        url = urlparse(path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        snapshot = None
        try:
            with self.lock:
                if method == "GET" and url.path in ("/", "/index.html"):
                    page = resources.files("maratox").joinpath("static/index.html").read_bytes()
                    return 200, "text/html; charset=utf-8", page
                if method == "GET" and url.path == "/api/state":
                    return self._json(self.state())
                if method == "GET" and url.path == "/api/why":
                    self._need_plan()
                    # Instantánea bajo el candado; el análisis (segundos) se hace fuera para no bloquear
                    # al resto de peticiones. Las acciones sustituyen inst/plan, nunca los modifican.
                    snapshot = (self.inst, self.plan)
            if snapshot is not None:
                text = why(snapshot[0], snapshot[1], q.get("p", ""), q.get("t", ""))
                return 200, "text/plain; charset=utf-8", text.encode()
            with self.lock:
                if method == "GET" and url.path == "/api/ics":
                    self._need_plan()
                    pid = q.get("p", "")
                    return 200, "text/calendar; charset=utf-8", to_ics(self.inst, self.plan, pid).encode()
                if method == "POST" and url.path == "/api/calls-done":
                    return self._json(self.calls_done(self._body(body)))
                if method == "POST" and url.path == "/api/preview/apply":
                    return self._json(self.apply_pending())
                if method == "POST" and url.path == "/api/preview/discard":
                    self.pending = None
                    return self._json(self.state())
                if method == "POST" and url.path in ("/api/solve", "/api/replan"):
                    data = self._body(body)
                    return self._json(self.do_solve(data) if url.path == "/api/solve" else self.do_replan(data))
            return self._json({"error": "No encontrado."}, 404)
        except ValidationError as exc:
            return self._json({"error": "Datos no válidos: " + "; ".join(e["msg"] for e in exc.errors()[:3])}, 400)
        except Conflict as exc:
            return self._json({"error": str(exc), "confirm": True}, 409)
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            return self._json({"error": str(exc)}, 400)

    @staticmethod
    def _body(body: bytes) -> dict:
        data = json.loads(body or b"{}")
        if not isinstance(data, dict):
            raise ValueError("El cuerpo debe ser un objeto JSON.")
        return data

    def _need_plan(self) -> None:
        if self.plan is None:
            raise ValueError("Primero hay que planificar.")

    @staticmethod
    def _json(data: dict, status: int = 200) -> tuple[int, str, bytes]:
        return status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode()


def request_rejection(method: str, headers, server_port: int, bind_host: str = "127.0.0.1") -> str | None:
    """Motivo para rechazar una petición que no viene de la propia página (None = aceptarla).

    Escuchar solo en 127.0.0.1 no basta: cualquier web abierta en el navegador puede enviar peticiones
    al servidor local. Se comprueba la cabecera Host (contra el «DNS rebinding»), el Origin de las
    peticiones que cambian la agenda y que lleven JSON (un formulario ajeno no puede enviar JSON sin
    una comprobación previa del navegador que este servidor no autoriza).
    """
    allowed = {f"{h}:{server_port}" for h in ("127.0.0.1", "localhost", bind_host.lower())}
    if server_port == 80:  # el navegador omite el puerto por defecto en Host
        allowed |= {"127.0.0.1", "localhost", bind_host.lower()}
    host = (headers.get("Host") or "").lower()
    if host not in allowed:
        return "Host no permitido."
    if method != "POST":
        return None
    origin = headers.get("Origin")
    if origin is not None and origin.lower() != f"http://{host}":
        return "Origen no permitido."
    if not (headers.get("Content-Type") or "").lower().startswith("application/json"):
        return "Las peticiones que cambian la agenda deben enviarse como JSON."
    return None


def make_server(app: App, host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    # El servidor no tiene usuarios ni contraseñas: abrirlo a la red expondría agendas y permitiría
    # cambiarlas a cualquiera de la red. Solo se permite escuchar en la propia máquina.
    if host.lower() not in LOOPBACK:
        raise ValueError(f"Por seguridad, el servidor solo escucha en esta máquina (127.0.0.1), no en «{host}»: "
                         "no tiene autenticación.")
    class Handler(BaseHTTPRequestHandler):
        def _send(self, method: str) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            reason = request_rejection(method, self.headers, self.server.server_port, host)
            if reason:
                status, ctype, data = App._json({"error": reason}, 403)
            elif size > 1_000_000:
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
