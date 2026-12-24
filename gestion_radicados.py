import contextlib, json, os, re, shutil, sys, tempfile, threading, unicodedata
from datetime import datetime
from pathlib import Path

import plataforma
import persistencia_json

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_JSON = os.path.join(BASE, "radicados.json")
_LOCK_RADICADOS = threading.RLock()
_PENDIENTE_ELIMINACION = None

def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

MENSAJE_RADICADO_INVALIDO = (
    "Radicado inválido: usa los 23 dígitos del C.U.N.R. o el formato corto AAAA-NNNNN "
    "(por ejemplo 2024-12345 o 202412345). No se guardó ningún proceso."
)


def normalizar_radicado(valor):
    """Regla única de validación para formulario y backend (estándar y radicados atípicos).

    - 23 dígitos CUNR (se admiten separadores, número interno o sufijo de cuaderno).
    - 21 dígitos SPOA NUNC (Fiscalía/Penal Ley 906).
    - Altas Cortes / Corte Constitucional (T-9.876.543, D-15432, SU-120/25, STC1234-2025, etc.).
    - 9 dígitos seguidos AAAANNNNN con año 19xx/20xx -> 'AAAA-NNNNN'.
    - Corto AAAA-N..NNNNNN o invertido NNNNN-AAAA -> 'AAAA-NNNNN'.
    - Cualquier otro texto -> '' (inválido).
    """
    import radicado_flexible as rf
    return rf.normalizar_radicado_flexible(valor)


@contextlib.contextmanager
def bloqueo_radicados(ruta=None):
    """Bloqueo de escritura exclusivo (hilos + procesos) sobre radicados.json."""
    objetivo = os.path.abspath(ruta or RUTA_JSON)
    with _LOCK_RADICADOS:
        with persistencia_json.bloqueo_json(objetivo) as dest:
            yield dest


def cargar_db(ruta=None, retornar_estado=False):
    objetivo = ruta or RUTA_JSON
    data, ok = persistencia_json.leer_json_seguro(
        objetivo,
        lambda: {"procesos": []},
        tipo_esperado=dict,
        respaldar_corrupto=True,
    )
    if ok and not isinstance(data.get("procesos"), list):
        respaldo = persistencia_json._respaldar_archivo_corrupto(os.path.abspath(objetivo))
        persistencia_json._registrar_aviso(
            os.path.abspath(objetivo),
            "estructura_invalida:procesos_no_lista",
            respaldo,
        )
        data, ok = {"procesos": []}, False
    if retornar_estado:
        return data, ok
    return data


def _escribir_atomico(objetivo, data):
    persistencia_json.escribir_json_atomico(
        objetivo,
        data,
        usar_lock=False,
        indent=2,
        ensure_ascii=False,
        prefix=".radicados_",
    )


def guardar_db(data, ruta=None, _ya_bloqueado=False):
    objetivo = os.path.abspath(ruta or RUTA_JSON)
    if _ya_bloqueado:
        _escribir_atomico(objetivo, data)
        return
    with bloqueo_radicados(objetivo) as dest:
        _escribir_atomico(dest, data)


def _digitos_radicado(valor):
    return re.sub(r"\D", "", str(valor or ""))


def radicados_activos():
    """Retorna los radicados activos normalizados; un JSON inválido se informa al llamador."""
    if not os.path.exists(RUTA_JSON):
        return set()
    with open(RUTA_JSON, encoding="utf-8") as archivo:
        data = json.load(archivo)
    if isinstance(data, list):
        procesos = data
    elif isinstance(data, dict) and isinstance(data.get("procesos"), list):
        procesos = data["procesos"]
    else:
        raise ValueError("radicados.json debe contener una lista de procesos.")
    return {
        _digitos_radicado(proceso.get("radicado"))
        for proceso in procesos
        if isinstance(proceso, dict) and proceso.get("activo", True) and _digitos_radicado(proceso.get("radicado"))
    }


def _resultado_borrado(radicado, **actualizaciones):
    resultado = {
        "ok": False,
        "parcial": False,
        "radicado": radicado,
        "json_ok": False,
        "sqlite_ok": False,
        "carpeta_ok": False,
        "errores": [],
    }
    resultado.update(actualizaciones)
    return resultado


