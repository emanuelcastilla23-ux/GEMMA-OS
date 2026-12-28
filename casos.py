import hashlib, json, os, re, shutil, sys, tempfile, threading, unicodedata, uuid
from datetime import date, datetime, timedelta, timezone

import calendario_judicial
import persistencia_json
import plataforma

RAIZ = os.environ.get("GEMMA_CASOS_DIR") or os.path.expanduser("~/Documentos/Asistente")
CARPETA_CASOS = os.path.join(RAIZ, "Casos")
RUTA_META = os.path.join(RAIZ, "casos_meta.json")
RUTA_TAREAS = os.path.join(RAIZ, "tareas.json")
RUTA_EVENTOS = os.path.join(RAIZ, "eventos.json")
RUTA_ICS = os.path.join(RAIZ, "Agenda_Casos.ics")
SUBCARPETAS = ("Autos", "Adjuntos", "Pruebas", "Providencias", "Memoriales", "Correos", "Otros")


def _dig(rad):
    return re.sub(r"\D", "", str(rad or ""))


_LOCK_TAREAS = threading.RLock()
_LOCK_ICS = threading.RLock()


class ArchivoTareasCorruptoError(RuntimeError):
    """Error controlado cuando tareas.json está corrupto y no debe tratarse como vacío ni sobrescribirse."""

    def __init__(self, ruta, respaldo="", detalle=""):
        self.ruta = ruta
        self.respaldo = respaldo
        self.detalle = detalle
        msg = "El archivo de tareas (%s) está corrupto y no fue sobrescrito" % os.path.basename(ruta)
        if respaldo:
            msg += "; se creó respaldo automático en %s" % respaldo
        if detalle:
            msg += " (%s)" % detalle
        msg += ". Revisa o restaura el archivo antes de continuar."
        super().__init__(msg)


def _leer(ruta, defecto):
    tipo = type(defecto) if isinstance(defecto, (dict, list)) else None
    datos, _ok = persistencia_json.leer_json_seguro(
        ruta,
        lambda: defecto.copy() if isinstance(defecto, (dict, list)) else defecto,
        tipo_esperado=tipo,
        respaldar_corrupto=True,
    )
    return datos


def _escribir(ruta, data):
    persistencia_json.escribir_json_atomico(
        ruta,
        data,
        usar_lock=True,
        indent=2,
        ensure_ascii=False,
        prefix=".casos_",
    )


def _respaldar_archivo_corrupto(ruta):
    objetivo = os.path.abspath(ruta)
    carpeta = os.path.dirname(objetivo) or "."
    nombre = os.path.basename(objetivo)
    try:
        with open(objetivo, "rb") as f:
            crudo = f.read()
    except OSError:
        crudo = b""
    h8 = hashlib.sha256(crudo).hexdigest()[:8]
    sufijo = "_%s.corrupto.json" % h8
    try:
        for existente in sorted(os.listdir(carpeta)):
            if existente.startswith(nombre + ".") and existente.endswith(sufijo):
                return os.path.join(carpeta, existente)
    except OSError:
        pass
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    respaldo = os.path.join(carpeta, "%s.%s%s" % (nombre, ts, sufijo))
    shutil.copy2(objetivo, respaldo)
    return respaldo


