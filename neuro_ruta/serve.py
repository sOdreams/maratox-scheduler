"""Servidor local de la demo: sirve la web y recalcula imprevistos nuevos en vivo con el motor.

uso:  python serve.py [puerto]      →  http://127.0.0.1:8765  (web)   ·   /slides  (presentación)

Solo escucha en 127.0.0.1 y solo acepta peticiones de la propia página (Host/Origin locales, JSON).
"""
import datetime as dt
import json
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import engine as e
import run
from extras import load_plan

H = Path(__file__).parent
PORT = 8765
# Segundos para la alternativa «menos días en el hospital» en vivo. Con 8 s no terminaba nunca en E03;
# con 30 s sí. Se puede cambiar con HILVAN_BUDGET.
BUDGET = float(os.environ.get("HILVAN_BUDGET", 30))
D = e.load()
BASE = load_plan()
PRESETS = {inc["scenario_id"]: inc for inc in D.incidents}
DATE = re.compile(r"2027-[0-9]{2}-[0-9]{2}")
TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
STAMP = re.compile(r"2027-[0-9]{2}-[0-9]{2} (?:[01][0-9]|2[0-3]):[0-5][0-9]")
NOW = "2027-01-31T08:00"   # reloj de la demo: todos los imprevistos en vivo llegan en el punto de partida
SOLVER = threading.Lock()  # un cálculo cada vez: CP-SAT ya usa varios núcleos
FILES = {"/": H / "out" / "app.html", "/index.html": H / "out" / "app.html",
         "/slides": H.parent / "presentacion" / "index.html"}
counter = [0]


def build(b):
    """Traduce el formulario de la web a un escenario como los de incidencies.csv (validando todo)."""
    if not isinstance(b, dict):
        raise ValueError("se espera un objeto con los datos del imprevisto")
    if "preset" in b:
        preset = PRESETS.get(str(b["preset"]))
        if preset is None:
            raise ValueError("escenario desconocido")
        return preset
    typ, tgt = b.get("type"), str(b.get("target", ""))
    counter[0] += 1
    inc = dict(scenario_id=f"N{counter[0]}", type=typ, target_id=tgt, data_o_periode="", inici="", fi="",
               reference="", trigger_at=NOW, accio="")
    if typ == "BLOCK_RESOURCE":
        if tgt not in D.free or not DATE.fullmatch(str(b.get("date", ""))):
            raise ValueError("recurso o fecha no válidos")
        s, f = b.get("start", "08:00"), b.get("end", "14:00")
        if not (TIME.fullmatch(str(s)) and TIME.fullmatch(str(f)) and s < f):
            raise ValueError("horas no válidas")
        dt.date.fromisoformat(b["date"])
        inc.update(data_o_periode=b["date"], inici=s, fi=f,
                   accio=f"{tgt} no disponible el {b['date']} de {s} a {f}")
    elif typ == "PARTICIPANT_UNAVAILABLE":
        if tgt not in BASE or not DATE.fullmatch(str(b.get("date", ""))):
            raise ValueError("participante o fecha no válidos")
        dt.date.fromisoformat(b["date"])
        inc.update(data_o_periode=b["date"], accio=f"{tgt} no puede venir el {b['date']}")
    elif typ == "RESULT_DELAY":
        act, visit, days = str(b.get("act", "A05")), str(b.get("visit", "S")), str(b.get("days", 3))
        if not re.fullmatch(r"[0-9]{1,2}", days):
            raise ValueError("número de días no válido")
        days = int(days)
        if tgt not in BASE or act not in D.acts or not 1 <= days <= 14:
            raise ValueError("datos no válidos")
        reports = e.proto(D, tgt)["cfg"].get("informes_abans", {}).get(visit, {})
        if act not in reports.get("requereix", ()):
            raise ValueError("ese informe no es un requisito de la visita indicada")
        inc.update(reference=act, visit=visit, dies=days,
                   accio=f"El informe de {act} de {tgt} ({visit}) se retrasa {days} días")
    else:
        raise ValueError("tipo de imprevisto no soportado")
    return inc


