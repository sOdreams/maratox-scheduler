import pytest
from conftest import tiny_instance

from maratox.explain import why
from maratox.relax import suggestions
from maratox.schema import Calendar, Companion, Participant, Protocol, Resource, TestType, Schedule, Unscheduled


def _blocked(days=("tue", "wed", "thu"), companion=True):
    """P1 solo viene el martes, el equipo abre el miércoles y el acompañante el jueves: nada coincide."""
    cal = lambda d: Calendar(weekly={d: ["09:00-13:00"]})  # noqa: E731
    return tiny_instance(
        resources=[Resource(id="R", name="Sala R", capacity=1, calendar=cal(days[1]))],
        tests=[TestType(id="A", name="Prueba A", duration_min=60, resources=["R"], requires_companion=companion)],
        protocols=[Protocol(id="X", tests=["A"])],
        companions=[Companion(id="C1", calendar=cal(days[2]))],
        participants=[Participant(id="P1", protocol="X", companion="C1", calendar=cal(days[0]))],
    )


def test_single_cause_gives_one_suggestion_per_relaxable_element():
    inst = _blocked()
    inst.companions[0].calendar = Calendar(weekly={"tue": ["09:00-13:00"]})  # el acompañante coincide con P1
    lines = suggestions(inst, "P1", "A")
    # Falta solo el equipo (miércoles): abrir el equipo o liberar a P1/acompañante lo arregla
    assert any("«Sala R» estuviera abierto" in x for x in lines)
    assert not any("Ninguna relajación" in x for x in lines)


def test_no_single_relaxation_is_reported_honestly():
    lines = suggestions(_blocked(), "P1", "A")
    assert len(lines) == 1 and lines[0].startswith("Ninguna relajación aislada basta")


def test_unscheduled_why_includes_suggestions_but_not_for_dependents():
    inst = _blocked()
    inst.companions[0].calendar = Calendar(weekly={"tue": ["09:00-13:00"]})
    sched = Schedule(instance="t", method="x", unscheduled=[Unscheduled(participant="P1", test="A", reason="sin hueco")])
    assert "habría hueco" in why(inst, sched, "P1", "A")
    sched.unscheduled[0].reason = "Requiere «X», que no se ha podido planificar."
    assert "habría hueco" not in why(inst, sched, "P1", "A")


def test_unknown_ids_are_rejected():
    with pytest.raises(ValueError):
        suggestions(_blocked(), "NOPE", "A")
