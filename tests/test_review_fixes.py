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


# ---- Segunda revisión de Codex -----------------------------------------------------------------

def test_server_refuses_to_listen_on_the_network(tiny):
    import pytest
    with pytest.raises(ValueError):
        web.make_server(web.App(tiny), host="0.0.0.0", port=0)


def test_fresh_solve_after_replan_needs_confirmation(tiny):
    plan = greedy(tiny)
    plan.appointments[0].status = "done"
    app = web.App(tiny, plan)
    status, err = _post(app, "/api/solve", {"method": "greedy"})
    assert status == 409 and err["confirm"] and app.plan is plan
    assert _post(app, "/api/solve", {"method": "greedy", "confirm_reset": True})[0] == 200


def test_replan_requires_an_explicit_now(tiny):
    app = web.App(tiny, greedy(tiny))
    status, err = _post(app, "/api/replan", {"events": [{"type": "resource_down", "resource": "R", "dates": ["2027-01-12"]}]})
    assert status == 400 and "Ahora" in err["error"]


def test_patch_fails_instead_of_publishing_an_invalid_agenda(tiny):
    from maratox.replan import NoShow
    plan = greedy(tiny)
    a = next(x for x in plan.appointments if (x.participant, x.test) == ("P1", "A"))
    b = next(x for x in plan.appointments if (x.participant, x.test) == ("P1", "B"))
    # A no se hizo (no se presentó), pero B, que exige A antes, ya se hizo: no hay arreglo válido.
    res = patch_replan(tiny, plan, ReplanRequest(now=b.end + timedelta(minutes=1), events=[NoShow(participant="P1", day=a.start.date())]))
    assert res.schedule.meta.get("failed") and "a mano" in res.schedule.meta["warnings"][-1]
    app = web.App(tiny, plan)
    status, err = _post(app, "/api/replan", {"now": (b.end + timedelta(minutes=1)).isoformat(), "method": "patch",
                                             "events": [{"type": "no_show", "participant": "P1", "day": a.start.date().isoformat()}]})
    assert status == 400 and app.plan is plan


def test_patch_moves_same_day_partners_together_when_needed():
    week = {d: ["09:00-13:00"] for d in ("mon", "tue", "wed", "thu", "fri")}
    inst = tiny_instance(
        resources=[Resource(id="R", name="Sala R", capacity=1, calendar=Calendar(weekly=week)),
                   Resource(id="S", name="Sala S", capacity=1, calendar=Calendar(weekly=week))],
        tests=[TestType(id="A", name="Prueba A", duration_min=60, resources=["R"]),
               TestType(id="B", name="Prueba B", duration_min=60, resources=["S"])],
        protocols=[Protocol(id="X", tests=["A", "B"], relations=[Relation(kind="same_day", a="A", b="B")])],
        participants=[tiny_instance().participants[0]],
    )
    plan = greedy(inst)
    day = plan.appointments[0].start.date()
    res = patch_replan(inst, plan, ReplanRequest(now=datetime(2027, 1, 10), events=[ResourceDown(resource="R", dates=[day])]))
    assert not res.schedule.unscheduled and verify(res.instance, res.schedule).ok
    days = {a.start.date() for a in res.schedule.appointments}
    assert len(days) == 1 and day not in days


def test_relaxation_reports_an_incomplete_search():
    from maratox.relax import _first_slot
    inst = tiny_instance()
    plan = greedy(inst)  # P1-B ocupa la sala el martes a las 9:00, el primer hueco posible de P2-A
    assert any((a.participant, a.test, a.start.hour) == ("P1", "B", 9) for a in plan.appointments)
    cut = _first_slot(inst, "P2", "A", plan, max_tries=1)
    assert cut.free is None and cut.complete is False and "resource_capacity" in cut.blockers
    full = _first_slot(inst, "P2", "A", plan)
    assert full.free is not None and full.complete


