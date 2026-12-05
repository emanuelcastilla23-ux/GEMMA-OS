import plataforma
import json, math, os, re, sys, unicodedata, zipfile
import subprocess_compat as subprocess
from datetime import date, datetime, timedelta
from xml.sax.saxutils import escape

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_JSON = os.path.join(BASE, "radicados.json")
RUTA_TERMINOS = os.path.join(BASE, "terminos.json")
CARPETA_SALIDA = os.path.expanduser("~/Documentos/Asistente-v1")
RUTA_XLSX = os.path.join(CARPETA_SALIDA, "Control_Terminos_Procesales_USB.xlsx")

NUMEROS_TEXTO = {
    "un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5,
    "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10, "once": 11,
    "doce": 12, "trece": 13, "catorce": 14, "quince": 15, "veinte": 20,
    "veinticinco": 25, "treinta": 30,
}

MESES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9,
    "octubre": 10, "noviembre": 11, "dic": 12, "diciembre": 12,
}

def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

def _pascua(anio):
    a = anio % 19
    b, c = anio // 100, anio % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = ((h + l - 7 * m + 114) % 31) + 1
    return date(anio, mes, dia)

def _lunes_emiliani(d):
    return d if d.weekday() == 0 else d + timedelta(days=(7 - d.weekday()))

def festivos_colombia(anio):
    p = _pascua(anio)
    fijos = {
        date(anio, 1, 1),   # Año Nuevo
        date(anio, 5, 1),   # Día del Trabajo
        date(anio, 7, 20),  # Independencia
        date(anio, 8, 7),   # Batalla de Boyacá
        date(anio, 12, 8),  # Inmaculada Concepción
        date(anio, 12, 25), # Navidad
    }
    emiliani = {
        _lunes_emiliani(date(anio, 1, 6)),   # Reyes Magos
        _lunes_emiliani(date(anio, 3, 19)),  # San José
        _lunes_emiliani(date(anio, 6, 29)),  # San Pedro y San Pablo
        _lunes_emiliani(date(anio, 8, 15)),  # Asunción
        _lunes_emiliani(date(anio, 10, 12)), # Raza / Diversidad
        _lunes_emiliani(date(anio, 11, 1)),  # Todos los Santos
        _lunes_emiliani(date(anio, 11, 11)), # Independencia de Cartagena
    }
    moviles = {
        p - timedelta(days=3),  # Jueves Santo
        p - timedelta(days=2),  # Viernes Santo
        p + timedelta(days=43), # Ascensión (lunes)
        p + timedelta(days=64), # Corpus Christi (lunes)
        p + timedelta(days=71), # Sagrado Corazón (lunes)
    }
    return fijos | emiliani | moviles

def es_dia_habil(d, incluir_vacancia=True):
    if d.weekday() >= 5:
        return False
    if d in festivos_colombia(d.year):
        return False
    if incluir_vacancia:
        if (d.month == 12 and d.day >= 20) or (d.month == 1 and d.day <= 10):
            return False
    return True

def siguiente_dia_habil(d, incluir_vacancia=True):
    cur = d + timedelta(days=1)
    while not es_dia_habil(cur, incluir_vacancia=incluir_vacancia):
        cur += timedelta(days=1)
    return cur

def calcular_vencimiento(fecha_notificacion_iso, dias_habiles, incluir_vacancia=True):
    f_notif = date.fromisoformat(fecha_notificacion_iso)
    if dias_habiles <= 0:
        return f_notif.isoformat(), f_notif.isoformat()
    primer_dia = siguiente_dia_habil(f_notif, incluir_vacancia=incluir_vacancia)
    cur = primer_dia
    contados = 1
    while contados < dias_habiles:
        cur = siguiente_dia_habil(cur, incluir_vacancia=incluir_vacancia)
        contados += 1
    return primer_dia.isoformat(), cur.isoformat()

