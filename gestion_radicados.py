import json, os, re, sys, unicodedata
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_JSON = os.path.join(BASE, "radicados.json")

def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

def cargar_db():
    if not os.path.exists(RUTA_JSON):
        return {"procesos": []}
    try:
        data = json.load(open(RUTA_JSON, encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("procesos"), list):
            return data
        if isinstance(data, list):
            return {"procesos": data}
    except Exception:
        pass
    return {"procesos": []}

def guardar_db(data):
    os.makedirs(os.path.dirname(RUTA_JSON), exist_ok=True)
    tmp = RUTA_JSON + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, RUTA_JSON)

def _extraer_radicado(texto):
    # Permite radicado de 23 dígitos incluso si fue dictado con espacios o guiones
    solo_dig = re.sub(r"[\s-]+", "", texto)
    m = re.search(r"(\d{23})", solo_dig)
    return m.group(1) if m else ""

def _extraer_despacho(texto):
    m = re.search(
        r"\b(juzgado\s+[a-z0-9áéíóúñ°ºª.\- ]{3,95}?)(?=\s*(?:,|;|\.|radicado|demandante|cliente|para|de\s+[A-ZÁÉÍÓÚÑ]|$))",
        texto,
        re.I,
    )
    if m:
        desp = re.sub(r"\s+", " ", m.group(1)).strip(" ,.;:-").upper()
        return desp
    return ""

def _extraer_nombre(texto, radicado, despacho):
    # 1. Etiqueta explícita: cliente: X / demandante: X / nombre: X
    m_etiq = re.search(
        r"(?:cliente|demandante|demandantes|nombre|proceso\s+de)\s*[:=-]\s*([^\n,;]+)",
        texto,
        re.I,
    )
    if m_etiq:
        cand = m_etiq.group(1).strip(" .;-")
        if desp_pos := re.search(r"\b(?:en\s+el\s+)?juzgado\b", cand, re.I):
            cand = cand[:desp_pos.start()].strip(" ,.;-")
        if len(cand) >= 3:
            return cand.upper()

    # 2. Patrón natural: "... radicado ... de/para Nombre Apellido en el Juzgado ..."
    limpio = texto
    if radicado:
        limpio = re.sub(r"[\d\s-]{23,30}", " ", limpio)
    if despacho:
        limpio = re.sub(re.escape(despacho), " ", limpio, flags=re.I)

    m_nat = re.search(
        r"\b(?:de|para|a\s+nombre\s+de)\s+([A-ZÁÉÍÓÚÑa-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+){1,4})(?=\s*(?:en\s+el\s+juzgado|juzgado|radicado|,|;|\.|$))",
        limpio,
        re.I,
    )
    if m_nat:
        cand = m_nat.group(1).strip(" ,.;:-")
        t_c = _norm(cand)
        if not any(w in t_c for w in ("radicado", "expediente", "proceso", "juzgado", "familia", "civil", "penal", "laboral", "cartagena")):
            return cand.upper()

    return ""

def _inferir_anio(radicado):
    if len(radicado) == 23:
        anio = radicado[12:16]
        if anio.isdigit() and 1990 <= int(anio) <= 2035:
            return anio
    return str(datetime.now().year)

