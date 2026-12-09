import terminos_rama
import json, os, re, sys
from datetime import datetime

if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWidgets import QApplication
import memoria_agente

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_JSON = os.path.join(BASE, "radicados.json")
URL_BUSQUEDA = os.environ.get("RAMA_URL_TEST") or "https://publicacionesprocesales.ramajudicial.gov.co/web/publicaciones-procesales/search?q="

from urllib.parse import quote

MESES = {
    "ene": 1, "jan": 1, "feb": 2, "mar": 3, "abr": 4, "apr": 4,
    "may": 5, "jun": 6, "jul": 7, "ago": 8, "aug": 8,
    "sep": 9, "oct": 10, "nov": 11, "dic": 12, "dec": 12,
}

JS_INSPECCIONAR = r"""((radicado, tokens, modo) => {
  const body = (document.body && document.body.innerText) ? document.body.innerText : '';
  const tituloPag = document.title || '';
  const radicadoBuscado = String(radicado || '').replace(/\D/g, '');
  const coincide = (txt) => {
    if (!radicadoBuscado) return true;
    if (txt.replace(/\D/g, '').includes(radicadoBuscado)) return true;
    if (radicadoBuscado.length !== 23 || modo === 'largo') return false;
    const anio = radicadoBuscado.slice(12, 16);
    const cons = String(parseInt(radicadoBuscado.slice(16, 21), 10));
    const sep0 = '[\\s\\-./]*', sepN = '[\\s\\-./]+';
    const corto = new RegExp('(?:^|\\D)(?:' + anio + '(?:\\s*de\\s*|' + sep0 + ')0*' + cons + '(?:' + sepN + '0\\d)?|0*' + cons + '(?:\\s*de\\s*|' + sepN + ')' + anio + ')(?=\\D|$)', 'i');
    return corto.test(txt);
  };
  const out = [], seen = new Set();

  document.querySelectorAll('.list-group-item, li').forEach(el => {
    const txt = (el.innerText || '').trim();
    if (!/el\s+d[ií]a\s+\d{1,2}-[a-zA-Z]{3}-\d{4}/i.test(txt) || txt.length > 1200) return;
    let exacto = coincide(txt);
    let posible = false;
    if ((modo === 'corto' || modo === 'corto_declarado') && exacto && !txt.replace(/\D/g, '').includes(radicadoBuscado)) {
      const nn = txt.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
      const tk = Array.isArray(tokens) ? tokens : [];
      const hits = tk.filter(t => nn.includes(t)).length;
      if (modo === 'corto' && hits < 2) return;
      if (modo === 'corto' || hits < 1) { exacto = false; posible = true; }
    }
    if (!exacto && !posible) {
      const n = txt.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
      const toks = Array.isArray(tokens) ? tokens : [];
      posible = toks.length >= 2 && toks.filter(t => n.includes(t)).length >= Math.min(3, toks.length);
      if (!posible) return;
    }
    const a = el.querySelector('a[href]');
    const titulo = a ? a.innerText.trim() : txt.split('\n')[0].trim();
    const key = titulo + '|' + txt.slice(0, 80);
    if (seen.has(key)) return;
    seen.add(key);
    out.push({ titulo, enlace: a ? a.href : '', posible: !exacto, texto: txt.replace(/\s+/g, ' ').trim() });
  });

  const esError = /\b(500|502|503|504)\b|bad\s+gateway|service\s+unavailable|gateway\s+time-?out|error\s+del\s+servidor|no\s+se\s+puede\s+acceder/i.test(tituloPag + ' ' + body.slice(0, 1500));
  const tieneUI = /publicaciones\s+procesales/i.test(body) && (!!document.querySelector('input[type="text"], input[type="search"]') || /b[uú]squeda/i.test(body));
  const matchResultados = body.match(/\b(\d+)\s+results?\s+for\b|\b(\d+)\s+resultados?\b/i);
  const resultadosTotal = matchResultados ? Number(matchResultados[1] || matchResultados[2]) : null;
  const ceroResultados = resultadosTotal === 0 || /no\s+se\s+encontraron\s+resultados|no\s+results\s+were\s+found/i.test(body);

  return JSON.stringify({
    items: out,
    es_error: esError,
    tiene_ui: tieneUI,
    cero_resultados: ceroResultados,
    resultados_total: resultadosTotal,
    largo_body: body.trim().length
  });
})"""

def parsear_fecha_es(texto):
    m = re.search(r"el\s+d[ií]a\s+(\d{1,2})-([a-zA-Z]{3})-(\d{4})", texto or "")
    if not m:
        return ""
    dia, mes_txt, anio = int(m.group(1)), m.group(2).lower(), int(m.group(3))
    mes = MESES.get(mes_txt)
    return f"{anio:04d}-{mes:02d}-{dia:02d}" if mes else ""

