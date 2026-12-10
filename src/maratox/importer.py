"""Importador de tablas (CSV o Excel .xlsx) al esquema interno, guiado por un fichero de correspondencias.

El día del evento el dataset llegará en un formato desconocido. En vez de programar un adaptador con
prisas, se escribe un ``mapping.yaml`` que dice qué columna de qué tabla es cada dato:

    name: sant-pau
    start_date: 11/01/2027
    horizon_days: 35
    base: reglas.yaml            # opcional: lo que no venga en tablas (pruebas, protocolos...) escrito a mano
    tables:
      participants:
        file: pacientes.xlsx
        sheet: Hoja1
        columns: {id: "NHC", protocol: "Estudio", companion: "Cuidador", release: "Desde", deadline: "Hasta"}
      availability:
        file: disponibilidad.csv
        columns: {who: "Persona", day: "Día", window: "Franja", type: "Tipo"}

Tablas posibles: ``resources``, ``tests``, ``protocols``, ``relations``, ``participants``, ``companions``,
``availability`` y ``closed_dates``. Solo la biblioteca estándar: el .xlsx se lee como el ZIP con XML que es.

Los valores se interpretan con tolerancia (fechas ``dd/mm/aaaa`` o de Excel, días «lunes»/«dilluns»/«L»,
franjas «9-13» o «09:00 a 13:30», duraciones «1h 30», sí/no «x»/«sí»/«1»...). Todos los errores se
juntan y se devuelven con fichero, fila y columna para corregirlos de una vez.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from xml.etree import ElementTree

import yaml
from pydantic import ValidationError

from .schema import WEEKDAYS, Instance

# ---------------------------------------------------------------------------------------------------
# Lectura de tablas
# ---------------------------------------------------------------------------------------------------

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
       "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
       "rel": "http://schemas.openxmlformats.org/package/2006/relationships"}


def _col_index(ref: str) -> int:
    letters = re.match(r"[A-Z]+", ref).group(0)  # type: ignore[union-attr]
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def read_xlsx(path: Path, sheet: str | None = None) -> list[list[str]]:
    """Filas de una hoja de Excel como texto (los números quedan como texto, p. ej. «45302» o «0.375»)."""
    with zipfile.ZipFile(path) as z:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ElementTree.fromstring(z.read("xl/sharedStrings.xml"))
            shared = ["".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")) for si in root.findall("m:si", _NS)]
        wb = ElementTree.fromstring(z.read("xl/workbook.xml"))
        sheets = wb.findall("m:sheets/m:sheet", _NS)
        if not sheets:
            raise ValueError(f"{path.name}: el libro no tiene hojas.")
        names = [s.get("name") for s in sheets]
        if sheet is None:
            target = sheets[0]
        else:
            target = next((s for s in sheets if s.get("name") == sheet), None)
            if target is None:
                raise ValueError(f"{path.name}: no hay ninguna hoja «{sheet}» (hay: {', '.join(map(str, names))}).")
        rid = target.get(f"{{{_NS['r']}}}id")
        rels = ElementTree.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        href = next(r.get("Target") for r in rels.findall("rel:Relationship", _NS) if r.get("Id") == rid)
        href = href.lstrip("/")
        part = href if href.startswith("xl/") else f"xl/{href}"
        root = ElementTree.fromstring(z.read(part))
    rows: list[list[str]] = []
    for row in root.iter(f"{{{_NS['m']}}}row"):
        values: dict[int, str] = {}
        for c in row.findall("m:c", _NS):
            kind, v = c.get("t"), c.find("m:v", _NS)
            if kind == "s" and v is not None:
                text = shared[int(v.text or 0)]
            elif kind == "inlineStr":
                text = "".join(t.text or "" for t in c.iter(f"{{{_NS['m']}}}t"))
            else:
                text = v.text if v is not None and v.text is not None else ""
            values[_col_index(c.get("r", "A1"))] = text
        if values:
            rows.append([values.get(i, "") for i in range(max(values) + 1)])
    return rows


def read_csv(path: Path) -> list[list[str]]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):  # Excel en Windows guarda en cp1252
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t")  # Excel en español separa con «;»
    except csv.Error:
        dialect = csv.excel
    return [row for row in csv.reader(io.StringIO(text), dialect) if any(cell.strip() for cell in row)]


def read_table(path: Path, sheet: str | None = None) -> list[dict[str, str]]:
    rows = read_xlsx(path, sheet) if path.suffix.lower() in (".xlsx", ".xlsm") else read_csv(path)
    if not rows:
        return []
    header = [h.strip() for h in rows[0]]
    return [{h: (r[i].strip() if i < len(r) else "") for i, h in enumerate(header) if h} for r in rows[1:]]


# ---------------------------------------------------------------------------------------------------
# Conversión de valores
# ---------------------------------------------------------------------------------------------------

def _plain(text: str) -> str:
    text = unicodedata.normalize("NFD", text.strip().lower())
    return "".join(c for c in text if unicodedata.category(c) != "Mn")


_DAYS = {
    "mon": ["lunes", "lun", "l", "dilluns", "dl", "monday", "mon"],
    "tue": ["martes", "mar", "m", "dimarts", "dt", "tuesday", "tue"],
    "wed": ["miercoles", "mie", "x", "dimecres", "dc", "wednesday", "wed"],
    "thu": ["jueves", "jue", "j", "dijous", "dj", "thursday", "thu"],
    "fri": ["viernes", "vie", "v", "divendres", "dv", "friday", "fri"],
    "sat": ["sabado", "sab", "s", "dissabte", "ds", "saturday", "sat"],
    "sun": ["domingo", "dom", "d", "diumenge", "dg", "sunday", "sun"],
}
_DAY_OF = {alias: key for key, aliases in _DAYS.items() for alias in aliases}
_YES = {"si", "s", "yes", "y", "x", "1", "true", "verdadero", "cert", "obligatorio", "sí"}
_NO = {"no", "n", "0", "false", "falso", "", "-", "fals"}


def to_bool(text: str) -> bool:
    t = _plain(text)
    if t in _YES:
        return True
    if t in _NO:
        return False
    raise ValueError(f"no se entiende «{text}» como sí/no")


def to_int(text: str) -> int:
    t = text.strip().replace(",", ".")
    value = float(t)
    if value != int(value):
        raise ValueError(f"«{text}» no es un número entero")
    return int(value)


def to_minutes(text: str) -> int:
    """«90», «90 min», «1h 30», «1:30», «1,5 h» -> minutos."""
    t = _plain(text).replace(",", ".")
    if m := re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:min|mins|minutos|minuts|m|')?", t):
        return round(float(m.group(1)))
    if m := re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:h|hora|horas|hores)", t):
        return round(float(m.group(1)) * 60)
    if m := re.fullmatch(r"(\d+)\s*(?:h|:)\s*(\d{1,2})\s*(?:min|m|')?", t):
        return int(m.group(1)) * 60 + int(m.group(2))
    raise ValueError(f"«{text}» no es una duración (p. ej. 90, «1h 30» o «1:30»)")


def to_date(text: str) -> date:
    t = text.strip()
    if re.fullmatch(r"\d{4,6}(\.0+)?", t):  # número de serie de Excel
        return date(1899, 12, 30) + timedelta(days=int(float(t)))
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(t.split(" ")[0], fmt).date()
        except ValueError:
            continue
    raise ValueError(f"«{text}» no es una fecha (p. ej. 11/01/2027)")


def _clock(text: str) -> str:
    t = text.strip().lower().replace("h", ":").rstrip(":")
    if re.fullmatch(r"0?\.\d+|1(\.0+)?", t):  # hora de Excel como fracción del día
        m = round(float(t) * 1440)
        return f"{m // 60:02d}:{m % 60:02d}"
    if m := re.fullmatch(r"(\d{1,2})(?:[:.](\d{2}))?", t):
        return f"{int(m.group(1)):02d}:{int(m.group(2) or 0):02d}"
    raise ValueError(f"«{text}» no es una hora")


def to_window(text: str) -> str:
    """«9-13», «09:00 - 13:30», «de 9 a 13», «9h a 13h30» -> «09:00-13:30»."""
    t = _plain(text).replace("de ", "").replace("desde ", "")
    parts = re.split(r"\s*(?:-|–|a|al|hasta|fins)\s+|\s*[-–]\s*", t)
    parts = [p for p in parts if p]
    if len(parts) != 2:
        raise ValueError(f"«{text}» no es una franja (p. ej. 09:00-13:00)")
    a, b = _clock(parts[0]), _clock(parts[1])
    if a >= b:
        raise ValueError(f"«{text}»: la franja termina antes de empezar")
    return f"{a}-{b}"


def to_windows(text: str) -> list[str]:
    return [to_window(x) for x in re.split(r"\s*[;/|]\s*|\s+y\s+|\s+i\s+", text.strip()) if x.strip()]


def to_list(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"[;,|/]", text) if x.strip()]


def to_weekday_or_date(text: str) -> str | date:
    key = _DAY_OF.get(_plain(text))
    return key if key else to_date(text)


# Campos de cada tabla y cómo se interpretan. Lo que no aparece aquí se pasa como texto.
_FIELDS: dict[str, dict[str, Callable[[str], Any]]] = {
    "resources": {"capacity": to_int},
    "tests": {"duration_min": to_minutes, "resources": to_list, "requires_companion": to_bool, "invasive": to_bool,
              "cognitive": to_bool, "fasting": to_bool, "start_window": to_window, "preferred_start_window": to_window,
              "preferred_weight": to_int, "busy_before_min": to_minutes, "busy_after_min": to_minutes,
              "scales_with_profile": to_bool},
    "protocols": {"tests": to_list, "max_daily_minutes": to_minutes, "max_visit_span_min": to_minutes,
                  "max_invasive_per_day": to_int, "buffer_min": to_minutes},
    "relations": {"min_gap_min": to_minutes, "max_gap_min": to_minutes, "min_days": to_int, "max_days": to_int,
                  "requires": to_bool, "hard": to_bool, "weight": to_int},
    "participants": {"priority": to_int, "release": to_date, "deadline": to_date, "tests": to_list},
    "companions": {},
    "availability": {"day": to_weekday_or_date, "window": to_windows},
    "closed_dates": {"date": to_date},
}
_KIND = {"precedencia": "precedence", "antes": "precedence", "precedence": "precedence", "abans": "precedence",
         "mismo dia": "same_day", "same day": "same_day", "mateix dia": "same_day",
         "distinto dia": "different_day", "dia distinto": "different_day", "different day": "different_day",
         "dies diferents": "different_day", "dia diferent": "different_day"}


class ImportProblems(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__(f"{len(problems)} problema(s) al importar:\n" + "\n".join(f"  - {p}" for p in problems))


# ---------------------------------------------------------------------------------------------------
# Importación
# ---------------------------------------------------------------------------------------------------

def import_instance(mapping_path: str | Path) -> Instance:
    mapping_path = Path(mapping_path)
    folder = mapping_path.parent
    cfg = yaml.safe_load(mapping_path.read_text(encoding="utf-8")) or {}
    problems: list[str] = []
    data: dict[str, Any] = {}
    if cfg.get("base"):
        data = yaml.safe_load((folder / cfg["base"]).read_text(encoding="utf-8")) or {}
    for key in ("name", "horizon_days", "slot_min"):
        if key in cfg:
            data[key] = cfg[key]
    if "start_date" in cfg:
        try:
            data["start_date"] = cfg["start_date"] if isinstance(cfg["start_date"], date) else to_date(str(cfg["start_date"]))
        except ValueError as exc:
            problems.append(f"mapping: start_date: {exc}")

    def rows_of(table: str) -> list[tuple[str, dict[str, Any]]]:
        spec = (cfg.get("tables") or {}).get(table)
        if not spec:
            return []
        path = folder / spec["file"]
        try:
            raw = read_table(path, spec.get("sheet"))
        except (OSError, ValueError, KeyError, zipfile.BadZipFile, ElementTree.ParseError) as exc:
            problems.append(f"{spec['file']}: no se puede leer ({exc})")
            return []
        columns: dict[str, str] = spec.get("columns") or {}
        if raw:
            missing = [f"«{col}» (para {field})" for field, col in columns.items() if col not in raw[0]]
            if missing:
                problems.append(f"{spec['file']}: faltan columnas {', '.join(missing)}; hay: {', '.join(raw[0])}")
                return []
        out = []
        for n, row in enumerate(raw, start=2):  # fila 1 = cabecera
            where = f"{spec['file']} fila {n}"
            rec: dict[str, Any] = {}
            for field, col in columns.items():
                text = row.get(col, "")
                if text == "":
                    continue
                conv = _FIELDS[table].get(field)
                try:
                    rec[field] = conv(text) if conv else text
                except ValueError as exc:
                    problems.append(f"{where}, columna «{col}»: {exc}")
            for field, value in (spec.get("defaults") or {}).items():
                rec.setdefault(field, value)
            if rec:
                out.append((where, rec))
        return out

    def upsert(section: str, records: list[dict[str, Any]]) -> None:
        current = {r["id"]: r for r in data.get(section, [])}
        for r in records:
            current[r["id"]] = {**current.get(r["id"], {}), **r}
        data[section] = list(current.values())

    def need_id(where: str, rec: dict[str, Any]) -> bool:
        if "id" not in rec:
            problems.append(f"{where}: falta el identificador (id)")
            return False
        return True

    upsert("resources", [r for w, r in rows_of("resources") if need_id(w, r)])
    upsert("tests", [r for w, r in rows_of("tests") if need_id(w, r)])
    upsert("protocols", [r for w, r in rows_of("protocols") if need_id(w, r)])
    upsert("companions", [r for w, r in rows_of("companions") if need_id(w, r)])
    upsert("participants", [r for w, r in rows_of("participants") if need_id(w, r)])

    # Reglas entre pruebas: una fila por regla, con la columna «protocol» indicando a qué circuito pertenece.
    protocols = {p["id"]: p for p in data.get("protocols", [])}
    for where, rec in rows_of("relations"):
        proto = protocols.get(rec.pop("protocol", ""))
        if proto is None:
            problems.append(f"{where}: protocolo desconocido")
            continue
        kind = _KIND.get(_plain(str(rec.get("kind", "precedence"))).replace("_", " "))
        if kind is None:
            problems.append(f"{where}: tipo de regla «{rec.get('kind')}» desconocido (precedencia, mismo día, distinto día)")
            continue
        rec["kind"] = kind
        proto.setdefault("relations", []).append(rec)

    # Disponibilidad en formato largo: quién, día de la semana o fecha, franjas y tipo (disponible / no disponible).
    owners: dict[str, dict] = {}
    for section in ("participants", "companions", "resources"):
        for r in data.get(section, []):
            owners.setdefault(str(r["id"]), r)
    for where, rec in rows_of("availability"):
        owner = owners.get(str(rec.get("who", "")))
        if owner is None:
            problems.append(f"{where}: «{rec.get('who')}» no es ningún participante, acompañante ni recurso")
            continue
        if "day" not in rec:
            problems.append(f"{where}: falta el día")
            continue
        cal = owner.setdefault("calendar", {})
        blocked = _plain(str(rec.get("type", ""))) in {"no", "no disponible", "bloqueado", "ocupado", "blocked", "no disponible"}
        windows = rec.get("window") or [None]
        day = rec["day"]
        if isinstance(day, str):
            if blocked:
                problems.append(f"{where}: «no disponible» necesita una fecha, no un día de la semana")
                continue
            cal.setdefault("weekly", {}).setdefault(day, []).extend(w for w in windows if w)
        else:
            target = "blocked" if blocked else "extra"
            for w in windows:
                if w is None and not blocked:
                    problems.append(f"{where}: para añadir disponibilidad en una fecha hace falta la franja")
                    continue
                cal.setdefault(target, []).append({"day": day, "window": w})

    data.setdefault("closed_dates", [])
    data["closed_dates"] += [r["date"] for _, r in rows_of("closed_dates") if "date" in r]

    if problems:
        raise ImportProblems(problems)
    try:
        return Instance.model_validate(data)
    except ValidationError as exc:
        raise ImportProblems([f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:30]]) from exc


TEMPLATE_MAPPING = """\
# Correspondencias entre las tablas recibidas y el esquema de maratox.
# Cambia los nombres entre comillas por los de las columnas reales y ejecuta:
#   maratox import mapping.yaml -o out/inst.json
name: plantilla
start_date: 11/01/2027
horizon_days: 28
slot_min: 5
tables:
  resources:
    file: recursos.csv
    columns: {id: "Código", name: "Nombre", capacity: "Capacidad"}
  tests:
    file: pruebas.csv
    columns: {id: "Código", name: "Prueba", duration_min: "Duración", resources: "Recursos",
              requires_companion: "Con acompañante", fasting: "En ayunas", busy_before_min: "Llegar antes",
              busy_after_min: "Observación después", instructions: "Instrucciones"}
  protocols:
    file: protocolos.csv
    columns: {id: "Código", name: "Nombre", tests: "Pruebas", max_daily_minutes: "Máx. por día"}
  relations:
    file: reglas.csv
    columns: {protocol: "Protocolo", kind: "Tipo", a: "Primero", b: "Después", min_days: "Días mín.", max_days: "Días máx."}
  participants:
    file: participantes.csv
    columns: {id: "Código", protocol: "Protocolo", companion: "Acompañante", release: "Desde", deadline: "Hasta"}
  companions:
    file: acompanantes.csv
    columns: {id: "Código"}
  availability:
    file: disponibilidad.csv
    columns: {who: "Quién", day: "Día", window: "Franja", type: "Tipo"}
