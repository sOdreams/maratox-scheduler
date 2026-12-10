import json
import threading
import urllib.request

import pytest

from maratox.greedy import greedy
from maratox.web import App, make_server


def call(app, method, path, body=None):
    status, ctype, data = app.handle(method, path, json.dumps(body).encode() if body is not None else b"")
    return status, (json.loads(data) if ctype.startswith("application/json") else data.decode())


@pytest.fixture
def app(tiny):
    return App(tiny)


def test_page_and_empty_state(app):
    status, page = call(app, "GET", "/")
    assert status == 200 and "Agenda de la unidad" in page
    status, st = call(app, "GET", "/api/state")
    assert status == 200 and st["plan"] is None and st["baseline"]["pct_scheduled"] == 100.0


def test_needs_a_plan_before_why_ics_and_replan(app):
    assert call(app, "GET", "/api/why?p=P1&t=A")[0] == 400
    assert call(app, "GET", "/api/ics?p=P1")[0] == 400
    assert call(app, "POST", "/api/replan", {"now": "2027-01-11T08:00", "events": []})[0] == 400


def test_solve_then_views(app):
    status, st = call(app, "POST", "/api/solve", {"method": "greedy"})
    assert status == 200 and st["plan"]["method"] == "greedy" and not st["plan"]["violations"]
    status, text = call(app, "GET", "/api/why?p=P1&t=A")
    assert status == 200 and "Prueba A de P1" in text
    status, ics = call(app, "GET", "/api/ics?p=P1")
    assert status == 200 and ics.startswith("BEGIN:VCALENDAR")


def test_patch_replan_moves_appointments_and_builds_call_list(tiny):
    app = App(tiny, greedy(tiny))
    first = min(a.start for a in app.plan.appointments)
    status, st = call(app, "POST", "/api/replan", {
        "now": "2027-01-11T00:00", "method": "patch",
        "events": [{"type": "resource_down", "resource": "R", "dates": [first.date().isoformat()]}]})
    assert status == 200, st
    assert st["changes"] and st["calls"] and not st["plan"]["violations"]
    assert all(not a["s"].startswith(first.date().isoformat()) for a in st["plan"]["appointments"])


def test_bad_input_is_a_clear_400(app):
    call(app, "POST", "/api/solve", {"method": "greedy"})
    status, err = call(app, "POST", "/api/replan", {"now": "ayer", "events": [{"type": "resource_down"}]})
    assert status == 400 and err["error"].startswith("Datos no válidos")
    status, err = call(app, "GET", "/api/why?p=NOPE&t=A")
    assert status == 400
    assert app.handle("POST", "/api/solve", b"{no es json")[0] == 400
    assert call(app, "GET", "/nada")[0] == 404


def test_real_http_server(app):
    server = make_server(app, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        req = urllib.request.Request(base + "/api/solve", data=b'{"method":"greedy"}',
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            assert json.load(r)["plan"]["appointments"]
        with urllib.request.urlopen(base + "/") as r:
            assert r.headers["Content-Type"].startswith("text/html")
    finally:
        server.shutdown()
        server.server_close()
