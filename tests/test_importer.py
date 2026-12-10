import zipfile
from datetime import date

import pytest

from maratox.greedy import greedy
from maratox.importer import (ImportProblems, import_instance, to_bool, to_date, to_minutes, to_weekday_or_date,
                              to_window, to_windows, write_template)
from maratox.instance import check_instance
from maratox.verifier import verify


def test_value_formats_found_in_real_spreadsheets():
    assert to_minutes("90") == 90 and to_minutes("1h 30") == 90 and to_minutes("1:30") == 90
    assert to_minutes("2 h") == 120 and to_minutes("1,5 h") == 90 and to_minutes("45 min") == 45
    assert to_window("9-13") == "09:00-13:00" and to_window("de 9 a 13:30") == "09:00-13:30"
    assert to_window("9h a 13h30") == "09:00-13:30" and to_window("0.375 - 0.5") == "09:00-12:00"
    assert to_windows("9-11; 12-14") == ["09:00-11:00", "12:00-14:00"]
    assert to_date("11/01/2027") == date(2027, 1, 11) == to_date("2027-01-11") == to_date("46398")
    assert to_weekday_or_date("Miércoles") == "wed" == to_weekday_or_date("dimecres")
    assert to_bool("Sí") and to_bool("x") and not to_bool("") and not to_bool("No")
    for bad, fn in (("mañana", to_date), ("tarde", to_window), ("quizás", to_bool), ("rato", to_minutes)):
        with pytest.raises(ValueError):
            fn(bad)


def test_template_imports_cleanly_and_can_be_planned(tmp_path):
    write_template(tmp_path)
    inst = import_instance(tmp_path / "mapping.yaml")
    assert not [i for i in check_instance(inst)]
    plan = greedy(inst)
    assert verify(inst, plan).ok and plan.appointments
    p1 = next(p for p in inst.participants if p.id == "P001")
    assert p1.calendar.blocked[0].day == date(2027, 1, 20)
    assert {r.kind for r in inst.protocols[0].relations} == {"precedence", "different_day"}
    with pytest.raises(FileExistsError):
        write_template(tmp_path)  # nunca sobrescribe


def test_all_problems_are_reported_together_with_file_row_and_column(tmp_path):
    write_template(tmp_path)
    (tmp_path / "pruebas.csv").write_text(
        "Código;Prueba;Duración;Recursos;Con acompañante;En ayunas;Llegar antes;Observación después;Instrucciones\n"
        "rm;RM;un rato;rm;quizás;no;;;\n", encoding="utf-8")
    (tmp_path / "disponibilidad.csv").write_text("Quién;Día;Franja;Tipo\nNADIE;lunes;9-13;\n", encoding="utf-8")
    with pytest.raises(ImportProblems) as exc:
        import_instance(tmp_path / "mapping.yaml")
    text = str(exc.value)
    assert "pruebas.csv fila 2, columna «Duración»" in text and "columna «Con acompañante»" in text
    assert "disponibilidad.csv fila 2" in text and "NADIE" in text


def test_missing_columns_are_named(tmp_path):
    write_template(tmp_path)
    (tmp_path / "recursos.csv").write_text("Code;Name\nrm;RM\n", encoding="utf-8")
    with pytest.raises(ImportProblems) as exc:
        import_instance(tmp_path / "mapping.yaml")
    assert "faltan columnas «Código» (para id)" in str(exc.value)


def _xlsx(path, rows, sheet="Pacientes"):
    """Libro .xlsx mínimo con texto compartido y números, como los que guarda Excel."""
    strings = sorted({c for r in rows for c in r if isinstance(c, str)})
    def cell(ref, v):
        if isinstance(v, str):
            return f'<c r="{ref}" t="s"><v>{strings.index(v)}</v></c>'
        return f'<c r="{ref}"><v>{v}</v></c>'
    body = "".join(f'<row r="{i + 1}">' + "".join(cell(f"{chr(65 + j)}{i + 1}", v) for j, v in enumerate(r)) + "</row>"
                   for i, r in enumerate(rows))
    m = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {m} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                                      f'<sheets><sheet name="Otra" sheetId="1" r:id="rId1"/><sheet name="{sheet}" sheetId="2" r:id="rId2"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Target="worksheets/sheet2.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f"<sst {m}>" + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {m}><sheetData/></worksheet>")
        z.writestr("xl/worksheets/sheet2.xml", f"<worksheet {m}><sheetData>{body}</sheetData></worksheet>")


def test_excel_workbook_with_serial_dates_and_named_sheet(tmp_path):
    write_template(tmp_path)
    _xlsx(tmp_path / "pacientes.xlsx", [["NHC", "Estudio", "Cuidador", "Desde"],
                                        ["P001", "basal", "C001", 46398], ["P002", "basal", "C002", 46399]])
    mapping = (tmp_path / "mapping.yaml").read_text(encoding="utf-8").replace(
        '''    file: participantes.csv
    columns: {id: "Código", protocol: "Protocolo", companion: "Acompañante", release: "Desde", deadline: "Hasta"}''',
        '''    file: pacientes.xlsx
    sheet: Pacientes
    columns: {id: "NHC", protocol: "Estudio", companion: "Cuidador", release: "Desde"}''')
    (tmp_path / "mapping.yaml").write_text(mapping, encoding="utf-8")
    inst = import_instance(tmp_path / "mapping.yaml")
    assert [(p.id, p.release) for p in inst.participants] == [("P001", date(2027, 1, 11)), ("P002", date(2027, 1, 12))]
    assert verify(inst, greedy(inst)).ok


def test_windows_excel_csv_with_commas_and_cp1252(tmp_path):
    write_template(tmp_path)
    (tmp_path / "recursos.csv").write_bytes("Código,Nombre,Capacidad\nrm,RM 3T,1\nneuro,Neuropsicología,2\nenf,Enfermería,2\n".encode("cp1252"))
    inst = import_instance(tmp_path / "mapping.yaml")
    assert {r.label for r in inst.resources} == {"RM 3T", "Neuropsicología", "Enfermería"}