def dias_habiles_restantes(fecha_vencimiento_iso, hoy=None, incluir_vacancia=True):
    hoy = hoy or date.today()
    venc = date.fromisoformat(fecha_vencimiento_iso)
    if hoy == venc:
        return 0
    if hoy < venc:
        cur = hoy
        cuenta = 0
        while cur < venc:
            cur += timedelta(days=1)
            if es_dia_habil(cur, incluir_vacancia=incluir_vacancia):
                cuenta += 1
        return cuenta
    cur = venc
    cuenta = 0
    while cur < hoy:
        cur += timedelta(days=1)
        if es_dia_habil(cur, incluir_vacancia=incluir_vacancia):
            cuenta -= 1
    return cuenta

def _parsear_fecha(txt):
    t = _norm(txt)
    if "hoy" in t:
        return date.today().isoformat()
    if "ayer" in t:
        return (date.today() - timedelta(days=1)).isoformat()
    if "manana" in t:
        return (date.today() + timedelta(days=1)).isoformat()
    m = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", t)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](20\d{2})\b", t)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return f"{y:04d}-{mo:02d}-{d:02d}"
    m = re.search(r"\b(\d{1,2})\s+de\s+([a-z]+)(?:\s+(?:de|del)\s+(20\d{2}))?\b", t)
    if m and m.group(2) in MESES:
        d, mo = int(m.group(1)), MESES[m.group(2)]
        y = int(m.group(3)) if m.group(3) else date.today().year
        return f"{y:04d}-{mo:02d}-{d:02d}"
    return ""

def extraer_terminos_de_texto(texto):
    limpio = re.sub(r"\s+", " ", texto or "").strip()
    hallados = []
    patrones = [
        r"(?:t[ée]rmino|plazo|traslado)(?:\s+improrrogable|\s+legal|\s+judicial|\s+de)?\s+(?:de\s+)?(?:([a-z]+)\s*\(\s*(\d{1,2})\s*\)|(\d{1,2})|([a-z]+))\s+d[ií]as(?:\s+h[aá]biles)?",
        r"(?:concede|confiere|otorga|dentro\s+de\s+los)\s+(?:un\s+t[ée]rmino\s+de\s+)?(?:([a-z]+)\s*\(\s*(\d{1,2})\s*\)|(\d{1,2})|([a-z]+))\s+d[ií]as(?:\s+h[aá]biles)?",
    ]
    vistos = set()
    for pat in patrones:
        for m in re.finditer(pat, limpio, re.I):
            num_dig = m.group(2) or m.group(3)
            num_txt = _norm(m.group(1) or m.group(4) or "")
            dias = int(num_dig) if num_dig else NUMEROS_TEXTO.get(num_txt, 0)
            if dias <= 0 or dias > 60:
                continue
            ini = max(0, m.start() - 120)
            fin = min(len(limpio), m.end() + 180)
            contexto = limpio[ini:fin].strip()
            clave = (dias, _norm(contexto)[:80])
            if clave in vistos:
                continue
            vistos.add(clave)
            hallados.append({"dias_habiles": dias, "contexto": contexto})
    return hallados

def cargar_terminos():
    if not os.path.exists(RUTA_TERMINOS):
        return {"terminos": []}
    try:
        return json.load(open(RUTA_TERMINOS, encoding="utf-8"))
    except Exception:
        return {"terminos": []}

def _limpiar_archivos_legacy_terminos():
    """Compatibilidad histórica: no crea ni elimina archivos auxiliares."""
    return None


def guardar_terminos(data):
    os.makedirs(CARPETA_SALIDA, exist_ok=True)
    tmp_json = RUTA_TERMINOS + ".tmp"
    with open(tmp_json, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_json, RUTA_TERMINOS)
    exportar_excel_terminos(data)

def renderizar_markdown(data=None):
    """Mantenido por compatibilidad: ya no genera .md ni .docx; todo sale en Excel."""
    return ""