def rad_corto(rad):
    d = re.sub(r"\D", "", str(rad or ""))
    return d[12:16] + "-" + d[16:21] if len(d) == 23 else ""

def tokens_nombre(nombre):
    import unicodedata
    t = unicodedata.normalize("NFD", str(nombre or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    stop = {"contra", "demandado", "demandante", "proceso", "ejecutivo", "verbal", "sociedad", "ltda", "los", "las"}
    out = []
    for w in re.findall(r"[a-z]{4,}", t):
        if w not in stop and w not in out:
            out.append(w)
    return out[:4]

def notificar_avatar(mensaje):
    sock = QLocalSocket()
    sock.connectToServer("avatar-opencode")
    if sock.waitForConnected(400):
        sock.write(("decir:" + mensaje).encode("utf-8"))
        sock.flush()
        sock.waitForBytesWritten(400)

def consultar_todos(procesos):
    app = QApplication.instance() or QApplication(sys.argv)
    profile = QWebEngineProfile()
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
    page = QWebEnginePage(profile)
    st = {"profile": profile, "page": page, "idx": 0, "intento": 0, "chequeos": 0, "token": 0, "res": {}, "listo": False, "fase": 0}

    def terminar():
        if not st["listo"]:
            st["listo"] = True
            for p in procesos[st["idx"]:]:
                rad = str(p["radicado"]).strip()
                st["res"].setdefault(rad, {
                    "estado": "error_portal",
                    "detalle": "Tiempo máximo global agotado esperando respuesta del portal.",
                    "items": []
                })
            app.quit()

    def guardar_y_seguir(rad, estado, detalle, items, posibles=None):
        pend = st.get("pend")
        clave = lambda i: (i.get("titulo"), (i.get("texto") or "")[:80])
        if pend:
            st["pend"] = None
            vistos = {clave(i) for i in pend["items"]}
            if estado in ("error_portal", "ok_sin_resultados"):
                estado, detalle, items = "ok_con_resultados", pend["detalle"], pend["items"]
            elif estado == "posible_coincidencia":
                posibles = [i for i in items if clave(i) not in vistos]
                estado, detalle, items = "ok_con_resultados", pend["detalle"], pend["items"]
            elif estado == "ok_con_resultados":
                items = pend["items"] + [i for i in items if clave(i) not in vistos]
                detalle = f"Portal verificado ({len(items)} publicaciones halladas)."
        for it in list(items) + list(posibles or []):
            it["fecha_iso"] = parsear_fecha_es(it.get("texto", ""))
        st["res"][rad] = {"estado": estado, "detalle": detalle, "items": items, "posibles": posibles or []}
        st["idx"] += 1
        iniciar_radicado()

    def lanzar_intento():
        if st["idx"] >= len(procesos):
            terminar()
            return
        st["intento"] += 1
        st["chequeos"] = 0
        st["token"] += 1
        tok = st["token"]
        rad = str(procesos[st["idx"]]["radicado"]).strip()
        q = rad
        if st["fase"] == 1:
            q = '"' + rad_corto(rad) + '"'
        elif st["fase"] == 2:
            q = '"' + " ".join(tokens_nombre(procesos[st["idx"]].get("nombre", ""))[:3]) + '"'
        print("[rama] fase", st["fase"], "->", q, file=sys.stderr)
        page.load(QUrl(URL_BUSQUEDA + quote(q)))
        QTimer.singleShot(45000, lambda: manejar_fallo_intento("Tiempo de carga excedido (45s)") if st["token"] == tok else None)

    def iniciar_radicado():
        if st["idx"] >= len(procesos):
            terminar()
            return
        st["intento"] = 0
        st["fase"] = 0
        st["pend"] = None
        _p0 = procesos[st["idx"]]
        if str(_p0.get("formato", "auto")).lower() == "corto" and rad_corto(_p0["radicado"]):
            st["fase"] = 1
        lanzar_intento()

    def siguiente_fase():
        p_ = procesos[st["idx"]]
        for f in (1, 2):
            if f <= st["fase"]:
                continue
            if f == 1 and (not rad_corto(p_["radicado"]) or str(p_.get("formato", "auto")).lower() == "largo"):
                continue
            if f == 2 and len(tokens_nombre(p_.get("nombre", ""))) < 2:
                continue
            st["fase"] = f
            st["intento"] = 0
            lanzar_intento()
            return True
        return False

    def manejar_fallo_intento(motivo):
        if st["listo"] or st["idx"] >= len(procesos):
            return
        rad = str(procesos[st["idx"]]["radicado"]).strip()
        if st["intento"] < 3:
            st["token"] += 1
            tok = st["token"]
            QTimer.singleShot(2000, lambda: lanzar_intento() if st["token"] == tok else None)
        else:
            guardar_y_seguir(rad, "error_portal", f"{motivo} tras 3 intentos.", [])

    def programar_chequeo(tok, espera_ms):
        if st["idx"] >= len(procesos):
            return
        rad = str(procesos[st["idx"]]["radicado"]).strip()
        toks = tokens_nombre(procesos[st["idx"]].get("nombre", "")) if st["fase"] >= 1 else []
        modo = ["completo", "corto", "nombre"][st["fase"]]
        _fmt = str(procesos[st["idx"]].get("formato", "auto")).lower()
        if modo == "corto" and _fmt == "corto":
            modo = "corto_declarado"
        elif modo == "completo" and _fmt == "largo":
            modo = "largo"
        script = f"({JS_INSPECCIONAR})({json.dumps(rad)}, {json.dumps(toks)}, {json.dumps(modo)})"
        QTimer.singleShot(espera_ms, lambda: page.runJavaScript(script, lambda raw: al_inspeccionar(tok, raw)) if st["token"] == tok else None)

    def al_inspeccionar(tok, raw):
        if st["listo"] or st["token"] != tok or st["idx"] >= len(procesos):
            return
        rad = str(procesos[st["idx"]]["radicado"]).strip()
        try:
            info = json.loads(raw or "{}")
        except Exception:
            info = {}

        items = info.get("items") or []
        print("[rama] fase", st["fase"], "total", info.get("resultados_total"), "items", len(items), file=sys.stderr)
        if items:
            exactos = [it for it in items if not it.get("posible")]
            if exactos:
                _pp = procesos[st["idx"]]
                _fm = str(_pp.get("formato", "auto")).lower()
                _sig = None
                if _fm == "todo" and st["fase"] == 0 and rad_corto(_pp["radicado"]):
                    _sig = 1
                elif st["fase"] < 2 and len(tokens_nombre(_pp.get("nombre", ""))) >= 2:
                    _sig = 2
                if _sig:
                    _prev = (st.get("pend") or {}).get("items", [])
                    _vs = {(x.get("titulo"), (x.get("texto") or "")[:80]) for x in _prev}
                    _todos = _prev + [x for x in exactos if (x.get("titulo"), (x.get("texto") or "")[:80]) not in _vs]
                    st["pend"] = {"items": _todos, "detalle": f"Portal verificado ({len(_todos)} publicaciones halladas)."}
                    st["fase"] = _sig
                    st["intento"] = 0
                    lanzar_intento()
                    return
                guardar_y_seguir(rad, "ok_con_resultados", f"Portal verificado ({len(exactos)} publicaciones halladas).", exactos)
            else:
                guardar_y_seguir(rad, "posible_coincidencia", f"Posible coincidencia ({len(items)}) por radicado corto o nombre: verificar radicado.", items)
            return

        if info.get("es_error"):
            manejar_fallo_intento("El portal devolvió un error HTTP o de servidor")
            return

        if info.get("tiene_ui") and (info.get("cero_resultados") or info.get("resultados_total") == 0):
            if siguiente_fase():
                return
            guardar_y_seguir(rad, "ok_sin_resultados", "Portal verificado correctamente; 0 publicaciones indexadas.", [])
            return

        st["chequeos"] += 1
        if st["chequeos"] < 8:
            programar_chequeo(tok, 1400)
        else:
            total = info.get("resultados_total")
            if st["fase"] >= 1 and info.get("tiene_ui") and isinstance(total, int) and total > 0:
                if siguiente_fase():
                    return
                guardar_y_seguir(rad, "ok_sin_resultados", "Sin publicaciones con el radicado; la búsqueda por nombre no encontró coincidencias en la primera página.", [])
                return
            if isinstance(total, int) and total > 0:
                manejar_fallo_intento(f"El portal informó {total} resultados, pero no se pudieron leer publicaciones que coincidan con el radicado")
            else:
                manejar_fallo_intento("El buscador del portal no terminó de renderizar")

    def al_cargar(ok):
        if st["listo"] or st["idx"] >= len(procesos):
            return
        tok = st["token"]
        if not ok:
            manejar_fallo_intento("Fallo de red o conexión rechazada por el servidor")
            return
        programar_chequeo(tok, 1600)

    page.loadFinished.connect(al_cargar)
    QTimer.singleShot(max(300000, 90000 * len(procesos)), terminar)
    iniciar_radicado()
    app.exec()
    res = st["res"]
    try:
        st["page"].deleteLater()
        st["profile"].deleteLater()
        st.clear()
        app.processEvents()
    except Exception:
        pass
    return res

def main():
    hoy = datetime.now().strftime("%Y-%m-%d")
    hora = datetime.now().strftime("%Y-%m-%d %H:%M")
    if not os.path.exists(RUTA_JSON):
        return
    datos = json.load(open(RUTA_JSON, encoding="utf-8"))
    procesos = [p for p in datos.get("procesos", []) if str(p.get("radicado", "")).strip()]
    if not procesos:
        return

    resultados = consultar_todos(procesos)
    nuevos_totales = 0
    errores_portal = []
    posibles = []
    verificados = 0

    for p in procesos:
        rad = str(p["radicado"]).strip()
        desde = p.get("desde") or datos.get("fecha_inicio_global") or hoy
        res = resultados.get(rad, {"estado": "error_portal", "detalle": "Sin respuesta.", "items": []})
        estado = res["estado"]
        p["ultima_revision"] = hora
        p["estado_consulta"] = estado
        p["detalle_estado"] = res["detalle"]
        hallados = res["items"]

        if estado == "error_portal":
            errores_portal.append(p["nombre"])
            continue

        if estado == "posible_coincidencia":
            posibles.append(p["nombre"])
            p["posibles_coincidencias"] = hallados[:5]
            continue
        p.pop("posibles_coincidencias", None)
        if res.get("posibles"):
            p["posibles_coincidencias"] = res["posibles"][:5]

        verificados += 1
        p["historial_portal"] = hallados[:5]
        if hallados:
            visibles = p.get("ultimas_publicaciones_visibles") or []
            claves_visibles = {(v.get("fecha"), v.get("archivo")) for v in visibles if isinstance(v, dict)}
            nuevos_visibles = []
            for item in hallados[:5]:
                fecha_item = item.get("fecha_iso") or ""
                titulo_item = item.get("titulo") or ""
                if (fecha_item, titulo_item) not in claves_visibles:
                    nuevos_visibles.append({
                        "fecha": fecha_item,
                        "descripcion": (item.get("texto") or titulo_item)[:160],
                        "archivo": titulo_item,
                    })
            if nuevos_visibles:
                p["ultimas_publicaciones_visibles"] = (nuevos_visibles + visibles)[:6]

        recientes = [item for item in hallados if item.get("fecha_iso") and item["fecha_iso"] >= desde]
        ya_registradas = {(n.get("titulo"), n.get("fecha_iso")) for n in p.get("novedades", [])}
        for item in recientes:
            if (item["titulo"], item["fecha_iso"]) not in ya_registradas:
                p.setdefault("novedades", []).append(item)
                nuevos_totales += 1

    # radicados.json es el registro interno que consume el exportador consolidado.
    tmp_json = RUTA_JSON + ".tmp"
    with open(tmp_json, "w", encoding="utf-8") as archivo:
        json.dump(datos, archivo, ensure_ascii=False, indent=2)
    os.replace(tmp_json, RUTA_JSON)

    if len(errores_portal) == len(procesos):
        resumen = f"Alerta Rama Judicial ({hora}): No se pudo confirmar la consulta del portal para ninguno de los {len(procesos)} procesos."
    elif errores_portal:
        resumen = f"Revisión parcial Rama Judicial ({hora}): {verificados} verificados ({nuevos_totales} novedades), pero no se pudo confirmar la consulta de {len(errores_portal)} proceso(s): {', '.join(errores_portal)}."
    else:
        resumen = f"Revisión Rama Judicial ({hora}): {verificados} procesos verificados correctamente sin fallos del portal, {nuevos_totales} publicaciones nuevas desde la fecha de inicio."

    if posibles:
        resumen += f" ATENCIÓN: posible coincidencia por nombre (verificar radicado) en: {', '.join(posibles)}."

    try:
        memoria_agente.guardar_memoria(resumen, ["rama_judicial", "publicaciones_procesales"])
    except Exception:
        pass
    proximos, _ = terminos_rama.evaluar_alertas(umbral_dias=2)
    if proximos:
        det = "; ".join(f"{x['proceso']} ({x['dias_habiles']}d -> vence {x['fecha_vencimiento']}, faltan {x['dias_restantes']} día(s) hábil(es))" for x in proximos)
        resumen += f" | ⚠️ ALERTA DE TÉRMINOS (<=2 días hábiles): {det}"
    if not os.environ.get("AVATAR_SIN_AVISO"):
        notificar_avatar(resumen)

if __name__ == "__main__":
    main()
