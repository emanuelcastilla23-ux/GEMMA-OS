import json
import os
import posixpath
import re
import zipfile
from datetime import date, datetime, timedelta
from xml.etree import ElementTree as ET
import especialidad
import plataforma
import subprocess_compat as subprocess

RUTA_PROMPT = getattr(especialidad, "ARCHIVO", os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompt.txt"))
RUTA_PUBLICACIONES_XLSX = os.path.expanduser(
    "~/Documentos/Asistente/Informes_Rama/Publicaciones_Procesales_USB.xlsx"
)
RUTA_TERMINOS_XLSX = os.path.expanduser(
    "~/Documentos/Asistente/Control_Terminos_Procesales_USB.xlsx"
)
MAX_CONTEXTO_RAMA = 2500
_XLSX_NS = {
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "p": "http://schemas.openxmlformats.org/package/2006/relationships",
}


def _leer_filas_xlsx(ruta, nombre_hoja):
    """Lee una hoja XLSX pequeña con la biblioteca estándar, sin cargar el libro completo."""
    try:
        with zipfile.ZipFile(ruta) as libro:
            libro_xml = ET.fromstring(libro.read("xl/workbook.xml"))
            rels_xml = ET.fromstring(libro.read("xl/_rels/workbook.xml.rels"))
            relaciones = {
                rel.attrib["Id"]: rel.attrib["Target"]
                for rel in rels_xml.findall("p:Relationship", _XLSX_NS)
            }
            destino = None
            for hoja in libro_xml.findall("m:sheets/m:sheet", _XLSX_NS):
                if hoja.attrib.get("name") == nombre_hoja:
                    destino = relaciones.get(hoja.attrib.get("{" + _XLSX_NS["r"] + "}id"))
                    break
            if not destino:
                return []
            destino = destino.lstrip("/") if destino.startswith("/") else posixpath.normpath(posixpath.join("xl", destino))
            compartidas = []
            if "xl/sharedStrings.xml" in libro.namelist():
                raiz_compartidas = ET.fromstring(libro.read("xl/sharedStrings.xml"))
                compartidas = ["".join(x.itertext()) for x in raiz_compartidas.findall("m:si", _XLSX_NS)]
            raiz = ET.fromstring(libro.read(destino))
            filas = []
            for fila in raiz.findall("m:sheetData/m:row", _XLSX_NS):
                valores = {}
                for celda in fila.findall("m:c", _XLSX_NS):
                    ref = celda.attrib.get("r", "")
                    columna = re.match(r"[A-Z]+", ref)
                    if not columna:
                        continue
                    tipo = celda.attrib.get("t", "")
                    if tipo == "inlineStr":
                        valor = "".join(celda.findall("m:is", _XLSX_NS)[0].itertext()) if celda.find("m:is", _XLSX_NS) is not None else ""
                    else:
                        nodo = celda.find("m:v", _XLSX_NS)
                        valor = nodo.text if nodo is not None and nodo.text else ""
                        if tipo == "s" and valor:
                            try:
                                valor = compartidas[int(valor)]
                            except (ValueError, IndexError):
                                valor = ""
                    valores[columna.group()] = str(valor).strip()
                if valores:
                    filas.append(valores)

        if not filas:
            return []
        indice_encabezados = next((
            i for i, fila in enumerate(filas)
            if (
                ("Radicado" in fila.values() or "Radicado Número" in fila.values())
                and ("Fecha" in fila.values() or "Estado del Término" in fila.values())
            )
        ), None)
        if indice_encabezados is None:
            return []
        encabezados = filas[indice_encabezados]
        return [
            {encabezados.get(col, "").strip(): valor for col, valor in fila.items() if encabezados.get(col, "").strip()}
            for fila in filas[indice_encabezados + 1:]
        ]
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, ET.ParseError):
        return []


def _fecha_xlsx(texto):
    texto = (texto or "").strip()
    if not texto:
        return None
    for formato in ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(texto[:16], formato).date()
        except ValueError:
            pass
    try:
        return date(1899, 12, 30) + timedelta(days=float(texto))
    except (ValueError, OverflowError):
        return None


