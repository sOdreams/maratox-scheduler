"""Tests rápidos del planificador NEURO-RUTA 02 (≈1 min).  uso: pytest neuro_ruta"""
import dataclasses
import json

import pytest

import engine as e
import build
from extras import load_plan
import run
import serve


@pytest.fixture(scope="module")
def D():
    return e.load()


@pytest.fixture(scope="module")
def snapshot():
    data = json.loads((build.OUT / "plan.json").read_text())
    data["extras"] = json.loads((build.OUT / "extras.json").read_text())
    return data


@pytest.fixture(scope="module")
def p001(snapshot):
    return load_plan(snapshot)["P001"], snapshot["infos"]["P001"]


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


def test_verifier_rejects_missing_resources_and_anchor(D, p001):
    bookings, _ = p001
    with_no_room = [dataclasses.replace(b, res=b.res[:-1]) if b.visit == "B" and b.act == "A10" else b
                    for b in bookings]
    without_d0 = [b for b in with_no_room if (b.visit, b.act) != ("B", "A09")]
    violations = run.verify(D, {"P001": without_d0})
    assert any("número de recursos" in error for error in violations)
    assert any("fija D0" in error for error in violations)


def test_incident_includes_room_only_change(D, snapshot, monkeypatch):
    plan = load_plan(snapshot)
    incident = dict(scenario_id="room", type="BLOCK_RESOURCE", target_id="CON01",
                    data_o_periode="2027-02-16", inici="10:00", fi="10:30",
                    trigger_at="2027-02-15T18:00", accio="Bloqueo de sala")
    moved = [dataclasses.replace(b, res=("NEU01", "CON02")) if (b.visit, b.act) == ("B", "A10") else b
             for b in plan["P001"]]
    monkeypatch.setattr(e, "solve_participant", lambda *args, **kwargs: (moved, {}))
    result = run.run_incident(D, plan, incident, time_limit=1)
    assert result["ok"] and result["moved"] == ["P001"]
    change, = result["changes"]
    assert change["old"] == change["new"] == "2027-02-16 10:00"
    assert change["old_res"] == ["NEU01", "CON01"]
    assert change["res"] == ["NEU01", "CON02"]


def test_cascade_keeps_unaffected_agendas_without_solving(D, snapshot, monkeypatch):
    plan = load_plan(snapshot)
    incident = dict(scenario_id="room", type="BLOCK_RESOURCE", target_id="CON01",
                    data_o_periode="2027-02-16", inici="10:00", fi="10:30",
                    trigger_at="2027-02-15T18:00", accio="Bloqueo de sala")
    moved = [dataclasses.replace(b, res=("NEU01", "CON02")) if (b.visit, b.act) == ("B", "A10") else b
             for b in plan["P001"]]
    calls = []

    def solve(D, free, pid, ctx, fixed=(), previous=None, **kwargs):
        calls.append(pid)   # los dos primeros intentos (solo afectados) fallan y fuerzan la cascada
        return (None, "sin solución") if len(calls) <= 2 else (moved, {})

    monkeypatch.setattr(e, "solve_participant", solve)
    monkeypatch.setattr(e, "diagnose", lambda *args: "sin agenda")
    result = run.run_incident(D, plan, incident, time_limit=1)
    assert result["ok"] and result["moved"] == ["P001"]
    assert set(calls) == {"P001"}   # el resto conserva su agenda sin pasar por el solver


def test_live_budget_skips_compact_alternative(D, snapshot, monkeypatch):
    plan = load_plan(snapshot)
    incident = dict(scenario_id="room", type="BLOCK_RESOURCE", target_id="CON01",
                    data_o_periode="2027-02-16", inici="10:00", fi="10:30",
                    trigger_at="2027-02-15T18:00", accio="Bloqueo de sala")
    moved = [dataclasses.replace(b, res=("NEU01", "CON02")) if (b.visit, b.act) == ("B", "A10") else b
             for b in plan["P001"]]
    monkeypatch.setattr(e, "solve_participant", lambda *args, **kwargs: (moved, {}))
    result = run.run_incident(D, plan, incident, time_limit=1, budget=0)
    assert result["ok"] and [o["key"] for o in result["options"]] == ["estable"]
    assert result["timed_out"] == ["compacta"]
    assert run.run_incident(D, plan, incident, time_limit=1)["timed_out"] == []


def test_first_fit_baseline_is_valid_and_worse_than_hilvan(D, snapshot):
    import baseline
    plan, fails, _ = baseline.plan_first_fit(D)
    assert not fails and run.verify(D, plan) == []   # la línea base también cumple el protocolo
    base, hilvan = baseline.summary(D, plan), baseline.summary(D, load_plan(snapshot))
    assert base["activities"] == hilvan["activities"]
    assert hilvan["days"] < base["days"] and hilvan["wait_hours"] < base["wait_hours"]
    saved = json.loads((build.OUT / "baseline.json").read_text())
    assert baseline.summary(D, load_plan(saved)) == base   # out/baseline.json está al día


def test_incident_rejects_proposal_with_violations(D, snapshot):
    plan = load_plan(snapshot)
    plan["P001"][0] = dataclasses.replace(plan["P001"][0], res=())
    incident = dict(scenario_id="check", type="BLOCK_RESOURCE", target_id="CON01",
                    data_o_periode="2027-12-31", inici="10:00", fi="10:30",
                    trigger_at="2027-12-30T18:00", accio="Bloqueo de sala")
    result = run.run_incident(D, plan, incident, time_limit=1)
    assert not result["ok"] and not result["options"][0]["ok"]
    assert result["violations"]