"""

TEMPLATE_TABLES = {
    "recursos.csv": "Código;Nombre;Capacidad\nrm;RM 3T;1\nneuro;Neuropsicología;2\nenf;Enfermería;2\n",
    "pruebas.csv": ("Código;Prueba;Duración;Recursos;Con acompañante;En ayunas;Llegar antes;Observación después;Instrucciones\n"
                    "consent;Consentimiento informado;45 min;neuro;sí;no;;;Traiga el DNI.\n"
                    "analitica;Analítica;15;enf;no;sí;;;\n"
                    "rm;Resonancia magnética;1h;rm;no;no;15;;No lleve objetos metálicos.\n"
                    "np;Evaluación neuropsicológica;2h 30;neuro;no;no;;;Traiga sus gafas.\n"),
    "protocolos.csv": "Código;Nombre;Pruebas;Máx. por día\nbasal;Visita basal;consent, analitica, rm, np;4h\n",
    "reglas.csv": ("Protocolo;Tipo;Primero;Después;Días mín.;Días máx.\n"
                   "basal;precedencia;consent;analitica;;\nbasal;precedencia;consent;rm;;\n"
                   "basal;precedencia;consent;np;;\nbasal;distinto día;rm;np;;\n"),
    "participantes.csv": "Código;Protocolo;Acompañante;Desde;Hasta\nP001;basal;C001;11/01/2027;05/02/2027\nP002;basal;C002;11/01/2027;\n",
    "acompanantes.csv": "Código\nC001\nC002\n",
    "disponibilidad.csv": ("Quién;Día;Franja;Tipo\n"
                           "rm;lunes;8-14;\nrm;miércoles;8-14;\n"
                           "neuro;lunes;8:00-15:00;\nneuro;martes;8:00-15:00;\nneuro;miércoles;8:00-15:00;\n"
                           "neuro;jueves;8:00-15:00;\nneuro;viernes;8:00-15:00;\n"
                           "enf;lunes;8-10;\nenf;martes;8-10;\nenf;miércoles;8-10;\nenf;jueves;8-10;\nenf;viernes;8-10;\n"
                           "P001;lunes;9-13;\nP001;miércoles;9-13;\nP001;20/01/2027;;no disponible\n"
                           "P002;martes;8 a 14;\nP002;miércoles;8 a 14;\nP002;jueves;8 a 14;\n"
                           "C001;lunes;9-13;\nC001;miércoles;9-13;\nC002;martes;8 a 14;\nC002;jueves;8 a 14;\n"),
}


def write_template(folder: str | Path) -> list[Path]:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for name, text in {"mapping.yaml": TEMPLATE_MAPPING, **TEMPLATE_TABLES}.items():
        path = folder / name
        if path.exists():
            raise FileExistsError(f"{path} ya existe; no se sobrescribe.")
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written