def test_calendar_uid_is_stable_and_carriage_returns_are_escaped():
    inst = tiny_instance()
    inst.tests[0].instructions = "Línea 1\r\nLínea 2\rLínea 3"
    plan = greedy(inst)
    ics1 = to_ics(inst, plan, "P1")
    for a in plan.appointments:
        a.start += timedelta(days=1); a.end += timedelta(days=1)
    ics2 = to_ics(inst, plan, "P1")
    uids = lambda t: sorted(x for x in t.split("\r\n") if x.startswith("UID:"))  # noqa: E731
    assert uids(ics1) == uids(ics2)
    assert "\r" not in ics1.replace("\r\n", "")


def test_state_carries_arrival_and_instructions(tiny):
    tiny.tests[0].busy_before_min, tiny.tests[0].instructions = 30, "Venga en ayunas."
    info = web.App(tiny).state()["testinfo"]["A"]
    assert info == {"before": 30, "after": 0, "instructions": "Venga en ayunas.", "fasting": False}


# ---- Tercera revisión de Codex -----------------------------------------------------------------

def test_invalid_replan_never_replaces_the_agenda(tiny, monkeypatch):
    app = web.App(tiny, greedy(tiny))
    before = app.plan
    bad = before.model_copy(deep=True)
    bad.appointments[0].start = bad.appointments[0].start.replace(hour=23, minute=30)  # cruza medianoche / fuera de horario
    bad.appointments[0].end = bad.appointments[0].start + timedelta(hours=1)
    monkeypatch.setattr(web, "replan", lambda *a, **k: ReplanResult(tiny, bad, []))
    status, err = _post(app, "/api/replan", {"now": "2027-01-11T00:00",
                                             "events": [{"type": "resource_down", "resource": "R", "dates": ["2027-01-15"]}]})
    assert status == 400 and "incumple" in err["error"] and app.plan is before


def test_patch_never_rebooks_a_completed_appointment():
    week = {d: ["09:00-13:00"] for d in ("mon", "tue", "wed", "thu", "fri")}
    inst = tiny_instance(
        resources=[Resource(id="R", name="Sala R", capacity=1, calendar=Calendar(weekly=week)),
                   Resource(id="S", name="Sala S", capacity=1, calendar=Calendar(weekly=week))],
        tests=[TestType(id="A", name="Prueba A", duration_min=60, resources=["R"]),
               TestType(id="B", name="Prueba B", duration_min=60, resources=["S"])],
        protocols=[Protocol(id="X", tests=["A", "B"], relations=[Relation(kind="same_day", a="A", b="B")])],
        participants=[tiny_instance().participants[0]],
    )
    plan = greedy(inst)
    a = next(x for x in plan.appointments if x.test == "A")
    a.status = "done"  # registrada como hecha, aunque «ahora» sea anterior
    b = next(x for x in plan.appointments if x.test == "B")
    res = patch_replan(inst, plan, ReplanRequest(now=datetime(2027, 1, 10), events=[ResourceDown(resource="S", dates=[b.start.date()])]))
    kept = next(x for x in res.schedule.appointments if x.test == "A") if any(x.test == "A" for x in res.schedule.appointments) else None
    assert kept is not None and kept.start == a.start and kept.status == "done"
    assert not any(c.test == "A" for c in res.changes)


def test_fresh_solve_with_pending_calls_needs_confirmation(tiny):
    app = web.App(tiny, greedy(tiny))
    app.calls = ["P1: llamar"]
    assert _post(app, "/api/solve", {"method": "greedy"})[0] == 409
    assert _post(app, "/api/solve", {"method": "greedy", "confirm_reset": True})[0] == 200 and app.calls == []


def test_cutoff_applies_to_arrival_not_to_the_test():
    inst = tiny_instance()
    inst.tests[0].busy_before_min = 30
    now = datetime(2027, 1, 11, 9, 0)
    sched = greedy(inst, not_before_min=9 * 60, only={("P1", "A")})
    a = next(x for x in sched.appointments if (x.participant, x.test) == ("P1", "A"))
    assert a.start - timedelta(minutes=30) >= now


def test_peak_capacity_counts_simultaneous_bookings_only():
    from maratox.greedy import _peak
    assert _peak([(600, 630), (630, 660)], 600, 660) == 1
    assert _peak([(600, 660), (610, 620)], 600, 660) == 2