def restore_agenda(entries):
    """Reproduce las aprobaciones sobre la agenda inicial y verifica cada versión."""
    if not isinstance(entries, list) or len(entries) > 64:
        raise ValueError("el historial de la agenda supera el límite de la demo")
    plan, context = BASE, None
    for entry in entries:
        try:
            incident = build(entry["source"])
            changes = entry["changes"]
            if not isinstance(changes, list) or len(changes) > 1000:
                raise ValueError("la aprobación contiene un número de cambios incorrecto")
            for c in changes:
                if not (isinstance(c, dict) and STAMP.fullmatch(str(c.get("new", "")))
                        and isinstance(c.get("res"), list) and all(isinstance(r, str) for r in c["res"])):
                    raise ValueError("la aprobación contiene un cambio mal formado")
            context = run.incident_context(D, plan, incident, context)
            candidate = run.apply_saved_changes(D, plan, changes, check_source=True)
            errors = run.verify_incident(D, plan, candidate, context)
            if errors:
                raise ValueError(errors[0])
        except (KeyError, TypeError, ValueError, OverflowError) as ex:
            raise ValueError(f"No se pudo verificar la agenda vigente: {ex}") from ex
        plan = candidate
    return plan, context


def check_current(plan, inc, prior):
    """Rechaza imprevistos que ya no pueden cambiar nada en la agenda vigente."""
    trigger = dt.datetime.fromisoformat(inc["trigger_at"])
    notice = max((trigger.date() - e.Y0).days * e.DAY + trigger.hour * 60 + trigger.minute,
                 prior.notice if prior else 0)
    if inc["type"] in ("BLOCK_RESOURCE", "PARTICIPANT_UNAVAILABLE"):
        day = e.dnum(inc["data_o_periode"])
        end = day * e.DAY + (e.hm(inc["fi"]) if inc["fi"] else e.DAY)
        if end <= notice:
            raise ValueError(f"esa fecha ya ha pasado en la agenda vigente (aviso del {e.fmt(notice)})")
    if inc["type"] == "RESULT_DELAY":
        visit = inc.get("visit") or "S"
        need = e.proto(D, inc["target_id"])["cfg"]["informes_abans"][visit]["activitat"]
        done = [b for b in plan[inc["target_id"]] if (b.visit, b.act) == (visit, need) and b.end <= notice]
        if done:
            raise ValueError(f"la actividad {need} de la visita {visit} ya se hizo: "
                             "el retraso de ese informe no cambia la agenda")


class Handler(BaseHTTPRequestHandler):
    timeout = 30   # una petición incompleta no bloquea el hilo para siempre

    def _local(self):
        host = self.headers.get("Host", "").rsplit(":", 1)[0]
        origin = self.headers.get("Origin")
        return host in ("127.0.0.1", "localhost") and (
            origin is None or origin in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"))

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        f = FILES.get(self.path.split("?")[0])
        if not self._local() or f is None or not f.exists():
            return self._send(404, {"error": "no encontrado"})
        self._send(200, f.read_bytes(), "text/html; charset=utf-8")

    def do_POST(self):
        if not self._local() or self.path != "/api/incident":
            return self._send(403, {"error": "prohibido"})
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self._send(415, {"error": "se espera JSON"})
        try:
            n = int(self.headers.get("Content-Length", 0))
            if n < 1:
                raise ValueError("falta el contenido de la solicitud")
            if n > 512_000:
                return self._send(413, {"error": "demasiado grande"})
            payload = json.loads(self.rfile.read(n))
            inc = build(payload)
            only_participant = payload.get("onlyParticipant", False)
            if only_participant and inc["type"] != "PARTICIPANT_UNAVAILABLE":
                raise ValueError("esta solicitud debe ser de indisponibilidad de un participante")
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError) as ex:
            return self._send(400, {"error": str(ex) or "solicitud no válida"})
        print(f"→ {inc['accio']}", flush=True)
        with SOLVER:
            try:
                plan, prior = restore_agenda(payload.get("history", []))
                check_current(plan, inc, prior)
            except (ValueError, TypeError, KeyError, OverflowError, RecursionError) as ex:
                return self._send(400, {"error": str(ex) or "solicitud no válida"})
            try:
                res = run.run_incident(D, plan, inc, time_limit=6, prior=prior,
                                       allow_cascade=not only_participant, budget=BUDGET)
            except Exception as ex:   # el servidor responde siempre, aunque falle el cálculo
                print(f"  error: {ex!r}", flush=True)
                return self._send(500, {"error": "el motor no pudo calcular este imprevisto"})
        print(f"  {len(res['changes'])} cambios · {'OK' if res['ok'] else 'sin agenda'}", flush=True)
        self._send(200, res)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    PORT = int(sys.argv[1]) if len(sys.argv) > 1 else PORT
    print(f"Hilván · demo en http://127.0.0.1:{PORT}  (presentación en /slides)", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