def _col_letra(idx):
    s = ""
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        s = chr(65 + rem) + s
    return s

def exportar_excel_terminos(data=None):
    """Genera el cuadro de cómputo de términos procesales en Excel corporativo decorado."""
    os.makedirs(CARPETA_SALIDA, exist_ok=True)
    data = data or cargar_terminos()
    hoy = date.today()
    ahora_txt = datetime.now().strftime("%Y-%m-%d %H:%M")

    # Mapa de despachos desde radicados.json por si algún término antiguo no lo tiene
    despachos_rad = {}
    if os.path.exists(RUTA_JSON):
        try:
            for p in json.load(open(RUTA_JSON, encoding="utf-8")).get("procesos", []):
                despachos_rad[str(p.get("radicado", "")).strip()] = (p.get("despacho") or "").strip().upper()
        except Exception:
            pass

    activos = [t for t in data.get("terminos", []) if t.get("estado", "activo") == "activo"]
    # Ordenar: primero los que vencen hoy o en <=2 días, luego en curso, luego vencidos más recientes
    def _clave_orden(item):
        r = dias_habiles_restantes(item["fecha_vencimiento"], hoy)
        if r == 0:
            return (0, 0)
        if r > 0:
            return (1, r)
        return (2, abs(r))

    activos.sort(key=_clave_orden)

    cnt_vencidos = 0
    cnt_hoy = 0
    cnt_alerta = 0
    cnt_curso = 0
    filas_excel = []

    for idx, t in enumerate(activos, 1):
        rest = dias_habiles_restantes(t["fecha_vencimiento"], hoy)
        t["dias_restantes"] = rest
        rad = str(t.get("radicado") or "SIN RADICADO").strip()
        proceso = (t.get("proceso") or "PROCESO SIN NOMBRE").strip().upper()
        despacho = (t.get("despacho") or despachos_rad.get(rad) or "JUZGADO NO ESPECIFICADO").strip().upper()
        concepto = re.sub(r"\s+", " ", (t.get("concepto") or "Actuación procesal")).strip()
        f_notif = str(t.get("fecha_notificacion") or "")
        f_ini = str(t.get("inicio_computo") or "")
        plazo = f"{t.get('dias_habiles', 0)} día(s) hábil(es)"
        f_venc = f"{t.get('fecha_vencimiento', '')} (5:00 p. m.)"

        if rest < 0:
            etiqueta = f"VENCIDO (hace {abs(rest)} día(s) hábil(es))"
            estilo_semaforo = 7  # Rojo suave + texto carmesí
            cnt_vencidos += 1
        elif rest == 0:
            etiqueta = "¡VENCE HOY! (antes de las 5:00 p. m.)"
            estilo_semaforo = 8  # Coral intenso + texto rojo oscuro
            cnt_hoy += 1
        elif rest <= 2:
            etiqueta = f"¡ALERTA! Faltan {rest} día(s) hábil(es)"
            estilo_semaforo = 9  # Ámbar + texto ocre oscuro
            cnt_alerta += 1
        else:
            etiqueta = f"EN CURSO ({rest} días hábiles restantes)"
            estilo_semaforo = 10  # Verde menta + texto verde bosque
            cnt_curso += 1

        filas_excel.append((
            idx, etiqueta, proceso, rad, despacho, concepto,
            f_notif, f_ini, plazo, f_venc, estilo_semaforo
        ))

    # Hoja 1: Control de Términos Procesales (10 columnas: A..J)
    # Estilos:
    # 0: Default
    # 1: Banner Título (Navy #1B365D, blanco bold 12pt, centrado)
    # 2: Subtítulo KPI (Azul hielo #E8EEF5, navy bold 10pt, izquierda)
    # 3: Cabecera Tabla (Navy #1B365D, blanco bold 10pt, centrado)
    # 4: Fila par texto izquierda (Blanco #FFFFFF, borde #CBD5E1)
    # 5: Fila impar texto izquierda (Gris muy suave #F8FAFC, borde #CBD5E1)
    # 6: Fila par/impar centrado (para N° y fechas)
    # 7: Semáforo VENCIDO (Fondo #FCE8E6, texto #C5221F bold)
    # 8: Semáforo VENCE HOY (Fondo #FAD2CF, texto #A50E0E bold)
    # 9: Semáforo ALERTA <=2d (Fondo #FEF7E0, texto #B06000 bold)
    # 10: Semáforo EN CURSO (Fondo #E6F4EA, texto #137333 bold)
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="8">'
        '<font><sz val="10"/><color rgb="FF1F2937"/><name val="Arial"/></font>'
        '<font><b/><sz val="12"/><color rgb="FFFFFFFF"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FF1B365D"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FFC5221F"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FFA50E0E"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FFB06000"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FF137333"/><name val="Arial"/></font>'
        '</fonts>'
        '<fills count="10">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF1B365D"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFE8EEF5"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFFFFFF"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFF8FAFC"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFCE8E6"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFAD2CF"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFEF7E0"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFE6F4EA"/><bgColor indexed="64"/></patternFill></fill>'
        '</fills>'
        '<borders count="2">'
        '<border><left/><right/><top/><bottom/><diagonal/></border>'
        '<border>'
        '<left style="thin"><color rgb="FFCBD5E1"/></left>'
        '<right style="thin"><color rgb="FFCBD5E1"/></right>'
        '<top style="thin"><color rgb="FFCBD5E1"/></top>'
        '<bottom style="thin"><color rgb="FFCBD5E1"/></bottom>'
        '<diagonal/>'
        '</border>'
        '</borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="11">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="2" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="3" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="4" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="5" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="4" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="4" fillId="6" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="5" fillId="7" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="6" fillId="8" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="7" fillId="9" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '</cellXfs>'
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        '</styleSheet>'
    )

    def _celda(col_idx, row_idx, val, style_id):
        ref = f"{_col_letra(col_idx)}{row_idx}"
        txt = escape(str(val if val is not None else ""))
        return f'<c r="{ref}" s="{style_id}" t="inlineStr"><is><t>{txt}</t></is></c>'

    rows_s1 = []
    tit = "CONSULTORIO JURÍDICO USB CARTAGENA — CONTROL DE TÉRMINOS PROCESALES (ART. 118 CGP)"
    rows_s1.append(f'<row r="1" ht="30" customHeight="1">{"".join([_celda(1, 1, tit, 1)] + [_celda(c, 1, "", 1) for c in range(2, 11)])}</row>')

    sub = (
        f"Actualizado: {ahora_txt}   |   Activos: {len(filas_excel)}   |   "
        f"Vencidos: {cnt_vencidos}   |   Vencen hoy: {cnt_hoy}   |   "
        f"Alerta (≤ 2 días): {cnt_alerta}   |   En curso: {cnt_curso}"
    )
    rows_s1.append(f'<row r="2" ht="22" customHeight="1">{"".join([_celda(1, 2, sub, 2)] + [_celda(c, 2, "", 2) for c in range(2, 11)])}</row>')
    rows_s1.append('<row r="3" ht="8" customHeight="1"/>')

    headers = [
        "N°",
        "Estado del Término",
        "Parte / Proceso",
        "Radicado Número",
        "Juzgado / Despacho",
        "Actuación / Concepto del Término",
        "Notificación / Estado",
        "Inicio Cómputo (Art. 118 CGP)",
        "Plazo Legal / Judicial",
        "Vencimiento Exacto",
    ]
    rows_s1.append(f'<row r="4" ht="28" customHeight="1">{"".join(_celda(i, 4, h, 3) for i, h in enumerate(headers, 1))}</row>')

    if not filas_excel:
        vacio = [_celda(1, 5, "No hay términos procesales activos registrados en este momento.", 4)] + [_celda(c, 5, "", 4) for c in range(2, 11)]
        rows_s1.append(f'<row r="5" ht="28" customHeight="1">{"".join(vacio)}</row>')
        ultima_fila = 5
        merges_s1 = '<mergeCells count="3"><mergeCell ref="A1:J1"/><mergeCell ref="A2:J2"/><mergeCell ref="A5:J5"/></mergeCells>'
    else:
        for idx_f, fila in enumerate(filas_excel, start=5):
            (num, etiqueta, proceso, rad, despacho, concepto, f_notif, f_ini, plazo, f_venc, st_sem) = fila
            st_txt = 4 if (idx_f % 2 == 1) else 5
            lineas_est = max(2, math.ceil(len(concepto) / 56))
            alto = max(34, min(140, lineas_est * 15 + 10))
            celdas = [
                _celda(1, idx_f, num, 6),
                _celda(2, idx_f, etiqueta, st_sem),
                _celda(3, idx_f, proceso, st_txt),
                _celda(4, idx_f, rad, 6),
                _celda(5, idx_f, despacho, st_txt),
                _celda(6, idx_f, concepto, st_txt),
                _celda(7, idx_f, f_notif, 6),
                _celda(8, idx_f, f_ini, 6),
                _celda(9, idx_f, plazo, 6),
                _celda(10, idx_f, f_venc, st_sem),
            ]
            rows_s1.append(f'<row r="{idx_f}" ht="{alto}" customHeight="1">{"".join(celdas)}</row>')
        ultima_fila = 4 + len(filas_excel)
        merges_s1 = '<mergeCells count="2"><mergeCell ref="A1:J1"/><mergeCell ref="A2:J2"/></mergeCells>'

    cols_s1 = (
        '<cols>'
        '<col min="1" max="1" width="6" customWidth="1"/>'
        '<col min="2" max="2" width="28" customWidth="1"/>'
        '<col min="3" max="3" width="26" customWidth="1"/>'
        '<col min="4" max="4" width="26" customWidth="1"/>'
        '<col min="5" max="5" width="32" customWidth="1"/>'
        '<col min="6" max="6" width="54" customWidth="1"/>'
        '<col min="7" max="7" width="18" customWidth="1"/>'
        '<col min="8" max="8" width="20" customWidth="1"/>'
        '<col min="9" max="9" width="18" customWidth="1"/>'
        '<col min="10" max="10" width="24" customWidth="1"/>'
        '</cols>'
    )

    sheet1_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="4" topLeftCell="A5" activePane="bottomLeft" state="frozen"/>'
        '</sheetView></sheetViews>'
        f'{cols_s1}'
        f'<sheetData>{"".join(rows_s1)}</sheetData>'
        f'{merges_s1}'
        f'<autoFilter ref="A4:J{ultima_fila}"/>'
        '</worksheet>'
    )

    # Hoja 2: Resumen y Reglas del Art. 118 CGP
    rows_s2 = [
        f'<row r="1" ht="28" customHeight="1">{_celda(1, 1, "RESUMEN EJECUTIVO Y CRITERIOS LEGALES DE CÓMPUTO (ART. 118 CGP)", 1)}{_celda(2, 1, "", 1)}</row>',
        '<row r="2" ht="8" customHeight="1"/>',
        f'<row r="3" ht="24" customHeight="1">{_celda(1, 3, "Indicador / Regla Procesal", 3)}{_celda(2, 3, "Valor / Criterio Aplicado", 3)}</row>',
        f'<row r="4" ht="24" customHeight="1">{_celda(1, 4, "Fecha y hora de corte", 4)}{_celda(2, 4, ahora_txt, 4)}</row>',
        f'<row r="5" ht="24" customHeight="1">{_celda(1, 5, "Términos vencidos", 5)}{_celda(2, 5, cnt_vencidos, 7 if cnt_vencidos else 5)}</row>',
        f'<row r="6" ht="24" customHeight="1">{_celda(1, 6, "Términos que vencen hoy", 4)}{_celda(2, 6, cnt_hoy, 8 if cnt_hoy else 4)}</row>',
        f'<row r="7" ht="24" customHeight="1">{_celda(1, 7, "Términos en alerta (1 a 2 días hábiles)", 5)}{_celda(2, 7, cnt_alerta, 9 if cnt_alerta else 5)}</row>',
        f'<row r="8" ht="24" customHeight="1">{_celda(1, 8, "Términos en curso (> 2 días hábiles)", 4)}{_celda(2, 8, cnt_curso, 10 if cnt_curso else 4)}</row>',
        f'<row r="9" ht="34" customHeight="1">{_celda(1, 9, "Inicio del cómputo (Art. 118 CGP)", 5)}{_celda(2, 9, "El término empieza a correr a partir del día hábil siguiente al de la notificación por estado o traslado.", 5)}</row>',
        f'<row r="10" ht="34" customHeight="1">{_celda(1, 10, "Días inhábiles descontados", 4)}{_celda(2, 10, "Sábados, domingos, festivos nacionales/Emiliani de Colombia y vacancia judicial (20 de diciembre a 10 de enero).", 4)}</row>',
        f'<row r="11" ht="26" customHeight="1">{_celda(1, 11, "Hora límite de radicación", 5)}{_celda(2, 11, "5:00 p. m. del día de vencimiento (cierre de despacho judicial).", 5)}</row>',
    ]
    sheet2_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<cols><col min="1" max="1" width="38" customWidth="1"/><col min="2" max="2" width="76" customWidth="1"/></cols>'
        f'<sheetData>{"".join(rows_s2)}</sheetData>'
        '<mergeCells count="1"><mergeCell ref="A1:B1"/></mergeCells>'
        '</worksheet>'
    )

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets>'
        '<sheet name="Control_Terminos_CGP" sheetId="1" r:id="rId1"/>'
        '<sheet name="Reglas_Art118_CGP" sheetId="2" r:id="rId2"/>'
        '</sheets>'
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
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '</Types>'
    )

    tmp_xlsx = f"{RUTA_XLSX}.tmp.{os.getpid()}"
    with zipfile.ZipFile(tmp_xlsx, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels_xml)
        z.writestr("xl/workbook.xml", workbook_xml)
        z.writestr("xl/_rels/workbook.xml.rels", wb_rels_xml)
        z.writestr("xl/styles.xml", styles_xml)
        z.writestr("xl/worksheets/sheet1.xml", sheet1_xml)
        z.writestr("xl/worksheets/sheet2.xml", sheet2_xml)
    os.replace(tmp_xlsx, RUTA_XLSX)

    return RUTA_XLSX