def registrar_proceso(texto):
    radicado = _extraer_radicado(texto)
    despacho = _extraer_despacho(texto)
    nombre = _extraer_nombre(texto, radicado, despacho)

    if not radicado:
        return (
            "Para registrar el expediente necesito el número de radicado completo de 23 dígitos.\n"
            "Ejemplo: «Registra el radicado 13001311000720260057000 de Rita Petrona en el Juzgado 007 de Familia del Circuito de Cartagena»."
        )

    if not nombre:
        return (
            f"Detecté el radicado {radicado}, pero falta el nombre del cliente o demandante.\n"
            f"Dime por ejemplo: «Registra el radicado {radicado} a nombre de [Nombre Completo] en el Juzgado [Nombre del Despacho]»."
        )

    db = cargar_db()
    procesos = db["procesos"]
    existente = next((p for p in procesos if str(p.get("radicado", "")).strip() == radicado), None)

    anio = _inferir_anio(radicado)
    despacho_final = despacho or (existente.get("despacho") if existente else "") or "JUZGADO DE CONOCIMIENTO DE CARTAGENA"

    if existente:
        existente["nombre"] = nombre
        existente["despacho"] = despacho_final
        existente["anio"] = existente.get("anio") or anio
        existente["activo"] = True
        guardar_db(db)
        return (
            f"Actualicé el expediente existente en radicados.json:\n"
            f"- Cliente: {existente['nombre']}\n"
            f"- Radicado: {radicado}\n"
            f"- Despacho: {existente['despacho']}"
        )

    nuevo = {
        "nombre": nombre,
        "radicado": radicado,
        "despacho": despacho_final,
        "anio": anio,
        "desde": datetime.now().strftime("%Y-%m-%d"),
        "ultima_revision": "",
        "activo": True,
        "agregado_en": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "novedades": [],
        "historial_portal": [],
    }
    procesos.append(nuevo)
    guardar_db(db)

    try:
        import bitacora_consultorio
        bitacora_consultorio.registrar_evento(
            modulo="Gestión de Procesos",
            accion="Registro de expediente",
            detalle=f"Despacho: {despacho_final}",
            cliente=nombre,
            radicado=radicado,
        )
    except Exception:
        pass

    return (
        f"Expediente registrado correctamente en radicados.json (ya disponible para consulta de Rama y memoriales):\n"
        f"- Cliente: {nombre}\n"
        f"- Radicado: {radicado}\n"
        f"- Despacho: {despacho_final}\n"
        f"- Año: {anio}"
    )

def listar_procesos():
    db = cargar_db()
    procesos = db["procesos"]
    if not procesos:
        return "Aún no tienes expedientes registrados en radicados.json."
    lineas = [f"Tienes {len(procesos)} expediente(s) registrado(s):"]
    for i, p in enumerate(procesos, 1):
        est = "Activo" if p.get("activo", True) else "Inactivo"
        lineas.append(f"{i}. {p.get('nombre', 'SIN NOMBRE')} — Rad: {p.get('radicado', 'N/A')} — {p.get('despacho', 'Sin despacho')} [{est}]")
    return "\n".join(lineas)

def eliminar_proceso(texto):
    db = cargar_db()
    procesos = db["procesos"]
    rad = _extraer_radicado(texto)
    t = _norm(texto)

    objetivo = None
    if rad:
        objetivo = next((p for p in procesos if str(p.get("radicado", "")).strip() == rad), None)
    if not objetivo:
        for p in procesos:
            nom = _norm(p.get("nombre", ""))
            tokens = [w for w in nom.split() if len(w) >= 3]
            if tokens and all(w in t for w in tokens):
                objetivo = p
                break

    if not objetivo:
        return "No encontré ese expediente en radicados.json. Puedes decir «Lista mis expedientes» para ver los registrados."

    procesos.remove(objetivo)
    guardar_db(db)
    return f"Eliminé el expediente de {objetivo.get('nombre')} (Radicado {objetivo.get('radicado')}) de radicados.json."

# --- encuesta de registro de procesos ---
import re as _re
import threading as _threading

try:
    from PySide6 import QtCore as _QtCore

    class _PuenteUI(_QtCore.QObject):
        """Permite abrir ventanas desde el hilo del chat, ejecutándolas en el hilo de la interfaz."""
        pedir = _QtCore.Signal(object)

        def __init__(self):
            super().__init__()
            self.pedir.connect(self._ejecutar)

        @_QtCore.Slot(object)
        def _ejecutar(self, tarea):
            tarea()

    _PUENTE = _PuenteUI()
except Exception:
    _PUENTE = None


