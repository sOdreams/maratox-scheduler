"""Esquema interno de datos.

Es deliberadamente independiente del formato del dataset oficial: el día del
evento solo hay que escribir un adaptador que traduzca ese dataset a este
esquema; el modelo, el verificador y la interfaz no cambian.

Convenciones
------------
* Tiempo en minutos y fechas de calendario reales (los desfases entre pruebas
  se expresan en días naturales, como en los protocolos).
* Las franjas horarias se escriben como texto ``"HH:MM-HH:MM"`` para que los
  ficheros YAML sean legibles por personal no técnico.
* Cada regla lleva ``source`` (``dataset`` / ``mentor`` / ``hypothesis``) para
  distinguir lo que viene de los datos, lo validado con clínicos y lo que es una
  suposición nuestra.
"""
from __future__ import annotations

from datetime import date, datetime
from functools import lru_cache
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .intervals import Span, merge_windows, subtract_windows

WEEKDAYS: tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WEEKDAY_ES = {
    "mon": "lunes", "tue": "martes", "wed": "miércoles", "thu": "jueves",
    "fri": "viernes", "sat": "sábado", "sun": "domingo",
}
Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
Source = Literal["dataset", "mentor", "hypothesis"]
MINUTES_PER_DAY = 24 * 60


@lru_cache(maxsize=8192)
def parse_clock(text: str) -> int:
    """``"09:30"`` -> 570."""
    try:
        hh, mm = text.strip().split(":")
        hours, minutes = int(hh), int(mm)
    except ValueError as exc:
        raise ValueError(f"Hora no válida: {text!r} (formato HH:MM)") from exc
    value = hours * 60 + minutes
    if not (0 <= minutes < 60 and 0 <= value <= MINUTES_PER_DAY):
        raise ValueError(f"Hora fuera de rango: {text!r}")
    return value


@lru_cache(maxsize=8192)
def parse_window(text: str) -> Span:
    """``"09:00-13:30"`` -> (540, 810), semiabierta."""
    try:
        a, b = text.split("-")
    except ValueError as exc:
        raise ValueError(f"Franja no válida: {text!r} (formato HH:MM-HH:MM)") from exc
    lo, hi = parse_clock(a), parse_clock(b)
    if hi <= lo:
        raise ValueError(f"Franja vacía o invertida: {text!r}")
    return lo, hi


