from datetime import datetime

from maratox.schema import Appointment, Schedule
from maratox.verifier import verify


def _sched(inst, apps):
    required = {(p.id, t) for p in inst.participants for t in ("A", "B")}
    done = {(a.participant, a.test) for a in apps}
    from maratox.schema import Unscheduled

    uns = [Unscheduled(participant=p, test=t, reason="test") for p, t in sorted(required - done)]
    return Schedule(instance=inst.name, method="manual", appointments=apps, unscheduled=uns)


def app(p, t, start, minutes=60):
    s = datetime.fromisoformat(start)
    return Appointment(participant=p, test=t, start=s, end=s.replace(hour=s.hour + minutes // 60), resources=["R"])


def codes(rep):
    return {v.code for v in rep.violations}


def test_valid_manual_plan(tiny):
    rep = verify(tiny, _sched(tiny, [app("P1", "A", "2027-01-11T09:00"), app("P1", "B", "2027-01-12T11:00"),
                                     app("P2", "A", "2027-01-12T09:00"), app("P2", "B", "2027-01-13T09:00")]))
    assert rep.ok, rep.violations
    assert rep.metrics["pct_scheduled"] == 100.0 and rep.metrics["trips_mean"] == 2


def test_detects_resource_overlap(tiny):
    rep = verify(tiny, _sched(tiny, [app("P1", "A", "2027-01-12T09:00"), app("P2", "A", "2027-01-12T09:00")]))
    assert "resource_capacity" in codes(rep)


def test_detects_precedence_and_availability(tiny):
    rep = verify(tiny, _sched(tiny, [app("P1", "A", "2027-01-12T09:00"), app("P1", "B", "2027-01-12T11:00"),
                                     app("P2", "A", "2027-01-11T09:00")]))
    c = codes(rep)
    assert "relation" in c                   # B el mismo día que A (min_days=1)
    assert "participant_availability" in c   # P2 no puede el lunes


def test_detects_missing_and_requires(tiny):
    s = Schedule(instance="tiny", method="manual", appointments=[app("P1", "B", "2027-01-12T09:00")])
    c = codes(verify(tiny, s))
    assert "missing" in c and "relation" in c  # B sin su requisito A