def leer_ultimas_actuaciones_xlsx(ruta=RUTA_PUBLICACIONES_XLSX, limite=5):
    filas = _leer_filas_xlsx(ruta, "Historial_Publicaciones")
    ultimas = {}
    for fila in filas:
        radicado = fila.get("Radicado", "").strip()
        fecha_txt = fila.get("Fecha", "").strip()
        fecha = _fecha_xlsx(fecha_txt)
        if not (radicado or fila.get("Parte / Cliente")):
            continue
        clave = radicado or fila.get("Parte / Cliente", "")
        item = {
            "parte": fila.get("Parte / Cliente", ""),
            "radicado": radicado,
            "fecha": fecha_txt,
            "titulo": fila.get("Documento / Título", ""),
            "detalle": fila.get("Descripción / Extracto", ""),
            "_orden": fecha or date.min,
        }
        if clave not in ultimas or item["_orden"] > ultimas[clave]["_orden"]:
            ultimas[clave] = item
    return sorted(ultimas.values(), key=lambda x: x["_orden"], reverse=True)[:max(0, limite)]


def _dias_restantes_etiqueta(estado):
    texto = (estado or "").strip().lower()
    if "vence hoy" in texto:
        return 0
    vencido = re.search(r"vencido\s*\(\s*hace\s*(\d+)\s*d[ií]a", texto)
    if vencido:
        return -int(vencido.group(1))
    m = re.search(r"(?:faltan|en curso\s*\()\s*(\d+)\s*d[ií]a", texto)
    if m:
        return int(m.group(1))
    return None


def leer_alertas_terminos_xlsx(ruta=RUTA_TERMINOS_XLSX, max_dias=3):
    filas = _leer_filas_xlsx(ruta, "Control_Terminos_CGP")
    hoy = date.today()
    alertas = []
    for fila in filas:
        estado = fila.get("Estado del Término", "")
        dias = _dias_restantes_etiqueta(estado)
        vencimiento = _fecha_xlsx(fila.get("Vencimiento Exacto", "").split(" ", 1)[0])
        if dias is None and vencimiento:
            dias = 0
            paso = 1 if vencimiento >= hoy else -1
            dia = hoy
            while dia != vencimiento:
                dia = date.fromordinal(dia.toordinal() + paso)
                if dia.weekday() < 5:
                    dias += paso
        if dias is None or not 0 <= dias <= max_dias:
            continue
        alertas.append({
            "dias": dias,
            "parte": fila.get("Parte / Proceso", ""),
            "radicado": fila.get("Radicado Número", ""),
            "despacho": fila.get("Juzgado / Despacho", ""),
            "actuacion": fila.get("Actuación / Concepto del Término", ""),
            "vencimiento": fila.get("Vencimiento Exacto", ""),
        })
    return sorted(alertas, key=lambda x: x["dias"])


def _bloque_excels_rama(limite_chars=MAX_CONTEXTO_RAMA):
    lineas = ["[DATOS RECIENTES DE LOS EXCEL CONSOLIDADOS]"]
    actuaciones = leer_ultimas_actuaciones_xlsx()
    if actuaciones:
        lineas.append("Últimas actuaciones por proceso:")
        for a in actuaciones:
            detalle = re.sub(r"\s+", " ", a["detalle"]).strip()[:220]
            lineas.append(
                f"- {a['parte']} | {a['radicado']} | {a['fecha']} | {a['titulo']}"
                + (f" | {detalle}" if detalle else "")
            )
    alertas = leer_alertas_terminos_xlsx()
    if alertas:
        lineas.append("Vencimientos próximos (0 a 3 días hábiles, según el Excel):")
        for a in alertas:
            linea = f"- {a['parte']} | {a['radicado']} | faltan {a['dias']} días hábiles | {a['vencimiento']} | {a['actuacion']}"
            lineas.append(linea[:260])
    lineas.append("[FIN DATOS DE LOS EXCEL]")
    bloque = "\n".join(lineas)
    return bloque[:limite_chars] if len(bloque) > limite_chars else bloque

