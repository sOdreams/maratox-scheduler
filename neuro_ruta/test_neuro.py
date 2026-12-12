"""Tests rápidos del planificador NEURO-RUTA 02 (≈1 min).  uso: pytest neuro_ruta"""
import dataclasses

import pytest

import engine as e
import run


@pytest.fixture(scope="module")
def D():
    return e.load()


@pytest.fixture(scope="module")
def p001(D):
    bs, info = e.solve_participant(D, e.copy_free(D.free), "P001", e.Ctx(), e.initial_fixed(D)["P001"],
                                   time_limit=10)
    assert bs is not None
    return bs, info


def test_protocol_is_read_from_data(D):
    assert sum(p["study_id"] == "NEURO-RUTA-02" for p in D.parts.values()) == 10 and len(D.acts) == 10
    assert [v for v, *_ in D.visits] == ["S", "B", "W4", "W8", "W12", "W16", "W20", "W24"]
    # P001 acepta tau: A07 en S y W24
    assert ("S", "A07") in e.required(D, "P001") and ("W24", "A07") in e.required(D, "P001")
    assert ("S", "A07") not in e.required(D, "P002")


def test_plan_keeps_confirmed_and_passes_verifier(D, p001):
    bs, info = p001
    assert {b.appt for b in bs} >= {"AP001", "AP002"}
    assert run.verify(D, {"P001": bs}) == []
    assert info["d0_dev"] <= 3


def test_verifier_catches_violations(D, p001):
    bs, _ = p001
    by = {(b.visit, b.act): b for b in bs}
    a08 = by[("S", "A08")]
    early = dataclasses.replace(a08, start=by[("S", "A06")].start, end=by[("S", "A06")].start + 20)
    bad = [early if b is a08 else b for b in bs]
    errs = run.verify(D, {"P001": bad})
    assert any("informe" in x for x in errs)


def test_e05_explains_cause(D):
    ctx = e.Ctx(avail={"P003": {2: (480, 720), 5: (480, 720)}}, not_before=e.START + 1440 + 480)
    msg = e.diagnose(D, e.copy_free(D.free), "P003", ctx, [], None)
    assert "23/02/2027" in msg and "310 min" in msg


def test_e06_pet_block_makes_selection_impossible(D):
    free = e.copy_free(D.free)
    for r in D.groups["PET"]:
        for d in range(e.dnum("2027-02-01"), e.dnum("2027-03-31") + 1):
            e.subtract(free, r, d * e.DAY + 480, d * e.DAY + 840)
    bs, why = e.solve_participant(D, free, "P005", e.Ctx(), time_limit=5)
    assert bs is None


def test_second_study_is_only_configuration(D):
    """E11: un estudio nuevo se añade con CSV + protocol.json, sin tocar el motor."""
    assert set(D.studies) == {"NEURO-RUTA-02", "NEURO-PREV-03"}
    bs, info = e.solve_participant(D, e.copy_free(D.free), "Q001", e.Ctx(), time_limit=8)
    assert bs is not None and run.verify(D, {"Q001": bs}) == []
    by = {(b.visit, b.act): b for b in bs}
    assert by[("V0", "A02")].start // e.DAY == e.dnum(info["D0"])      # ancla D0 de su protocolo
    assert ("S", "A06") not in by                                       # sin PET en este estudio
