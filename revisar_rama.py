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

MESES = {
    "ene": 1, "jan": 1, "feb": 2, "mar": 3, "abr": 4, "apr": 4,
    "may": 5, "jun": 6, "jul": 7, "ago": 8, "aug": 8,
    "sep": 9, "oct": 10, "nov": 11, "dic": 12, "dec": 12,
}

JS_INSPECCIONAR = r"""((radicado) => {
  const body = (document.body && document.body.innerText) ? document.body.innerText : '';
  const tituloPag = document.title || '';
  const radicadoBuscado = String(radicado || '').replace(/\D/g, '');
  const out = [], seen = new Set();

  document.querySelectorAll('.list-group-item, li').forEach(el => {
    const txt = (el.innerText || '').trim();
    if (!/el\s+d[ií]a\s+\d{1,2}-[a-zA-Z]{3}-\d{4}/i.test(txt) || txt.length > 1200) return;
    if (radicadoBuscado && !txt.replace(/\D/g, '').includes(radicadoBuscado)) return;
    const a = el.querySelector('a[href]');
    const titulo = a ? a.innerText.trim() : txt.split('\n')[0].trim();
    const key = titulo + '|' + txt.slice(0, 80);
    if (seen.has(key)) return;
    seen.add(key);
    out.push({ titulo, enlace: a ? a.href : '', texto: txt.replace(/\s+/g, ' ').trim() });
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
    st = {"profile": profile, "page": page, "idx": 0, "intento": 0, "chequeos": 0, "token": 0, "res": {}, "listo": False}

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

    def guardar_y_seguir(rad, estado, detalle, items):
        for it in items:
            it["fecha_iso"] = parsear_fecha_es(it.get("texto", ""))
        st["res"][rad] = {"estado": estado, "detalle": detalle, "items": items}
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
        page.load(QUrl(URL_BUSQUEDA + rad))
        QTimer.singleShot(45000, lambda: manejar_fallo_intento("Tiempo de carga excedido (45s)") if st["token"] == tok else None)

    def iniciar_radicado():
        if st["idx"] >= len(procesos):
            terminar()
            return
        st["intento"] = 0
        lanzar_intento()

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
        script = f"({JS_INSPECCIONAR})({json.dumps(rad)})"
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
        if items:
            guardar_y_seguir(rad, "ok_con_resultados", f"Portal verificado ({len(items)} publicaciones halladas).", items)
            return

        if info.get("es_error"):
            manejar_fallo_intento("El portal devolvió un error HTTP o de servidor")
            return

        if info.get("tiene_ui") and (info.get("cero_resultados") or info.get("resultados_total") == 0):
            guardar_y_seguir(rad, "ok_sin_resultados", "Portal verificado correctamente; 0 publicaciones indexadas.", [])
            return

        st["chequeos"] += 1
        if st["chequeos"] < 8:
            programar_chequeo(tok, 1400)
        else:
            total = info.get("resultados_total")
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
    QTimer.singleShot(300000, terminar)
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
