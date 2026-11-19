from datetime import date

import pytest

from maratox.generator import generate
from maratox.schema import Calendar, Instance, Participant, Protocol, Relation, Resource, TestType

MON = date(2027, 1, 11)  # lunes
WEEK = {d: ["09:00-13:00"] for d in ("mon", "tue", "wed", "thu", "fri")}


def tiny_instance(**overrides) -> Instance:
    """Dos pruebas A -> B (días distintos) que comparten un recurso de capacidad 1."""
    data = dict(
        name="tiny", start_date=MON, horizon_days=5, slot_min=15,
        resources=[Resource(id="R", name="Sala R", capacity=1, calendar=Calendar(weekly=WEEK))],
        tests=[TestType(id="A", name="Prueba A", duration_min=60, resources=["R"]),
               TestType(id="B", name="Prueba B", duration_min=60, resources=["R"])],
        protocols=[Protocol(id="X", tests=["A", "B"],
                            relations=[Relation(kind="precedence", a="A", b="B", min_days=1)])],
        participants=[
            Participant(id="P1", protocol="X", calendar=Calendar(weekly=WEEK)),
            Participant(id="P2", protocol="X", calendar=Calendar(weekly={"tue": ["09:00-11:00"],
                                                                         "wed": ["09:00-11:00"]})),
        ],
    )
    data.update(overrides)
    return Instance(**data)


@pytest.fixture
def tiny() -> Instance:
    return tiny_instance()


@pytest.fixture(scope="session")
def small_generated() -> Instance:
    return generate(8, seed=3)
