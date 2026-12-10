"""Un test por cada problema que señaló la revisión de Codex."""
import json
from datetime import datetime, timedelta, timezone

from conftest import MON, tiny_instance

import maratox.web as web
from maratox.explain import why
from maratox.greedy import greedy
from maratox.itinerary import easy_read, to_ics
from maratox.relax import suggestions
from maratox.replan import ReplanRequest, ReplanResult, ResourceDown, patch_replan
from maratox.schema import Appointment, Calendar, Protocol, Relation, Resource, Schedule, TestType, Unscheduled
from maratox.verifier import verify

DAY = {"mon": ["09:00-17:00"]}


def _post(app, path, body):
    status, _, data = app.handle("POST", path, json.dumps(body).encode())
    return status, json.loads(data)


# P1: una replanificación fallida no sustituye la agenda ni genera llamadas
def test_failed_replan_keeps_the_agenda(tiny, monkeypatch):
    app = web.App(tiny, greedy(tiny))
    before = app.plan
    empty = Schedule(instance="tiny", method="replan", meta={"failed": True, "warnings": ["sin solución"]})
    monkeypatch.setattr(web, "replan", lambda *a, **k: ReplanResult(tiny, empty, []))
    status, err = _post(app, "/api/replan", {"now": "2027-01-11T00:00",
                                             "events": [{"type": "resource_down", "resource": "R", "dates": ["2027-01-12"]}]})
    assert status == 400 and "siguen como estaban" in err["error"]
    assert app.plan is before and app.calls == []


def test_failed_solve_keeps_the_previous_plan(tiny, monkeypatch):
    app = web.App(tiny, greedy(tiny))
    before = app.plan
    monkeypatch.setattr(web, "solve", lambda *a, **k: Schedule(instance="t", method="cpsat", meta={"failed": True}))
    assert _post(app, "/api/solve", {"method": "cpsat"})[0] == 400
    assert app.plan is before


# P1: peticiones de otras webs
def test_cross_origin_and_non_json_mutations_are_rejected():
    ok = {"Host": "127.0.0.1:8000", "Content-Type": "application/json", "Origin": "http://127.0.0.1:8000"}
    assert web.request_rejection("POST", ok, 8000) is None
    assert web.request_rejection("GET", {"Host": "localhost:8000"}, 8000) is None
    assert web.request_rejection("POST", {**ok, "Origin": "https://malo.example"}, 8000)
    assert web.request_rejection("POST", {**ok, "Content-Type": "text/plain"}, 8000)
    assert web.request_rejection("GET", {"Host": "malo.example:8000"}, 8000)  # DNS rebinding


# P1: el parche marca como hechas las citas pasadas
def test_patch_marks_past_appointments_as_done(tiny):
    plan = greedy(tiny)
    first = min(plan.appointments, key=lambda a: a.start)
    later = max(plan.appointments, key=lambda a: a.start)
    req = ReplanRequest(now=first.end + timedelta(minutes=1), events=[ResourceDown(resource="R", dates=[later.start.date()])])
    res = patch_replan(tiny, plan, req)
    kept = next(a for a in res.schedule.appointments if (a.participant, a.test) == (first.participant, first.test))
    assert kept.status == "done" and kept.start == first.start
    assert verify(res.instance, res.schedule).ok
    assert res.schedule.meta["now"]


# P1: instrucciones de la prueba en el itinerario y en el .ics
def test_instructions_reach_itinerary_and_calendar():
    inst = tiny_instance()
    inst.tests[0].instructions = "Venga en ayunas."
    plan = greedy(inst)
    assert "Venga en ayunas." in easy_read(inst, plan, "P1")
    assert "Venga en ayunas." in to_ics(inst, plan, "P1").replace("\r\n ", "")


# P2: .ics de la llegada al final de la observación, con horas absolutas y DTSTAMP en UTC
def test_calendar_event_spans_arrival_to_observation_and_stamp_is_utc():
    inst = tiny_instance()
    inst.tests[0].busy_before_min, inst.tests[0].busy_after_min = 30, 45
    plan = greedy(inst)
    a = next(x for x in plan.appointments if (x.participant, x.test) == ("P1", "A"))
    ics = to_ics(inst, plan, "P1", now=datetime(2027, 1, 1, 12, 0, tzinfo=timezone(timedelta(hours=1))))
    assert f"DTSTART:{(a.start - timedelta(minutes=30)):%Y%m%dT%H%M%S}" in ics
    assert f"DTEND:{(a.end + timedelta(minutes=45)):%Y%m%dT%H%M%S}" in ics
    assert "DTSTAMP:20270101T110000Z" in ics
    assert "antes de la hora" not in ics


