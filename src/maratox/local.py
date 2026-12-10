"""Comprobar el efecto de mover o añadir una sola cita sin verificar todo el plan cada vez.

Mover la cita (participante, prueba) solo puede afectar a reglas que la tocan: las del propio
participante, la capacidad de sus equipos y la agenda de su acompañante. Se verifica un plan reducido
con esas citas y se cuentan solo las violaciones *nuevas* respecto al plan reducido de partida, así
las ausencias de otras citas (que el verificador marcaría como «missing») no cuentan.
"""
from __future__ import annotations

from dataclasses import dataclass

from .instance import Idx
from .schema import Appointment, Instance, Schedule
from .verifier import verify

# Motivos legibles de cada código del verificador.
REASONS = {
    "relation": "rompe una regla entre pruebas (orden o plazo respecto a otra prueba)",
    "resource_capacity": "el equipo ya está ocupado por otro participante",
    "participant_overlap": "se solapa con otra prueba del mismo participante",
    "companion_overlap": "el acompañante ya está en otra prueba",
    "daily_load": "supera la carga máxima de minutos del día",
    "daily_invasive": "supera el máximo de pruebas invasivas del día",
    "visit_span": "alarga demasiado el tiempo en el hospital ese día",
    "participant_availability": "el participante no está disponible",
    "companion_availability": "el acompañante no está disponible",
    "resource_calendar": "el equipo no está abierto",
    "closed_date": "el hospital está cerrado",
    "start_window": "queda fuera de la franja obligatoria de inicio",
    "window": "queda fuera de la ventana del participante",
}

# Códigos que indican que el hueco está ocupado por otra cita (frente a reglas del protocolo).
OCCUPIED = {"resource_capacity", "participant_overlap", "companion_overlap"}


@dataclass
class Probe:
    blockers: list[str]   # códigos de reglas obligatorias nuevas que se romperían
    soft: int             # reglas blandas incumplidas en el plan reducido
    trips: int            # viajes del participante


class LocalCheck:
    def __init__(self, inst: Instance, sched: Schedule, pid: str, test: str):
        idx = Idx(inst)
        p, t = idx.participants[pid], idx.tests[test]
        mates = {q.id for q in inst.participants if p.companion and q.companion == p.companion}
        res = set(t.resources)
        self.inst, self.pid, self.test = inst, pid, test
        self.others = [a for a in sched.appointments
                       if not (a.participant == pid and a.test == test)
                       and (a.participant == pid or a.participant in mates or res & set(a.resources))]
        self.unscheduled = [u for u in sched.unscheduled if not (u.participant == pid and u.test == test)]
        self.instance_name = sched.instance
        self.idx = idx
        base = self._verify(None)
        self.base = {str(v) for v in base.violations}

    def _verify(self, appt: Appointment | None):
        apps = self.others + ([appt] if appt is not None else [])
        uns = self.unscheduled if appt is not None else [*self.unscheduled]
        return verify(self.inst, Schedule(instance=self.instance_name, method="probe", appointments=apps, unscheduled=uns),
                      light=True, idx=self.idx)

    def probe(self, appt: Appointment) -> Probe:
        rep = self._verify(appt)
        new = sorted({v.code for v in rep.violations if str(v) not in self.base and v.code != "missing"})
        trips = len({a.start.date() for a in [*self.others, appt] if a.participant == self.pid})
        return Probe(new, len(rep.soft), trips)