def _validar_carpeta_proceso(raiz, radicado):
    base = Path(raiz).expanduser().absolute()
    if base.is_symlink():
        raise ValueError("El directorio base de procesos no puede ser un enlace simbólico.")
    destino = base / radicado
    if destino.is_symlink():
        raise ValueError("La carpeta del proceso no puede ser un enlace simbólico.")
    base_resuelta = base.resolve()
    destino_resuelto = destino.resolve()
    try:
        destino_resuelto.relative_to(base_resuelta)
    except ValueError as error:
        raise ValueError("La carpeta del proceso queda fuera del directorio base.") from error
    if destino.exists():
        if not destino.is_dir():
            raise ValueError("La ruta del proceso no es una carpeta.")
        for actual, directorios, archivos in os.walk(destino, followlinks=False):
            for nombre in directorios + archivos:
                if (Path(actual) / nombre).is_symlink():
                    raise ValueError("La carpeta del proceso contiene un enlace simbólico.")
    return destino_resuelto


def _rutas_carpeta_proceso(radicado):
    import casos
    import carpeta_probatoria

    raiz_probatoria = (
        os.environ.get("GEMMA_PROBATORIA_DIR")
        or carpeta_probatoria._resolver_raiz_casos()
    )
    rutas = []
    raices_vistas = set()
    for raiz in (casos.CARPETA_CASOS, raiz_probatoria):
        destino = _validar_carpeta_proceso(raiz, radicado)
        if destino not in rutas and str(Path(raiz).expanduser().absolute()) not in raices_vistas:
            rutas.append(destino)
            raices_vistas.add(str(Path(raiz).expanduser().absolute()))
    return rutas


def _cargar_json_estricto(ruta, defecto):
    if not os.path.exists(ruta):
        return defecto
    with open(ruta, encoding="utf-8") as archivo:
        return json.load(archivo)


def _limpiar_estado_vigilancia(estado, radicado, procesos):
    if not isinstance(estado, dict):
        raise ValueError("estado_vigilancia.json debe contener un objeto JSON.")
    for campo in ("hallazgos_nuevos", "alertas_terminos"):
        filas = estado.get(campo)
        if isinstance(filas, list):
            estado[campo] = [
                fila for fila in filas
                if not isinstance(fila, dict) or _digitos_radicado(fila.get("radicado")) != radicado
            ]
    filas = estado.get("radicados_pendientes")
    if isinstance(filas, list):
        estado["radicados_pendientes"] = [
            fila for fila in filas if _digitos_radicado(fila) != radicado
        ]
    filas = estado.get("descargas_pendientes")
    if isinstance(filas, list):
        estado["descargas_pendientes"] = [
            fila for fila in filas if _digitos_radicado(str(fila).split("|", 1)[0]) != radicado
        ]
    estado["procesos_activos"] = sum(
        1 for proceso in procesos
        if isinstance(proceso, dict) and proceso.get("activo", True)
    )
    return estado