def test_demo_snapshots_replay_as_verified_choices(D, snapshot):
    build.verify_presets(D, snapshot)
    assert snapshot["violations"] == []
    assert [r["ok"] for r in snapshot["incidents"]] == [True, True, True, True, False, False]
    e03 = snapshot["incidents"][2]
    assert [o["days_delta"] for o in e03["options"] if o["ok"]] == [4, -1]
    request = snapshot["extras"]["alternatives"]["P003"]["2027-02-17"]
    assert request["ok"] and all(c["pid"] == "P003" and c["new_end"] for c in request["changes"])


def test_replanning_restores_approved_moves_and_resource_blocks(D, snapshot):
    build.verify_presets(D, snapshot)
    stable = snapshot["incidents"][2]["options"][0]
    incident = dict(source=dict(preset="E03"), changes=stable["changes"])
    plan, context = serve.restore_agenda([incident])
    assert run.plan_changes(load_plan(snapshot), plan) == stable["changes"]
    assert context.blocked and {resource for resource, _, _ in context.blocked} == {"PET01"}

    requests = snapshot["extras"]["alternatives"]["P003"]
    bad = dict(source=dict(type="PARTICIPANT_UNAVAILABLE", target="P003", date="2027-02-17"),
               changes=requests["2027-02-17"]["changes"])
    with pytest.raises(ValueError, match="solape"):
        serve.restore_agenda([incident, bad])

    good = dict(source=dict(type="PARTICIPANT_UNAVAILABLE", target="P003", date="2027-02-18"),
                changes=requests["2027-02-18"]["changes"])
    approved, after = serve.restore_agenda([incident, good])
    assert after.blocked == context.blocked
    assert approved["P001"] == plan["P001"]
    assert all(e.ddate(b.start // e.DAY).isoformat() != "2027-02-18" for b in approved["P003"])
    with pytest.raises(ValueError, match="original ha cambiado"):
        serve.restore_agenda([incident, good, good])


def test_successive_incidents_keep_previous_unavailability(D, snapshot):
    plan = load_plan(snapshot)
    one = serve.build(dict(type="PARTICIPANT_UNAVAILABLE", target="P003", date="2027-02-17"))
    two = serve.build(dict(type="PARTICIPANT_UNAVAILABLE", target="P003", date="2027-02-18"))
    prior = run.incident_context(D, plan, one)
    context = run.incident_context(D, plan, two, prior)
    assert context.solver.forbid["P003", "S", "A01"] == {e.dnum("2027-02-17"), e.dnum("2027-02-18")}
    assert prior.solver.forbid["P003", "S", "A01"] == {e.dnum("2027-02-17")}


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


def test_second_study_is_only_configuration(D, snapshot):
    """E11: un estudio nuevo se añade con CSV + protocol.json, sin tocar el motor."""
    assert set(D.studies) == {"NEURO-RUTA-02", "NEURO-PREV-03"}
    old = load_plan(snapshot)["Q001"]
    fixed = [b for b in old if (b.visit, b.act) != ("V0", "A10")]
    bs, info = e.solve_participant(D, e.copy_free(D.free), "Q001", e.Ctx(), fixed, time_limit=3)
    assert bs is not None and run.verify(D, {"Q001": bs}) == []
    by = {(b.visit, b.act): b for b in bs}
    assert by[("V0", "A02")].start // e.DAY == e.dnum(info["D0"])      # ancla D0 de su protocolo
    assert ("S", "A06") not in by                                       # sin PET en este estudio


def test_centre_rules_come_from_data(D):
    """R07–R09 y R12 se leen de data/centre.json; el motor y el verificador usan los mismos valores."""
    centre = json.loads((e.DATA / "centre.json").read_text(encoding="utf-8"))
    assert e.MARGIN == run.V_MARGIN == centre["marge_recurs_min"]
    assert e.REPORT_AT == run.V_REPORT_AT == e.hm(centre["hora_informes"])
    cfg = e.proto(D, "P001")["cfg"]
    assert D.acts["A05"]["site"] == "B" and D.acts["A02"]["site"] == "A"
    assert e.transfer_gap(D, cfg, "A02", "A05") == centre["trasllat_min"]["altre_edifici"]
    assert e.transfer_gap(D, cfg, "A02", "A03") == centre["trasllat_min"]["mateix_edifici"]
    assert e.transfer_gap(D, cfg, "A04", "A03") == cfg["descans_posterior"]["A04"]


def test_activity_in_two_buildings_is_rejected(monkeypatch):
    real = e.rd

    def fake(name):
        rows = real(name)
        if name == "recursos.csv":
            rows = [dict(r, edifici="B") if r["resource_id"] == "CON02" else r for r in rows]
        return rows

    monkeypatch.setattr(e, "rd", fake)
    with pytest.raises(ValueError, match="varios edificios"):
        e.load()


def test_deterministic_mode_repeats_the_same_agenda(D, monkeypatch):
    monkeypatch.setattr(e, "DETERMINISTIC", True)
    runs = [e.solve_participant(D, e.copy_free(D.free), "P002", e.Ctx(), time_limit=1) for _ in range(2)]
    (first, _), (second, _) = runs
    assert first is not None and first == second