def fmt_clock(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def fmt_window(span: Span) -> str:
    return f"{fmt_clock(span[0])}-{fmt_clock(span[1])}"


def _check_window(value: str | None) -> str | None:
    if value is not None:
        parse_window(value)
    return value


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------
# Calendarios
# --------------------------------------------------------------------------
class DatedWindow(_Model):
    """Franja en una fecha concreta. ``window=None`` significa el día entero."""

    day: date
    window: str | None = None

    @field_validator("window")
    @classmethod
    def _valid_window(cls, v: str | None) -> str | None:
        return _check_window(v)


class Calendar(_Model):
    """Disponibilidad semanal más excepciones por fecha.

    Orden de aplicación: franjas semanales + ``extra`` - ``blocked``;
    ``closed_dates`` anula el día entero.
    """

    weekly: dict[Weekday, list[str]] = Field(default_factory=dict)
    closed_dates: list[date] = Field(default_factory=list)
    blocked: list[DatedWindow] = Field(default_factory=list)
    extra: list[DatedWindow] = Field(default_factory=list)

    @field_validator("weekly")
    @classmethod
    def _valid_weekly(cls, v: dict[str, list[str]]) -> dict[str, list[str]]:
        for windows in v.values():
            for w in windows:
                parse_window(w)
        return v

    def windows_on(self, day: date) -> list[Span]:
        """Franjas libres (semiabiertas, minuto del día) en una fecha."""
        if day in self.closed_dates:
            return []
        spans = [parse_window(w) for w in self.weekly.get(WEEKDAYS[day.weekday()], [])]
        for x in self.extra:
            if x.day == day:
                spans.append(parse_window(x.window) if x.window else (0, MINUTES_PER_DAY))
        spans = merge_windows(spans)
        cuts: list[Span] = []
        for b in self.blocked:
            if b.day == day:
                if b.window is None:
                    return []
                cuts.append(parse_window(b.window))
        return subtract_windows(spans, cuts) if cuts else spans


# --------------------------------------------------------------------------
# Entidades
# --------------------------------------------------------------------------
class Resource(_Model):
    """Sala, equipo o persona del equipo investigador con capacidad limitada."""

    id: str
    name: str = ""
    kind: Literal["room", "equipment", "staff", "other"] = "equipment"
    capacity: int = Field(1, ge=1)
    calendar: Calendar = Field(default_factory=Calendar)

    @property
    def label(self) -> str:
        return self.name or self.id


class TestType(_Model):
    """Tipo de prueba o procedimiento del estudio."""

    id: str
    name: str = ""
    duration_min: int = Field(gt=0)
    resources: list[str] = Field(default_factory=list)
    requires_companion: bool = False
    invasive: bool = False
    cognitive: bool = False
    fasting: bool = False
    # Franja (dura) en la que debe EMPEZAR la prueba, p. ej. ayuno -> "08:00-09:30".
    start_window: str | None = None
    # Franja preferida (blanda) para empezar, p. ej. cognitivas por la mañana.
    preferred_start_window: str | None = None
    preferred_weight: int = Field(30, ge=0)
    # Tiempo en que el participante está ocupado pero el recurso no
    # (p. ej. captación del PET antes de la adquisición, observación tras la PL).
    busy_before_min: int = Field(0, ge=0)
    busy_after_min: int = Field(0, ge=0)
    # Si la duración se multiplica por el factor del perfil del participante.
    scales_with_profile: bool = False
    instructions: str = ""  # texto para el itinerario del participante
    source: Source = "dataset"

    @field_validator("start_window", "preferred_start_window")
    @classmethod
    def _valid_window(cls, v: str | None) -> str | None:
        return _check_window(v)

    @property
    def label(self) -> str:
        return self.name or self.id


class Relation(_Model):
    """Regla temporal entre dos pruebas del mismo participante.

    * ``precedence``: ``a`` antes que ``b``. Opcionalmente con separación mínima
      o máxima en minutos (``min_gap_min``/``max_gap_min``, medida desde el fin
      de ``a`` hasta el inicio de ``b``) y en días naturales (``min_days``/``max_days``).
      Con ``requires`` (por defecto), ``b`` no se planifica si ``a`` no está.
    * ``same_day``: ``a`` y ``b`` el mismo día.
    * ``different_day``: ``a`` y ``b`` en días distintos (incompatibilidad).

    Si ``hard`` es falso, la regla es una preferencia con coste ``weight``
    (minutos-equivalentes) cada vez que se incumple.
    """

    kind: Literal["precedence", "same_day", "different_day"]
    a: str
    b: str
    min_gap_min: int | None = Field(None, ge=0)
    max_gap_min: int | None = Field(None, ge=0)
    min_days: int | None = None
    max_days: int | None = None
    requires: bool = True
    hard: bool = True
    weight: int = Field(60, ge=0)
    source: Source = "dataset"
    note: str = ""


class Protocol(_Model):
    """Circuito de investigación: qué pruebas, qué reglas y qué límites de carga."""

    id: str
    name: str = ""
    tests: list[str]
    relations: list[Relation] = Field(default_factory=list)
    max_daily_minutes: int | None = Field(None, gt=0)    # minutos de prueba por día
    max_visit_span_min: int | None = Field(None, gt=0)   # tiempo total en el hospital por día
    max_invasive_per_day: int | None = Field(None, ge=0)
    buffer_min: int = Field(0, ge=0)                     # traslado entre pruebas

    @property
    def label(self) -> str:
        return self.name or self.id


class Profile(_Model):
    id: str
    duration_multiplier: float = Field(1.0, gt=0)
    description: str = ""


class Companion(_Model):
    id: str
    name: str = ""
    calendar: Calendar = Field(default_factory=Calendar)


class Participant(_Model):
    id: str
    protocol: str
    profile: str = "default"
    priority: int = Field(1, ge=1)
    calendar: Calendar = Field(default_factory=Calendar)
    companion: str | None = None
    release: date | None = None   # primer día en que puede empezar
    deadline: date | None = None  # último día para completar el circuito
    tests: list[str] | None = None  # si no, las del protocolo
    notes: str = ""


class Weights(_Model):
    """Pesos del objetivo en *minutos-equivalentes*.

    Se leen como tipos de cambio: con ``trip=120`` el planificador acepta hasta
    120 minutos más de espera para ahorrarle un viaje al participante.
    """

    trip: int = Field(120, ge=0)
    wait_per_min: int = Field(1, ge=0)
    completion_per_day: int = Field(30, ge=0)
    soft_multiplier: int = Field(1, ge=0)
    fairness: int = Field(0, ge=0)
    # Replanificación. Deben dominar a las ganancias de calidad: si no, un
    # imprevisto se aprovecha para "mejorar" el plan de otros y cada cambio es
    # una llamada. Con estos valores, avisar a un participante más cuesta lo
    # mismo que ~8 viajes.
    move: int = Field(100, ge=0)       # mover una cita (misma fecha, otra hora)
    move_day: int = Field(200, ge=0)   # adicional si cambia de día
    affected: int = Field(1000, ge=0)  # por participante al que hay que llamar
    frozen: int = Field(2000, ge=0)    # adicional si la cita estaba en la ventana congelada


class Instance(_Model):
    name: str = "instancia"
    start_date: date
    horizon_days: int = Field(ge=1, le=400)
    slot_min: int = Field(5, ge=1, le=60)
    closed_dates: list[date] = Field(default_factory=list)  # festivos globales
    resources: list[Resource] = Field(default_factory=list)
    tests: list[TestType]
    protocols: list[Protocol]
    profiles: list[Profile] = Field(default_factory=list)
    companions: list[Companion] = Field(default_factory=list)
    participants: list[Participant]
    weights: Weights = Field(default_factory=Weights)
    notes: str = ""


# --------------------------------------------------------------------------
# Solución
# --------------------------------------------------------------------------
class Appointment(_Model):
    participant: str
    test: str
    start: datetime
    end: datetime
    resources: list[str] = Field(default_factory=list)
    status: Literal["planned", "done"] = "planned"


class Unscheduled(_Model):
    participant: str
    test: str
    reason: str


class Schedule(_Model):
    instance: str
    method: str
    appointments: list[Appointment] = Field(default_factory=list)
    unscheduled: list[Unscheduled] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)