def eliminar_proceso_definitivo(radicado):
    """Elimina un proceso en JSON, caché CPNU y sus carpetas locales validadas."""
    crudo = str(radicado or "").strip()
    if not crudo or "/" in crudo or "\\" in crudo or ".." in crudo or not re.fullmatch(r"[\d\s-]+", crudo):
        return _resultado_borrado("", errores=["Radicado inválido."])
    objetivo = _digitos_radicado(crudo)
    if not objetivo:
        return _resultado_borrado("", errores=["Radicado inválido."])

    try:
        with bloqueo_radicados(RUTA_JSON) as ruta:
            db = _cargar_json_estricto(ruta, {"procesos": []})
            if isinstance(db, list):
                db = {"procesos": db}
            procesos = db.get("procesos") if isinstance(db, dict) else None
            if not isinstance(procesos, list):
                raise ValueError("radicados.json debe contener una lista de procesos.")
            pendientes = db.get("_eliminaciones_pendientes", [])
            if not isinstance(pendientes, list):
                raise ValueError("La lista interna de eliminaciones pendientes no es válida.")
            existe_proceso = any(
                isinstance(proceso, dict) and _digitos_radicado(proceso.get("radicado")) == objetivo
                for proceso in procesos
            )
            existe_pendiente = objetivo in {_digitos_radicado(item) for item in pendientes}
            if not existe_proceso and not existe_pendiente:
                return _resultado_borrado(
                    objetivo, ok=True, json_ok=True, sqlite_ok=True, carpeta_ok=True
                )
    except Exception as error:
        return _resultado_borrado(
            objetivo, errores=[f"radicados.json: {type(error).__name__}: {error}"]
        )

    try:
        rutas_carpetas = _rutas_carpeta_proceso(objetivo)
    except Exception as error:
        return _resultado_borrado(
            objetivo, errores=[f"carpeta: {type(error).__name__}: {error}"]
        )

    resultado = _resultado_borrado(objetivo)
    try:
        with bloqueo_radicados(RUTA_JSON) as ruta:
            db = _cargar_json_estricto(ruta, {"procesos": []})
            if isinstance(db, list):
                db = {"procesos": db}
            if not isinstance(db, dict) or not isinstance(db.get("procesos"), list):
                raise ValueError("radicados.json debe contener una lista de procesos.")
            procesos = db["procesos"]
            pendientes = db.get("_eliminaciones_pendientes", [])
            if not isinstance(pendientes, list):
                raise ValueError("La lista interna de eliminaciones pendientes no es válida.")
            existe_proceso = any(
                isinstance(proceso, dict) and _digitos_radicado(proceso.get("radicado")) == objetivo
                for proceso in procesos
            )
            pendientes = {_digitos_radicado(item) for item in pendientes}
            if not existe_proceso and objetivo not in pendientes:
                return _resultado_borrado(
                    objetivo, ok=True, json_ok=True, sqlite_ok=True, carpeta_ok=True
                )
            if existe_proceso:
                nuevas = [
                    proceso for proceso in procesos
                    if not isinstance(proceso, dict) or _digitos_radicado(proceso.get("radicado")) != objetivo
                ]
                db["procesos"] = nuevas
                pendientes.add(objetivo)
                db["_eliminaciones_pendientes"] = sorted(pendientes)
                guardar_db(db, ruta=ruta, _ya_bloqueado=True)
            else:
                nuevas = procesos
        import terminos_rama
        terminos_rama.eliminar_terminos_radicado(objetivo)
        import casos
        casos.eliminar_datos_proceso(objetivo)
        ruta_novedades = os.path.join(BASE, "novedades_ui.json")
        novedades = _cargar_json_estricto(ruta_novedades, {})
        if not isinstance(novedades, dict):
            raise ValueError("novedades_ui.json debe contener un objeto JSON.")
        for clave in list(novedades):
            if _digitos_radicado(clave) == objetivo:
                del novedades[clave]
        _escribir_atomico(ruta_novedades, novedades)
        import vigilancia_rama
        ruta_estado = vigilancia_rama.RUTA_ESTADO
        estado = _cargar_json_estricto(ruta_estado, {})
        _limpiar_estado_vigilancia(estado, objetivo, nuevas)
        _, alertas_actuales, _ = vigilancia_rama._recopilar_alertas_terminos()
        estado["alertas_terminos"] = alertas_actuales[:8]
        _escribir_atomico(ruta_estado, estado)
        resultado["json_ok"] = True
    except Exception as error:
        resultado.update(
            parcial=True,
            errores=[f"JSON: {type(error).__name__}: {error}"],
        )
        return resultado

    try:
        import cpnu_cache
        cpnu_cache.eliminar_radicado(objetivo)
        resultado["sqlite_ok"] = True
    except Exception as error:
        resultado.update(
            parcial=True,
            errores=[f"SQLite CPNU: {type(error).__name__}: {error}"],
        )
        return resultado

    try:
        for ruta in rutas_carpetas:
            if ruta.exists():
                _validar_carpeta_proceso(ruta.parent, objetivo)
                shutil.rmtree(ruta)
        resultado["carpeta_ok"] = True
    except Exception as error:
        resultado.update(
            parcial=True,
            errores=[f"carpeta: {type(error).__name__}: {error}"],
        )
        return resultado
    try:
        with bloqueo_radicados(RUTA_JSON) as ruta:
            db = _cargar_json_estricto(ruta, {"procesos": []})
            if isinstance(db, dict):
                pendientes = db.get("_eliminaciones_pendientes", [])
                if not isinstance(pendientes, list):
                    raise ValueError("La lista interna de eliminaciones pendientes no es válida.")
                restantes = [
                    _digitos_radicado(item) for item in pendientes
                    if _digitos_radicado(item) != objetivo
                ]
                if restantes:
                    db["_eliminaciones_pendientes"] = restantes
                else:
                    db.pop("_eliminaciones_pendientes", None)
                guardar_db(db, ruta=ruta, _ya_bloqueado=True)
    except Exception as error:
        resultado.update(
            parcial=True,
            errores=[f"JSON de cierre: {type(error).__name__}: {error}"],
        )
        return resultado
    resultado["ok"] = True
    return resultado