# P2: precedencia respetada cuando la sucesora ya está fijada
def test_greedy_respects_a_retained_successor():
    inst = tiny_instance()  # A -> B con al menos 1 día entre medias
    b = Appointment(participant="P1", test="B", start=datetime(2027, 1, 11, 9), end=datetime(2027, 1, 11, 10),
                    resources=["R"], status="done")
    sched = greedy(inst, keep=[b], only={("P1", "A")})
    assert not [a for a in sched.appointments if a.test == "A" and a.participant == "P1"]
    assert any(u.participant == "P1" and u.test == "A" for u in sched.unscheduled)


# P2: el límite de tiempo en el hospital no descarta el día si cabe más tarde
def test_visit_span_tries_later_slots_instead_of_skipping_the_day():
    inst = tiny_instance(
        horizon_days=1,
        resources=[Resource(id="R", name="Sala R", capacity=1, calendar=Calendar(weekly=DAY))],
        protocols=[Protocol(id="X", tests=["A", "B"], max_visit_span_min=120)],
        participants=[tiny_instance().participants[0].model_copy(update={"calendar": Calendar(weekly=DAY)})],
    )
    b = Appointment(participant="P1", test="B", start=datetime(2027, 1, 11, 14), end=datetime(2027, 1, 11, 15), resources=["R"])
    sched = greedy(inst, keep=[b])
    a = next(x for x in sched.appointments if x.test == "A")  # antes se descartaba el lunes entero
    assert a.start.date() == datetime(2027, 1, 11).date() and verify(inst, sched).ok


# P2: el parche no da citas a quien ya estaba sin planificar y no está afectado
def test_patch_leaves_unrelated_backlog_alone(tiny):
    plan = greedy(tiny)
    gone = next(a for a in plan.appointments if (a.participant, a.test) == ("P2", "B"))
    plan.appointments.remove(gone)
    plan.unscheduled.append(Unscheduled(participant="P2", test=gone.test, reason="pendiente"))
    other_day = MON + timedelta(days=4)
    res = patch_replan(tiny, plan, ReplanRequest(now=datetime(2027, 1, 11), events=[ResourceDown(resource="R", dates=[other_day])]))
    assert not any((a.participant, a.test) == ("P2", gone.test) for a in res.schedule.appointments)
    assert any((u.participant, u.test) == ("P2", gone.test) for u in res.schedule.unscheduled)
    assert not any(c.participant == "P2" for c in res.changes)


# P2: «qué relajar» distingue hueco libre de hueco ya ocupado en el plan
def test_relaxation_checks_the_plan():
    cal = lambda d: Calendar(weekly={d: ["09:00-10:00"]})  # noqa: E731
    inst = tiny_instance(
        resources=[Resource(id="R", name="Sala R", capacity=1, calendar=cal("tue"))],
        tests=[TestType(id="A", name="Prueba A", duration_min=60, resources=["R"])],
        protocols=[Protocol(id="X", tests=["A"])],
        participants=[tiny_instance().participants[0].model_copy(update={"calendar": cal("mon")}),
                      tiny_instance().participants[0].model_copy(update={"id": "P2", "calendar": cal("tue")})],
    )
    plan = greedy(inst)  # P2 ocupa el único hueco del martes; P1 queda sin planificar
    assert any(u.participant == "P1" for u in plan.unscheduled)
    lines = suggestions(inst, "P1", "A", plan)
    assert any("ya están ocupados" in x for x in lines if "pudiera venir" in x)
    assert any("hueco libre en el plan" in x for x in lines if "Sala R" in x)


# P2: «por qué aquí» no mueve citas hechas ni propone horas antes de «ahora»
def test_why_ignores_done_appointments_and_past_slots(tiny):
    plan = greedy(tiny)
    a = plan.appointments[0]
    a.status = "done"
    assert "ya realizada" in why(tiny, plan, a.participant, a.test)
    a.status = "planned"
    plan.meta["now"] = (a.start + timedelta(days=2)).isoformat()
    from maratox.explain import alternatives
    cutoff = a.start + timedelta(days=2)
    for alt in alternatives(tiny, plan, a.participant, a.test):
        start = datetime.combine(tiny.start_date, datetime.min.time()) + timedelta(minutes=alt.start_min)
        assert start >= cutoff


# P3: la página recibe el tiempo límite del servidor
def test_state_carries_server_time_limit(tiny):
    assert web.App(tiny, time_limit=37).state()["time_limit"] == 37
