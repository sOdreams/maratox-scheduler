from datetime import timedelta

import pytest

from maratox.greedy import greedy
from maratox.itinerary import easy_read, to_ics


@pytest.fixture
def plan(tiny):
    return tiny, greedy(tiny)


def test_easy_read_lists_visits_and_tests(plan):
    inst, sched = plan
    text = easy_read(inst, sched, "P1")
    assert "VISITA 1" in text and "Prueba A" in text and "Prueba B" in text
    assert text.index("Prueba A") < text.index("Prueba B")


def test_unknown_participant_is_rejected(plan):
    inst, sched = plan
    with pytest.raises(ValueError):
        easy_read(inst, sched, "NOPE")
    with pytest.raises(ValueError):
        to_ics(inst, sched, "NOPE")


def test_ics_is_well_formed(plan):
    inst, sched = plan
    ics = to_ics(inst, sched, "P1")
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert ics.count("BEGIN:VEVENT") == ics.count("END:VEVENT") == 2
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))


def test_ics_escapes_and_folds_long_lines(plan):
    inst, sched = plan
    inst.tests[0].name = "Prueba; con, símbolos " + "ñ" * 60
    ics = to_ics(inst, sched, "P1")
    assert r"\;" in ics and r"\," in ics
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))
    unfolded = ics.replace("\r\n ", "")
    assert "ñ" * 60 in unfolded


def test_visit_times_include_prep_and_observation(plan):
    inst, sched = plan
    inst.tests[0].busy_before_min = 30
    inst.tests[1].busy_after_min = 45
    first = min(a.start for a in sched.appointments if a.participant == "P1" and a.test == "A")
    last = max(a.end for a in sched.appointments if a.participant == "P1" and a.test == "B")
    text = easy_read(inst, sched, "P1")
    assert f"{(first - timedelta(minutes=30)):%H:%M}" in text
    assert f"{(last + timedelta(minutes=45)):%H:%M}" in text