CSS_HUD = """
* { box-sizing: border-box; }
html body .bubble {
  bottom: 58px !important; top: auto !important;
  left: 10px !important; right: 10px !important;
  max-height: 210px !important; border-radius: 16px !important;
  box-shadow: 0 8px 24px rgba(0,0,0,.32) !important;
}
html body #hud-top {
  position: fixed !important; top: 8px !important; left: 8px !important; right: 8px !important;
  z-index: 9999 !important; display: flex !important; flex-direction: column !important;
  gap: 6px !important; padding: 7px !important; border-radius: 16px !important;
  background: rgba(20, 18, 34, 0.78) !important;
  backdrop-filter: blur(10px) !important; -webkit-backdrop-filter: blur(10px) !important;
  border: 1px solid rgba(255, 255, 255, 0.14) !important;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.3) !important;
}
html body .hud-row {
  display: flex !important; align-items: center !important;
  justify-content: space-between !important; gap: 4px !important; width: 100% !important;
}
"""
CSS_HUD += """
html body #hud-top button, html body #hud-top select {
  position: static !important; inset: auto !important; margin: 0 !important;
  height: 28px !important; min-height: 28px !important; max-height: 28px !important;
  padding: 0 7px !important; border-radius: 14px !important;
  border: 1px solid rgba(255, 255, 255, 0.16) !important; outline: none !important;
  font: 600 10.5px "Segoe UI", system-ui, sans-serif !important;
  line-height: 1 !important; white-space: nowrap !important; cursor: pointer !important;
  display: inline-flex !important; align-items: center !important; justify-content: center !important;
  background: rgba(255, 255, 255, 0.94) !important; color: #241f3a !important;
  box-shadow: 0 2px 6px rgba(0,0,0,.18) !important;
}
html body #hud-top button.hud-motor {
  background: linear-gradient(135deg, #7a56e0, #5e3cc4) !important; color: #fff !important;
  flex: 1 1 auto !important; max-width: 112px !important; overflow: hidden !important; text-overflow: ellipsis !important;
}
html body #hud-top button#btn-prompt {
  background: rgba(122, 86, 224, 0.32) !important; color: #f2edff !important;
  border-color: rgba(167, 139, 250, 0.6) !important;
}
html body #hud-row-2 button { flex: 1 1 0 !important; padding: 0 4px !important; font-size: 10px !important; }
html body #hud-row-2 button[data-on="true"] {
  background: linear-gradient(135deg, #2589f5, #1868c7) !important; color: #fff !important;
}
html body #hud-top select#fuente { max-width: 78px !important; padding: 0 5px !important; }
html body #hud-top button#mic {
  width: 28px !important; min-width: 28px !important; max-width: 28px !important;
  padding: 0 !important; border-radius: 50% !important; flex: 0 0 28px !important;
}
html body #hud-top button#mic.on { background: #e04a5f !important; color: #fff !important; }
"""
CSS_HUD += """
html body #hud-bottom {
  position: fixed !important; left: 8px !important; right: 8px !important; bottom: 8px !important;
  z-index: 9999 !important; display: flex !important; align-items: center !important; gap: 6px !important;
}
html body #entrada {
  position: static !important; inset: auto !important; flex: 1 1 auto !important;
  height: 40px !important; padding: 0 14px !important; border-radius: 20px !important;
  border: 1px solid rgba(255,255,255,.25) !important; outline: none !important;
  font: 13.5px "Segoe UI", system-ui, sans-serif !important;
  background: rgba(255,255,255,.95) !important; color: #241f3a !important;
  box-shadow: 0 4px 14px rgba(0,0,0,.25) !important;
}
html body #hud-bottom button {
  position: static !important; inset: auto !important;
  width: 40px !important; height: 40px !important; min-width: 40px !important;
  padding: 0 !important; border-radius: 50% !important; border: 0 !important;
  background: rgba(255,255,255,.95) !important; color: #241f3a !important;
  display: inline-flex !important; align-items: center !important; justify-content: center !important;
  box-shadow: 0 4px 14px rgba(0,0,0,.25) !important; cursor: pointer !important;
}
html body #modal-prompt {
  position: fixed !important; inset: 8px !important; z-index: 20000 !important;
  display: none; flex-direction: column; gap: 10px; padding: 14px; border-radius: 18px;
  background: rgba(20, 18, 34, 0.97); border: 1px solid rgba(159, 130, 255, 0.45);
  box-shadow: 0 14px 36px rgba(0,0,0,.6); color: #f4f2ff; font-family: "Segoe UI", sans-serif;
}
html body #modal-prompt.abierto { display: flex !important; }
.mp-head { display: flex; align-items: center; justify-content: space-between; font-weight: 700; font-size: 13.5px; }
.mp-close { width: 26px; height: 26px; border-radius: 50%; border: 0; background: rgba(255,255,255,.12); color: #fff; cursor: pointer; }
#prompt-editor {
  flex: 1; width: 100%; resize: none; border-radius: 12px; padding: 10px;
  border: 1px solid rgba(255,255,255,.18); background: rgba(12,11,22,.9);
  color: #f7f6ff; font: 12.5px/1.45 monospace; outline: none;
}
.mp-foot { display: flex; align-items: center; justify-content: space-between; font-size: 11px; color: #a59ec7; }
.mp-btn { height: 30px; padding: 0 12px; border-radius: 10px; border: 0; font: 600 12px sans-serif; cursor: pointer; }
.mp-btn-sec { background: rgba(255,255,255,.1); color: #fff; }
.mp-btn-pri { background: linear-gradient(135deg, #7a56e0, #5e3cc4); color: #fff; margin-left: 6px; }

html body #hud-row-1 { flex-wrap: wrap !important; row-gap: 4px !important; }
html body #hud-top button.hud-modo {
  flex: 1 1 0 !important; padding: 0 5px !important; font-size: 9.8px !important;
}
html body #hud-top button.hud-modo[data-on="true"] {
  background: linear-gradient(135deg, #2589f5, #1868c7) !important; color: #fff !important;
  border-color: rgba(147, 197, 253, 0.7) !important;
}
html body :is(button, select, input, textarea):focus-visible {
  outline: 2px solid #00E5FF !important;
  outline-offset: 2px !important;
}
"""