def reconciliar_procesos_activos():
    """Elimina filas CPNU huérfanas sin alterar carpetas locales."""
    import cpnu_cache
    return cpnu_cache.reconciliar_radicados_activos(radicados_activos())


class ErrorPersistenciaCorrupta(RuntimeError):
    """Se lanza cuando radicados.json está corrupto y se aborta el guardado."""


def actualizar_db(mutador, ruta=None):
    """Ejecuta lectura, mutación y guardado atómico de radicados.json bajo bloqueo."""
    with bloqueo_radicados(ruta) as objetivo:
        db, lectura_ok = cargar_db(objetivo, retornar_estado=True)
        if not lectura_ok:
            persistencia_json._registrar_aviso(
                objetivo,
                "abortado_guardado_por_corrupcion",
                "",
            )
            raise ErrorPersistenciaCorrupta(
                "No se pudo guardar porque radicados.json está dañado o inválido. "
                "Se preservó el archivo original y se creó una copia de respaldo (.bak)."
            )
        guardar, resultado = mutador(db)
        if guardar:
            guardar_db(db, ruta=objetivo, _ya_bloqueado=True)
        return resultado


def _clave_norm_formato(rad):
    crudo = str(rad or "").strip()
    if not crudo:
        return ""
    dig = re.sub(r"\D", "", crudo)
    if len(dig) == 23:
        return dig
    try:
        import radicado_flexible as _rf
        norm = _rf.normalizar_radicado_flexible(crudo)
        if norm:
            return norm.upper()
    except Exception:
        pass
    return crudo.upper()


def guardar_formatos_procesos(mapa, ruta=None):
    """Actualiza los formatos de consulta de procesos bajo bloqueo y reemplazo atómico."""
    validos = ("largo", "corto", "auto", "todo")
    with bloqueo_radicados(ruta) as objetivo:
        if not os.path.exists(objetivo):
            return False
        try:
            with open(objetivo, encoding="utf-8") as f:
                db = json.load(f)
        except Exception:
            return False
        mapa_raw = {}
        mapa_norm = {}
        for k, v in (mapa or {}).items():
            val = str(v or "").strip().lower()
            if val not in validos:
                continue
            k_str = str(k or "").strip()
            if not k_str:
                continue
            mapa_raw[k_str] = val
            kn = _clave_norm_formato(k_str)
            if kn:
                mapa_norm[kn] = val
        cambio = False
        for p in db.get("procesos", []):
            crudo = str(p.get("radicado", "")).strip()
            dig = re.sub(r"\D", "", crudo)
            kn = _clave_norm_formato(crudo)
            nuevo = (
                mapa_raw.get(crudo)
                or mapa_norm.get(kn)
                or (mapa_raw.get(dig) if len(dig) in (21, 23) else "")
                or ""
            )
            if nuevo in validos and str(p.get("formato", "auto")).lower() != nuevo:
                p["formato"] = nuevo
                cambio = True
        if cambio:
            guardar_db(db, ruta=objetivo, _ya_bloqueado=True)
        return True

def _extraer_radicado(texto, permitir_corto=False):
    # Permite radicado de 23 dígitos incluso si fue dictado con espacios o guiones
    solo_dig = re.sub(r"[\s-]+", "", texto or "")
    m = re.search(r"(\d{23})", solo_dig)
    if m:
        return m.group(1)
    if permitir_corto:
        mc = re.search(r"\b((?:19|20)\d{2})\s*[-./]\s*(\d{1,5})(?:\s*[-./]\s*\d{2})?\b", texto or "")
        if mc:
            return f"{mc.group(1)}-{int(mc.group(2)):05d}"
    return ""

