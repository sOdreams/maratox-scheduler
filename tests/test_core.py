from datetime import datetime

from conftest import WEEK, tiny_instance

from maratox.instance import Idx, check_instance
from maratox.intervals import intersect_closed, merge_windows, starts_within, subtract_windows
from maratox.schema import Calendar, DatedWindow, Participant
from maratox.windows import start_domain


def test_interval_ops():
    assert merge_windows([(0, 10), (10, 20), (30, 40)]) == [(0, 20), (30, 40)]
    assert subtract_windows([(0, 100)], [(20, 30), (90, 120)]) == [(0, 20), (30, 90)]
    assert intersect_closed([(0, 10), (20, 30)], [(5, 25)]) == [(5, 10), (20, 25)]
    # inicio s con [s-10, s+30) dentro de [0, 100) -> s en [10, 70]
    assert starts_within([(0, 100)], 10, 30) == [(10, 70)]
    assert starts_within([(0, 30)], 10, 30) == []


def test_calendar_exceptions(tiny):
    cal = Calendar(weekly=WEEK, blocked=[DatedWindow(day=tiny.start_date, window="10:00-11:00")],
                   closed_dates=[tiny.start_date.replace(day=12)])
    assert cal.windows_on(tiny.start_date) == [(540, 600), (660, 780)]
    assert cal.windows_on(tiny.start_date.replace(day=12)) == []


def test_domain_and_reason(tiny):
    idx = Idx(tiny)
    p1, a = idx.participants["P1"], idx.tests["A"]
    dom = start_domain(idx, p1, a)
    assert sorted(dom.per_day) == [0, 1, 2, 3, 4]
    assert dom.per_day[0] == [(540, 720)]  # 09:00 a 12:00 (dura 60 en 09-13)
    # participante que solo puede el sábado -> motivo legible
    sat = Participant(id="P3", protocol="X", calendar=Calendar(weekly={"sat": ["09:00-13:00"]}))
    inst = tiny_instance(participants=[sat])
    idx = Idx(inst)
    dom = start_domain(idx, sat, idx.tests["A"])
    assert dom.empty and "P3" in dom.reason


def test_check_instance_detects_errors(tiny):
    bad = tiny.model_copy(deep=True)
    bad.tests[0].resources.append("NO_EXISTE")
    bad.protocols[0].relations.append(bad.protocols[0].relations[0].model_copy(update={"a": "B", "b": "A"}))
    messages = " ".join(str(i) for i in check_instance(bad))
    assert "NO_EXISTE" in messages and "ciclo" in messages


def test_time_conversions(tiny):
    idx = Idx(tiny)
    dt = datetime(2027, 1, 12, 9, 30)
    assert idx.to_dt(idx.to_min(dt)) == dt
