from conftest import tiny_instance

from maratox.cpsat import SolveOptions, solve
from maratox.generator import generate
from maratox.greedy import greedy
from maratox.schema import Calendar, Participant
from maratox.verifier import verify

FAST = SolveOptions(time_limit_s=5, workers=4)


def test_tiny_all_scheduled_and_valid(tiny):
    s = solve(tiny, FAST)
    rep = verify(tiny, s)
    assert rep.ok, rep.violations
    assert len(s.appointments) == 4 and not s.unscheduled
    by = {(a.participant, a.test): a for a in s.appointments}
    for p in ("P1", "P2"):
        assert by[(p, "B")].start.date() > by[(p, "A")].start.date()


def test_impossible_task_has_reason():
    sat = Participant(id="P3", protocol="X", calendar=Calendar(weekly={"sat": ["09:00-13:00"]}))
    inst = tiny_instance(participants=[sat])
    s = solve(inst, FAST)
    reasons = {u.test: u.reason for u in s.unscheduled}
    assert set(reasons) == {"A", "B"}
    assert "P3" in reasons["A"]
    assert verify(inst, s).ok


def test_capacity_forces_unscheduled():
    # 4 participantes que solo pueden el martes 09-11 con un recurso de capacidad 1 y pruebas de 60 min
    tue = Calendar(weekly={"tue": ["09:00-11:00"]})
    parts = [Participant(id=f"P{i}", protocol="X", calendar=tue, tests=["A"]) for i in range(4)]
    inst = tiny_instance(participants=parts)
    s = solve(inst, FAST)
    assert len(s.appointments) == 2 and len(s.unscheduled) == 2
    assert verify(inst, s).ok


def test_generated_instances_verify(small_generated):
    for seed in (0, 1):
        inst = generate(8, seed=seed)
        s = solve(inst, FAST)
        g = greedy(inst)
        rs, rg = verify(inst, s), verify(inst, g)
        assert rs.ok, rs.violations[:3]
        assert rg.ok, rg.violations[:3]
        assert rs.metrics["scheduled"] >= rg.metrics["scheduled"]


def test_cpsat_reduces_trips_vs_greedy():
    inst = generate(12, seed=2)
    s, g = verify(inst, solve(inst, SolveOptions(time_limit_s=15, workers=4))), verify(inst, greedy(inst))
    assert s.metrics["scheduled"] >= g.metrics["scheduled"]
    assert s.metrics["trips_mean"] < g.metrics["trips_mean"]


def test_experimental_lns_keeps_plan_valid():
    inst = generate(6, seed=5)
    s = solve(inst, SolveOptions(time_limit_s=6, workers=4, lns_fraction=0.5, lns_step_s=0.2))
    assert verify(inst, s).ok
    assert s.meta["lns"]["end_objective"] <= s.meta["lns"]["start_objective"]