def _extraer_despacho(texto):
    m = re.search(
        r"\b(juzgado\s+[a-z0-9áéíóúñ°ºª.\- ]{3,95}?)(?=\s*(?:,|;|\.|radicado|demandante|cliente|para|$))",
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
    d = re.sub(r"\D", "", str(radicado or ""))
    if len(d) == 23:
        anio = d[12:16]
        if anio.isdigit() and 1990 <= int(anio) <= 2035:
            return anio
    m = re.match(r"^((?:19|20)\d{2})\b", str(radicado or "").strip())
    if m:
        return m.group(1)
    return str(datetime.now().year)

def registrar_proceso(texto):
    radicado = _extraer_radicado(texto)
    despacho = _extraer_despacho(texto)
    nombre = _extraer_nombre(texto, radicado, despacho)

    # Soporta "con alias X" además de "cliente: X" / "de X"
    alias_expl = ""
    m_alias = re.search(r"\bcon\s+alias\s+([^\n,;]+)", texto or "", re.I)
    if m_alias:
        alias_expl = m_alias.group(1).strip(" .;-").upper()
        if not nombre:
            nombre = alias_expl

    if not radicado:
        return (
            "Para registrar el expediente necesito el número de radicado completo de 23 dígitos.\n"
            "Ejemplo: «Registra el radicado 11001310300120260000100 de Ejemplo Demandante en el Juzgado 007 de Familia del Circuito de Cartagena»."
        )

    if not nombre:
        return (
            f"Detecté el radicado {radicado}, pero falta el nombre del cliente o demandante.\n"
            f"Dime por ejemplo: «Registra el radicado {radicado} a nombre de [Nombre Completo] en el Juzgado [Nombre del Despacho]»."
        )

    anio = _inferir_anio(radicado)

    def _mutar(db):
        procesos = db["procesos"]
        existente = next((p for p in procesos if str(p.get("radicado", "")).strip() == radicado), None)
        despacho_final = despacho or (existente.get("despacho") if existente else "") or "JUZGADO DE CONOCIMIENTO DE CARTAGENA"
        if existente:
            existente["nombre"] = nombre
            if alias_expl:
                existente["alias"] = alias_expl
            existente["despacho"] = despacho_final
            existente["anio"] = existente.get("anio") or anio
            existente["activo"] = True
            return True, (False, despacho_final, (
                f"Actualicé el expediente existente en radicados.json:\n"
                f"- Cliente: {existente['nombre']}\n"
                f"- Radicado: {radicado}\n"
                f"- Despacho: {existente['despacho']}"
            ))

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
        if alias_expl:
            nuevo["alias"] = alias_expl
        procesos.append(nuevo)
        return True, (True, despacho_final, (
            f"Expediente registrado correctamente en radicados.json (ya disponible para consulta de Rama y memoriales):\n"
            f"- Cliente: {nombre}\n"
            f"- Radicado: {radicado}\n"
            f"- Despacho: {despacho_final}\n"
            f"- Año: {anio}"
        ))

    try:
        es_nuevo, despacho_final, mensaje = actualizar_db(_mutar)
    except ErrorPersistenciaCorrupta as exc:
        return f"Error al registrar el expediente: {exc}"
    if es_nuevo:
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
    return mensaje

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
    objetivo = _buscar_objetivo(cargar_db().get("procesos", []), texto)
    if not objetivo:
        return "No encontré ese expediente en radicados.json. Puedes decir «Lista mis expedientes» para ver los registrados."
    global _PENDIENTE_ELIMINACION
    _PENDIENTE_ELIMINACION = _digitos_radicado(objetivo.get("radicado"))
    return (
        "La eliminación será definitiva e incluirá alertas de términos, agenda, historial y carpeta local. "
        f"Para continuar, responde: «confirmo eliminar definitivamente el radicado {_PENDIENTE_ELIMINACION}». "
        "Para cancelar, di «cancela la eliminación»."
    )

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

    campo("radicado", "1. Radicado (23 d\u00edgitos o AAAA-NNNNN)", "13001310300420250012300", rad0)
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
        if not normalizar_radicado(campos["radicado"].text()):
            error.setText("El radicado debe tener 23 d\u00edgitos o formato corto AAAA-NNNNN (ej. 2024-12345).")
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
        "radicado": normalizar_radicado(campos["radicado"].text()),
        "nombre": campos["nombre"].text(),
        "despacho": campos["despacho"].text(),
    }


