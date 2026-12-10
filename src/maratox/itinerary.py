"""Itinerario del participante: texto de lectura fácil y calendario .ics (solo biblioteca estándar)."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from urllib.parse import quote

from .instance import Idx
from .schema import Appointment, Instance, Schedule

DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
          "septiembre", "octubre", "noviembre", "diciembre"]


def _day(dt: datetime) -> str:
    return f"{DAYS[dt.weekday()]} {dt.day} de {MONTHS[dt.month - 1]}"


def _tips(idx: Idx, a: Appointment) -> list[str]:
    """Avisos prácticos con horas absolutas, más las instrucciones propias de la prueba."""
    t = idx.tests[a.test]
    tips = []
    if t.busy_before_min:
        arrive = a.start - timedelta(minutes=t.busy_before_min)
        tips.append(f"Llegue a las {arrive:%H:%M} ({t.busy_before_min} minutos antes) para prepararse.")
    if t.busy_after_min:
        leave = a.end + timedelta(minutes=t.busy_after_min)
        tips.append(f"Después se quedará en observación hasta las {leave:%H:%M}.")
    if t.requires_companion:
        tips.append("Esta prueba requiere que venga con su acompañante.")
    if t.fasting and "ayunas" not in t.instructions.lower():
        tips.append("Venga en ayunas.")
    if t.instructions:
        tips.append(t.instructions)
    return tips


def _appointments(sched: Schedule, pid: str) -> list[Appointment]:
    return sorted((a for a in sched.appointments if a.participant == pid and a.status == "planned"),
                  key=lambda a: a.start)


def easy_read(inst: Instance, sched: Schedule, pid: str) -> str:
    """Una sección por visita (día), con las pruebas en orden y los avisos prácticos."""
    idx = Idx(inst)
    if pid not in idx.participants:
        raise ValueError(f"El participante «{pid}» no existe.")
    p = idx.participants[pid]
    by_day: dict = defaultdict(list)
    for a in _appointments(sched, pid):
        by_day[a.start.date()].append(a)
    out = [f"Itinerario de {pid}", ""]
    if not by_day:
        out.append("No hay visitas pendientes.")
    for n, (day, apps) in enumerate(sorted(by_day.items()), start=1):
        arrive = min(a.start - timedelta(minutes=idx.tests[a.test].busy_before_min) for a in apps)
        leave = max(a.end + timedelta(minutes=idx.tests[a.test].busy_after_min) for a in apps)
        out.append(f"VISITA {n}: {_day(apps[0].start)}")
        out.append(f"  Venga a las {arrive:%H:%M}. Saldrá hacia las {leave:%H:%M}.")
        if p.companion and any(idx.tests[a.test].requires_companion for a in apps):
            out.append(f"  Acompañante: {p.companion}.")
        for a in apps:
            out.append(f"  - {a.start:%H:%M}  {idx.tests[a.test].label}")
            out.extend(f"      {tip}" for tip in _tips(idx, a))
        out.append("")
    for u in sched.unscheduled:
        if u.participant == pid:
            out.append(f"Pendiente de cita: {idx.tests[u.test].label}. Le llamaremos. ({u.reason})")
    return "\n".join(out).rstrip() + "\n"


def _escape(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")  # CR sueltos rompen lectores estrictos
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> list[str]:
    """RFC 5545: líneas de 75 octetos como máximo; la continuación empieza con un espacio."""
    raw, parts, limit = line.encode("utf-8"), [], 75
    while len(raw) > limit:
        cut = limit
        while (raw[cut] & 0xC0) == 0x80:  # no partir un carácter multibyte
            cut -= 1
        parts.append(raw[:cut].decode("utf-8"))
        raw, limit = raw[cut:], 74
    parts.append(raw.decode("utf-8"))
    return [parts[0]] + [" " + p for p in parts[1:]]


def _uid(*parts: str) -> str:
    """Identificador estable de la cita (no depende de la hora): al reprogramarla, el calendario la
    actualiza en lugar de duplicarla."""
    # Codificación sin pérdidas: «a.b» y «a_b» deben dar identificadores distintos.
    return "/".join(quote(x, safe="") for x in parts) + "@maratox"


def to_ics(inst: Instance, sched: Schedule, pid: str, now: datetime | None = None) -> str:
    """Calendario con una cita por prueba, de la llegada al final de la observación.

    Las horas de las citas son «flotantes» (hora local del hospital, sin zona); DTSTAMP va en UTC,
    como exige RFC 5545.
    """
    idx = Idx(inst)
    if pid not in idx.participants:
        raise ValueError(f"El participante «{pid}» no existe.")
    now = now or datetime.now(timezone.utc)
    now = now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    upcoming = _appointments(sched, pid)
    if not upcoming:
        # RFC 5545 exige al menos un evento: un calendario vacío lo rechazan algunos programas.
        raise ValueError(f"«{pid}» no tiene citas pendientes: no hay calendario que descargar.")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//maratox-scheduler//ES", "CALSCALE:GREGORIAN"]
    for a in upcoming:
        t = idx.tests[a.test]
        arrive = a.start - timedelta(minutes=t.busy_before_min)
        leave = a.end + timedelta(minutes=t.busy_after_min)
        desc = " ".join([f"Prueba de {a.start:%H:%M} a {a.end:%H:%M}.", *_tips(idx, a)])
        lines += ["BEGIN:VEVENT", f"UID:{_uid(inst.name, inst.start_date.isoformat(), pid, a.test)}", f"DTSTAMP:{stamp}",
                  f"DTSTART:{arrive:%Y%m%dT%H%M%S}", f"DTEND:{leave:%Y%m%dT%H%M%S}",
                  f"SUMMARY:{_escape(t.label)}", f"DESCRIPTION:{_escape(desc)}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(part for line in lines for part in _fold(line)) + "\r\n"