def registrar_termino(proceso, radicado, despacho, fecha_notif_iso, dias_habiles, concepto, origen="manual"):
    data = cargar_terminos()
    inicio_iso, venc_iso = calcular_vencimiento(fecha_notif_iso, dias_habiles)
    rest = dias_habiles_restantes(venc_iso)
    nuevo = {
        "id": f"{radicado}_{fecha_notif_iso}_{dias_habiles}_{abs(hash(concepto)) % 10000}",
        "proceso": proceso,
        "radicado": radicado,
        "despacho": despacho,
        "fecha_notificacion": fecha_notif_iso,
        "inicio_computo": inicio_iso,
        "dias_habiles": dias_habiles,
        "fecha_vencimiento": venc_iso,
        "dias_restantes": rest,
        "concepto": concepto,
        "origen": origen,
        "estado": "activo",
    }
    lista = data.setdefault("terminos", [])
    for i, ex in enumerate(lista):
        if ex.get("radicado") == radicado and ex.get("fecha_notificacion") == fecha_notif_iso and ex.get("dias_habiles") == dias_habiles:
            lista[i] = nuevo
            guardar_terminos(data)
            return nuevo
    lista.append(nuevo)
    guardar_terminos(data)
    return nuevo

def registrar_desde_pdf(proceso, radicado, despacho, fecha_publicacion, texto_pdf, nombre_doc=""):
    detectados = extraer_terminos_de_texto(texto_pdf)
    if not detectados:
        return []
    f_base = fecha_publicacion or date.today().isoformat()
    registrados = []
    for d in detectados[:2]:
        concepto = f"[{nombre_doc}] {d['contexto']}" if nombre_doc else d["contexto"]
        reg = registrar_termino(proceso, radicado, despacho, f_base, d["dias_habiles"], concepto, origen="pdf_auto")
        registrados.append(reg)
    return registrados

