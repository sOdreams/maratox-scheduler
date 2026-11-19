"""Generador de instancias sintéticas inspiradas en una unidad de investigación
en Alzheimer.

AVISO: todos los parámetros clínico-logísticos de este fichero (duraciones,
franjas, reglas entre pruebas, multiplicadores por perfil, patrones de
disponibilidad) son SUPOSICIONES para probar el software. No son datos
clínicos y deben sustituirse por el dataset oficial y validarse con el equipo
de Sant Pau. Las reglas que son hipótesis nuestras van marcadas con
``source="hypothesis"`` y como blandas.
"""
from __future__ import annotations

import random
from datetime import date, timedelta

from .schema import (
    WEEKDAYS, Calendar, Companion, DatedWindow, Instance, Participant, Profile, Protocol, Relation, Resource,
    TestType,
)

WORKDAYS = WEEKDAYS[:5]


def catalan_holidays(years: range) -> list[date]:
    """Festivos de fecha fija en Catalunya + locales de Barcelona (sin Semana Santa)."""
    fixed = [(1, 1), (1, 6), (5, 1), (6, 24), (8, 15), (9, 11), (9, 24), (10, 12), (11, 1), (12, 6), (12, 8),
             (12, 25), (12, 26)]
    return [date(y, m, d) for y in years for m, d in fixed]


def _weekly(days, *windows: str) -> dict[str, list[str]]:
    return {d: list(windows) for d in days}


def build_catalog() -> tuple[list[Resource], list[TestType], list[Protocol], list[Profile]]:
    weekdays = list(WORKDAYS)
    resources = [
        Resource(id="coord_office", name="Despacho de coordinación", kind="room", capacity=1,
                 calendar=Calendar(weekly=_weekly(weekdays, "08:00-15:00"))),
        Resource(id="nurse", name="Enfermería de investigación", kind="staff", capacity=2,
                 calendar=Calendar(weekly=_weekly(weekdays, "08:00-15:00"))),
        Resource(id="extraction_room", name="Sala de extracciones", kind="room", capacity=1,
                 calendar=Calendar(weekly=_weekly(weekdays, "08:00-10:00"))),
        Resource(id="neuropsychologist", name="Neuropsicología", kind="staff", capacity=2,
                 calendar=Calendar(weekly={**_weekly(weekdays, "08:00-15:00"), "thu": ["08:00-15:00", "15:00-19:00"]})),
        Resource(id="neurologist", name="Neurología (investigación)", kind="staff", capacity=1,
                 calendar=Calendar(weekly=_weekly(weekdays, "09:00-14:00"))),
        Resource(id="mri", name="RM 3T (franjas de investigación)", kind="equipment", capacity=1,
                 calendar=Calendar(weekly={"mon": ["08:00-14:00"], "wed": ["08:00-14:00"], "fri": ["15:00-20:00"]})),
        Resource(id="pet", name="PET (días con dosis)", kind="equipment", capacity=1,
                 calendar=Calendar(weekly={"tue": ["09:00-13:00"], "thu": ["09:00-13:00"]})),
        Resource(id="lp_room", name="Sala de procedimientos", kind="room", capacity=1,
                 calendar=Calendar(weekly=_weekly(weekdays, "08:00-13:00"))),
    ]
    tests = [
        TestType(id="consent", name="Consentimiento informado", duration_min=45, resources=["coord_office"],
                 requires_companion=True, instructions="Venga con su acompañante. Traiga el DNI y su medicación."),
        TestType(id="blood", name="Analítica en ayunas", duration_min=20, resources=["nurse", "extraction_room"],
                 fasting=True, start_window="08:00-09:40", instructions="Venga en ayunas (sin desayunar)."),
        TestType(id="neuropsych", name="Evaluación neuropsicológica", duration_min=120,
                 resources=["neuropsychologist"], cognitive=True, scales_with_profile=True,
                 preferred_start_window="08:00-12:00", instructions="Traiga sus gafas y audífonos si los usa."),
        TestType(id="cdr", name="Entrevista clínica con informante (CDR)", duration_min=45, resources=["neurologist"],
                 requires_companion=True, cognitive=True, instructions="Su acompañante debe estar presente."),
        TestType(id="mri", name="Resonancia magnética 3T", duration_min=45, resources=["mri"],
                 instructions="No lleve objetos metálicos. Avise si tiene marcapasos o implantes."),
        TestType(id="pet", name="PET amiloide", duration_min=30, resources=["pet"], busy_before_min=90,
                 instructions="Llegue 1 h 30 min antes: inyección y reposo antes de la exploración."),
        TestType(id="lp", name="Punción lumbar", duration_min=30, resources=["neurologist", "lp_room"], invasive=True,
                 busy_after_min=60, start_window="08:00-11:30",
                 instructions="Después quedará en observación aproximadamente 1 hora."),
        TestType(id="questionnaires", name="Cuestionarios y escalas", duration_min=30, resources=["nurse"]),
    ]
    consent_first = [Relation(kind="precedence", a="consent", b=t, note="Consentimiento antes de cualquier procedimiento")
                     for t in ("blood", "neuropsych", "cdr", "mri", "pet", "lp", "questionnaires")]
    baseline = Protocol(
        id="baseline", name="Visita basal (cohorte)",
        tests=["consent", "blood", "neuropsych", "cdr", "mri", "pet", "lp", "questionnaires"],
        relations=consent_first + [
            Relation(kind="precedence", a="blood", b="lp", max_days=30,
                     note="Analítica (incl. coagulación) vigente antes de la PL"),
            Relation(kind="precedence", a="mri", b="pet", max_days=21, note="PET tras la RM"),
            Relation(kind="different_day", a="pet", b="lp", note="PET y PL en días distintos"),
            Relation(kind="precedence", a="neuropsych", b="lp", requires=False, hard=False, weight=90,
                     source="hypothesis", note="evaluación cognitiva antes del procedimiento invasivo"),
            Relation(kind="precedence", a="mri", b="lp", requires=False, hard=False, weight=60,
                     source="hypothesis", note="RM antes de la PL"),
        ],
        max_daily_minutes=240, max_visit_span_min=360, max_invasive_per_day=1, buffer_min=10,
    )
    follow_up = Protocol(
        id="follow_up", name="Seguimiento anual",
        tests=["blood", "neuropsych", "cdr", "mri", "questionnaires"],
        relations=[
            Relation(kind="same_day", a="neuropsych", b="cdr", hard=False, weight=60, source="hypothesis",
                     note="un solo viaje para el acompañante"),
        ],
        max_daily_minutes=240, max_visit_span_min=360, max_invasive_per_day=1, buffer_min=10,
    )
    profiles = [
        Profile(id="control", duration_multiplier=1.0, description="Sin deterioro cognitivo"),
        Profile(id="mci", duration_multiplier=1.25, description="Deterioro cognitivo leve (hipótesis: +25 %)"),
        Profile(id="dementia", duration_multiplier=1.5, description="Demencia leve (hipótesis: +50 %)"),
    ]
    return resources, tests, [baseline, follow_up], profiles


