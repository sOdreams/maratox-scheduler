from collections import Counter
from datetime import datetime, time

from maratox.cpsat import SolveOptions, solve
from maratox.generator import generate
from maratox.replan import CompanionUnavailable, NoShow, ReplanRequest, ResourceDown, call_list, replan
from maratox.verifier import verify

OPTS = SolveOptions(time_limit_s=8, workers=4)


def _setup():
    inst = generate(10, seed=4)
    plan = solve(inst, OPTS)
    assert verify(inst, plan).ok
    return inst, plan


def test_resource_down_moves_only_affected():
    inst, plan = _setup()
    busiest = Counter(a.start.date() for a in plan.appointments if a.test == "mri").most_common(1)[0][0]
    now = datetime.combine(inst.start_date, time(0, 0))
    req = ReplanRequest(now=now, events=[ResourceDown(resource="mri", dates=[busiest])])
    res = replan(inst, plan, req, OPTS)
    rep = verify(res.instance, res.schedule)
    assert rep.ok, rep.violations[:3]
    assert not [a for a in res.schedule.appointments if a.test == "mri" and a.start.date() == busiest]
    n_mri = sum(1 for a in plan.appointments if a.test == "mri" and a.start.date() == busiest)
    # Estabilidad: solo se avisa a los participantes con RM ese día (y sus pruebas dependientes)
    owners = {a.participant for a in plan.appointments if a.test == "mri" and a.start.date() == busiest}
    assert {c.participant for c in res.changes} <= owners
    assert len(res.changes) <= 3 * n_mri
    scratch = replan(inst, plan, req, OPTS, stable=False)
    assert len(scratch.changes) > len(res.changes)
    assert call_list(res.instance, res.changes)


def test_done_appointments_are_frozen_and_no_show_rescheduled():
    inst, plan = _setup()
    days = sorted({a.start.date() for a in plan.appointments})
    cut = days[len(days) // 2]
    now = datetime.combine(cut, time(12, 0))
    victim = next(a for a in plan.appointments if a.start.date() == cut and a.start.time() < time(12, 0))
    events = [NoShow(participant=victim.participant, day=cut)]
    p = next(x for x in inst.participants if x.id == victim.participant)
    if p.companion:
        events.append(CompanionUnavailable(companion=p.companion, dates=[days[-1]]))
    res = replan(inst, plan, ReplanRequest(now=now, events=events), OPTS)
    rep = verify(res.instance, res.schedule)
    assert rep.ok, rep.violations[:3]
    new = {(a.participant, a.test): a for a in res.schedule.appointments}
    for a in plan.appointments:
        before_now = a.start < now and not (a.participant == victim.participant and a.start.date() == cut)
        if before_now:
            assert new[(a.participant, a.test)].start == a.start
            assert new[(a.participant, a.test)].status == "done"
    moved = new.get((victim.participant, victim.test))
    assert moved is None or moved.start >= now


def test_patch_baseline_moves_only_affected_and_stays_valid():
    from maratox.replan import patch_replan

    inst, plan = _setup()
    busiest = Counter(a.start.date() for a in plan.appointments if a.test == "mri").most_common(1)[0][0]
    now = datetime.combine(inst.start_date, time(0, 0))
    req = ReplanRequest(now=now, events=[ResourceDown(resource="mri", dates=[busiest])])
    res = patch_replan(inst, plan, req)
    rep = verify(res.instance, res.schedule)
    assert rep.ok, rep.violations[:3]
    assert not [a for a in res.schedule.appointments if a.test == "mri" and a.start.date() == busiest]
    assert res.schedule.method == "patch"
    # El parche no pierde pruebas que antes sí estaban planificadas.
    keys = lambda sched: {(u.participant, u.test) for u in sched.unscheduled}  # noqa: E731
    assert keys(res.schedule) <= keys(plan)
    owners = {a.participant for a in plan.appointments if a.test == "mri" and a.start.date() == busiest}
    assert {c.participant for c in res.changes} <= owners
    assert res.changes