def _leer_tareas_seguro(ruta=None):
    objetivo = ruta or RUTA_TAREAS
    with _LOCK_TAREAS:
        if not os.path.exists(objetivo):
            return []
        try:
            with open(objetivo, encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as e:
            respaldo = _respaldar_archivo_corrupto(objetivo)
            raise ArchivoTareasCorruptoError(objetivo, respaldo=respaldo, detalle=str(e)) from e
        if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
            respaldo = _respaldar_archivo_corrupto(objetivo)
            raise ArchivoTareasCorruptoError(
                objetivo,
                respaldo=respaldo,
                detalle="formato raíz inválido (se esperaba una lista de tareas)",
            )
        return data


def _escribir_tareas_seguro(lista, ruta=None):
    objetivo = ruta or RUTA_TAREAS
    if not isinstance(lista, list) or not all(isinstance(item, dict) for item in lista):
        raise ValueError("La lista de tareas debe contener únicamente objetos JSON válidos.")
    with _LOCK_TAREAS:
        if os.path.exists(objetivo):
            _leer_tareas_seguro(objetivo)
        _escribir(objetivo, lista)


def _leer_json_borrado(ruta, defecto):
    if not os.path.exists(ruta):
        return defecto
    with open(ruta, encoding="utf-8") as archivo:
        return json.load(archivo)


def eliminar_datos_proceso(radicado):
    """Elimina metadatos, tareas y eventos de un proceso y regenera la agenda."""
    objetivo = _dig(radicado)
    if not objetivo:
        raise ValueError("Radicado inválido para eliminar datos del caso.")

    meta = _leer_json_borrado(RUTA_META, {})
    tareas_actuales = _leer_json_borrado(RUTA_TAREAS, [])
    eventos_actuales = _leer_json_borrado(RUTA_EVENTOS, [])
    if not isinstance(meta, dict):
        raise ValueError("casos_meta.json debe contener un objeto JSON.")
    if not isinstance(tareas_actuales, list) or not all(isinstance(item, dict) for item in tareas_actuales):
        raise ValueError("tareas.json debe contener una lista de objetos JSON.")
    if not isinstance(eventos_actuales, list) or not all(isinstance(item, dict) for item in eventos_actuales):
        raise ValueError("eventos.json debe contener una lista de objetos JSON.")

    for clave in list(meta):
        if _dig(clave) == objetivo:
            del meta[clave]
    tareas_filtradas = [item for item in tareas_actuales if _dig(item.get("radicado")) != objetivo]
    eventos_filtrados = [item for item in eventos_actuales if _dig(item.get("radicado")) != objetivo]

    _escribir(RUTA_META, meta)
    with _LOCK_TAREAS:
        _escribir(RUTA_TAREAS, tareas_filtradas)
    _escribir(RUTA_EVENTOS, eventos_filtrados)
    exportar_ics()


def _id():
    return uuid.uuid4().hex[:8]


# ---------- ficha del caso
def get_meta(rad):
    data, _ok = persistencia_json.leer_json_seguro(
        RUTA_META,
        dict,
        tipo_esperado=dict,
        respaldar_corrupto=True,
    )
    m = data.get(_dig(rad), {})
    if not isinstance(m, dict):
        m = {}
    return {"etapa": m.get("etapa", ""), "prioridad": m.get("prioridad", "media"),
            "cliente": m.get("cliente", ""), "notas": m.get("notas", ""),
            "proximo_hito": m.get("proximo_hito", "")}


def set_meta(rad, **campos):
    permitidos = ("etapa", "prioridad", "cliente", "notas", "proximo_hito")
    clave = _dig(rad)

    def _mod(data):
        m = data.setdefault(clave, {})
        if not isinstance(m, dict):
            m = {}
            data[clave] = m
        for k, v in campos.items():
            if k in permitidos:
                m[k] = str(v)
        return True

    ok = persistencia_json.actualizar_json_atomico(
        RUTA_META,
        _mod,
        default_factory=dict,
        tipo_esperado=dict,
        respaldar_corrupto=True,
    )
    if not ok:
        return {"etapa": "", "prioridad": "media", "cliente": "", "notas": "", "proximo_hito": ""}
    return get_meta(rad)


# ---------- archivos por caso
def carpeta_caso(rad):
    base = os.path.join(CARPETA_CASOS, _dig(rad))
    for sub in SUBCARPETAS:
        os.makedirs(os.path.join(base, sub), exist_ok=True)
    return base


def listar_archivos(rad, texto=""):
    base = carpeta_caso(rad)
    q = texto.lower().strip()
    out = []
    for sub in SUBCARPETAS:
        carpeta = os.path.join(base, sub)
        for nombre in sorted(os.listdir(carpeta)):
            ruta = os.path.join(carpeta, nombre)
            if not os.path.isfile(ruta) or (q and q not in nombre.lower()):
                continue
            st = os.stat(ruta)
            out.append({"nombre": nombre, "subcarpeta": sub, "ruta": ruta, "tam": st.st_size,
                        "fecha": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")})
    return out


def archivos_del(rad, rutas):
    base = os.path.realpath(carpeta_caso(rad))
    n = 0
    for r in rutas or []:
        ruta = os.path.realpath(str(r))
        if ruta.startswith(base + os.sep) and os.path.isfile(ruta):
            try:
                import carpeta_probatoria
                carpeta_probatoria.eliminar_documento(rad, ruta, borrar_archivo=True, raiz_casos=CARPETA_CASOS)
                if os.path.isfile(ruta):
                    os.remove(ruta)
            except Exception:
                os.remove(ruta)
            n += 1
    return n


def archivos_mover(rad, rutas, subcarpeta):
    if subcarpeta not in SUBCARPETAS:
        return 0
    base = os.path.realpath(carpeta_caso(rad))
    n = 0
    for r in rutas or []:
        ruta = os.path.realpath(str(r))
        if not (ruta.startswith(base + os.sep) and os.path.isfile(ruta)):
            continue
        if os.path.dirname(ruta) == os.path.join(base, subcarpeta):
            continue
        try:
            import carpeta_probatoria
            carpeta_probatoria.mover_documento(
                rad,
                ruta,
                subcarpeta,
                subcarpeta_forzada=subcarpeta,
                raiz_casos=CARPETA_CASOS,
            )
            n += 1
            continue
        except Exception:
            pass
        destino = os.path.join(base, subcarpeta, os.path.basename(ruta))
        if os.path.exists(destino):
            nombre, ext = os.path.splitext(os.path.basename(ruta))
            destino = os.path.join(base, subcarpeta, "%s_%s%s" % (nombre, _id(), ext))
        shutil.move(ruta, destino)
        n += 1
    return n


def clasificar_archivo(rad, ruta_origen, subcarpeta="Otros"):
    if subcarpeta not in SUBCARPETAS:
        subcarpeta = "Otros"
    try:
        import carpeta_probatoria
        res = carpeta_probatoria.registrar_documento(
            rad,
            ruta_origen,
            categoria=subcarpeta,
            subcarpeta_forzada=subcarpeta,
            fuente="casos_clasificar",
            raiz_casos=CARPETA_CASOS,
        )
        return res["ruta"]
    except Exception:
        destino = os.path.join(carpeta_caso(rad), subcarpeta, os.path.basename(ruta_origen))
        if os.path.exists(destino):
            nombre, ext = os.path.splitext(os.path.basename(ruta_origen))
            destino = os.path.join(os.path.dirname(destino), "%s_%s%s" % (nombre, _id(), ext))
        shutil.copy2(ruta_origen, destino)
        return destino


# ---------- tareas
def tareas(rad=None):
    lista = _leer_tareas_seguro()
    return [t for t in lista if not rad or t.get("radicado") == _dig(rad)]


def tarea_add(rad, texto, fecha=""):
    with _LOCK_TAREAS:
        lista = _leer_tareas_seguro()
        t = {"id": _id(), "radicado": _dig(rad), "texto": str(texto).strip(), "fecha": str(fecha).strip(), "hecha": False}
        lista.append(t)
        _escribir_tareas_seguro(lista)
        return t


def tarea_toggle(tid):
    with _LOCK_TAREAS:
        lista = _leer_tareas_seguro()
        for t in lista:
            if t.get("id") == tid:
                t["hecha"] = not t.get("hecha", False)
        _escribir_tareas_seguro(lista)


def tarea_del(tid):
    with _LOCK_TAREAS:
        lista = _leer_tareas_seguro()
        _escribir_tareas_seguro([t for t in lista if t.get("id") != tid])


# ---------- eventos
def eventos(rad=None):
    lista, _ok = persistencia_json.leer_json_seguro(
        RUTA_EVENTOS,
        list,
        tipo_esperado=list,
        respaldar_corrupto=True,
    )
    return [e for e in lista if isinstance(e, dict) and (not rad or e.get("radicado") == _dig(rad))]


def evento_add(rad, titulo, inicio, fin="", lugar="", tipo="audiencia"):
    e = {"id": _id(), "radicado": _dig(rad), "titulo": str(titulo).strip(), "inicio": str(inicio).strip(),
         "fin": str(fin).strip(), "lugar": str(lugar).strip(), "tipo": tipo}

    def _mod(lista):
        lista.append(e)
        return True

    persistencia_json.actualizar_json_atomico(
        RUTA_EVENTOS,
        _mod,
        default_factory=list,
        tipo_esperado=list,
        respaldar_corrupto=True,
    )
    return e


def evento_del(eid):
    persistencia_json.actualizar_json_atomico(
        RUTA_EVENTOS,
        lambda lista: [e for e in lista if not (isinstance(e, dict) and e.get("id") == eid)],
        default_factory=list,
        tipo_esperado=list,
        respaldar_corrupto=True,
    )


# ---------- términos (los calcula terminos_rama.py)
def _rest(f):
    try:
        import terminos_rama
        return terminos_rama.dias_habiles_restantes(f)
    except Exception as exc:
        print(f"[casos] Error calculando días hábiles restantes: {exc.__class__.__name__}: {exc}", file=sys.stderr)
        return None


def _terminos(hoy=None):
    try:
        import terminos_rama
        d = terminos_rama.cargar_terminos()
    except Exception as exc:
        print(f"[casos] Error cargando términos: {exc.__class__.__name__}: {exc}", file=sys.stderr)
        return []
    lista = (d.get("terminos") or d.get("items") or []) if isinstance(d, dict) else (d or [])
    import gestion_radicados as g
    vivos = g.radicados_activos()
    out = []
    for t in lista:
        if not isinstance(t, dict):
            continue
        f = str(t.get("fecha_vencimiento", "")).strip()[:10]
        if f and t.get("estado", "activo") == "activo" and _dig(t.get("radicado", "")) in vivos:
            conc = re.sub(r"\s+", " ", str(t.get("concepto") or "término")).strip()
            if len(conc) > 70:
                conc = conc[:70].rstrip() + "…"
            try:
                sem = terminos_rama.calcular_semaforo_urgencia(
                    fecha_vencimiento_iso=f,
                    hoy=hoy,
                    incluir_vacancia=t.get("incluir_vacancia", True),
                )
            except Exception as exc:
                print(
                    f"[casos] Error calculando semáforo de término {t.get('id', '')}: {exc.__class__.__name__}: {exc}",
                    file=sys.stderr,
                )
                sem = None
            item = {
                "tipo": "termino",
                "titulo": "Vence: %s" % conc,
                "fecha": f,
                "radicado": _dig(t.get("radicado", "")),
                "id": str(t.get("id", "")),
                "restantes": sem["dias_restantes"] if sem else _rest(f),
            }
            if sem:
                item["semaforo"] = sem["nivel"]
                item["semaforo_etiqueta"] = sem["etiqueta"]
                item["semaforo_corta"] = sem["etiqueta_corta"]
                item["semaforo_color"] = sem["color_texto"]
                item["semaforo_fondo"] = sem["color_fondo"]
                item["semaforo_detalle"] = sem
            out.append(item)
    return out


def semaforo_proceso(rad=None, hoy=None):
    """Resumen del semáforo de urgencia para un radicado o para todos los procesos activos."""
    try:
        import terminos_rama
    except Exception:
        return {
            "total": 0, "vencido": 0, "rojo": 0, "amarillo": 0, "verde": 0,
            "vence_hoy": 0, "alertas": 0, "peor_nivel": "", "peor_semaforo": None,
        }
    items = _terminos(hoy=hoy)
    if rad is not None:
        objetivo = _dig(rad)
        items = [t for t in items if t.get("radicado") == objetivo]
    return terminos_rama.resumir_semaforos(items, hoy=hoy)


def termino_del(tid):
    import terminos_rama
    data = terminos_rama.cargar_terminos()
    antes = len(data.get("terminos", []))
    data["terminos"] = [t for t in data.get("terminos", []) if str(t.get("id", "")) != str(tid)]
    if len(data["terminos"]) != antes:
        terminos_rama.guardar_terminos(data)
        return True
    return False


def agenda(dias=90, rad=None):
    limite = (calendario_judicial.hoy_bogota() + timedelta(days=dias)).isoformat()
    import gestion_radicados as g
    vivos = g.radicados_activos()
    objetivo = _dig(rad) if rad else None
    items = []
    for e in eventos(rad):
        if _dig(e.get("radicado")) not in vivos or (objetivo and _dig(e.get("radicado")) != objetivo):
            continue
        items.append({"tipo": e.get("tipo", "evento"), "titulo": e["titulo"], "fecha": e["inicio"],
                      "radicado": e["radicado"], "id": e["id"], "lugar": e.get("lugar", "")})
    for t in _terminos():
        if t["radicado"] in vivos and (not objetivo or t["radicado"] == objetivo):
            items.append(t)
    for t in tareas(rad):
        if (_dig(t.get("radicado")) in vivos and (not objetivo or _dig(t.get("radicado")) == objetivo)
                and t.get("fecha") and not t.get("hecha")):
            items.append({"tipo": "tarea", "titulo": t["texto"], "fecha": t["fecha"],
                          "radicado": t["radicado"], "id": t["id"]})
    items = [i for i in items if i["fecha"][:10] <= limite]
    return sorted(items, key=lambda i: i["fecha"])


# ---------- exportar .ics
def _ics_txt(s):
    return str(s).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _ics_fecha(f):
    f = f.strip()
    if len(f) >= 16:
        return ";TZID=America/Bogota", f[:10].replace("-", "") + "T" + f[11:16].replace(":", "") + "00"
    return ";VALUE=DATE", f[:10].replace("-", "")


def exportar_ics(ruta=None, dias=365):
    ruta_salida = ruta or RUTA_ICS
    destino = os.path.abspath(ruta_salida)
    lineas = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//GEMMA OS//Casos//ES",
        "X-WR-TIMEZONE:America/Bogota",
        "BEGIN:VTIMEZONE",
        "TZID:America/Bogota",
        "BEGIN:STANDARD",
        "DTSTART:19700101T000000",
        "TZOFFSETFROM:-0500",
        "TZOFFSETTO:-0500",
        "TZNAME:COT",
        "END:STANDARD",
        "END:VTIMEZONE",
    ]
    for i in agenda(dias=dias):
        tipo, ini = _ics_fecha(i["fecha"])
        dt_end = ""
        if tipo == ";TZID=America/Bogota":
            try:
                dt_obj = datetime.strptime(ini, "%Y%m%dT%H%M%S") + timedelta(hours=1)
                dt_end = "DTEND;TZID=America/Bogota:%s" % dt_obj.strftime("%Y%m%dT%H%M%S")
            except ValueError:
                dt_end = ""
        lineas += ["BEGIN:VEVENT", "UID:%s-%s@gemma" % (i["tipo"], i["id"] or _dig(i["radicado"]) + i["fecha"][:10]),
                   "DTSTAMP:%s" % datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
                   "DTSTART%s:%s" % (tipo, ini)]
        if dt_end:
            lineas.append(dt_end)
        lineas += ["SUMMARY:%s" % _ics_txt("[%s] %s" % (i["tipo"], i["titulo"])),
                   "DESCRIPTION:%s" % _ics_txt("Radicado " + i["radicado"]), "END:VEVENT"]
    lineas.append("END:VCALENDAR")
    contenido = "\r\n".join(lineas) + "\r\n"
    carpeta = os.path.dirname(destino) or "."
    with _LOCK_ICS:
        os.makedirs(carpeta, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".agenda_", suffix=".ics.tmp", dir=carpeta)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                f.write(contenido)
                f.flush()
                os.fsync(f.fileno())
            plataforma.reemplazar_atomico(tmp_path, destino)
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise
    return ruta_salida


# ---------- clasificación automática e importación de carpetas
EXT_OK = (".pdf", ".doc", ".docx", ".eml", ".msg", ".xlsx", ".xls", ".txt", ".png", ".jpg", ".jpeg")
_KW_PROV = ("auto", "admite", "inadmite", "rechaza", "resuelve", "nulidad", "fallo", "sentencia", "mandamiento",
            "avoca", "requiere", "fija fecha", "decreta", "traslado", "providencia", "interlocutorio",
            "sustanciacion", "libra oficio", "termina proceso")
_KW_MEMO = ("memorial", "memoriales", "impulso", "solicitud", "solicitudes", "peticion", "recurso", "reposicion",
            "apelacion", "contestacion", "excepciones", "subsanacion", "alegatos", "desistimiento",
            "sustitucion", "liquidacion", "constancia")
_KW_CORR = ("correo", "email", "acuse", "reparto", "tyba", "notificacion electronica", "ventanilla virtual")
_KW_OTROS = ("demanda", "poder", "anexo", "cedula", "registro civil", "certificado", "camara de comercio",
             "contrato", "pagare", "letra", "factura", "historia clinica", "dictamen", "escritura", "folio")


def _norm(txt):
    t = unicodedata.normalize("NFD", str(txt or "").lower())
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _coincide(kw, spaced, compact):
    if " " in kw:
        return kw.replace(" ", "") in compact
    if len(kw) >= 6:
        return kw in compact
    return any(t.startswith(kw) and not t.startswith(("autori", "automa", "automo")) for t in spaced.split())


def clasificar_nombre(nombre):
    base, ext = os.path.splitext(str(nombre))
    if ext.lower() in (".eml", ".msg"):
        return "Correos"
    sp = _norm(base)
    cp = sp.replace(" ", "")
    if _coincide("memorial", sp, cp):
        return "Memoriales"
    for cat, kws in (("Providencias", _KW_PROV), ("Memoriales", _KW_MEMO), ("Correos", _KW_CORR), ("Otros", _KW_OTROS)):
        if any(_coincide(k, sp, cp) for k in kws):
            return cat
    return None


def reclasificar_local(rad, desde="todos"):
    n = 0
    for f in listar_archivos(rad):
        if desde != "todos" and f["subcarpeta"] != desde:
            continue
        cat = clasificar_nombre(f["nombre"])
        if cat and cat != f["subcarpeta"]:
            n += archivos_mover(rad, [f["ruta"]], cat)
    return n


def importar_carpeta(rad, origen):
    import carpeta_probatoria
    origen = os.path.realpath(str(origen))
    base = os.path.realpath(carpeta_caso(rad))
    res = {"copiados": 0, "omitidos": 0, "ignorados": 0,
           "por_carpeta": {sub: 0 for sub in SUBCARPETAS}, "dudosos": []}
    if not os.path.isdir(origen) or origen == base or origen.startswith(base + os.sep):
        return res
    for raiz, _dirs, archivos in os.walk(origen):
        for nombre in sorted(archivos):
            if os.path.splitext(nombre)[1].lower() not in EXT_OK:
                res["ignorados"] += 1
                continue
            ruta = os.path.join(raiz, nombre)
            cat = clasificar_nombre(nombre)
            sub = cat or "Otros"
            try:
                reg = carpeta_probatoria.registrar_documento(
                    rad,
                    ruta,
                    categoria=sub,
                    subcarpeta_forzada=sub,
                    fuente="importar_carpeta",
                    raiz_casos=CARPETA_CASOS,
                )
            except Exception:
                res["ignorados"] += 1
                continue
            if reg.get("duplicado"):
                res["omitidos"] += 1
                continue
            final = reg["ruta"]
            sub_final = reg.get("subcarpeta") or sub
            res["copiados"] += 1
            res["por_carpeta"][sub_final] = res["por_carpeta"].get(sub_final, 0) + 1
            if cat is None:
                res["dudosos"].append(final)
    return res