def evaluar_alertas(umbral_dias=2):
    data = cargar_terminos()
    hoy = date.today()
    proximos, todos = [], []
    for t in data.get("terminos", []):
        if t.get("estado", "activo") != "activo":
            continue
        rest = dias_habiles_restantes(t["fecha_vencimiento"], hoy)
        t["dias_restantes"] = rest
        todos.append(t)
        if 0 <= rest <= umbral_dias:
            proximos.append(t)
    guardar_terminos(data)
    return proximos, todos

def procesar_consulta_chat(texto):
    t = _norm(texto)
    m_dias = re.search(r"\b(\d{1,2})\s+d[ií]as(?:\s+h[aá]biles)?\b", t)
    if not m_dias:
        for w, n in NUMEROS_TEXTO.items():
            if re.search(rf"\b{w}\s+d[ií]as(?:\s+h[aá]biles)?\b", t):
                m_dias = n
                break
    else:
        m_dias = int(m_dias.group(1))

    f_iso = _parsear_fecha(texto)
    quiere_registrar = any(k in t for k in ("registra", "guarda", "anota", "agenda", "agrega", "crea"))

    proc_match = None
    if os.path.exists(RUTA_JSON):
        procs = json.load(open(RUTA_JSON, encoding="utf-8")).get("procesos", [])
        for p in procs:
            tokens = [w for w in _norm(p.get("nombre", "")).split() if len(w) >= 4]
            if any(w in t for w in tokens) or p.get("radicado", "") in t:
                proc_match = p
                break

    if m_dias and (f_iso or quiere_registrar):
        f_base = f_iso or date.today().isoformat()
        ini_iso, venc_iso = calcular_vencimiento(f_base, m_dias)
        rest = dias_habiles_restantes(venc_iso)
        if quiere_registrar and proc_match:
            reg = registrar_termino(
                proc_match["nombre"], proc_match["radicado"], proc_match.get("despacho", ""),
                f_base, m_dias, texto.strip(), origen="chat"
            )
            return json.dumps({"accion": "termino_registrado", "termino": reg, "excel": RUTA_XLSX}, ensure_ascii=False)
        return json.dumps({
            "accion": "calculo_rapido",
            "fecha_notificacion": f_base,
            "dias_habiles": m_dias,
            "inicio_computo_cgp": ini_iso,
            "fecha_vencimiento": venc_iso,
            "dias_habiles_restantes_hoy": rest,
            "alerta_proxima": 0 <= rest <= 2,
        }, ensure_ascii=False)

    proximos, todos = evaluar_alertas(umbral_dias=2)
    return json.dumps({
        "accion": "estado_terminos",
        "hoy": date.today().isoformat(),
        "alertas_2_dias_o_menos": proximos,
        "todos_los_terminos_activos": todos,
        "excel": RUTA_XLSX,
    }, ensure_ascii=False)