JS_HUD = "(function(){const s=document.createElement('style');s.id='hud-css';s.textContent=" + json.dumps(CSS_HUD) + ";document.head.appendChild(s);" + r"""
  const top = document.createElement("div"); top.id = "hud-top";
  const r1 = document.createElement("div"); r1.className = "hud-row"; r1.id = "hud-row-1";
  const r2 = document.createElement("div"); r2.className = "hud-row"; r2.id = "hud-row-2";
  top.append(r1, r2); document.body.appendChild(top);

  const bot = document.createElement("div"); bot.id = "hud-bottom";
  document.body.appendChild(bot);

  const inp = document.createElement("input");
  inp.id = "entrada"; inp.placeholder = "Escríbeme algo y pulsa Enter"; inp.autocomplete = "off";
  bot.appendChild(inp);
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && inp.value.trim()) {
      const t = inp.value.trim(); inp.value = ""; setEstado("pensando");
      console.log("__ENVIAR__" + t);
    }
  });
  inp.focus();

  const bp = document.createElement("button");
  bp.id = "btn-prompt"; bp.textContent = "📝 Prompt"; bp.title = "Editar prompt activo";
  bp.addEventListener("click", () => console.log("__ABRIR_PROMPT__"));

  const sel = document.createElement("select"); sel.id = "fuente";
  sel.innerHTML = '<option value="sistema">Sistema</option><option value="mic">Micrófono</option><option value="ambos">Ambos</option><option value="conversar">Conversar</option>';

  const mic = document.createElement("button"); mic.id = "mic"; mic.title = "Escuchar y transcribir";
  mic.innerHTML = '<svg viewBox="0 0 24 24" width="15" height="15" fill="currentColor"><path d="M12 14a3 3 0 0 0 3-3V6a3 3 0 0 0-6 0v5a3 3 0 0 0 3 3zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V21h2v-3.08A7 7 0 0 0 19 11h-2z"/></svg>';
  mic.addEventListener("click", () => console.log("__ESCUCHAR__" + sel.value));
  sel.addEventListener("change", () => console.log("__FUENTE_AUDIO__" + sel.value));
  window.getFuenteAudio = () => sel.value;
  r1.append(bp, sel, mic);
  const bComp = document.createElement("button");
  bComp.type = "button"; bComp.id = "btn-companero"; bComp.className = "hud-modo";
  bComp.dataset.on = "false"; bComp.textContent = "Compañero: off";
  bComp.title = "Encender o apagar modo Compañero";
  bComp.addEventListener("click", () => console.log("__COMPANERO__"));

  const bCop = document.createElement("button");
  bCop.type = "button"; bCop.id = "btn-copiloto"; bCop.className = "hud-modo";
  bCop.dataset.on = "false"; bCop.textContent = "Copiloto: off";
  bCop.title = "Encender o apagar modo Copiloto";
  bCop.addEventListener("click", () => console.log("__COPILOTO__"));

  const rModos = document.createElement("div");
  rModos.className = "hud-row"; rModos.id = "hud-row-modos";
  rModos.append(bComp, bCop);
  top.insertBefore(rModos, r1);

  window.setModoBotones = (compOn, copModo) => {
    bComp.dataset.on = compOn ? "true" : "false";
    bComp.textContent = compOn ? "Compañero: ON" : "Compañero: off";
    const copActivo = Boolean(copModo);
    bCop.dataset.on = copActivo ? "true" : "false";
    if (!copActivo) {
      bCop.textContent = "Copiloto: off";
    } else if (copModo === "debate") {
      bCop.textContent = "Copiloto: Debate";
    } else {
      bCop.textContent = "Copiloto: Jurídico";
    }
  };

  window.micEstado = (a) => { mic.classList.toggle("on", a); sel.disabled = a; };
"""
JS_HUD += r"""
  const mod = document.createElement("div"); mod.id = "modal-prompt";
  mod.innerHTML = '<div class="mp-head"><span>📝 Prompt del sistema</span><button type="button" class="mp-close" id="mp-x">✕</button></div>' +
    '<textarea id="prompt-editor" spellcheck="false"></textarea>' +
    '<div class="mp-foot"><span id="mp-cnt">0 chars</span><div>' +
    '<button type="button" class="mp-btn mp-btn-sec" id="mp-c">Cancelar</button>' +
    '<button type="button" class="mp-btn mp-btn-pri" id="mp-g">Guardar</button></div></div>';
  document.body.appendChild(mod);

  const ed = document.getElementById("prompt-editor"), cnt = document.getElementById("mp-cnt");
  const upd = () => { cnt.textContent = ed.value.length + " caracteres"; };
  const cerrar = () => { mod.classList.remove("abierto"); inp.focus(); };
  const guardar = () => { console.log("__GUARDAR_PROMPT__" + JSON.stringify(ed.value.trim())); cerrar(); };
  ed.addEventListener("input", upd);
  ed.addEventListener("keydown", (e) => { if (e.key === "Escape") cerrar(); else if ((e.ctrlKey || e.metaKey) && e.key === "Enter") guardar(); });
  document.getElementById("mp-x").addEventListener("click", cerrar);
  document.getElementById("mp-c").addEventListener("click", cerrar);
  document.getElementById("mp-g").addEventListener("click", guardar);
  window.abrirModalPrompt = (t) => { ed.value = t || ""; upd(); mod.classList.add("abierto"); ed.focus(); };

  const sync = (b) => { const t = (b.textContent || "").toLowerCase(); b.dataset.on = /\bon\b/.test(t) ? "true" : "false"; };
  window.organizarHUD = function () {
    document.head.appendChild(s);
    document.querySelectorAll("button").forEach((b) => {
      if (b.closest("#hud-top, #hud-bottom, #modal-prompt, #bandeja")) return;
      const t = (b.textContent || "").toLowerCase(), ti = (b.title || "").toLowerCase();
      if (b.id.includes("adj") || ti.includes("adjunt") || t.includes("📎")) { bot.appendChild(b); return; }
      if (b.id.includes("motor") || /copilot|codex|opencode|stockfish/.test(t)) { b.classList.add("hud-motor"); r1.insertBefore(b, r1.firstChild); return; }
      r2.appendChild(b); sync(b);
      if (!b._o) { b._o = new MutationObserver(() => sync(b)); b._o.observe(b, { childList: true, characterData: true, subtree: true }); }
    });
    const p = (el) => { const t = (el.textContent || "").toLowerCase(); return t.includes("activa") ? 1 : t.includes("voz") ? 2 : t.includes("mira") ? 3 : t.includes("olvidar") ? 4 : 5; };
    Array.from(r2.children).sort((a, b) => p(a) - p(b)).forEach((el) => r2.appendChild(el));
  };
  new MutationObserver(() => window.organizarHUD()).observe(document.body, { childList: true });
  window.hablar = function (t, ms) {
    setEstado("hablando"); mostrar(""); let i = 0;
    const d = ms > 0 ? Math.max(6, ms / Math.max(t.length, 1)) : Math.max(6, Math.min(35, 3500 / Math.max(t.length, 1)));
    (function paso() {
      if (i < t.length) { bubble.textContent += t[i++]; bubble.scrollTop = bubble.scrollHeight; timer = setTimeout(paso, d); }
      else { timer = setTimeout(() => { setEstado("reposo"); clearTimeout(ocultar); ocultar = setTimeout(() => bubble.classList.remove("visible"), Math.max(6000, t.length * 60)); }, 700); }
    })();
  };
})();"""