def _en_hilo_ui(funcion, espera=900):
    """Ejecuta funcion en el hilo de la interfaz y devuelve su resultado."""
    res = {}
    listo = _threading.Event()

    def tarea():
        try:
            res["v"] = funcion()
        except Exception as e:  # noqa: BLE001
            res["e"] = e
        finally:
            listo.set()

    _PUENTE.pedir.emit(tarea)
    if not listo.wait(espera):
        return {}
    if "e" in res:
        raise res["e"]
    return res.get("v")


def _dialogo_proceso(texto):
    """Ventana con 3 preguntas. Devuelve dict con los datos, o {} si se cancela."""
    from PySide6 import QtCore, QtWidgets

    rad0 = _extraer_radicado(texto) or ""
    desp0 = ""
    nom0 = ""
    try:
        desp0 = _extraer_despacho(texto) or ""
        nom0 = _extraer_nombre(texto, rad0, desp0) or ""
    except Exception:
        pass

    dlg = QtWidgets.QDialog(QtWidgets.QApplication.activeWindow())
    dlg.setWindowTitle("GEMMA OS \u00b7 Registrar proceso")
    dlg.setModal(True)
    dlg.setMinimumWidth(480)
    dlg.setStyleSheet(
        "QDialog{background:#0F172A;}"
        "QLabel{color:#E2E8F0;font-size:13px;}"
        "QLabel#titulo{font-size:16px;font-weight:bold;color:#38BDF8;}"
        "QLabel#error{color:#F87171;}"
        "QLineEdit{background:#111927;color:#F1F5F9;border:1px solid #22304A;border-radius:8px;"
        "padding:8px;font-size:13px;}"
        "QLineEdit:focus{border:1px solid #38BDF8;}"
        "QPushButton{background:#1E293B;color:#E2E8F0;border:1px solid #22304A;border-radius:8px;"
        "padding:8px 18px;}"
        "QPushButton:hover{border:1px solid #38BDF8;}"
    )
    lay = QtWidgets.QVBoxLayout(dlg)
    lay.setContentsMargins(22, 20, 22, 18)
    lay.setSpacing(6)
    titulo = QtWidgets.QLabel("Registrar un proceso")
    titulo.setObjectName("titulo")
    lay.addWidget(titulo)

    campos = {}

    def campo(clave, etiqueta, ayuda, valor):
        lay.addSpacing(6)
        lay.addWidget(QtWidgets.QLabel(etiqueta))
        e = QtWidgets.QLineEdit(valor)
        e.setPlaceholderText(ayuda)
        lay.addWidget(e)
        campos[clave] = e

    campo("radicado", "1. Radicado (23 d\u00edgitos)", "13001310300420250012300", rad0)
    campo("nombre", "2. Nombre del cliente o demandante", "Nombre completo", nom0)
    campo("despacho", "3. Juzgado o despacho", "Juzgado 004 Civil del Circuito de Cartagena", desp0)

    error = QtWidgets.QLabel("")
    error.setObjectName("error")
    lay.addSpacing(4)
    lay.addWidget(error)

    botones = QtWidgets.QDialogButtonBox()
    guardar = botones.addButton("Guardar", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
    botones.addButton("Cancelar", QtWidgets.QDialogButtonBox.ButtonRole.RejectRole)
    lay.addWidget(botones)

    def validar():
        digitos = _re.sub(r"\D", "", campos["radicado"].text())
        if len(digitos) != 23:
            error.setText("El radicado debe tener 23 d\u00edgitos (ahora tiene %d)." % len(digitos))
            campos["radicado"].setFocus()
            return
        if not campos["nombre"].text().strip():
            error.setText("Falta el nombre del cliente o demandante.")
            campos["nombre"].setFocus()
            return
        dlg.accept()

    botones.accepted.connect(validar)
    botones.rejected.connect(dlg.reject)
    guardar.setDefault(True)
    for e in campos.values():
        e.returnPressed.connect(validar)
    campos["radicado"].setFocus()
    dlg.raise_()
    dlg.activateWindow()

    if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
        return {}
    return {
        "radicado": _re.sub(r"\D", "", campos["radicado"].text()),
        "nombre": campos["nombre"].text(),
        "despacho": campos["despacho"].text(),
    }


def registrar_datos(nombre, radicado, despacho=""):
    """Guarda un proceso con datos ya validados (lo usa la encuesta)."""
    from datetime import datetime as _dt

    nombre = _re.sub(r"\s+", " ", (nombre or "").strip())
    radicado = _re.sub(r"\D", "", radicado or "")
    despacho = _re.sub(r"\s+", " ", (despacho or "").strip())

    db = cargar_db()
    procesos = db["procesos"]
    existente = next((p for p in procesos if str(p.get("radicado", "")).strip() == radicado), None)
    anio = _inferir_anio(radicado)
    despacho_final = despacho or (existente.get("despacho") if existente else "") or "JUZGADO DE CONOCIMIENTO DE CARTAGENA"

    if existente:
        existente["nombre"] = nombre
        existente["despacho"] = despacho_final
        existente["anio"] = existente.get("anio") or anio
        existente["activo"] = True
        guardar_db(db)
        return (
            "Actualic\u00e9 el expediente existente en radicados.json:\n"
            f"- Cliente: {nombre}\n- Radicado: {radicado}\n- Despacho: {despacho_final}"
        )

    procesos.append({
        "nombre": nombre,
        "radicado": radicado,
        "despacho": despacho_final,
        "anio": anio,
        "desde": _dt.now().strftime("%Y-%m-%d"),
        "ultima_revision": "",
        "activo": True,
        "agregado_en": _dt.now().strftime("%Y-%m-%d %H:%M"),
        "novedades": [],
        "historial_portal": [],
    })
    guardar_db(db)
    try:
        import bitacora_consultorio
        bitacora_consultorio.registrar_evento(
            modulo="Gesti\u00f3n de Procesos",
            accion="Registro de expediente",
            detalle=f"Despacho: {despacho_final}",
            cliente=nombre,
            radicado=radicado,
        )
    except Exception:
        pass
    return (
        "Expediente registrado correctamente en radicados.json (ya disponible para consulta de Rama y memoriales):\n"
        f"- Cliente: {nombre}\n- Radicado: {radicado}\n- Despacho: {despacho_final}\n- A\u00f1o: {anio}"
    )


def registrar_con_encuesta(texto=""):
    """Abre la encuesta de 3 preguntas y guarda el proceso."""
    if _PUENTE is None:
        return (
            "Dime por ejemplo: \u00abRegistra el radicado [23 d\u00edgitos] a nombre de [Nombre] "
            "en el Juzgado [Despacho]\u00bb."
        )
    datos = _en_hilo_ui(lambda: _dialogo_proceso(texto))
    if not datos:
        return "Registro cancelado. No se guard\u00f3 ning\u00fan proceso."
    return registrar_datos(datos["nombre"], datos["radicado"], datos.get("despacho", ""))


# --- lista de procesos (ventana) ---
_VIVOS_LISTA = []


def _abrir_lista_ui():
    """Abre la ventana de procesos (debe ejecutarse en el hilo de la interfaz)."""
    from PySide6 import QtWidgets
    from selector_procesos import SelectorProcesosRadicados

    procesos = []
    for p in cargar_db().get("procesos", []):
        d = dict(p)
        d["juzgado"] = p.get("despacho") or p.get("juzgado") or ""
        procesos.append(d)
    if not procesos:
        return False

    principal = None
    for w in QtWidgets.QApplication.topLevelWidgets():
        if hasattr(w, "_submit_text"):
            principal = w
            break

    dlg = SelectorProcesosRadicados(procesos=procesos, parent=principal)
    _VIVOS_LISTA.append(dlg)

    def enviar(texto, cerrar):
        if principal is not None:
            principal._submit_text(texto)
        if cerrar:
            dlg.accept()

    def quien(p):
        return (p.get("nombre") or p.get("alias") or "").strip(), str(p.get("radicado", "")).strip()

    def verificar(p):
        nombre, rad = quien(p)
        enviar(
            "Revisar el proceso de %s (radicado %s) en Rama Judicial y sus \u00faltimas actuaciones." % (nombre, rad),
            True,
        )

    def descargar(p):
        import json, os, sys
        from PySide6 import QtCore, QtGui
        nombre, rad = quien(p)
        consulta = "Descarga la providencia de la última actuación del proceso %s de %s." % (rad, nombre)
        carpeta = os.path.dirname(os.path.abspath(__file__))
        proc = QtCore.QProcess(dlg)
        proc.setWorkingDirectory(carpeta)
        proc.setProgram(sys.executable)
        _env = QtCore.QProcessEnvironment.systemEnvironment()
        _env.insert("PYTHONIOENCODING", "utf-8")
        _env.insert("PYTHONUTF8", "1")
        proc.setProcessEnvironment(_env)
        proc.setArguments([os.path.join(carpeta, "descargar_rama.py"), consulta])

        def fin(*_):
            salida = bytes(proc.readAllStandardOutput()).decode("utf-8", "replace")
            res, dec = None, json.JSONDecoder()
            for i, ch in enumerate(salida):
                if ch == "{":
                    try:
                        cand, _ = dec.raw_decode(salida[i:])
                        if isinstance(cand, dict) and "ok" in cand:
                            res = cand
                            break
                    except ValueError:
                        pass
            if res and res.get("ok") and res.get("archivo_guardado"):
                ruta = res["archivo_guardado"]
                dlg.lbl_feedback.setText("Descargada: " + ruta)
                QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(ruta))
            else:
                msg = (res or {}).get("mensaje") or "No se pudo completar la descarga."
                dlg.lbl_feedback.setText("No pude descargarla: " + str(msg)[:300])
            dlg.lbl_feedback.show()

        proc.finished.connect(fin)
        proc.start()

    def eliminar(p):
        _nombre, rad = quien(p)
        enviar("Elimina el radicado %s." % rad, False)

    dlg.verificar_solicitado.connect(verificar)
    dlg.descargar_providencia_solicitado.connect(descargar)
    dlg.eliminar_solicitado.connect(eliminar)
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    return True