def interceptar_chat(texto):
    t = _norm(texto)
    if len(t.split()) < 2:
        return None
    if any(k in t for k in ("memorial", "impulso", "subsanacion", "conciliacion", "audiencia", "copiloto", "audita", "auditar")):
        return None

    es_consulta_terminos = (
        any(k in t for k in (
            "computo de termino", "computo de terminos",
            "calculo de termino", "calculo de terminos",
            "control de terminos", "terminos procesales",
            "excel de terminos", "cuadro de terminos",
            "informe de terminos", "reporte de terminos",
            "como van los terminos", "como van mis terminos",
            "vencimiento de terminos", "terminos rama",
            "mis terminos", "que terminos tengo", "cuales terminos",
            "revisa los terminos", "revisar los terminos",
            "consulta los terminos", "estado de los terminos", "estado de terminos",
        ))
        or (
            any(v in t for v in ("calcula", "calcular", "computa", "computar", "registra", "anota", "dame", "muestra", "genera", "hazme", "haz"))
            and (
                re.search(r"\b(\d{1,2}|un|uno|una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|quince|veinte|treinta)\s+d[ií]as(?:\s+h[aá]biles)?\b", t)
                or re.search(r"\bterminos?\b", t)
            )
            and not any(x in t for x in ("procesos", "publicaciones", "demanda", "tutela", "estudio", "temporizador", "pomodoro"))
        )
    )

    if not es_consulta_terminos:
        return None

    res_json = json.loads(procesar_consulta_chat(texto))
    accion = res_json.get("accion")

    if accion == "calculo_rapido":
        rest = res_json["dias_habiles_restantes_hoy"]
        estado_txt = (
            f"vencido hace {abs(rest)} día(s) hábil(es)" if rest < 0
            else ("vence HOY a las 5:00 p. m." if rest == 0 else f"quedan {rest} día(s) hábil(es)")
        )
        msg = (
            f"Cómputo Art. 118 CGP ({res_json['dias_habiles']} días hábiles desde {res_json['fecha_notificacion']}):\n"
            f"- Inicio del término: {res_json['inicio_computo_cgp']}\n"
            f"- Vencimiento exacto: {res_json['fecha_vencimiento']} (5:00 p. m.) — {estado_txt}."
        )
        if any(k in t for k in ("excel", "cuadro", "informe", "reporte")):
            ruta_xlsx = exportar_excel_terminos()
            if not os.environ.get("AVATAR_SIN_GUI"):
                try:
                    plataforma.abrir(ruta_xlsx)
                except Exception:
                    pass
            msg += f"\n- Control general en Excel: {ruta_xlsx}"
        return msg

    ruta_xlsx = exportar_excel_terminos()
    if not os.environ.get("AVATAR_SIN_GUI"):
        try:
            plataforma.abrir(ruta_xlsx)
        except Exception:
            pass

    if accion == "termino_registrado":
        reg = res_json["termino"]
        return (
            f"Término registrado y cuadro en Excel actualizado:\n"
            f"- Proceso: {reg['proceso']} | Vence: {reg['fecha_vencimiento']} (5:00 p. m.)\n"
            f"- Archivo Excel: {ruta_xlsx}"
        )

    todos = res_json.get("todos_los_terminos_activos") or []
    proximos = res_json.get("alertas_2_dias_o_menos") or []
    vencidos = [x for x in todos if isinstance(x.get("dias_restantes"), (int, float)) and x["dias_restantes"] < 0]

    lineas = [
        f"Cuadro de cómputo de términos generado en Excel ({len(todos)} activo(s), {len(proximos)} urgente(s), {len(vencidos)} vencido(s)):",
        f"- Archivo Excel: {ruta_xlsx}",
    ]
    for item in (proximos + vencidos)[:5]:
        r = item.get("dias_restantes", 0)
        etq = f"VENCIDO hace {abs(int(r))}d" if r < 0 else ("VENCE HOY" if r == 0 else f"Faltan {r}d")
        lineas.append(f"  • {item.get('proceso', 'Proceso')}: {etq} ({item.get('fecha_vencimiento', '')})")
    return "\n".join(lineas)

if __name__ == "__main__":
    arg = " ".join(sys.argv[1:]).strip()
    print(procesar_consulta_chat(arg or "estado de terminos"))