def leer_prompt(fb=""):
    try:
        with open(RUTA_PROMPT, "r", encoding="utf-8") as f:
            t = f.read()
            return t if t.strip() else fb
    except OSError:
        return fb

def abrir_modal(view, mostrar_fn, fb=""):
    mostrar_fn()
    view.page().runJavaScript("abrirModalPrompt(" + json.dumps(leer_prompt(fb)) + ")")

def guardar_desde_js(payload, fb="", avisar_fn=None):
    try: nuevo = json.loads(payload)
    except Exception: nuevo = payload
    final = (nuevo or "").strip() or fb
    try:
        os.makedirs(os.path.dirname(RUTA_PROMPT), exist_ok=True)
        tmp = RUTA_PROMPT + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f: f.write(final)
        plataforma.reemplazar_atomico(tmp, RUTA_PROMPT)
        if avisar_fn: avisar_fn("Prompt actualizado y activo.")
    except OSError as e:
        if avisar_fn: avisar_fn("Error al guardar prompt: " + str(e))

JS_HUD += r"""
(function () {
  const st = document.createElement("style");
  st.textContent = "html,body,#hud-top{cursor:grab}html:active,body:active,#hud-top:active{cursor:grabbing}.bubble,input,textarea{cursor:auto}button,select{cursor:pointer}";
  document.head.appendChild(st);

  let p0 = null, movido = false;
  const esUI = (el) => el && el.closest("button,select,input,textarea,.bubble,#modal-prompt");

  document.addEventListener("mousedown", (e) => {
    if (e.button !== 0 || esUI(e.target)) return;
    p0 = { x: e.clientX, y: e.clientY };
    movido = false;
    if (e.target.closest("#hud-top")) {
      movido = true;
      console.log("__MOVER__");
    }
  }, true);

  document.addEventListener("mousemove", (e) => {
    if (!p0 || movido || (e.buttons & 1) === 0) return;
    if (Math.hypot(e.clientX - p0.x, e.clientY - p0.y) > 4) {
      movido = true;
      console.log("__MOVER__");
    }
  }, true);

  window.addEventListener("mouseup", () => { p0 = null; movido = false; }, true);
})();
"""


