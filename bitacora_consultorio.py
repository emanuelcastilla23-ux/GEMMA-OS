import bitacora_ejecucion
import plataforma
import json, os, re, unicodedata, zipfile
from datetime import date, datetime
from xml.sax.saxutils import escape

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_PLANTILLA = os.path.join(BASE, "plantilla_usb.docx")
RUTA_PERFIL = os.path.join(BASE, "perfil_abogado.json")
CARPETA_BITACORA = os.path.expanduser("~/Documentos/Asistente/Bitacora")
RUTA_LOG = os.path.join(CARPETA_BITACORA, "bitacora_gestion.json")
MAX_BYTES_BITACORA_GESTION = 2 * 1024 * 1024
MAX_ARCHIVOS_BITACORA_GESTION = 3

def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

def _cargar_perfil():
    defecto = {
        "nombre": "[NOMBRE SIN REGISTRAR]",
        "cedula": "[CÉDULA SIN REGISTRAR]",
        "correo": "consultoriojuridico@usbctg.edu.co",
    }
    try:
        if os.path.exists(RUTA_PERFIL):
            datos = json.load(open(RUTA_PERFIL, encoding="utf-8"))
            defecto.update({k: v for k, v in datos.items() if v})
    except Exception:
        pass
    return defecto

def _cargar_eventos_sin_lock(ruta_log):
    if not os.path.exists(ruta_log):
        return []
    try:
        with open(ruta_log, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def cargar_eventos(ruta_log=None):
    objetivo = os.path.abspath(ruta_log or RUTA_LOG)
    if not os.path.exists(objetivo):
        return []
    with bitacora_ejecucion.bloqueo_bitacora(objetivo) as dest:
        return _cargar_eventos_sin_lock(dest)


def registrar_evento(
    modulo,
    accion,
    detalle,
    cliente="",
    radicado="",
    archivo="",
    nivel="INFO",
    ruta_log=None,
    max_bytes=MAX_BYTES_BITACORA_GESTION,
    max_archivos=MAX_ARCHIVOS_BITACORA_GESTION,
):
    try:
        niv = bitacora_ejecucion.normalizar_nivel(nivel)
    except ValueError:
        niv = "INFO"
    objetivo = os.path.abspath(ruta_log or RUTA_LOG)
    carpeta = os.path.dirname(objetivo) or CARPETA_BITACORA
    mod_limpio = bitacora_ejecucion.sanitizar_texto(modulo, max_chars=120)
    acc_limpia = bitacora_ejecucion.sanitizar_texto(accion, max_chars=160)
    det_limpio = bitacora_ejecucion.sanitizar_texto(detalle, max_chars=1200)
    cli_limpio = bitacora_ejecucion.sanitizar_texto((cliente or "").upper(), max_chars=160)
    rad_limpio = bitacora_ejecucion.sanitizar_texto(str(radicado or ""), max_chars=80)
    arch_limpio = bitacora_ejecucion.sanitizar_texto(archivo or "", max_chars=400)
    try:
        os.makedirs(carpeta, exist_ok=True)
        with bitacora_ejecucion.bloqueo_bitacora(objetivo) as dest:
            eventos = _cargar_eventos_sin_lock(dest)
            ahora = datetime.now()
            nuevo_ev = {
                "fecha": ahora.strftime("%Y-%m-%d"),
                "hora": ahora.strftime("%H:%M"),
                "nivel": niv,
                "modulo": mod_limpio,
                "accion": acc_limpia,
                "cliente": cli_limpio,
                "radicado": rad_limpio,
                "detalle": det_limpio,
                "archivo": arch_limpio,
            }
            eventos.append(nuevo_ev)
            raw_json = json.dumps(eventos, ensure_ascii=False, indent=2).encode("utf-8")
            if max_bytes and len(raw_json) > int(max_bytes) and len(eventos) > 1:
                bitacora_ejecucion._rotar_bajo_bloqueo(dest, max(1, int(max_archivos or 3)))
                conservar = max(1, len(eventos) // 4)
                eventos = eventos[-conservar:]
                raw_json = json.dumps(eventos, ensure_ascii=False, indent=2).encode("utf-8")
            bitacora_ejecucion.escribir_bytes_atomico(dest, raw_json)
        bitacora_ejecucion.registrar(
            niv,
            mod_limpio or "consultorio",
            f"{acc_limpia}: {det_limpio}" if acc_limpia else det_limpio,
            evento="bitacora_consultorio",
            contexto={"radicado": rad_limpio, "cliente": cli_limpio, "archivo": arch_limpio},
        )
    except Exception:
        pass

def _col_letra(idx):
    s = ""
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        s = chr(65 + rem) + s
    return s

def _exportar_xlsx_nativo(ruta_xlsx, filas):
    """Genera un archivo .xlsx estándar sin depender de librerías externas."""
    encabezados = ["Fecha", "Hora", "Área / Módulo", "Actuación", "Usuario / Parte", "Radicado", "Detalle / Soporte"]
    todas = [encabezados] + filas

    sheet_rows = []
    for r_idx, fila in enumerate(todas, 1):
        celdas = []
        for c_idx, val in enumerate(fila, 1):
            ref = f"{_col_letra(c_idx)}{r_idx}"
            txt = escape(str(val or ""))
            celdas.append(f'<c r="{ref}" t="inlineStr"><is><t>{txt}</t></is></c>')
        sheet_rows.append(f'<row r="{r_idx}">{"".join(celdas)}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(sheet_rows)}</sheetData>'
        '</worksheet>'
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Bitacora_CJ_USB" sheetId="1" r:id="rId1"/></sheets>'
        '</workbook>'
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    wb_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '</Relationships>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '</Types>'
    )

    with zipfile.ZipFile(ruta_xlsx, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels_xml)
        z.writestr("xl/workbook.xml", workbook_xml)
        z.writestr("xl/_rels/workbook.xml.rels", wb_rels_xml)
        z.writestr("xl/worksheets/sheet1.xml", sheet_xml)

def exportar_informe(solo_mes_actual=False):
    os.makedirs(CARPETA_BITACORA, exist_ok=True)
    eventos = cargar_eventos()
    mes_actual = date.today().strftime("%Y-%m")
    if solo_mes_actual:
        eventos = [e for e in eventos if str(e.get("fecha", "")).startswith(mes_actual)]

    if not eventos:
        return {
            "ok": False,
            "mensaje": "Aún no hay actuaciones registradas en la bitácora. Cada memorial, conciliación, radicado o revisión que hagas desde ahora quedará anotada automáticamente.",
        }

    perfil = _cargar_perfil()
    hoy = date.today().isoformat()
    sufijo = f"_{mes_actual}" if solo_mes_actual else f"_{hoy}"
    ruta_docx = os.path.join(CARPETA_BITACORA, f"Informe_Gestion_CJ_USB{sufijo}.docx")
    ruta_xlsx = os.path.join(CARPETA_BITACORA, f"Informe_Gestion_CJ_USB{sufijo}.xlsx")

    # 1. Exportar Excel (.xlsx)
    filas_xlsx = [
        [
            e.get("fecha", ""),
            e.get("hora", ""),
            e.get("modulo", ""),
            e.get("accion", ""),
            e.get("cliente", "") or "N/A",
            e.get("radicado", "") or "N/A",
            e.get("detalle", ""),
        ]
        for e in eventos
    ]
    _exportar_xlsx_nativo(ruta_xlsx, filas_xlsx)

    # 2. Exportar Word institucional (.docx)
    usa_tpl = os.path.exists(RUTA_PLANTILLA)
    doc = Document(RUTA_PLANTILLA) if usa_tpl else Document()
    if not usa_tpl:
        for s in doc.sections:
            s.top_margin = Cm(3.0)
            s.bottom_margin = Cm(2.5)
            s.left_margin = Cm(2.5)
            s.right_margin = Cm(2.5)

    def add_p(txt, bold=False, align=WD_ALIGN_PARAGRAPH.LEFT, after=4, size=10.5):
        p = doc.add_paragraph()
        p.alignment = align
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(after)
        r = p.add_run(txt)
        r.bold = bold
        r.font.name = "Arial"
        r.font.size = Pt(size)
        return p

    periodo = f"Mes {mes_actual}" if solo_mes_actual else f"Corte a {hoy}"
    add_p("INFORME DE GESTIÓN Y BITÁCORA DE ACTUACIONES", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=2, size=12)
    add_p("CONSULTORIO JURÍDICO Y CENTRO DE CONCILIACIÓN – UNIVERSIDAD DE SAN BUENAVENTURA CARTAGENA", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=10, size=10)

    add_p(f"Estudiante / Auxiliar: {perfil['nombre']} (C.C. {perfil['cedula']})", bold=True, after=2)
    add_p(f"Periodo reportado: {periodo} | Total actuaciones registradas: {len(eventos)}", after=8)

    # Conteo por módulo
    conteos = {}
    for e in eventos:
        m = e.get("modulo", "General")
        conteos[m] = conteos.get(m, 0) + 1
    resumen_mod = " | ".join(f"{k}: {v}" for k, v in conteos.items())
    add_p(f"Resumen por línea de gestión: {resumen_mod}", bold=True, after=8)

    tabla = doc.add_table(rows=1, cols=5)
    tabla.style = "Table Grid"
    headers = ["Fecha", "Módulo", "Actuación", "Usuario / Radicado", "Detalle"]
    for idx, h in enumerate(headers):
        cell = tabla.rows[0].cells[idx]
        cell.text = ""
        r = cell.paragraphs[0].add_run(h)
        r.bold = True
        r.font.name = "Arial"
        r.font.size = Pt(9.5)

    for e in eventos:
        row = tabla.add_row().cells
        usr_rad = e.get("cliente") or "N/A"
        if e.get("radicado"):
            usr_rad += f"\n({e['radicado']})"
        vals = [
            f"{e.get('fecha', '')}\n{e.get('hora', '')}",
            e.get("modulo", ""),
            e.get("accion", ""),
            usr_rad,
            e.get("detalle", ""),
        ]
        for idx, val in enumerate(vals):
            row[idx].text = ""
            r = row[idx].paragraphs[0].add_run(val)
            r.font.name = "Arial"
            r.font.size = Pt(9)

    add_p("", after=18)
    add_p("_____________________________________", after=0)
    add_p(perfil["nombre"], bold=True, after=0)
    add_p(f"C.C {perfil['cedula']} – Estudiante adscrito al CJCC USB Cartagena", after=0)

    doc.save(ruta_docx)
    return {
        "ok": True,
        "total": len(eventos),
        "archivo_docx": ruta_docx,
        "archivo_xlsx": ruta_xlsx,
    }

def resumen_rapido():
    eventos = cargar_eventos()
    if not eventos:
        return "La bitácora del Consultorio Jurídico aún no tiene registros. Se irá llenando automáticamente con cada memorial, conciliación, radicado o revisión."
    ultimos = eventos[-5:]
    lineas = [f"Bitácora del Consultorio Jurídico ({len(eventos)} actuación(es) acumuladas). Últimas {len(ultimos)}:"]
    for e in reversed(ultimos):
        cli = f" — {e['cliente']}" if e.get("cliente") else ""
        lineas.append(f"• [{e.get('fecha')} {e.get('hora')}] {e.get('accion')}{cli}: {e.get('detalle')}")
    return "\n".join(lineas)

def interceptar_chat(texto):
    t = _norm(texto)
    if re.match(
        r"^(?:que es|que significa|que debo|como\b|explicame|explica|"
        r"cuentame|dime como|cual\b|cuales\b|por que|cuando\b|donde\b|para que)\b",
        t.lstrip("¿¡ "),
    ):
        return None

    if any(k in t for k in ("bitacora", "bitácora", "informe de gestion", "informe de gestión", "reporte de gestion", "reporte de gestión", "reporte consultorio", "informe consultorio")):
        if any(v in t for v in ("ver", "muestra", "consulta", "resumen", "cuantas", "cuántas")) and not any(
            x in t for x in ("genera", "exporta", "crea", "haz", "descarga", "word", "excel", "informe", "reporte")
        ):
            return resumen_rapido()
        solo_mes = any(k in t for k in ("este mes", "mes actual", "mensual"))
        res = exportar_informe(solo_mes_actual=solo_mes)
        if not res.get("ok"):
            return res["mensaje"]
        try:
            plataforma.abrir(res["archivo_docx"])
        except Exception:
            pass
        return (
            f"Listo. Exporté tu Informe de Gestión del Consultorio Jurídico USB ({res['total']} actuaciones):\n"
            f"- Word institucional (.docx): {res['archivo_docx']}\n"
            f"- Excel tabular (.xlsx): {res['archivo_xlsx']}"
        )
    return None

if __name__ == "__main__":
    print(json.dumps(exportar_informe(), ensure_ascii=False, indent=2))