def generate(n_participants: int = 30, seed: int = 0, start: date = date(2027, 1, 11), horizon_days: int = 35,
             slot_min: int = 5, follow_up_share: float = 0.3) -> Instance:
    """Instancia reproducible (misma semilla -> misma instancia)."""
    rng = random.Random(seed)
    resources, tests, protocols, profiles = build_catalog()
    end = start + timedelta(days=horizon_days - 1)
    days = [start + timedelta(days=i) for i in range(horizon_days)]
    workdays = [d for d in days if d.weekday() < 5]

    def random_dates(k: int) -> list[date]:
        return sorted(rng.sample(workdays, min(k, len(workdays))))

    participants: list[Participant] = []
    companions: list[Companion] = []
    for i in range(1, n_participants + 1):
        pid, cid = f"P{i:03d}", f"C{i:03d}"
        kind = rng.choices(["flexible", "mornings", "some_days"], [0.4, 0.3, 0.3])[0]
        if kind == "flexible":
            weekly = _weekly(WORKDAYS, "08:00-15:00")
        elif kind == "mornings":
            weekly = _weekly(WORKDAYS, "08:00-12:30")
        else:
            weekly = _weekly(sorted(rng.sample(WORKDAYS, 3), key=WORKDAYS.index), "08:00-15:00")
        p_cal = Calendar(weekly=weekly, blocked=[DatedWindow(day=d) for d in random_dates(rng.randint(0, 3))])

        ckind = rng.choices(["retired_partner", "working_child", "early_only"], [0.45, 0.35, 0.2])[0]
        if ckind == "retired_partner":
            c_weekly = _weekly(WORKDAYS, "08:00-15:00")
        elif ckind == "working_child":
            c_weekly = _weekly(sorted(rng.sample(WORKDAYS, rng.randint(1, 2)), key=WORKDAYS.index), "08:00-15:00")
        else:
            c_weekly = _weekly(WORKDAYS, "08:00-10:30")
        companions.append(Companion(id=cid, name=f"Acompañante de {pid}", calendar=Calendar(
            weekly=c_weekly, blocked=[DatedWindow(day=d) for d in random_dates(rng.randint(0, 2))])))

        is_follow_up = rng.random() < follow_up_share
        release = start + timedelta(days=rng.randint(0, max(0, horizon_days // 3)))
        window = 20 if is_follow_up else 27
        participants.append(Participant(
            id=pid, protocol="follow_up" if is_follow_up else "baseline",
            profile=rng.choices(["control", "mci", "dementia"], [0.35, 0.45, 0.2])[0],
            calendar=p_cal, companion=cid, release=release, deadline=min(end, release + timedelta(days=window)),
            notes=f"disponibilidad={kind}; acompañante={ckind}",
        ))

    return Instance(
        name=f"sintetico-n{n_participants}-s{seed}", start_date=start, horizon_days=horizon_days, slot_min=slot_min,
        closed_dates=[d for d in catalan_holidays(range(start.year, end.year + 1)) if start <= d <= end],
        resources=resources, tests=tests, protocols=protocols, profiles=profiles, companions=companions,
        participants=participants,
        notes="Instancia sintética: parámetros clínico-logísticos supuestos, no validados.",
    )