def _registrar_desde_chat(r_json, texto, radicado):
    import re
    import gestion_radicados as g
    with g.bloqueo_radicados(r_json) as ruta_segura:
        try:
            with open(ruta_segura, encoding="utf-8") as f_in:
                datos = json.load(f_in)
        except Exception:
            datos = {"fecha_inicio_global": __import__("datetime").datetime.now().strftime("%Y-%m-%d"), "procesos": []}
        if any(p.get("radicado") == radicado for p in datos.get("procesos", [])):
            return False
        limpio = re.sub(r"\b\d{23}\b", "", texto)
        limpio = re.sub(r"(?i)\b(agrega|añade|registra|vigila|hazle|haz|seguimiento|al|a|la|el|proceso|radicado|de|con|desde|hoy|por favor)\b", " ", limpio)
        nombre = " ".join(limpio.split()).strip(" .,:;-").upper() or f"PROCESO {radicado[-6:]}"
        hoy = __import__("datetime").datetime.now().strftime("%Y-%m-%d")
        desde_ini = hoy
        try:
            import calendario_judicial as _cj
            desde_ini = _cj.sumar_dias_habiles(hoy, -35, incluir_vacancia=True).isoformat()
        except Exception:
            pass
        datos.setdefault("procesos", []).append({
            "nombre": nombre, "radicado": radicado, "despacho": "",
            "desde": desde_ini, "ultima_revision": "", "novedades": []
        })
        g.guardar_db(datos, ruta=ruta_segura, _ya_bloqueado=True)
        return True