def registrar_datos(nombre, radicado, despacho="", clase="", formato="", alias=""):
    """Guarda un proceso con datos ya validados (lo usa la encuesta y la pestaña Nuevo Radicado)."""
    from datetime import datetime as _dt

    nombre = _re.sub(r"\s+", " ", (nombre or "").strip()) or "EXPEDIENTE EN VIGILANCIA"
    rad_norm = normalizar_radicado(radicado)
    if not rad_norm:
        return MENSAJE_RADICADO_INVALIDO
    alias_expl = _re.sub(r"\s+", " ", (alias or "").strip()).upper()
    despacho = _re.sub(r"\s+", " ", (despacho or "").strip())
    clase = _re.sub(r"\s+", " ", (clase or "").strip())

    anio = _inferir_anio(rad_norm)

    def _mutar(db):
        procesos = db["procesos"]
        existente = next(
            (p for p in procesos
             if (normalizar_radicado(p.get("radicado", "")) or str(p.get("radicado", "")).strip()) == rad_norm),
            None,
        )
        despacho_final = despacho or (existente.get("despacho") if existente else "") or "JUZGADO DE CONOCIMIENTO DE CARTAGENA"
        if existente:
            existente["nombre"] = nombre
            if alias_expl:
                existente["alias"] = alias_expl
            existente["despacho"] = despacho_final
            if clase:
                existente["clase"] = clase
            if formato in ("largo", "corto", "auto", "todo"):
                existente["formato"] = formato
            existente["anio"] = existente.get("anio") or anio
            existente["activo"] = True
            return True, (False, despacho_final, (
                "Actualic\u00e9 el expediente existente en radicados.json:\n"
                f"- Cliente: {nombre}\n- Radicado: {rad_norm}\n- Despacho: {despacho_final}"
            ))

        nuevo_reg = {
            "nombre": nombre,
            "radicado": rad_norm,
            "despacho": despacho_final,
            "anio": anio,
            "desde": _dt.now().strftime("%Y-%m-%d"),
            "ultima_revision": "",
            "activo": True,
            "agregado_en": _dt.now().strftime("%Y-%m-%d %H:%M"),
            "novedades": [],
            "historial_portal": [],
        }
        if alias_expl:
            nuevo_reg["alias"] = alias_expl
        if clase:
            nuevo_reg["clase"] = clase
        if formato in ("largo", "corto", "auto", "todo"):
            nuevo_reg["formato"] = formato
        elif len(rad_norm) != 23:
            nuevo_reg["formato"] = "corto"
        procesos.append(nuevo_reg)
        return True, (True, despacho_final, (
            "Expediente registrado correctamente en radicados.json (ya disponible para consulta de Rama y memoriales):\n"
            f"- Cliente: {nombre}\n- Radicado: {rad_norm}\n- Despacho: {despacho_final}\n- A\u00f1o: {anio}"
        ))

    try:
        es_nuevo, despacho_final, mensaje = actualizar_db(_mutar)
    except ErrorPersistenciaCorrupta as exc:
        return f"Error al registrar el expediente: {exc}"
    if es_nuevo:
        try:
            import bitacora_consultorio
            bitacora_consultorio.registrar_evento(
                modulo="Gesti\u00f3n de Procesos",
                accion="Registro de expediente",
                detalle=f"Despacho: {despacho_final}",
                cliente=nombre,
                radicado=rad_norm,
            )
        except Exception:
            pass
    return mensaje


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
        resultado = eliminar_proceso_definitivo(rad)
        if resultado.get("json_ok"):
            dlg._procesos = [
                proceso for proceso in dlg._procesos
                if _digitos_radicado(proceso.get("radicado")) != _digitos_radicado(rad)
            ]
            dlg._filtrar_procesos(dlg.input_filtro.text())
        if principal is not None and hasattr(principal, "_refrescar_procesos_agenda"):
            principal._refrescar_procesos_agenda()
        detalle = "; ".join(resultado.get("errores", []))
        if resultado.get("ok"):
            mensaje = f"Eliminación definitiva completada para {rad}."
        elif resultado.get("parcial"):
            mensaje = f"Borrado parcial de {rad}; requiere revisión: {detalle}"
        else:
            mensaje = f"No se pudo eliminar {rad}: {detalle}"
        dlg.lbl_feedback.setText(mensaje)
        dlg.lbl_feedback.show()

    dlg.verificar_solicitado.connect(verificar)
    dlg.descargar_providencia_solicitado.connect(descargar)
    dlg.eliminar_solicitado.connect(eliminar)
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    return True


