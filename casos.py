import json, os, re, shutil, unicodedata, uuid
from datetime import date, datetime, timedelta, timezone

RAIZ = os.environ.get("GEMMA_CASOS_DIR") or os.path.expanduser("~/Documentos/Asistente")
CARPETA_CASOS = os.path.join(RAIZ, "Casos")
RUTA_META = os.path.join(RAIZ, "casos_meta.json")
RUTA_TAREAS = os.path.join(RAIZ, "tareas.json")
RUTA_EVENTOS = os.path.join(RAIZ, "eventos.json")
RUTA_ICS = os.path.join(RAIZ, "Agenda_Casos.ics")
SUBCARPETAS = ("Providencias", "Memoriales", "Correos", "Otros")


def _dig(rad):
    return re.sub(r"\D", "", str(rad or ""))


def _leer(ruta, defecto):
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return defecto


def _escribir(ruta, data):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    tmp = "%s.tmp.%d" % (ruta, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, ruta)


def _id():
    return uuid.uuid4().hex[:8]


# ---------- ficha del caso
def get_meta(rad):
    m = _leer(RUTA_META, {}).get(_dig(rad), {})
    return {"etapa": m.get("etapa", ""), "prioridad": m.get("prioridad", "media"),
            "cliente": m.get("cliente", ""), "notas": m.get("notas", ""),
            "proximo_hito": m.get("proximo_hito", "")}


def set_meta(rad, **campos):
    permitidos = ("etapa", "prioridad", "cliente", "notas", "proximo_hito")
    data = _leer(RUTA_META, {})
    m = data.setdefault(_dig(rad), {})
    for k, v in campos.items():
        if k in permitidos:
            m[k] = str(v)
    _escribir(RUTA_META, data)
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
    destino = os.path.join(carpeta_caso(rad), subcarpeta, os.path.basename(ruta_origen))
    if os.path.exists(destino):
        nombre, ext = os.path.splitext(os.path.basename(ruta_origen))
        destino = os.path.join(os.path.dirname(destino), "%s_%s%s" % (nombre, _id(), ext))
    shutil.copy2(ruta_origen, destino)
    return destino


# ---------- tareas
def tareas(rad=None):
    lista = _leer(RUTA_TAREAS, [])
    return [t for t in lista if not rad or t.get("radicado") == _dig(rad)]


def tarea_add(rad, texto, fecha=""):
    lista = _leer(RUTA_TAREAS, [])
    t = {"id": _id(), "radicado": _dig(rad), "texto": str(texto).strip(), "fecha": str(fecha).strip(), "hecha": False}
    lista.append(t)
    _escribir(RUTA_TAREAS, lista)
    return t


def tarea_toggle(tid):
    lista = _leer(RUTA_TAREAS, [])
    for t in lista:
        if t.get("id") == tid:
            t["hecha"] = not t.get("hecha", False)
    _escribir(RUTA_TAREAS, lista)


def tarea_del(tid):
    _escribir(RUTA_TAREAS, [t for t in _leer(RUTA_TAREAS, []) if t.get("id") != tid])


# ---------- eventos
def eventos(rad=None):
    lista = _leer(RUTA_EVENTOS, [])
    return [e for e in lista if not rad or e.get("radicado") == _dig(rad)]


def evento_add(rad, titulo, inicio, fin="", lugar="", tipo="audiencia"):
    lista = _leer(RUTA_EVENTOS, [])
    e = {"id": _id(), "radicado": _dig(rad), "titulo": str(titulo).strip(), "inicio": str(inicio).strip(),
         "fin": str(fin).strip(), "lugar": str(lugar).strip(), "tipo": tipo}
    lista.append(e)
    _escribir(RUTA_EVENTOS, lista)
    return e


def evento_del(eid):
    _escribir(RUTA_EVENTOS, [e for e in _leer(RUTA_EVENTOS, []) if e.get("id") != eid])


# ---------- términos (los calcula terminos_rama.py)
def _rest(f):
    try:
        import terminos_rama
        return terminos_rama.dias_habiles_restantes(f)
    except Exception:
        return None


def _terminos():
    try:
        import terminos_rama
        d = terminos_rama.cargar_terminos()
    except Exception:
        return []
    lista = (d.get("terminos") or d.get("items") or []) if isinstance(d, dict) else (d or [])
    vivos = set()
    try:
        import gestion_radicados as g
        vivos = {_dig(p.get("radicado")) for p in g.cargar_db().get("procesos", [])}
    except Exception:
        pass
    out = []
    for t in lista:
        if not isinstance(t, dict):
            continue
        f = str(t.get("fecha_vencimiento", "")).strip()[:10]
        if f and t.get("estado", "activo") == "activo" and (not vivos or _dig(t.get("radicado", "")) in vivos):
            conc = re.sub(r"\s+", " ", str(t.get("concepto") or "término")).strip()
            if len(conc) > 70:
                conc = conc[:70].rstrip() + "…"
            out.append({"tipo": "termino", "titulo": "Vence: %s" % conc,
                        "fecha": f, "radicado": _dig(t.get("radicado", "")), "id": str(t.get("id", "")), "restantes": _rest(f)})
    return out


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
    limite = (date.today() + timedelta(days=dias)).isoformat()
    items = []
    for e in eventos(rad):
        items.append({"tipo": e.get("tipo", "evento"), "titulo": e["titulo"], "fecha": e["inicio"],
                      "radicado": e["radicado"], "id": e["id"], "lugar": e.get("lugar", "")})
    for t in _terminos():
        if not rad or t["radicado"] == _dig(rad):
            items.append(t)
    for t in tareas(rad):
        if t.get("fecha") and not t.get("hecha"):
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
        return ";VALUE=DATE-TIME", f[:10].replace("-", "") + "T" + f[11:16].replace(":", "") + "00"
    return ";VALUE=DATE", f[:10].replace("-", "")


def exportar_ics(ruta=None, dias=365):
    ruta = ruta or RUTA_ICS
    lineas = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//GEMMA OS//Casos//ES"]
    for i in agenda(dias=dias):
        tipo, ini = _ics_fecha(i["fecha"])
        lineas += ["BEGIN:VEVENT", "UID:%s-%s@gemma" % (i["tipo"], i["id"] or _dig(i["radicado"]) + i["fecha"][:10]),
                   "DTSTAMP:%s" % datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
                   "DTSTART%s:%s" % (tipo, ini),
                   "SUMMARY:%s" % _ics_txt("[%s] %s" % (i["tipo"], i["titulo"])),
                   "DESCRIPTION:%s" % _ics_txt("Radicado " + i["radicado"]), "END:VEVENT"]
    lineas.append("END:VCALENDAR")
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, "w", encoding="utf-8", newline="") as f:
        f.write("\r\n".join(lineas) + "\r\n")
    return ruta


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
                tam = os.path.getsize(ruta)
                if any(os.path.exists(os.path.join(base, x, nombre)) and
                       os.path.getsize(os.path.join(base, x, nombre)) == tam for x in SUBCARPETAS):
                    res["omitidos"] += 1
                    continue
                final = clasificar_archivo(rad, ruta, sub)
            except Exception:
                res["ignorados"] += 1
                continue
            res["copiados"] += 1
            res["por_carpeta"][sub] += 1
            if cat is None:
                res["dudosos"].append(final)
    return res