def contexto_rama(texto="", permitir_memorial=True):
    import re, sys
    import subprocess_compat as subprocess
    base_dir = os.path.dirname(os.path.abspath(__file__))
    r_json = os.path.join(base_dir, "radicados.json")
    t = (texto or "").lower()

    m_rad = re.search(r"\b(\d{23})\b", texto or "")
    alta_kws = ("agrega", "añade", "registra", "vigila", "hazle seguimiento", "haz seguimiento")
    agregado = _registrar_desde_chat(r_json, texto, m_rad.group(1)) if (m_rad and any(k in t for k in alta_kws)) else False

    if not os.path.exists(r_json):
        return ""
    try:
        with open(r_json, encoding="utf-8") as f:
            datos = json.load(f)
    except Exception:
        return ""
    procesos = datos.get("procesos", [])
    if not procesos:
        return ""

    claves = ("radicado", "rama", "publicacion", "publicación", "proceso", "procesos", "juzgado", "informe", "seguimiento", "estado", "traslado", "notificacion", "notificación", "auto", "pdf", "documento", "termino", "término", "terminos", "términos", "plazo", "vencimiento", "vence", "habil", "hábil", "habiles", "hábiles", "memorial", "impulso", "sustitucion", "sustitución", "renuncia", "subsanacion", "subsanación", "reposicion", "reposición", "perfil abogado", "cpnu", "actuacion", "actuación", "actuaciones", "ultimas", "últimas", "como van", "cómo van")
    nombres = [p.get("nombre", "").lower() for p in procesos if p.get("nombre")]
    tokens_nom = [w for n in nombres for w in n.split() if len(w) >= 4]
    es_tema = agregado or any(c in t for c in claves) or any(w in t for w in tokens_nom)
    if not es_tema:
        return ""

    descarga_kws = ("descarga", "descargar", "baja", "bajar", "descárgame", "descargame", "bájame", "bajame", "obtener pdf")
    resumen_doc_kws = ("resumen", "resume", "resúmelo", "resumelo", "resúmeme", "resumeme", "qué dice", "que dice", "contenido", "lee el", "lee la")
    pide_doc = any(d in t for d in descarga_kws) or (any(r in t for r in resumen_doc_kws) and any(x in t for x in ("documento", "pdf", "notificacion", "notificación", "estado", "auto", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre", "enero", "febrero", "marzo", "abril")))

    bloque_doc = ""
    if pide_doc:
        try:
            out = subprocess.check_output([sys.executable, os.path.join(base_dir, "descargar_rama.py"), texto], timeout=320, text=True, **subprocess.kwargs_subproceso_oculto())
            bloque_doc = "\n[RESULTADO DE DESCARGA Y LECTURA DE DOCUMENTO JUDICIAL (~/Documentos/Asistente/Descargas_Rama/):\n" + out.strip() + "\nInstrucción estricta: NO abras navegadores ni uses el campo 'enlace' de radicados.json (caduca). Si ok es true, indica la ruta exacta en ~/Documentos/Asistente/Descargas_Rama/ donde quedó guardado el PDF y resume la decisión. Si ok es false, informa exactamente el campo 'mensaje' sin inventar ni abrir Chromium.]\n"
        except Exception as e:
            bloque_doc = f"\n[ERROR AL DESCARGAR DOCUMENTO JUDICIAL: {e}]\n"

    acciones = ("en vivo", "forzar", "consulta el portal", "revisa el portal", "publicaciones procesales")
    es_pregunta_o_memorial = (
        re.match(r"^(?:por\s+qu[eé]|y\s+por\s+qu[eé]|c[oó]mo\s+as[ií]|qu[eé]\s+significa)\b", t.strip())
        or any(k in t for k in ("memorial", "audita", "auditar", "impulso", "demanda"))
    )
    if not pide_doc and not es_pregunta_o_memorial and (agregado or any(a in t for a in acciones)):
        env = dict(os.environ, AVATAR_SIN_AVISO="1", AGENTMEMORY_NO_AUTOSTART="1")
        subprocess.run([sys.executable, os.path.join(base_dir, "revisar_rama.py")], env=env, timeout=320, check=False, **subprocess.kwargs_subproceso_oculto())
        try:
            with open(r_json, encoding="utf-8") as f:
                datos = json.load(f)
        except Exception:
            pass

    resumen_procs = []
    for p in procesos:
        vis_p = [it for it in (p.get("ultimas_publicaciones_visibles") or []) if isinstance(it, dict)]
        pubs_p = [it for it in ((p.get("novedades") or []) + (p.get("historial_portal") or [])) if isinstance(it, dict)]
        ult_pub_lista = vis_p if vis_p else pubs_p
        ult_p = "; ".join(
            f"{(it.get('fecha_iso') or it.get('fecha_publicacion') or 's/f')}: {str(it.get('titulo') or '')[:70]}"
            for it in ult_pub_lista[:2]
        )
        rad_p = str(p.get("radicado") or "").strip()
        detalle_est = str(p.get("detalle_estado") or "").strip()
        est_portal = str(p.get("estado_consulta") or "pendiente").strip()
        ult_cpnu = p.get("ultima_actuacion_cpnu") if isinstance(p.get("ultima_actuacion_cpnu"), dict) else {}
        est_cpnu = str(p.get("estado_cpnu") or ult_cpnu.get("estado_consulta") or "").strip()
        cpnu_err = str(p.get("cpnu_error") or ult_cpnu.get("error") or "").strip()
        txt_cpnu = ""
        if ult_cpnu.get("actuacion") or ult_cpnu.get("fecha_actuacion"):
            anot_c = str(ult_cpnu.get("anotacion") or "").strip()[:120]
            txt_cpnu = (
                f"{ult_cpnu.get('fecha_actuacion') or 's/f'}: {str(ult_cpnu.get('actuacion') or '')[:80]}"
                + (f" ({anot_c})" if anot_c else "")
            )
        extra_alerta = ""
        extra_carp = ""
        try:
            import terminos_rama as _tr
            est_p = _tr.estado_alerta_y_carpeta_proceso(rad_p, crear_carpeta=False)
            al_p = est_p.get("alertas_terminos") or []
            if al_p:
                sem0 = al_p[0].get("semaforo_detalle") or {}
                extra_alerta = f" | alerta=[{sem0.get('etiqueta_corta', al_p[0].get('semaforo', '')).upper()}] {al_p[0].get('fecha_vencimiento', '')}"
            carp_p = est_p.get("carpeta_probatoria") or {}
            if carp_p.get("ruta"):
                extra_carp = f" | carpeta={carp_p['ruta']} ({carp_p.get('total_documentos', 0)} doc(s))"
        except Exception:
            pass
        partes_linea = [
            f"- {p.get('nombre', 'SIN NOMBRE')} | {rad_p} | {p.get('despacho', '')}",
            f"Publicaciones={est_portal}" + (f" ({detalle_est[:140]})" if detalle_est else ""),
            f"rev={p.get('ultima_revision', 'n/a')}",
        ]
        if ult_p:
            partes_linea.append(f"ult_publicaciones_visibles: {ult_p}")
        if txt_cpnu:
            suf_err_c = f" [ERROR CPNU: {cpnu_err[:90]}]" if cpnu_err else ""
            partes_linea.append(f"CPNU={est_cpnu or 'ok'}: {txt_cpnu}{suf_err_c}")
        elif est_cpnu or cpnu_err:
            partes_linea.append(f"CPNU={est_cpnu or 'sin_datos'}" + (f" ({cpnu_err[:100]})" if cpnu_err else ""))
        resumen_procs.append(" | ".join(partes_linea) + extra_alerta + extra_carp)
    bloque = "\n[DATOS DE VIGILANCIA JUDICIAL (resumen radicados.json):\n" + "\n".join(resumen_procs) + "\n]\n"
    bloque_excel = _bloque_excels_rama(1400)
    mem_kws = ("memorial", "impulso procesal", "solicitud de impulso", "sustitucion de poder", "sustitución de poder", "renuncia a poder", "acceso al expediente", "expediente digital", "subsanacion", "subsanación", "recurso de reposicion", "recurso de reposición", "configura mis datos", "mis datos de abogado", "perfil abogado")
    bloque_mem = ""
    if permitir_memorial and (any(k in t for k in mem_kws) or (("redacta" in t or "elabora" in t or "genera" in t or "haz" in t or "crea" in t or "prepara" in t) and any(x in t for x in ("solicitud", "escrito", "oficio", "requerimiento", "proceso", "juzgado", "memorial", "impulso")))):
        try:
            out_m = subprocess.check_output([sys.executable, os.path.join(base_dir, "generar_memorial.py"), texto], timeout=25, text=True, **subprocess.kwargs_subproceso_oculto())
            bloque_mem = "\n[GENERADOR AUTOMÁTICO DE MEMORIALES DOCX (~/Documentos/Asistente/Memoriales/):\n" + out_m.strip() + "\nInstrucción: PROHIBIDO crear otro archivo .docx o usar plantillas propias; el documento oficial con membrete de la Universidad de San Buenaventura ya fue creado en archivo_docx. Entrega únicamente la ruta exacta de archivo_docx y un breve resumen natural sin escribir encabezados como 'Respuesta al usuario'. Si el firmante aún no tiene cédula/T.P./correo configurados, recuérdale que puede guardarlos diciéndote sus datos una sola vez.]\n"
        except Exception as e:
            bloque_mem = f"\n[ERROR GENERANDO MEMORIAL: {e}]\n"
    # Priorizar documento descargado / memorial antes del resumen de vigilancia para nunca truncar PDFs judiciales
    contexto = bloque_doc + bloque_mem + bloque + "\n" + bloque_excel
    limite = 8000 if (bloque_doc or bloque_mem) else max(3200, MAX_CONTEXTO_RAMA)
    if len(contexto) > limite:
        marcador = "\n[CONTEXTO RAMA RECORTADO]\n"
        contexto = contexto[:limite - len(marcador)] + marcador
    return contexto