def test_relaxation_first_reports_an_existing_free_slot(tiny):
    plan = greedy(tiny)
    plan.appointments = [a for a in plan.appointments if (a.participant, a.test) != ("P2", "B")]
    plan.unscheduled.append(Unscheduled(participant="P2", test="B", reason="pendiente"))
    lines = suggestions(tiny, "P2", "B", plan)
    assert len(lines) == 1 and lines[0].startswith("Ya hay un hueco libre")


def test_calendar_uids_do_not_collide_for_similar_ids():
    from maratox.itinerary import _uid
    assert _uid("i", "P1", "a.b") != _uid("i", "P1", "a_b")


def test_fasting_flag_reaches_the_itinerary():
    inst = tiny_instance()
    inst.tests[0].fasting, inst.tests[0].instructions = True, ""
    plan = greedy(inst)
    assert "Venga en ayunas." in easy_read(inst, plan, "P1")


def test_no_calendar_without_upcoming_appointments(tiny):
    import pytest
    plan = greedy(tiny)
    for a in plan.appointments:
        a.status = "done"
    with pytest.raises(ValueError):
        to_ics(tiny, plan, "P1")


def test_ipv6_loopback_is_rejected_clearly(tiny):
    import pytest
    with pytest.raises(ValueError):
        web.make_server(web.App(tiny), host="::1", port=0)


def test_patch_finds_a_common_day_for_same_day_tests():
    week = {d: ["09:00-13:00"] for d in ("mon", "tue", "wed", "thu", "fri")}
    inst = tiny_instance(
        resources=[Resource(id="R", name="Sala R", capacity=1, calendar=Calendar(weekly=week)),
                   Resource(id="S", name="Sala S", capacity=1, calendar=Calendar(weekly=week))],
        tests=[TestType(id="A", name="Prueba A", duration_min=60, resources=["R"]),
               TestType(id="B", name="Prueba B", duration_min=60, resources=["S"])],
        protocols=[Protocol(id="X", tests=["A", "B"], relations=[Relation(kind="same_day", a="A", b="B")])],
        participants=[tiny_instance().participants[0]],
    )
    plan = greedy(inst)
    mon = plan.appointments[0].start.date()
    tue = mon + timedelta(days=1)
    # Lunes: cae la sala R. Martes: la sala S. A solo cabe el martes o después; B, del miércoles en adelante.
    res = patch_replan(inst, plan, ReplanRequest(now=datetime(2027, 1, 10), events=[
        ResourceDown(resource="R", dates=[mon]), ResourceDown(resource="S", dates=[mon, tue])]))
    assert not res.schedule.unscheduled and verify(res.instance, res.schedule).ok
    days = {a.start.date() for a in res.schedule.appointments}
    assert days == {mon + timedelta(days=2)}


# ---- Cuarta revisión de Codex ------------------------------------------------------------------

def test_stable_replan_keeps_recorded_done_appointments(tiny):
    from maratox.cpsat import SolveOptions
    from maratox.replan import replan
    plan = greedy(tiny)
    last = max(plan.appointments, key=lambda a: a.start)
    last.status = "done"  # registrada como hecha; «ahora» es anterior
    res = replan(tiny, plan, ReplanRequest(now=datetime(2027, 1, 10), events=[ResourceDown(resource="R", dates=[MON])]),
                 SolveOptions(time_limit_s=5, workers=2))
    kept = next(a for a in res.schedule.appointments if (a.participant, a.test) == (last.participant, last.test))
    assert kept.start == last.start and kept.status == "done"
    assert not any((c.participant, c.test) == (last.participant, last.test) for c in res.changes)


def test_pending_calls_survive_a_second_replan(tiny):
    app = web.App(tiny, greedy(tiny))
    first_day = min(a.start for a in app.plan.appointments).date()
    s1, st1 = _post(app, "/api/replan", {"now": "2027-01-10T00:00", "method": "patch",
                                         "events": [{"type": "resource_down", "resource": "R", "dates": [first_day.isoformat()]}]})
    assert s1 == 200 and st1["calls"]
    pending = {(c["p"], c["t"]) for c in st1["changes"]}
    s2, st2 = _post(app, "/api/replan", {"now": "2027-01-10T00:00", "method": "patch",
                                         "events": [{"type": "resource_down", "resource": "R", "dates": ["2027-01-15"]}]})
    assert s2 == 200 and pending <= {(c["p"], c["t"]) for c in st2["changes"]}
    s3, st3 = _post(app, "/api/calls-done", {})
    assert s3 == 200 and st3["calls"] == [] and st3["changes"] == []


