from datetime import timedelta

import pytest
from conftest import tiny_instance

from maratox.explain import alternatives, why
from maratox.greedy import greedy
from maratox.schema import Protocol


def test_why_reports_blockers_for_a_tight_plan(tiny):
    sched = greedy(tiny)
    text = why(tiny, sched, "P1", "A")
    assert "Prueba A de P1" in text
    assert "rompe una regla entre pruebas" in text or "ocupado" in text


def test_why_flags_a_better_valid_alternative():
    inst = tiny_instance(protocols=[Protocol(id="X", tests=["A", "B"])])
    sched = greedy(inst)
    b = next(a for a in sched.appointments if a.participant == "P1" and a.test == "B")
    a_ = next(a for a in sched.appointments if a.participant == "P1" and a.test == "A")
    assert b.start.date() == a_.start.date()
    b.start += timedelta(days=1); b.end += timedelta(days=1)   # plan deliberadamente peor: un viaje de más
    alts = alternatives(inst, sched, "P1", "B")
    assert any(not x.blockers and x.extra_trips == -1 for x in alts)
    text = why(inst, sched, "P1", "B")
    assert "mejora el plan" in text and "-1 viaje" in text


def test_why_handles_unscheduled_and_bad_input(tiny):
    sched = greedy(tiny)
    sched.appointments = [a for a in sched.appointments if not (a.participant == "P2" and a.test == "B")]
    assert "no está planificada" in why(tiny, sched, "P2", "B")
    with pytest.raises(ValueError):
        why(tiny, sched, "NOPE", "A")
    with pytest.raises(ValueError):
        alternatives(tiny, sched, "P2", "B")


def test_fewer_trips_with_more_soft_violations_is_not_called_better(monkeypatch):
    import maratox.explain as ex
    from maratox.explain import Alternative

    inst = tiny_instance(protocols=[Protocol(id="X", tests=["A", "B"])])
    sched = greedy(inst)
    monkeypatch.setattr(ex, "alternatives", lambda *a, **k: [Alternative(0, [], -1, 5)])
    assert "Ninguna otra hora válida mejora" in why(inst, sched, "P1", "A")