def interceptar_chat(texto):
    t = _norm(texto)

    # No confundir con generación de memoriales o demandas
    if any(k in t for k in ("memorial", "impulso", "subsanacion", "reposicion", "sustitucion", "demanda", "acuerdo", "cesacion")):
        return None

    # Listar expedientes
    if any(v in t for v in ("lista", "muestra", "cuales son", "ver", "consulta")) and any(o in t for o in ("radicados", "expedientes", "procesos registrados")):
        if _PUENTE is not None and not any(k in t for k in ("actuacion", "rama", "revisa", "novedad")):
            try:
                if _en_hilo_ui(_abrir_lista_ui):
                    return "Abr\u00ed la lista de procesos. Elige uno para verificarlo, descargar su \u00faltima providencia o eliminarlo."
            except Exception:
                pass
        return listar_procesos()

    # Eliminar expediente
    if any(v in t for v in ("elimina", "borra", "quita")) and any(o in t for o in ("radicado", "expediente", "proceso")):
        return eliminar_proceso(texto)

    # Registrar / agregar expediente
    verbos_reg = ("registra", "agrega", "anade", "añade", "guarda", "incorpora", "ingresa", "nuevo radicado", "nuevo expediente")
    objetos_reg = ("radicado", "expediente", "proceso", "caso")
    if (any(v in t for v in verbos_reg) and any(o in t for o in objetos_reg)) or (
        any(v in t for v in ("registra", "agrega", "guarda")) and bool(_extraer_radicado(texto))
    ):
        if not _extraer_radicado(texto):
            return registrar_con_encuesta(texto)
        _res_reg = registrar_proceso(texto)
        if _res_reg.startswith("Detect\u00e9 el radicado"):
            return registrar_con_encuesta(texto)
        return _res_reg

    return None

if __name__ == "__main__":
    q = " ".join(sys.argv[1:]).strip()
    print(interceptar_chat(q) or listar_procesos())