def test_greedy_solve_is_verified_before_publishing(tiny, monkeypatch):
    app = web.App(tiny, greedy(tiny))
    before = app.plan
    bad = before.model_copy(deep=True)
    bad.appointments[0].start = bad.appointments[0].start.replace(hour=23, minute=30)
    bad.appointments[0].end = bad.appointments[0].start + timedelta(hours=1)
    monkeypatch.setattr(web, "greedy", lambda *a, **k: bad)
    status, err = _post(app, "/api/solve", {"method": "greedy"})
    assert status == 400 and app.plan is before


def test_patch_does_not_book_tests_that_had_no_appointment(tiny):
    plan = greedy(tiny)
    b = next(a for a in plan.appointments if (a.participant, a.test) == ("P1", "B"))
    plan.appointments.remove(b)
    plan.unscheduled.append(Unscheduled(participant="P1", test="B", reason="pendiente"))
    a = next(x for x in plan.appointments if (x.participant, x.test) == ("P1", "A"))
    res = patch_replan(tiny, plan, ReplanRequest(now=datetime(2027, 1, 10), events=[ResourceDown(resource="R", dates=[a.start.date()])]))
    assert not any((x.participant, x.test) == ("P1", "B") for x in res.schedule.appointments)
    assert not any((c.participant, c.test) == ("P1", "B") for c in res.changes)


def test_same_day_search_lets_later_successors_use_other_days():
    week = {d: ["09:00-13:00"] for d in ("mon", "tue", "wed", "thu", "fri")}
    inst = tiny_instance(
        resources=[Resource(id=r, name=f"Sala {r}", capacity=1, calendar=Calendar(weekly=week)) for r in "RSU"],
        tests=[TestType(id="A", name="Prueba A", duration_min=60, resources=["R"]),
               TestType(id="B", name="Prueba B", duration_min=60, resources=["S"]),
               TestType(id="C", name="Prueba C", duration_min=60, resources=["U"])],
        protocols=[Protocol(id="X", tests=["A", "B", "C"], relations=[
            Relation(kind="same_day", a="A", b="B"), Relation(kind="precedence", a="B", b="C", min_days=1)])],
        participants=[tiny_instance().participants[0]],
    )
    plan = greedy(inst)
    mon = min(a.start for a in plan.appointments).date()
    tue = mon + timedelta(days=1)
    res = patch_replan(inst, plan, ReplanRequest(now=datetime(2027, 1, 10), events=[
        ResourceDown(resource="R", dates=[mon]), ResourceDown(resource="S", dates=[mon, tue])]))
    assert not res.schedule.unscheduled and verify(res.instance, res.schedule).ok
    when = {a.test: a.start.date() for a in res.schedule.appointments}
    assert when["A"] == when["B"] and when["C"] > when["B"]


def test_calendar_uid_includes_the_instance_start():
    from maratox.itinerary import _uid
    assert _uid("demo", "2027-01-11", "P1", "A") != _uid("demo", "2027-03-01", "P1", "A")


def test_port_80_accepts_a_portless_host():
    assert web.request_rejection("GET", {"Host": "localhost"}, 80) is None
    assert web.request_rejection("GET", {"Host": "localhost"}, 8000)


def test_solver_never_returns_a_plan_worse_than_its_warm_start(monkeypatch):
    import maratox.cpsat as cp
    inst = tiny_instance()
    poor = Schedule(instance="tiny", method="cpsat", appointments=[], meta={"warnings": []},
                    unscheduled=[Unscheduled(participant=p.id, test=t, reason="x") for p in inst.participants for t in ("A", "B")])
    monkeypatch.setattr(cp._Builder, "run", lambda self: poor)
    plan = cp.solve(inst, cp.SolveOptions(time_limit_s=2, workers=1))
    assert plan.meta.get("fallback") == "warm_start" and len(plan.appointments) == 4 and verify(inst, plan).ok