def _buscar_objetivo(procesos, texto):
    rad = _extraer_radicado(texto, permitir_corto=True)
    if rad:
        obj = next((p for p in procesos if str(p.get("radicado", "")).strip() == rad), None)
        if obj:
            return obj
    t = _norm(texto)
    for p in procesos:
        for campo in ("alias", "nombre"):
            val = _norm(p.get(campo, ""))
            tokens = [w for w in val.split() if len(w) >= 3]
            if tokens and all(w in t for w in tokens):
                return p
    return None


def cambiar_estado_proceso(texto, activo):
    def _mutar(db):
        obj = _buscar_objetivo(db["procesos"], texto)
        if not obj:
            return False, "No encontré ese expediente en radicados.json."
        obj["activo"] = bool(activo)
        verbo = "reactivado" if activo else "pausado"
        return True, f"Expediente de {obj.get('alias') or obj.get('nombre')} (Radicado {obj.get('radicado')}) {verbo} correctamente."

    try:
        return actualizar_db(_mutar)
    except ErrorPersistenciaCorrupta as exc:
        return f"Error al cambiar el estado del expediente: {exc}"


def cambiar_alias_proceso(texto):
    m = re.search(r"\balias\b.*?\ba\s+([^\n.;,]+)", texto or "", re.I)
    if not m:
        return "Indica el nuevo alias, por ejemplo: «cambia el alias del radicado 13001... a CLIENTE UNO»."
    nuevo_alias = m.group(1).strip(" .\"'").upper()
    texto_sin_nuevo = (texto or "")[:m.start(1)]

    def _mutar(db):
        obj = _buscar_objetivo(db["procesos"], texto_sin_nuevo)
        if not obj:
            return False, "No encontré ese expediente en radicados.json."
        obj["alias"] = nuevo_alias
        return True, f"Actualicé el alias del radicado {obj.get('radicado')} a {nuevo_alias}."

    try:
        return actualizar_db(_mutar)
    except ErrorPersistenciaCorrupta as exc:
        return f"Error al cambiar el alias del expediente: {exc}"


def interceptar_chat(texto):
    t = _norm(texto)
    global _PENDIENTE_ELIMINACION

    if _PENDIENTE_ELIMINACION:
        if re.search(r"\b(?:cancelar|cancela)\b", t):
            _PENDIENTE_ELIMINACION = None
            return "Eliminación cancelada; el proceso y sus datos siguen intactos."
        if "confirmo" in t and "definitiv" in t and "elimin" in t:
            confirmado = _digitos_radicado(_extraer_radicado(texto))
            if confirmado != _PENDIENTE_ELIMINACION:
                return "El radicado confirmado no coincide con la solicitud pendiente. No se eliminó ningún proceso."
            objetivo = _PENDIENTE_ELIMINACION
            _PENDIENTE_ELIMINACION = None
            resultado = eliminar_proceso_definitivo(objetivo)
            if resultado["ok"]:
                return f"Eliminación definitiva completada para el radicado {objetivo}."
            detalle = "; ".join(resultado.get("errores", []))
            if resultado["parcial"]:
                return f"Borrado parcial del radicado {objetivo}; requiere revisión: {detalle}"
            return f"No se eliminó el radicado {objetivo}: {detalle}"
        _PENDIENTE_ELIMINACION = None

    # No confundir con generación de memoriales o demandas
    if any(k in t for k in ("memorial", "impulso", "subsanacion", "reposicion", "sustitucion", "demanda", "acuerdo", "cesacion")):
        return None

    # Cambiar alias
    if "cambia" in t and "alias" in t and any(o in t for o in ("radicado", "expediente", "proceso")):
        return cambiar_alias_proceso(texto)

    # Pausar / reactivar / vigilar expediente existente
    if re.search(r"\b(?:pausa|pausar|desactiva|desactivar)\b", t) and any(o in t for o in ("radicado", "expediente", "proceso")):
        return cambiar_estado_proceso(texto, False)
    if re.search(r"\b(?:reactiva|reactivar|vigila|vigilar)\b", t) and any(o in t for o in ("radicado", "expediente", "proceso")):
        return cambiar_estado_proceso(texto, True)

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
