import persistencia_json
import plataforma
import http.server, json, os, re, shutil, signal, socketserver, sys, tempfile, threading, time, unicodedata
import subprocess_compat as subprocess
from datetime import date, datetime

import glob as _glob_venv, os as _os_venv, sys as _sys_venv
for _sp_v in _glob_venv.glob(_os_venv.path.join(_os_venv.path.dirname(_os_venv.path.abspath(__file__)), "venv/lib/python*/site-packages")):
    if _sp_v not in _sys_venv.path:
        _sys_venv.path.append(_sp_v)
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_JSON = os.path.join(BASE, "radicados.json")
RUTA_PERFIL = os.path.join(BASE, "perfil_abogado.json")
RUTA_PLANTILLA = os.path.join(BASE, "plantilla_usb.docx")
RUTA_ESTADO = os.path.join(BASE, "estado_copiloto.json")
RUTA_PID = os.path.join(BASE, ".copiloto_vivo.pid")
RUTA_COLA_COPILOTO = os.path.join(BASE, "cola_copiloto.txt")
CARPETA_AUDIENCIAS = os.path.expanduser("~/Documentos/Asistente/Audiencias")
CARPETA_DEBATES = os.path.expanduser("~/Documentos/Asistente/Debates")
PYTHON_VOZ = plataforma.python_app()

HTML_LIVE_DOC = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<title>Copiloto Multiespecialidad en Vivo</title>
<style>
  body { font-family: 'Segoe UI', Arial, sans-serif; background: #0f172a; color: #e2e8f0; margin: 0; padding: 24px; }
  .hoja { max-width: 980px; margin: 0 auto; background: #1e293b; border: 1px solid #334155; border-radius: 10px; padding: 28px 34px; box-shadow: 0 10px 30px rgba(0,0,0,0.45); }
  .header { border-bottom: 2px solid #f59e0b; padding-bottom: 14px; margin-bottom: 20px; display: flex; justify-content: space-between; align-items: center; gap: 12px; }
  .titulo { font-size: 18px; font-weight: 700; color: #f8fafc; }
  .sub { font-size: 13px; color: #94a3b8; margin-top: 4px; }
  .badges { display: flex; gap: 8px; align-items: center; }
  .esp { background: #1d4ed8; color: #fff; font-weight: 700; font-size: 11px; padding: 6px 10px; border-radius: 6px; text-transform: uppercase; }
  .badge { background: #dc2626; color: #fff; font-weight: 700; font-size: 12px; padding: 6px 12px; border-radius: 20px; letter-spacing: 0.5px; }
  .badge.off { background: #475569; }
  .entrada { background: #0f172a; border-left: 4px solid #38bdf8; border-radius: 6px; padding: 16px 18px; margin-bottom: 16px; }
  .hora { font-size: 12px; color: #94a3b8; margin-bottom: 6px; font-weight: 600; }
  .interlocutor { font-size: 15px; color: #cbd5e1; margin-bottom: 12px; line-height: 1.5; }
  .interlocutor strong { color: #38bdf8; }
  .guion { background: #172554; border: 1px solid #2563eb; border-radius: 6px; padding: 14px 16px; margin-bottom: 8px; }
  .guion-tit { font-size: 12px; font-weight: 700; color: #fbbf24; text-transform: uppercase; margin-bottom: 6px; }
  .guion-txt { font-size: 16px; font-weight: 600; color: #ffffff; line-height: 1.5; white-space: pre-wrap; }
  .nota { font-size: 13px; color: #34d399; margin-top: 6px; }
  .vacio { text-align: center; color: #64748b; padding: 44px 0; font-size: 15px; }
</style>
</head>
<body>
<div class="hoja">
  <div class="header">
    <div>
      <div class="titulo" id="caso">COPILOTO EN VIVO</div>
      <div class="sub" id="meta">Iniciando escucha...</div>
    </div>
    <div class="badges">
      <span class="esp" id="esp">ESPECIALIDAD</span>
      <span class="badge" id="estado">● EN VIVO</span>
    </div>
  </div>
  <div id="contenido"><div class="vacio">Escuchando intervención en sala o debate...</div></div>
</div>
<script>
async function actualizar() {
  try {
    const r = await fetch('/estado?t=' + Date.now());
    const d = await r.json();
    document.getElementById('caso').textContent = (d.caso || 'SESIÓN EN VIVO');
    document.getElementById('esp').textContent = (d.especialidad || 'GENERAL');
    document.getElementById('meta').textContent = 'Audio: ' + (d.fuente || 'Sistema') + ' | Intervenciones: ' + (d.intervenciones ? d.intervenciones.length : 0);
    const b = document.getElementById('estado');
    if (d.activo) { b.textContent = '● ESCUCHANDO EN VIVO'; b.className = 'badge'; }
    else { b.textContent = 'FINALIZADO'; b.className = 'badge off'; }

    const cont = document.getElementById('contenido');
    if (!d.intervenciones || d.intervenciones.length === 0) return;

    cont.innerHTML = d.intervenciones.slice().reverse().map(it => {
      const resp = (it.posibles_respuestas && it.posibles_respuestas.length)
        ? it.posibles_respuestas.map(r => `<div class="guion-txt" style="margin-bottom:6px;">• ${r}</div>`).join('')
        : `<div class="guion-txt">${it.que_decir || ''}</div>`;
      return `
      <div class="entrada">
        <div class="hora">[${it.hora}] — ${it.actor_display || 'Sala'} · ${it.diagnostico || ''}</div>
        <div class="interlocutor"><strong>Se escuchó:</strong> "${it.texto_escuchado || ''}"</div>
        ${it.analisis_argumento ? `<div class="nota" style="color:#fbbf24;margin-bottom:10px;">🔎 <strong>Análisis del argumento:</strong> ${it.analisis_argumento}</div>` : ''}
        <div class="guion">
          <div class="guion-tit">💬 Posibles respuestas / Guion para usar ahora:</div>
          ${resp}
        </div>
        ${it.nota_clave ? `<div class="nota">📌 Apunte estratégico: ${it.nota_clave}</div>` : ''}
      </div>
    `;
    }).join('');
  } catch (e) {}
}
setInterval(actualizar, 1100);
actualizar();
</script>
</body>
</html>
"""

def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

def _cargar_estado():
    datos, _ = persistencia_json.leer_json_seguro(
        RUTA_ESTADO,
        lambda: {"activo": False, "especialidad": "juridico", "intervenciones": []},
        tipo_esperado=dict,
        respaldar_corrupto=True,
    )
    return datos

def _escribir_estado_atomico(data):
    persistencia_json.escribir_json_atomico(RUTA_ESTADO, data, usar_lock=True)

def _guardar_estado(data):
    _escribir_estado_atomico(data)
    if data.get('activo'):
        actualizar_word_copiloto(data, abrir=False)


def _detectar_especialidad(texto):
    t = _norm(texto)
    if any(k in t for k in (
        "debate", "debater", "mocion", "moción", "bancada", "gobierno",
        "oposicion", "oposición", "parlamentario", "orador", "refutacion", "refutación",
    )):
        return "debate"
    return "juridico"



def _buscar_contexto(texto, especialidad):
    t = _norm(texto)
    if especialidad == "juridico" and os.path.exists(RUTA_JSON):
        try:
            datos_rad, _ = persistencia_json.leer_json_seguro(
                RUTA_JSON, dict, tipo_esperado=dict, respaldar_corrupto=False
            )
            procesos = datos_rad.get("procesos", [])
            for p in procesos:
                nom = _norm(p.get("nombre", ""))
                tokens = [w for w in nom.split() if len(w) >= 3]
                if tokens and sum(1 for w in tokens if w in t) >= 1:
                    return (
                        f"AUDIENCIA: {p.get('nombre', '').upper()} (Rad. {p.get('radicado', 'N/A')})",
                        f"Cliente representado: {p.get('nombre')}. Despacho: {p.get('despacho')}. Radicado: {p.get('radicado')}.",
                    )
        except Exception:
            pass

    tema = re.sub(
        r"^(?:por\s+favor\s+)?(?:activa|inicia|abre|pon)\s+(?:el\s+)?(?:copiloto|modo\s+debate|asistente\s+en\s+vivo)\s*"
        r"(?:en\s+modo\s+(?:debate|juridico|jurídico|general|libre)\s*)?(?:en\s+vivo\s*)?"
        r"(?:para|sobre|de|por\s+microfono|por\s+micrófono)?\s*",
        "",
        texto.strip(),
        flags=re.I,
    ).strip(" .:-")

    if tema:
        prefijo = "DEBATE EN VIVO" if especialidad == "debate" else ("AUDIENCIA EN VIVO" if especialidad == "juridico" else "SESIÓN EN VIVO")
        return f"{prefijo}: {tema.upper()}", tema

    if especialidad == "debate":
        return "DEBATE Y ARGUMENTACIÓN LÓGICA EN VIVO", "Debate libre y análisis de argumentos"
    if especialidad == "general":
        return "ASISTENTE DE RESPUESTA EN VIVO", "Conversación y análisis general"
    return "AUDIENCIA JUDICIAL EN VIVO", "Diligencia oral bajo el Código General del Proceso"

def _formatear_respuesta_chat(item, num_intervencion, modo_origen="manual"):
    """Formatea análisis del argumento y posibles respuestas/preguntas para el chat del Avatar."""
    actor_disp = item.get("actor_display") or "Sala"
    hora = item.get("hora", "")
    escuchado = (item.get("texto_escuchado") or "").strip()
    analisis = (item.get("analisis_argumento") or item.get("diagnostico") or "").strip()
    opciones = [str(x).strip() for x in (item.get("posibles_respuestas") or []) if str(x).strip()]
    que_decir = (item.get("que_decir") or "").strip()
    nota = (item.get("nota_clave") or "").strip()

    encabezado = (
        f"🎧 Escucha en vivo ({actor_disp}) · #{num_intervencion} ({hora})"
        if modo_origen == "vivo"
        else f"⚖️ Copiloto ({actor_disp}) · #{num_intervencion} ({hora})"
    )
    lineas = [encabezado]
    if escuchado:
        prev = escuchado if len(escuchado) <= 180 else (escuchado[:177] + "…")
        lineas.append(f"• Escuchado: «{prev}»")
    if analisis:
        lineas.append(f"\n🔎 Análisis del argumento:\n{analisis}")

    if opciones:
        lineas.append("\n💬 Posibles respuestas / preguntas:")
        for idx, op in enumerate(opciones, 1):
            op_limpia = re.sub(r"^(?:Opci[oó]n\s*\d+\s*[:.-]?|\d+[.)]\s*)", "", op, flags=re.I).strip()
            lineas.append(f"{idx}. {op_limpia}")
    elif que_decir:
        lineas.append(f"\n💬 Qué decir / preguntar:\n{que_decir}")

    if nota:
        lineas.append(f"\n📌 Apunte clave: {nota}")
    return "\n".join(lineas)


def _publicar_en_chat_avatar(item, num_intervencion):
    """Envía el análisis en vivo al globo/chat de Avatar de forma atómica (sin voz)."""
    try:
        msg = _formatear_respuesta_chat(item, num_intervencion, modo_origen="vivo")
        tmp = f"{RUTA_COLA_COPILOTO}.tmp.{os.getpid()}.{threading.get_ident()}"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(msg)
        plataforma.reemplazar_atomico(tmp, RUTA_COLA_COPILOTO)
    except Exception:
        pass


def analizar_intervencion(dicho, especialidad, contexto="", previas=None, modo_turno="instruccion", actor="usuario", pide_preguntas=False):
    """Genera primero análisis del argumento y luego posibles respuestas o preguntas en JURIDICO, DEBATE o GENERAL."""
    dicho_limpio = (dicho or "").strip()
    actor_low = (actor or "").lower()
    esp_low = (especialidad or "juridico").lower()
    tipo_salida = "PREGUNTAS INCISIVAS" if (pide_preguntas or actor_low in ("testigo", "declarante", "perito")) else "POSIBLES RESPUESTAS / RÉPLICAS"

    if esp_low == "debate":
        if modo_turno == "sala":
            if actor_low in ("juez", "jueza", "jueces", "jurado", "adjudicador", "adjudicadores", "panel"):
                prompt_dirigido = (
                    f"EVENTO EN DEBATE — EL JUEZ / PANEL DE JUECES INDICÓ: «{dicho_limpio}». "
                    f"Moción / Contexto del debate: {contexto}. "
                    f"Analiza primero qué criterio o duda plantea el panel y entrega {tipo_salida} (2 o 3 opciones concretas iniciando con 'Señores jueces, ...') para responder y reencuadrar la carga de la prueba."
                )
            elif "debater 1" in actor_low or "orador 1" in actor_low or "primer debater" in actor_low:
                prompt_dirigido = (
                    f"EVENTO EN DEBATE — DEBATER 1 ARGUMENTÓ: «{dicho_limpio}». "
                    f"Moción / Contexto del debate: {contexto}. "
                    f"Analiza primero la tesis, premisas ocultas y falacias del Debater 1 y entrega {tipo_salida} (2 o 3 opciones de refutación oral listas para leer al panel)."
                )
            elif "debater 2" in actor_low or "orador 2" in actor_low or "segundo debater" in actor_low:
                prompt_dirigido = (
                    f"EVENTO EN DEBATE — DEBATER 2 ARGUMENTÓ: «{dicho_limpio}». "
                    f"Moción / Contexto del debate: {contexto}. "
                    f"Analiza primero sus extensiones e impactos frente a los nuestros y entrega {tipo_salida} (2 o 3 opciones de choque comparativo listas para leer)."
                )
            else:
                prompt_dirigido = (
                    f"EVENTO EN DEBATE — INTERVENCIÓN CONTRARIA ({actor_low.upper()}): «{dicho_limpio}». "
                    f"Moción / Contexto del debate: {contexto}. "
                    f"Analiza primero el argumento (premisa, falacia o vacío probatorio) y entrega {tipo_salida} (2 o 3 opciones listas para refutar en voz alta)."
                )
        else:
            prompt_dirigido = (
                f"SOLICITUD DIRECTA DEL DEBATIENTE USUARIO: «{dicho_limpio}». "
                f"Moción / Contexto del debate: {contexto}. "
                f"Cumple exactamente lo pedido: analiza primero el punto y entrega 2 o 3 opciones concretas en 'posibles_respuestas' (si pide POI o preguntas, entrega preguntas cortas y letales; si pide refutación o discurso, guiones listos para leer). NO rebatas al usuario."
            )
    else:
        if modo_turno == "sala":
            if pide_preguntas or actor_low in ("testigo", "declarante", "perito"):
                prompt_dirigido = (
                    f"EVENTO EN AUDIENCIA — {actor_low.upper()} MANIFESTÓ: «{dicho_limpio}». "
                    f"Contexto del caso: {contexto}. "
                    f"Analiza primero la declaración/punto (inconsistencias, testigo de oídas, razón de ciencia o vacío fáctico) "
                    f"y entrega en 'posibles_respuestas' 3 preguntas concretas, incisivas y no sugestivas listas para contrainterrogar o contradecir."
                )
            elif actor_low in ("juez", "jueza", "jueces", "despacho"):
                prompt_dirigido = (
                    f"EVENTO EN AUDIENCIA — EL DESPACHO / JUEZ MANIFESTÓ: «{dicho_limpio}». "
                    f"Contexto del caso: {contexto}. "
                    f"Analiza primero el alcance jurídico de la decisión o requerimiento del Juez y entrega en 'posibles_respuestas' 2 o 3 respuestas orales listas para pronunciar en estrados (iniciando con 'Señor Juez, ...': ej. opción 1 recurso de reposición y en subsidio apelación Art. 318/322 CGP si niega/afecta derechos, y opción 2 aclaración o respuesta procesal)."
                )
            else:
                prompt_dirigido = (
                    f"EVENTO EN AUDIENCIA — {actor_low.upper()} ARGUMENTÓ: «{dicho_limpio}». "
                    f"Contexto del caso: {contexto}. "
                    f"Analiza primero las premisas, debilidades probatorias o jurídicas de lo argumentado y entrega en 'posibles_respuestas' 2 o 3 opciones de réplica oral formal dirigidas al Juez (iniciando con 'Señor Juez, ...'), listas para leer en estrados."
                )
        else:
            prompt_dirigido = (
                f"SOLICITUD DIRECTA DEL ABOGADO USUARIO: «{dicho_limpio}». "
                f"Contexto del caso: {contexto}. "
                f"Cumple exactamente lo que pide el usuario: analiza primero el punto jurídico/fáctico y entrega en 'posibles_respuestas' 2 o 3 opciones concretas (preguntas si pide preguntas, o guiones orales si pide réplica/alegato/objeción). NO rebatas al usuario."
            )

    res = _analizar_intervencion_base(prompt_dirigido, esp_low, contexto, previas)
    qd = (res.get("que_decir") or "").strip()

    if modo_turno == "sala" and not pide_preguntas and actor_low not in ("testigo", "declarante", "perito") and qd.startswith("¿") and len(qd) < 180:
        if esp_low == "debate":
            res["que_decir"] = (
                f"Señores jueces, la afirmación sobre que {dicho_limpio.rstrip('.')} parte de una premisa no demostrada "
                f"y omite el impacto real que hemos acreditado en el debate. Incluso concediendo ese punto en el mejor "
                f"escenario para la contraparte, nuestro argumento prevalece por alcance y probabilidad sobre la moción."
            )
        else:
            res["que_decir"] = (
                f"Señor Juez, me opongo respetuosamente a lo manifestado respecto a que {dicho_limpio.rstrip('.')}. "
                f"Dicha postura carece de sustento probatorio suficiente en el expediente y desconoce las normas aplicables "
                f"al caso. Solicito al Despacho valorar en conjunto el acervo probatorio y resolver conforme a derecho."
            )
        if not res.get("posibles_respuestas"):
            res["posibles_respuestas"] = [res["que_decir"]]
    return res



def _analizar_intervencion_base(texto_escuchado, especialidad, contexto, historial_previo):
    sys.path.insert(0, BASE)
    import motor

    if especialidad == "debate":
        sys_prompt = (
            "Eres un campeón de debate competitivo, lógica formal, análisis crítico y cultura general.\n"
            "Estás asistiendo en vivo a un debatiente.\n"
            "Primero analiza el argumento o intervención y luego entrega 2 o 3 posibles respuestas/preguntas listas para usar.\n"
            "Devuelve ÚNICAMENTE un JSON válido:\n"
            "{\n"
            '  "analisis_argumento": "Análisis claro en 2 frases: tesis que sostiene, premisa oculta o falacia lógica y por qué es vulnerable.",\n'
            '  "diagnostico": "Etiqueta táctica breve (ej. Falsa Dicotomía / Carga de la prueba / Punto de choque)",\n'
            '  "posibles_respuestas": [\n'
            '    "Opción 1 (Refutación directa): ...",\n'
            '    "Opción 2 (Reencuadre o pregunta/POI): ..."\n'
            '  ],\n'
            '  "que_decir": "Guion principal recomendado listo para leer en voz alta (2 a 4 frases).",\n'
            '  "nota_clave": "Punto de cierre o impacto para adjudicación."\n'
            "}\n"
            "No uses corchetes ni explicaciones fuera del JSON."
        )
    elif especialidad == "general":
        sys_prompt = (
            "Eres un copiloto conversacional rápido, agudo y claro.\n"
            "Primero analiza brevemente lo dicho y luego propón 2 posibles respuestas.\n"
            "Devuelve ÚNICAMENTE un JSON válido:\n"
            "{\n"
            '  "analisis_argumento": "Idea central, intención y punto clave a responder.",\n'
            '  "diagnostico": "Resumen táctico breve",\n'
            '  "posibles_respuestas": ["Opción 1: ...", "Opción 2: ..."],\n'
            '  "que_decir": "Respuesta principal recomendada (2 a 3 frases).",\n'
            '  "nota_clave": "Dato complementario útil."\n'
            "}\n"
            "Devuelve solo el JSON."
        )
    else:
        sys_prompt = (
            "Eres un abogado litigante experto en oralidad procesal colombiana (Código General del Proceso – Ley 1564 de 2012).\n"
            "Estás asistiendo en vivo al apoderado en audiencia.\n"
            "Primero analiza el argumento, decisión o declaración; luego entrega 2 o 3 posibles respuestas o preguntas listas para decir en estrados.\n"
            "Devuelve ÚNICAMENTE un JSON válido:\n"
            "{\n"
            '  "analisis_argumento": "Análisis jurídico/probatorio en 2 frases: qué sostiene o decide, qué debilidad, contradicción o agravio procesal presenta y qué conviene hacer.",\n'
            '  "diagnostico": "Ej. Decisión impugnable (Arts. 318/322 CGP) / Testigo de oídas / Carga probatoria",\n'
            '  "posibles_respuestas": [\n'
            '    "Opción 1 (Principal): ...",\n'
            '    "Opción 2 (Alternativa / Pregunta / Recurso): ..."\n'
            '  ],\n'
            '  "que_decir": "Guion principal recomendado listo para leer en voz alta ante el Juez o testigo.",\n'
            '  "nota_clave": "Fundamento normativo (artículos CGP / C.P.) o apunte para alegatos."\n'
            "}\n"
            "Sin corchetes ni texto fuera del JSON."
        )

    prev = "\n".join(
        f"- Dijo: {x['texto_escuchado']} -> Respuesta usada: {x['que_decir']}"
        for x in (historial_previo or [])[-3:]
    ) or "Inicio de sesión"

    ctx_integral = ""
    try:
        import aprendizaje_autonomo
        ctx_integral = aprendizaje_autonomo.contexto_integral(f"{contexto} {texto_escuchado}", modo="copiloto", limite_chars=900)
    except Exception:
        pass

    usr_prompt = (
        (ctx_integral if ctx_integral else "")
        + f"Especialidad activa: {especialidad}\n"
        + f"Tema / Contexto: {contexto}\n"
        + f"Historial reciente:\n{prev}\n"
        + f"Intervención recién escuchada: \"{texto_escuchado}\"\n"
        + "Devuelve solo el JSON."
    )

    try:
        r = motor.ejecutar(usr_prompt, [], sys_prompt)
        out = (getattr(r, "stdout", "") or "").strip()
        m = re.search(r"\{[\s\S]*\}", out)
        if m:
            data = json.loads(m.group(0))
            opciones = [str(x).strip() for x in (data.get("posibles_respuestas") or []) if str(x).strip()]
            qd_val = str(data.get("que_decir") or (opciones[0] if opciones else "")).strip()
            if qd_val:
                if not opciones:
                    opciones = [qd_val]
                return {
                    "analisis_argumento": str(data.get("analisis_argumento") or data.get("diagnostico") or "").strip(),
                    "diagnostico": str(data.get("diagnostico") or "Análisis en vivo").strip(),
                    "posibles_respuestas": opciones[:3],
                    "que_decir": qd_val,
                    "nota_clave": str(data.get("nota_clave") or "").strip(),
                }
    except Exception:
        pass

    if especialidad == "debate":
        qd_fb = "Tu conclusión parte de una premisa que aún no has demostrado. Si comparamos las hazañas verificables y las reglas internas, el argumento cae en una falsa equivalencia."
        return {
            "analisis_argumento": "La intervención da por probada una premisa controvertida y omite comparar el impacto bajo la carga de la prueba.",
            "diagnostico": "Generalización apresurada / Carga de la prueba",
            "posibles_respuestas": [
                f"Opción 1 (Refutación): {qd_fb}",
                "Opción 2 (Pregunta / POI): ¿Qué evidencia verificable dentro de este debate demuestra ese nexo causal por encima de nuestra explicación alternativa?",
            ],
            "que_decir": qd_fb,
            "nota_clave": "Exige evidencia concreta antes de conceder el punto.",
        }

    t_low = _norm(texto_escuchado)
    if any(k in t_low for k in ("juez", "despacho", "niega", "rechaza", "auto", "resuelve", "decreta", "improcedente")):
        qd_j = "Señor Juez, con el debido respeto interpongo recurso de reposición y en subsidio el de apelación contra la decisión proferida, toda vez que compromete el derecho de defensa y contradicción (Art. 29 C.P.). Solicito revocarla y acceder a lo pedido."
        return {
            "analisis_argumento": "El Despacho adoptó una determinación desfavorable susceptible de impugnación inmediata en estrados para no dejar precluir el término.",
            "diagnostico": "Decisión judicial — Recurso en estrados (Arts. 318 y 322 CGP)",
            "posibles_respuestas": [
                f"Opción 1 (Recurso en estrados): {qd_j}",
                "Opción 2 (Aclaración/Complementación): Señor Juez, respetuosamente solicito precisar el fundamento probatorio de la negativa a efectos de ejercer adecuadamente la contradicción.",
            ],
            "que_decir": qd_j,
            "nota_clave": "Sustentar brevemente el agravio concreto antes de cerrar intervención (Arts. 318 y 322 CGP).",
        }

    qd_g = "Señor Juez, me opongo a lo manifestado por la contraparte porque carece de respaldo probatorio suficiente en el expediente y solicita tener en cuenta los hechos debidamente acreditados."
    return {
        "analisis_argumento": "Afirmación de parte o de testigo que requiere contraste probatorio inmediato y control sobre la fuente de conocimiento.",
        "diagnostico": "Réplica / Control probatorio (Arts. 167 y 221 CGP)",
        "posibles_respuestas": [
            f"Opción 1 (Réplica al Juez): {qd_g}",
            "Opción 2 (Pregunta de control): ¿Le consta de manera directa y personal ese hecho, o solo por comentarios de terceros?",
        ],
        "que_decir": qd_g,
        "nota_clave": "Verificar carga de la prueba (Art. 167 CGP) y razón de ciencia del testigo (Art. 221 num. 3 CGP).",
    }

def _fuente_audio_pulse(modo):
    if modo == "microfono":
        return "default"
    if not sys.platform.startswith("linux"):
        print(
            "[copiloto_audiencia] Captura de audio del sistema vía PulseAudio exclusiva de Linux; "
            "se usa entrada predeterminada.",
            flush=True,
        )
        return "default"
    try:
        sink = subprocess.check_output(["pactl", "get-default-sink"], text=True, timeout=3).strip()
        if sink:
            return f"{sink}.monitor"
    except Exception:
        pass
    return "default"

def _inicializar_stt():
    try:
        from faster_whisper import WhisperModel
        modelo = WhisperModel("base", device="cpu", compute_type="int8")
        return ("faster_whisper", modelo)
    except Exception:
        pass
    try:
        import whisper
        modelo = whisper.load_model("base")
        return ("whisper", modelo)
    except Exception:
        pass
    try:
        import speech_recognition as sr
        return ("sr", sr.Recognizer())
    except Exception:
        pass
    return (None, None)

def _transcribir_wav(stt_pack, ruta_wav):
    tipo, motor_stt = stt_pack
    if not tipo or not os.path.exists(ruta_wav):
        return ""
    try:
        if tipo == "faster_whisper":
            segs, _ = motor_stt.transcribe(ruta_wav, language="es", vad_filter=True, vad_parameters={"threshold": 0.35, "min_silence_duration_ms": 400})
            return " ".join(s.text.strip() for s in segs).strip()
        if tipo == "whisper":
            res = motor_stt.transcribe(ruta_wav, language="es", fp16=False)
            return (res.get("text") or "").strip()
        if tipo == "sr":
            import speech_recognition as sr
            with sr.AudioFile(ruta_wav) as src:
                audio = motor_stt.record(src)
            return motor_stt.recognize_google(audio, language="es-CO").strip()
    except Exception:
        return ""
    return ""

def _limpiar_alucinaciones_stt(txt):
    if not txt:
        return ""
    s = re.sub(r"^\d{1,2}/\d{1,2}/\d{2,4}\s*\|\s*fuente:[^\n]*?\s+(?=[A-ZÁÉÍÓÚÑa-záéíóúñ])", "", txt).strip()
    basura = (
        "subtitulos por la comunidad de amara",
        "subtítulos por la comunidad de amara",
        "subtitulos realizados por la comunidad",
        "subtítulos realizados por la comunidad",
        "amara.org",
        "gracias por ver el video",
        "suscribete al canal",
        "suscríbete al canal",
    )
    for b in basura:
        s = re.sub(re.escape(b) + r"[.!?,;:\s]*", " ", s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s.split()) >= 3 else ""


def _iniciar_servidor_web():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/estado"):
                body = json.dumps(_cargar_estado(), ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                body = HTML_LIVE_DOC.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
    puerto = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, puerto

def _normalizar_audio_f32(audio_f32):
    import numpy as np
    pico = float(np.abs(audio_f32).max()) if audio_f32.size else 0.0
    if 0.0015 < pico < 0.45:
        ganancia = min(14.0, 0.50 / pico)
        audio_f32 = np.clip(audio_f32 * ganancia, -1.0, 1.0)
    return audio_f32


_RECIENTES_COPILOTO = []
_DEDUP_LOCK = threading.Lock()


def _es_duplicado_copiloto(texto):
    tn = _norm(texto)
    if not tn:
        return True
    ahora = time.time()
    with _DEDUP_LOCK:
        _RECIENTES_COPILOTO[:] = [(ts, tx) for ts, tx in _RECIENTES_COPILOTO if ahora - ts < 14.0]
        for _, tx in _RECIENTES_COPILOTO:
            if tn == tx or (len(tn) > 18 and (tn in tx or tx in tn)):
                return True
        _RECIENTES_COPILOTO.append((ahora, tn))
    return False


def _worker_vivo(especialidad, caso, contexto, modo_fuente):
    from collections import deque
    import numpy as np

    with open(RUTA_PID, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))

    srv, puerto = _iniciar_servidor_web()
    modo_init = (modo_fuente or "ambos").strip().lower()

    est_prev = _cargar_estado()
    estado = {
        "activo": True,
        "especialidad": est_prev.get("especialidad") or especialidad,
        "caso": est_prev.get("caso") or caso,
        "contexto": est_prev.get("contexto") or contexto,
        "modo_fuente": est_prev.get("modo_fuente") or modo_init,
        "fuente": modo_init,
        "url": f"http://127.0.0.1:{puerto}/",
        "inicio": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "participantes": est_prev.get("participantes") or {},
        "intervenciones": est_prev.get("intervenciones") or [],
    }
    _guardar_estado(estado)

    stt_pack = _inicializar_stt()
    print(f"[copiloto_vivo] iniciado modo={modo_init} stt={stt_pack[0]} (parec dual + ganancia)", flush=True)

    lock_hablando = os.path.join(BASE, ".hablando.lock")
    parar_ev = threading.Event()
    stt_lock = threading.Lock()
    procesando_lock = threading.Lock()
    procs_activos = []

    def _salir(signum, frame):
        parar_ev.set()
        for pr in list(procs_activos):
            try:
                pr.terminate()
            except Exception:
                pass
        try:
            if os.path.exists(RUTA_PID) and open(RUTA_PID, encoding="utf-8").read().strip() == str(os.getpid()):
                os.remove(RUTA_PID)
        except Exception:
            pass
        try:
            srv.shutdown()
        except Exception:
            pass
        os._exit(0)

    signal.signal(signal.SIGTERM, _salir)
    signal.signal(signal.SIGINT, _salir)

    sample_rate = 16000
    bytes_step = sample_rate * 2 // 5  # bloques de 0.2s
    aluc_re = re.compile(
        r"^(subt[ií]tulos|gracias por ver|am[eé]n|suscr[ií]bete|m[uú]sica|aplausos|\.+|\s*)$",
        re.I,
    )

    def _transcribir_pcm(bruto_pcm):
        tipo, motor_stt = stt_pack
        if not tipo:
            return ""
        audio = np.frombuffer(bruto_pcm, np.int16).astype(np.float32) / 32768.0
        audio = _normalizar_audio_f32(audio)
        with stt_lock:
            if tipo == "faster_whisper":
                segs, _ = motor_stt.transcribe(
                    audio,
                    language="es",
                    vad_filter=False,
                    beam_size=5,
                    condition_on_previous_text=False,
                    no_speech_threshold=0.65,
                )
                return " ".join(s.text.strip() for s in segs).strip()
            if tipo == "whisper":
                res = motor_stt.transcribe(audio, language="es", fp16=False)
                return (res.get("text") or "").strip()
        return ""

    def _bucle_fuente(clave_fuente, dispositivo_pulse):
        p = subprocess.Popen(
            [
                "parec",
                f"--device={dispositivo_pulse}",
                "--format=s16le",
                f"--rate={sample_rate}",
                "--channels=1",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        procs_activos.append(p)
        frames = []
        pre_buffer = deque(maxlen=5)
        historial_rms = deque(maxlen=35)
        hablo = False
        silencio = 0.0
        ultimo_log = 0.0

        for _ in range(4):
            d_cal = p.stdout.read(bytes_step)
            if d_cal and len(d_cal) == bytes_step:
                arr_c = np.frombuffer(d_cal, np.int16).astype(np.float32)
                historial_rms.append(float(np.sqrt(np.mean(arr_c * arr_c))))

        ultimo_chequeo_est = 0.0
        modo_act = modo_init
        escucha_pausada = False

        try:
            while not parar_ev.is_set():
                datos = p.stdout.read(bytes_step)
                if not datos or len(datos) < bytes_step:
                    break

                ahora_est = time.time()
                if (ahora_est - ultimo_chequeo_est) >= 0.6:
                    ultimo_chequeo_est = ahora_est
                    est_act = _cargar_estado()
                    if not est_act.get("activo", False):
                        parar_ev.set()
                        break
                    modo_act = (est_act.get("modo_fuente") or modo_init).strip().lower()
                    escucha_pausada = bool(est_act.get("escucha_pausada", False))
                if escucha_pausada or modo_act == "manual":
                    frames.clear()
                    pre_buffer.clear()
                    hablo = False
                    silencio = 0.0
                    continue
                if clave_fuente == "sistema" and modo_act in ("mic", "microfono", "micrófono", "conversar"):
                    frames.clear()
                    hablo = False
                    continue
                if clave_fuente == "mic" and modo_act == "sistema":
                    frames.clear()
                    hablo = False
                    continue

                if os.path.exists(lock_hablando):
                    frames.clear()
                    pre_buffer.clear()
                    hablo = False
                    silencio = 0.0
                    continue

                arr = np.frombuffer(datos, np.int16).astype(np.float32)
                rms = float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
                historial_rms.append(rms)

                piso = float(np.percentile(historial_rms, 35)) if historial_rms else 120.0
                umbral = max(85.0, piso * 1.35)

                if (time.time() - ultimo_log) >= 12.0:
                    print(f"[copiloto_vivo:{clave_fuente}] rms={rms:.1f} umbral={umbral:.1f}", flush=True)
                    ultimo_log = time.time()

                if rms >= umbral:
                    silencio = 0.0
                    if not hablo:
                        hablo = True
                        frames.extend(pre_buffer)
                        pre_buffer.clear()
                    frames.append(datos)
                else:
                    if not hablo:
                        pre_buffer.append(datos)
                    else:
                        frames.append(datos)
                        silencio += 0.2
                        if silencio >= 1.0 or len(frames) >= 60:
                            bruto = b"".join(frames)
                            frames.clear()
                            hablo = False
                            silencio = 0.0
                            try:
                                raw_txt = _transcribir_pcm(bruto)
                                txt = _limpiar_alucinaciones_stt(raw_txt)
                            except Exception as e:
                                print(f"[copiloto_vivo:{clave_fuente}] error stt: {e}", flush=True)
                                txt = ""

                            _es_ext_w, _q_ext_w = extraer_consulta_externa(txt)
                            if _es_ext_w and _q_ext_w:
                                print(f"[copiloto_vivo:{clave_fuente}] consulta externa: {_q_ext_w}", flush=True)
                                _tmp_ext = ""
                                try:
                                    _dst_ext = os.path.join(BASE, ".consulta_externa.txt")
                                    os.makedirs(BASE, exist_ok=True)
                                    _fd_ext, _tmp_ext = tempfile.mkstemp(prefix=".consulta_externa.", suffix=".tmp", dir=BASE)
                                    with os.fdopen(_fd_ext, "w", encoding="utf-8") as _fe:
                                        _fe.write(_q_ext_w)
                                        _fe.flush()
                                        os.fsync(_fe.fileno())
                                    plataforma.reemplazar_atomico(_tmp_ext, _dst_ext)
                                    _tmp_ext = ""
                                except Exception:
                                    pass
                                finally:
                                    if _tmp_ext and os.path.exists(_tmp_ext):
                                        try:
                                            os.unlink(_tmp_ext)
                                        except OSError:
                                            pass
                                continue
                            if txt and not aluc_re.match(txt) and not _es_duplicado_copiloto(txt):
                                print(f"[copiloto_vivo:{clave_fuente}] escuchado: {txt}", flush=True)
                                def _enviar_a_word(t_in, f_in):
                                    with procesando_lock:
                                        try:
                                            _procesar_audio_vivo(t_in, f_in)
                                        except Exception as ex:
                                            print(f"[copiloto_vivo] error analizando: {ex}", flush=True)
                                threading.Thread(target=_enviar_a_word, args=(txt, clave_fuente), daemon=True).start()
        finally:
            try:
                p.terminate()
                p.wait(timeout=1)
            except Exception:
                p.kill()

    t_sis = threading.Thread(target=_bucle_fuente, args=("sistema", "@DEFAULT_MONITOR@"), daemon=True)
    t_mic = threading.Thread(target=_bucle_fuente, args=("mic", "@DEFAULT_SOURCE@"), daemon=True)
    t_sis.start()
    t_mic.start()

    while not parar_ev.is_set() and (t_sis.is_alive() or t_mic.is_alive()):
        parar_ev.wait(0.5)

def _exportar_docx_final(estado):
    esp = estado.get("especialidad", "juridico")
    carpeta = CARPETA_AUDIENCIAS if esp == "juridico" else CARPETA_DEBATES
    os.makedirs(carpeta, exist_ok=True)

    usa_tpl = (esp == "juridico") and os.path.exists(RUTA_PLANTILLA)
    doc = Document(RUTA_PLANTILLA) if usa_tpl else Document()
    if not usa_tpl:
        for s in doc.sections:
            s.top_margin, s.bottom_margin, s.left_margin, s.right_margin = Cm(2.5), Cm(2.5), Cm(2.5), Cm(2.5)

    def add_p(txt, bold=False, align=WD_ALIGN_PARAGRAPH.LEFT, after=5, size=10.5):
        p = doc.add_paragraph()
        p.alignment = align
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(after)
        r = p.add_run(txt)
        r.bold = bold
        r.font.name, r.font.size = "Arial", Pt(size)
        return p

    caso = estado.get("caso") or "SESIÓN EN VIVO"
    intervenciones = estado.get("intervenciones") or []

    if esp == "juridico":
        perfil = {"nombre": "[NOMBRE SIN REGISTRAR]", "cedula": "[CÉDULA SIN REGISTRAR]"}
        try:
            if os.path.exists(RUTA_PERFIL):
                d, _ = persistencia_json.leer_json_seguro(
                    RUTA_PERFIL, dict, tipo_esperado=dict, respaldar_corrupto=False
                )
                perfil.update({k: v for k, v in d.items() if v})
        except Exception:
            pass
        add_p("REGISTRO DE COPILOTO EN VIVO — AUDIENCIA Y LITIGIO ORAL", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=2, size=12)
        add_p("CONSULTORIO JURÍDICO – UNIVERSIDAD DE SAN BUENAVENTURA CARTAGENA", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=8, size=10)
        add_p(f"Expediente / Tema: {caso}", bold=True, after=2)
        add_p(f"Apoderado: {perfil['nombre']} (C.C. {perfil['cedula']}) | Fecha: {date.today().isoformat()}", after=10)
    else:
        add_p(f"MEMORIA DE COPILOTO EN VIVO — ESPECIALIDAD {esp.upper()}", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=2, size=12)
        add_p(f"Tema: {caso} | Fecha: {date.today().isoformat()}", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=10, size=10)

    if not intervenciones:
        add_p("No se registraron intervenciones durante la sesión.", after=8)
    else:
        for idx, it in enumerate(intervenciones, 1):
            add_p(f"{idx}. [{it.get('hora', '')}] — {it.get('actor_display', 'Sala')} · {it.get('diagnostico', '')}", bold=True, after=2)
            add_p(f"Intervención escuchada: «{it.get('texto_escuchado', '')}»", after=2)
            if it.get("analisis_argumento"):
                add_p(f"Análisis del argumento: {it['analisis_argumento']}", after=2)
            opciones = [str(x).strip() for x in (it.get("posibles_respuestas") or []) if str(x).strip()]
            if opciones:
                add_p("Posibles respuestas / preguntas:", bold=True, after=1)
                for n_op, op in enumerate(opciones, 1):
                    add_p(f"  {n_op}. {op}", after=1)
            else:
                add_p(f"Guion sugerido: {it.get('que_decir', '')}", bold=True, after=2)
            if it.get("nota_clave"):
                add_p(f"Apunte clave: {it['nota_clave']}", after=8)

    slug = re.sub(r"[^a-zA-Z0-9]+", "_", _norm(caso)).strip("_")[:45] or "sesion_vivo"
    ruta_docx = os.path.join(carpeta, f"copiloto_{esp}_{slug}_{datetime.now().strftime('%Y%m%d_%H%M')}.docx")
    doc.save(ruta_docx)

    if esp == "juridico":
        try:
            import bitacora_consultorio
            bitacora_consultorio.registrar_evento(
                modulo="Copiloto Jurídico en Vivo",
                accion="Asistencia oral en audiencia",
                detalle=f"{caso} ({len(intervenciones)} intervenciones analizadas)",
                cliente=caso,
                archivo=ruta_docx,
            )
        except Exception:
            pass

    return ruta_docx


RUTA_WORD_VIVO = os.path.expanduser("~/Documentos/Asistente/Copiloto_Audiencia_En_Vivo.docx")


_REFRESCO_OO_LOCK = threading.Lock()


def _refrescar_onlyoffice_si_abierto(ruta_docx):
    """Cierra la ventana/proceso del copiloto en ONLYOFFICE, limpia locks y reabre el .docx en Página 1."""
    if not sys.platform.startswith("linux"):
        print(
            "[copiloto_audiencia] Control y refresco de ventana ONLYOFFICE exclusivo de Linux; "
            "el documento actualizado queda guardado para su apertura con el visor predeterminado.",
            flush=True,
        )
        return False
    import glob, signal, time
    import subprocess_compat as subprocess
    if not _REFRESCO_OO_LOCK.acquire(blocking=False):
        return
    try:
        nombre_base = os.path.basename(ruta_docx)
        pids_doc = []
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                cmd_raw = open(f"/proc/{entry}/cmdline", "rb").read().decode("utf-8", "ignore")
                if "DesktopEditors" in cmd_raw and nombre_base in cmd_raw:
                    pids_doc.append(int(entry))
            except Exception:
                continue

        if shutil.which("kdotool"):
            try:
                wids = subprocess.check_output(
                    ["kdotool", "search", "--name", "Copiloto_Audiencia_En_Vivo"],
                    stderr=subprocess.DEVNULL, timeout=1.5
                ).decode("utf-8", "ignore").split()
                for wid in wids:
                    subprocess.run(["kdotool", "windowclose", wid], check=False, timeout=1.5)
            except Exception:
                pass

        for _ in range(10):
            if not any(os.path.exists(f"/proc/{p}") for p in pids_doc):
                break
            time.sleep(0.1)

        for p in pids_doc:
            if os.path.exists(f"/proc/{p}"):
                try:
                    os.kill(p, signal.SIGTERM)
                except Exception:
                    pass

        for _ in range(15):
            if not any(os.path.exists(f"/proc/{p}") for p in pids_doc):
                break
            time.sleep(0.1)

        carpeta = os.path.dirname(ruta_docx)
        for pat_lk in ("*Copiloto_Audiencia_En_Vivo*.lock*", "~$Copiloto_Audiencia_En_Vivo*"):
            for lk in glob.glob(os.path.join(carpeta, pat_lk)):
                try:
                    os.remove(lk)
                except Exception:
                    pass

        env = os.environ.copy()
        env.setdefault("DISPLAY", ":0")
        bin_oo = "/usr/bin/onlyoffice-desktopeditors" if os.path.exists("/usr/bin/onlyoffice-desktopeditors") else "onlyoffice-desktopeditors"
        subprocess.Popen(
            [bin_oo, ruta_docx],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
        )

        time.sleep(1.1)
        if shutil.which("kdotool"):
            try:
                w_nueva = subprocess.check_output(
                    ["kdotool", "search", "--name", "Copiloto_Audiencia_En_Vivo"],
                    stderr=subprocess.DEVNULL, timeout=1.2
                ).decode("utf-8", "ignore").split()
                if w_nueva:
                    subprocess.run(["kdotool", "windowactivate", w_nueva[-1]], check=False, timeout=1.0)
            except Exception:
                pass
        if shutil.which("xdotool"):
            try:
                xids = subprocess.check_output(
                    ["xdotool", "search", "--name", "Copiloto_Audiencia_En_Vivo"],
                    env=env, stderr=subprocess.DEVNULL, timeout=1.2
                ).decode("utf-8", "ignore").split()
                if xids:
                    subprocess.run(["xdotool", "key", "--window", xids[-1], "--clearmodifiers", "ctrl+Home"], env=env, check=False, timeout=1.0)
            except Exception:
                pass
    except Exception:
        pass
    finally:
        _REFRESCO_OO_LOCK.release()



def actualizar_word_copiloto(est, abrir=False):
    """Genera/actualiza el Word en vivo con diseño ejecutivo, tarjetas de lectura rápida e idioma es-CO."""
    import subprocess_compat as subprocess
    from datetime import datetime
    try:
        from docx import Document
        from docx.shared import Pt, RGBColor, Cm
        from docx.oxml import OxmlElement, parse_xml
        from docx.oxml.ns import qn, nsdecls
    except Exception:
        return None

    def _set_cell_bg(cell, hex_color):
        shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
        cell._tc.get_or_add_tcPr().append(shading)

    def _set_cell_margins(cell, top=140, bottom=140, left=200, right=200):
        tcPr = cell._tc.get_or_add_tcPr()
        tcMar = OxmlElement("w:tcMar")
        for m, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
            node = OxmlElement(f"w:{m}")
            node.set(qn("w:w"), str(val))
            node.set(qn("w:type"), "dxa")
            tcMar.append(node)
        tcPr.append(tcMar)

    def _set_cell_borders(cell, left_color=None, left_sz="24", box_color=None, box_sz="4"):
        tcPr = cell._tc.get_or_add_tcPr()
        tcBorders = OxmlElement("w:tcBorders")
        for side in ("top", "left", "bottom", "right"):
            el = OxmlElement(f"w:{side}")
            if side == "left" and left_color:
                el.set(qn("w:val"), "single")
                el.set(qn("w:sz"), str(left_sz))
                el.set(qn("w:space"), "0")
                el.set(qn("w:color"), left_color)
            elif box_color:
                el.set(qn("w:val"), "single")
                el.set(qn("w:sz"), str(box_sz))
                el.set(qn("w:space"), "0")
                el.set(qn("w:color"), box_color)
            else:
                el.set(qn("w:val"), "none")
            tcBorders.append(el)
        tcPr.append(tcBorders)

    def _quitar_bordes_tabla(tbl):
        tblPr = tbl._tbl.tblPr
        borders = parse_xml(
            f'<w:tblBorders {nsdecls("w")}>'
            '<w:top w:val="none"/><w:left w:val="none"/><w:bottom w:val="none"/>'
            '<w:right w:val="none"/><w:insideH w:val="none"/><w:insideV w:val="none"/>'
            '</w:tblBorders>'
        )
        tblPr.append(borders)

    os.makedirs(os.path.dirname(RUTA_WORD_VIVO), exist_ok=True)
    doc = Document()

    # Márgenes amplios y cómodos para pantalla dividida
    for sec in doc.sections:
        sec.top_margin = Cm(1.3)
        sec.bottom_margin = Cm(1.3)
        sec.left_margin = Cm(1.6)
        sec.right_margin = Cm(1.6)

    # Tipografía base e idioma Español (Colombia) para eliminar subrayados rojos
    estilo_normal = doc.styles["Normal"]
    estilo_normal.font.name = "Calibri"
    estilo_normal.font.size = Pt(11.5)
    rPr = estilo_normal.element.get_or_add_rPr()
    lang = OxmlElement("w:lang")
    lang.set(qn("w:val"), "es-CO")
    lang.set(qn("w:eastAsia"), "es-CO")
    lang.set(qn("w:bidi"), "es-CO")
    rPr.append(lang)

    esp = (est.get("especialidad") or "juridico").upper()
    ctx = re.sub(r"^(?:AUDIENCIA EN VIVO:\s*)+", "", (est.get("contexto") or "Diligencia en curso").strip(), flags=re.I)
    if ":" in ctx:
        p1, p2 = [x.strip() for x in ctx.split(":", 1)]
        if p1.lower() == p2.lower():
            ctx = p1
    intervenciones = est.get("intervenciones") or []
    ahora = datetime.now().strftime("%H:%M:%S")

    # ── BANNER SUPERIOR AZUL MARINO ──────────────────────────────────────────
    tbl_hdr = doc.add_table(rows=2, cols=1)
    tbl_hdr.autofit = False
    _quitar_bordes_tabla(tbl_hdr)

    c_top = tbl_hdr.cell(0, 0)
    c_top.width = Cm(17.8)
    _set_cell_bg(c_top, "162B4D")
    _set_cell_margins(c_top, top=140, bottom=120, left=220, right=220)
    p_t = c_top.paragraphs[0]
    p_t.paragraph_format.space_before = Pt(0)
    p_t.paragraph_format.space_after = Pt(2)
    icono_hdr = "🎙️" if esp == "DEBATE" else "⚖️"
    titulo_hdr = "COPILOTO DE DEBATE EN VIVO" if esp == "DEBATE" else "COPILOTO DE AUDIENCIA EN VIVO"
    r_t1 = p_t.add_run(f"{icono_hdr}  {titulo_hdr}  •  {esp}")
    r_t1.bold = True
    r_t1.font.size = Pt(14.5)
    r_t1.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)

    p_sub = c_top.add_paragraph()
    p_sub.paragraph_format.space_before = Pt(0)
    p_sub.paragraph_format.space_after = Pt(0)
    r_sub = p_sub.add_run(f"Actualizado: {ahora}   |   Intervenciones en sala: {len(intervenciones)}")
    r_sub.font.size = Pt(10)
    r_sub.font.color.rgb = RGBColor(0xCB, 0xD5, 0xE1)

    c_ctx = tbl_hdr.cell(1, 0)
    c_ctx.width = Cm(17.8)
    _set_cell_bg(c_ctx, "EEF2F7")
    _set_cell_borders(c_ctx, box_color="CBD5E1", box_sz="4")
    _set_cell_margins(c_ctx, top=90, bottom=90, left=220, right=220)
    p_ctx = c_ctx.paragraphs[0]
    p_ctx.paragraph_format.space_before = Pt(0)
    p_ctx.paragraph_format.space_after = Pt(0)
    r_cl = p_ctx.add_run("MOCIÓN / TEMA DE DEBATE: " if esp == "DEBATE" else "EXPEDIENTE / DILIGENCIA: ")
    r_cl.bold = True
    r_cl.font.size = Pt(10.5)
    r_cl.font.color.rgb = RGBColor(0x1E, 0x3A, 0x8A)
    r_cv = p_ctx.add_run(ctx)
    r_cv.font.size = Pt(10.5)
    r_cv.font.color.rgb = RGBColor(0x1E, 0x29, 0x3B)

    p_sp1 = doc.add_paragraph()
    p_sp1.paragraph_format.space_before = Pt(4)
    p_sp1.paragraph_format.space_after = Pt(4)

    if not intervenciones:
        tbl_wait = doc.add_table(rows=1, cols=1)
        _quitar_bordes_tabla(tbl_wait)
        cw = tbl_wait.cell(0, 0)
        cw.width = Cm(17.8)
        _set_cell_bg(cw, "F8FAFC")
        _set_cell_borders(cw, left_color="1D4ED8", left_sz="24", box_color="CBD5E1", box_sz="4")
        _set_cell_margins(cw, top=220, bottom=220, left=240, right=220)
        pw = cw.paragraphs[0]
        rw1 = pw.add_run("🎙️  SALA LISTA — ESPERANDO INTERVENCIÓN\n\n")
        rw1.bold = True
        rw1.font.size = Pt(13.5)
        rw1.font.color.rgb = RGBColor(0x1E, 0x3A, 0x8A)
        rw2 = pw.add_run(
            "Háblame o escribe en el asistente lo que diga la contraparte, el juez o el testigo.\n"
            "Aquí aparecerá tu guion literal listo para leer en voz alta."
        )
        rw2.font.size = Pt(12.5)
        rw2.font.color.rgb = RGBColor(0x33, 0x41, 0x55)
    else:
        ultima = intervenciones[-1]

        # ── TARJETA PRINCIPAL: GUION LITERAL O RESPUESTA SOLICITADA ──────────
        modo_u = ultima.get("modo", "sala")
        actor_u = (ultima.get("actor") or "sala").lower()
        if modo_u == "instruccion":
            borde_hex = "1D4ED8"
            titulo_card = f"📋  GUION / PREGUNTAS SOLICITADAS ({ultima.get('hora', '')})"
        elif actor_u in ("testigo", "declarante", "perito"):
            borde_hex = "0F766E"
            titulo_card = f"❓  PREGUNTAS PARA {actor_u.upper()} ({ultima.get('hora', '')})"
        else:
            borde_hex = "991B1B"
            titulo_card = (
                f"🗣️  REFUTACIÓN / INTERVENCIÓN ({ultima.get('hora', '')}) — LEER LITERAL"
                if (est.get("especialidad") or "").lower() == "debate"
                else f"🗣️  QUÉ DECIR EN AUDIENCIA ({ultima.get('hora', '')}) — LEER LITERAL"
            )

        tbl_guion = doc.add_table(rows=1, cols=1)
        _quitar_bordes_tabla(tbl_guion)
        cg = tbl_guion.cell(0, 0)
        cg.width = Cm(17.8)
        _set_cell_bg(cg, "F8FAFC")
        _set_cell_borders(cg, left_color=borde_hex, left_sz="30", box_color="CBD5E1", box_sz="6")
        _set_cell_margins(cg, top=180, bottom=180, left=240, right=220)

        pg_lbl = cg.paragraphs[0]
        pg_lbl.paragraph_format.space_before = Pt(0)
        pg_lbl.paragraph_format.space_after = Pt(8)
        rl = pg_lbl.add_run(titulo_card)
        rl.bold = True
        rl.font.size = Pt(11.5)
        rl.font.color.rgb = RGBColor.from_string(borde_hex)

        texto_qd = (ultima.get("que_decir") or "").strip()
        opciones_u = [str(x).strip() for x in (ultima.get("posibles_respuestas") or []) if str(x).strip()]
        if len(opciones_u) > 1:
            for idx_op, op in enumerate(opciones_u, 1):
                p_ln = cg.add_paragraph()
                p_ln.paragraph_format.space_before = Pt(0)
                p_ln.paragraph_format.space_after = Pt(7 if idx_op < len(opciones_u) - 1 else 0)
                p_ln.paragraph_format.line_spacing = 1.18
                r_ln = p_ln.add_run(f"{idx_op}. {op}")
                r_ln.bold = True
                r_ln.font.size = Pt(13.5)
                r_ln.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)
        else:
            lineas_qd = [ln.strip() for ln in texto_qd.splitlines() if ln.strip()]
            if len(lineas_qd) > 1:
                for idx_l, ln in enumerate(lineas_qd):
                    p_ln = cg.add_paragraph()
                    p_ln.paragraph_format.space_before = Pt(0)
                    p_ln.paragraph_format.space_after = Pt(6 if idx_l < len(lineas_qd) - 1 else 0)
                    p_ln.paragraph_format.line_spacing = 1.18
                    r_ln = p_ln.add_run(ln)
                    r_ln.bold = True
                    r_ln.font.size = Pt(14)
                    r_ln.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)
            else:
                pg_txt = cg.add_paragraph()
                pg_txt.paragraph_format.space_before = Pt(0)
                pg_txt.paragraph_format.space_after = Pt(0)
                pg_txt.paragraph_format.line_spacing = 1.22
                rg = pg_txt.add_run(f"«{texto_qd}»")
                rg.bold = True
                rg.font.size = Pt(15)
                rg.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)

        p_sp2 = doc.add_paragraph()
        p_sp2.paragraph_format.space_before = Pt(4)
        p_sp2.paragraph_format.space_after = Pt(4)

        # ── TARJETA DE ANÁLISIS DEL ARGUMENTO Y FUNDAMENTO JURÍDICO ──────────
        tbl_est = doc.add_table(rows=1, cols=1)
        _quitar_bordes_tabla(tbl_est)
        ce = tbl_est.cell(0, 0)
        ce.width = Cm(17.8)
        _set_cell_bg(ce, "FFFBEB")
        _set_cell_borders(ce, left_color="B45309", left_sz="24", box_color="FDE68A", box_sz="4")
        _set_cell_margins(ce, top=140, bottom=140, left=220, right=200)

        pe1 = ce.paragraphs[0]
        pe1.paragraph_format.space_before = Pt(0)
        pe1.paragraph_format.space_after = Pt(6)
        re1_l = pe1.add_run("🔎  ANÁLISIS DEL ARGUMENTO: " if ultima.get("analisis_argumento") else "🎯  DIAGNÓSTICO TÁCTICO: ")
        re1_l.bold = True
        re1_l.font.size = Pt(11.5)
        re1_l.font.color.rgb = RGBColor(0x92, 0x40, 0x0E)
        re1_v = pe1.add_run(ultima.get("analisis_argumento") or ultima.get("diagnostico", ""))
        re1_v.font.size = Pt(11.5)
        re1_v.font.color.rgb = RGBColor(0x1E, 0x29, 0x3B)

        if ultima.get("nota_clave"):
            pe2 = ce.add_paragraph()
            pe2.paragraph_format.space_before = Pt(0)
            pe2.paragraph_format.space_after = Pt(0)
            pe2.paragraph_format.line_spacing = 1.15
            re2_l = pe2.add_run("🧠  CLAVE DE ADJUDICACIÓN / IMPACTO: " if (est.get("especialidad") or "").lower() == "debate" else "📚  FUNDAMENTO NORMATIVO: ")
            re2_l.bold = True
            re2_l.font.size = Pt(11.5)
            re2_l.font.color.rgb = RGBColor(0x92, 0x40, 0x0E)
            re2_v = pe2.add_run(ultima.get("nota_clave", ""))
            re2_v.font.size = Pt(11.5)
            re2_v.font.color.rgb = RGBColor(0x1E, 0x29, 0x3B)

        p_sp3 = doc.add_paragraph()
        p_sp3.paragraph_format.space_before = Pt(3)
        p_sp3.paragraph_format.space_after = Pt(3)

        # ── CINTA INFERIOR: LO QUE SE DIJO EN SALA ───────────────────────────
        tbl_sala = doc.add_table(rows=1, cols=1)
        _quitar_bordes_tabla(tbl_sala)
        cs = tbl_sala.cell(0, 0)
        cs.width = Cm(17.8)
        _set_cell_bg(cs, "F1F5F9")
        _set_cell_borders(cs, box_color="CBD5E1", box_sz="4")
        _set_cell_margins(cs, top=90, bottom=90, left=200, right=200)
        ps = cs.paragraphs[0]
        ps.paragraph_format.space_before = Pt(0)
        ps.paragraph_format.space_after = Pt(0)
        actor_disp = ultima.get("actor_display") or actor_u.capitalize()
        etq_cinta = f"🎧  Escuchado en sala ({actor_disp}): " if modo_u == "sala" else "💬  Solicitud: "
        rs_l = ps.add_run(etq_cinta)
        rs_l.bold = True
        rs_l.font.size = Pt(10.5)
        rs_l.font.color.rgb = RGBColor(0x47, 0x55, 0x69)
        rs_v = ps.add_run(ultima.get("texto_escuchado", "").lstrip(": -"))
        rs_v.italic = True
        rs_v.font.size = Pt(10.5)
        rs_v.font.color.rgb = RGBColor(0x33, 0x41, 0x55)

        # ── PÁGINA 2: TABLA HISTORIAL DE LA AUDIENCIA ────────────────────────
        if len(intervenciones) > 1:
            doc.add_page_break()
            p_hh = doc.add_paragraph()
            r_hh = p_hh.add_run("HISTORIAL CRONOLÓGICO DE LA AUDIENCIA")
            r_hh.bold = True
            r_hh.font.size = Pt(13)
            r_hh.font.color.rgb = RGBColor(0x16, 0x2B, 0x4D)

            tbl_h = doc.add_table(rows=1, cols=3)
            _quitar_bordes_tabla(tbl_h)
            anchos = (Cm(2.1), Cm(6.2), Cm(9.5))
            titulos = ("Hora", "Intervención en Sala", "Guion Utilizado")
            for idx, (tit, w_col) in enumerate(zip(titulos, anchos)):
                cell_h = tbl_h.rows[0].cells[idx]
                cell_h.width = w_col
                _set_cell_bg(cell_h, "162B4D")
                _set_cell_margins(cell_h, top=100, bottom=100, left=120, right=120)
                ph = cell_h.paragraphs[0]
                rh = ph.add_run(tit)
                rh.bold = True
                rh.font.size = Pt(10.5)
                rh.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)

            for row_idx, item in enumerate(reversed(intervenciones[:-1])):
                row = tbl_h.add_row()
                bg = "FFFFFF" if row_idx % 2 == 0 else "F8FAFC"
                vals = (
                    item.get("hora", ""),
                    item.get("texto_escuchado", "").lstrip(": -"),
                    f"«{item.get('que_decir', '')}»",
                )
                for c_idx, (val, w_col) in enumerate(zip(vals, anchos)):
                    c = row.cells[c_idx]
                    c.width = w_col
                    _set_cell_bg(c, bg)
                    _set_cell_borders(c, box_color="CBD5E1", box_sz="4")
                    _set_cell_margins(c, top=90, bottom=90, left=120, right=120)
                    p = c.paragraphs[0]
                    r = p.add_run(val)
                    r.font.size = Pt(10.5)
                    if c_idx == 0:
                        r.bold = True

    tmp_docx = RUTA_WORD_VIVO + ".tmp.docx"
    doc.save(tmp_docx)
    plataforma.reemplazar_atomico(tmp_docx, RUTA_WORD_VIVO)

    if abrir:
        try:
            if sys.platform.startswith("linux") and shutil.which("onlyoffice-desktopeditors"):
                subprocess.Popen(["onlyoffice-desktopeditors", RUTA_WORD_VIVO], start_new_session=True)
            else:
                plataforma.abrir(RUTA_WORD_VIVO)
        except Exception:
            pass
    elif est.get("activo", True) and sys.platform.startswith("linux"):
        threading.Thread(target=_refrescar_onlyoffice_si_abierto, args=(RUTA_WORD_VIVO,), daemon=True).start()

    return RUTA_WORD_VIVO



def iniciar_copiloto(texto, abrir_word=True):
    t = _norm(texto)
    especialidad = _detectar_especialidad(texto)
    es_manual = any(k in t for k in ("solo manual", "modo manual", "copiloto manual", "sin microfono", "sin escucha"))
    if es_manual:
        modo = "manual"
    elif any(k in t for k in ("solo microfono", "solo micrófono", "por microfono", "por micrófono", "presencial")):
        modo = "microfono"
    elif any(k in t for k in ("solo sistema", "por sistema", "audio del sistema")):
        modo = "sistema"
    else:
        modo = "ambos"

    texto_limpio_ctx = re.sub(
        r"(?i)(--worker-vivo|worker[-_ ]vivo|\bambos\b|\bsolo sistema\b|\bsolo microfono\b|\bsolo micrófono\b|\bsolo manual\b|\bmodo manual\b)",
        " ", texto,
    )
    texto_limpio_ctx = re.sub(r"\s+", " ", texto_limpio_ctx).strip()
    caso, contexto = _buscar_contexto(texto_limpio_ctx, especialidad)
    if len(caso) > 140 or "worker" in caso.lower():
        caso = "DEBATE EN VIVO" if especialidad == "debate" else "AUDIENCIA EN VIVO"
    if len(contexto) > 350 or "worker" in contexto.lower():
        contexto = caso

    detener_copiloto(exportar=False)

    est = {
        "activo": True,
        "especialidad": especialidad,
        "caso": caso,
        "contexto": contexto if (contexto and len(contexto) >= len(caso)) else (caso or contexto),
        "modo_fuente": modo,
        "escucha_pausada": False,
        "participantes": {},
        "intervenciones": [],
    }
    _escribir_estado_atomico(est)

    actualizar_word_copiloto(est, abrir=abrir_word)

    if modo == "manual":
        return (
            f"Copiloto activo en modo MANUAL ({especialidad.upper()}). "
            f"Cuéntame lo que diga el juez, testigo o contraparte (ej.: «mira, el juez dijo... necesito una respuesta») "
            f"y te entrego análisis del argumento, posibles respuestas y Word actualizado."
        )

    py_voz = plataforma.python_app()
    if not os.path.exists(py_voz):
        py_voz = sys.executable
    log_vivo = os.path.join(BASE, "copiloto_vivo.log")
    try:
        subprocess.Popen(
            [
                py_voz,
                os.path.abspath(__file__),
                "--worker-vivo",
                especialidad,
                est["caso"],
                est["contexto"],
                modo,
            ],
            stdin=subprocess.DEVNULL,
            stdout=open(log_vivo, "a", encoding="utf-8"),
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except Exception as e:
        with open(log_vivo, "a", encoding="utf-8") as lf:
            print("[error lanzar worker]", e, file=lf)

    url_web = ""
    for _ in range(10):
        time.sleep(0.15)
        u = _cargar_estado().get("url", "")
        if u:
            url_web = u
            break

    extra_url = f"\n- Panel en vivo: {url_web}" if url_web else ""
    return (
        f"Copiloto activo ({especialidad.upper()}) en modo automático ({modo}) + consultas manuales.\n"
        f"- Escucha activa en vivo: analizará cada argumento escuchado y propondrá posibles respuestas/preguntas en el chat y en Copiloto_Audiencia_En_Vivo.docx."
        f"{extra_url}"
    )


def detener_copiloto(exportar=True):
    est = _cargar_estado()
    est["activo"] = False
    _guardar_estado(est)

    if os.path.exists(RUTA_PID):
        try:
            pid = int(open(RUTA_PID, encoding="utf-8").read().strip())
            os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
        try:
            os.remove(RUTA_PID)
        except Exception:
            pass

    if not exportar:
        return ""

    ruta_docx = _exportar_docx_final(est)
    try:
        plataforma.abrir(ruta_docx)
    except Exception:
        pass
    return f"Copiloto detenido. Documento consolidado guardado y abierto:\n- Archivo: {ruta_docx}"

_RE_BYPASS_INICIO = re.compile(
    # "consulta" es ambiguo: como nombre del asistente va seguido de puntuación
    # ("Consulta, revisa esto"); como verbo lleva su objeto tras un espacio
    # ("consulta el estado de los procesos") y en ese caso NO debe recortarse.
    r"^[¿¡\"'.,!\s]*(?:(?:oye|hey|eh|mira|disculpa|perd[oó]n|por\s+favor)[,.:;!\s]+)?"
    r"(?:(?:gato|gemma|gema|asistente)\b[:,.?!;\s]+|consulta\b[:,.?!;]+)(.+)$",
    re.I | re.S,
)
_RE_BYPASS_FRASE = re.compile(
    r"\bfuera\s+de\s+copiloto\b[:,.?!;\s]*(.+)$",
    re.I | re.S,
)


def extraer_consulta_externa(texto):
    if not texto:
        return False, ""
    limpio = _limpiar_alucinaciones_stt(texto) if "_limpiar_alucinaciones_stt" in globals() else texto.strip()
    if not limpio:
        limpio = texto.strip()
    m1 = _RE_BYPASS_INICIO.match(limpio)
    if m1:
        return True, m1.group(1).strip()
    m2 = _RE_BYPASS_FRASE.search(limpio)
    if m2 and m2.group(1).strip():
        return True, m2.group(1).strip()
    return False, limpio


def _inferir_actor_en_vivo(texto, especialidad="juridico"):
    t = _norm(texto)
    if any(k in t for k in ("senor juez", "señor juez", "el despacho", "se resuelve", "se niega", "se decreta", "recurso de reposicion", "fijacion del litigio", "traslado", "auto")):
        return "juez", "Juez / Despacho"
    if any(k in t for k in ("juro decir", "me consta", "yo vi", "yo escuche", "yo trabajaba", "soy vecino", "soy vecina", "no recuerdo", "no me consta")):
        return "testigo", "Testigo"
    if especialidad == "debate":
        if any(k in t for k in ("debater 1", "primer orador", "bancada de gobierno")):
            return "debater 1", "Debater 1"
        if any(k in t for k in ("debater 2", "segundo orador", "extension")):
            return "debater 2", "Debater 2"
        return "oponente", "Oponente (Debate)"
    return "contraparte", "Sala / Contraparte"


def _parsear_consulta_manual(texto, participantes):
    """
    Interpreta frases naturales de modo manual:
    - "mira el juez dijo esto, necesito una respuesta"
    - "el testigo dijo que no recuerda, dame una pregunta"
    - "la contraparte afirmó X, qué le respondo"
    Devuelve dict con {modo_turno, actor, actor_display, dicho, pide_preguntas} o None si no es consulta de sala.
    """
    raw = (texto or "").strip()
    if not raw:
        return None
    sin_muletilla = re.sub(
        r"^[¿¡\"'.,!\s]*(?:(?:mira|oye|eh|escucha|resulta\s+que|fijate|fíjate|disculpa|por\s+favor)[,.:;!\s]+)+",
        "",
        raw,
        flags=re.I,
    ).strip()

    nombres_esc = [re.escape(k) for k in sorted((participantes or {}).keys(), key=len, reverse=True) if k]
    pat_nombres = ("|" + "|".join(nombres_esc)) if nombres_esc else ""
    pat_actores = (
        rf"debater\s*1|debater\s*2|orador\s*1|orador\s*2|"
        rf"primer\s+debater|segundo\s+debater|jueces|juez|jueza|jurado|adjudicador|adjudicadores|panel|"
        rf"despacho|contraparte|apoderado|apoderada|abogado|abogada|"
        rf"demandado|demandada|demandante|fiscal|fiscalia|fiscalía|defensa|oponente|"
        rf"testigo|declarante|perito|perita{pat_nombres}"
    )
    pat_verbos = (
        r"dijo|dijeron|acaba\s+de\s+decir|esta\s+diciendo|está\s+diciendo|dice|"
        r"respondio|respondió|respondieron|manifesto|manifestó|manifestaron|"
        r"resolvio|resolvió|nego|negó|decreto|decretó|ordeno|ordenó|pregunto|preguntó|preguntaron|"
        r"fijo|fijó|alego|alegó|alegaron|pidio|pidió|pidieron|solicito|solicitó|solicitaron|"
        r"objeto|objetó|argumento|argumentó|argumentaron|afirmo|afirmó|afirmaron|sostuvo|sostuvieron|"
        r"declaro|declaró|contesto|contestó|explico|explicó|ofrecio|ofreció|indico|indicó|indicaron|senalo|señaló"
    )

    t_norm = _norm(sin_muletilla)
    pide_preguntas = bool(re.search(
        r"\b(necesito\s+una\s+pregunta|dame\s+(?:una\s+|unas\s+)?preguntas?|que\s+le\s+pregunto|"
        r"qué\s+le\s+pregunto|como\s+lo\s+contrainterrogo|contrainterrogatorio|hazle\s+preguntas?|"
        r"punto\s+de\s+informacion|poi)\b",
        t_norm,
    ))
    pide_respuesta_manual = bool(re.search(
        r"\b(necesito\s+(?:una\s+)?respuesta|que\s+(?:le\s+)?respondo|qué\s+(?:le\s+)?respondo|"
        r"como\s+(?:le\s+)?respondo|cómo\s+(?:le\s+)?respondo|como\s+refuto|cómo\s+refuto|"
        r"que\s+digo|qué\s+digo|dame\s+(?:una\s+)?respuesta|ayudame\s+a\s+responder|ayúdame\s+a\s+responder|"
        r"necesito\s+una\s+objecion|como\s+objeto)\b",
        t_norm,
    ))

    m_sala = re.search(
        rf"(?:^|[,\.;:\s]+)(?:(?:el|la|los|las|al)\s+)?(?P<actor>{pat_actores})\s+(?:{pat_verbos})\s*(?:que\s+|[:=-]\s*)?(?P<contenido>.+)$",
        sin_muletilla,
        re.I,
    )
    m_dos_puntos = re.match(
        rf"^(?:(?:el|la|los|las)\s+)?(?P<actor>{pat_actores})\s*[:=-]\s*(?P<contenido>.+)$",
        sin_muletilla,
        re.I,
    )
    m_envivo = re.match(
        r"^(?P<actor>en\s+vivo|en\s+sala|audiencia|debate|dijo|respondio|respondió)\s*[:=-]\s*(?P<contenido>.+)$",
        sin_muletilla,
        re.I,
    )

    m_hit = m_sala or m_dos_puntos
    if m_hit:
        actor_raw = m_hit.group("actor").strip()
        info_p = (participantes or {}).get(_norm(actor_raw))
        if info_p:
            actor = info_p["rol"]
            etiqueta_actor = f"{info_p['nombre']} ({info_p['rol'].title()})"
        else:
            actor = re.sub(r"\s+", " ", actor_raw.lower()).replace("debater1", "debater 1").replace("debater2", "debater 2")
            etiqueta_actor = actor_raw.capitalize()
        contenido = m_hit.group("contenido").strip()
        return {
            "modo_turno": "sala",
            "actor": actor,
            "actor_display": etiqueta_actor,
            "dicho": contenido,
            "pide_preguntas": pide_preguntas,
        }

    if m_envivo:
        return {
            "modo_turno": "sala",
            "actor": "sala",
            "actor_display": "Sala",
            "dicho": m_envivo.group("contenido").strip(),
            "pide_preguntas": pide_preguntas,
        }

    if pide_preguntas or pide_respuesta_manual:
        m_actor_menc = re.search(rf"\b(?P<actor>{pat_actores})\b", t_norm)
        actor_m = m_actor_menc.group("actor") if m_actor_menc else ("testigo" if pide_preguntas else "usuario")
        etq = actor_m.capitalize() if m_actor_menc else "Manual"
        return {
            "modo_turno": "sala" if m_actor_menc else "instruccion",
            "actor": actor_m,
            "actor_display": etq,
            "dicho": sin_muletilla,
            "pide_preguntas": pide_preguntas,
        }

    return None


def _procesar_audio_vivo(txt, clave_fuente):
    """Procesa una frase capturada por el worker de audio en vivo (sistema o micrófono)."""
    est = _cargar_estado()
    if not est.get("activo") or est.get("escucha_pausada"):
        return

    # Si viene por micrófono y es una consulta manual directa o comando de control, usar interceptar_chat
    if clave_fuente == "mic":
        t_low = _norm(txt)
        es_ctrl = any(k in t_low for k in (
            "apaga el copiloto", "exporta el copiloto", "pausa la escucha", "reanuda la escucha",
            "cambia el copiloto", "abre el word del copiloto",
        ))
        parsed_manual = _parsear_consulta_manual(txt, est.get("participantes") or {})
        if es_ctrl or parsed_manual:
            res_man = interceptar_chat(txt, origen="voz_vivo")
            if res_man:
                tmp = f"{RUTA_COLA_COPILOTO}.tmp.{os.getpid()}.{threading.get_ident()}"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(res_man)
                plataforma.reemplazar_atomico(tmp, RUTA_COLA_COPILOTO)
            return

    esp = est.get("especialidad") or _detectar_especialidad(txt)
    actor, etq_base = _inferir_actor_en_vivo(txt, esp)
    etiqueta_fuente = "Sistema" if clave_fuente == "sistema" else "Mic"
    etiqueta_actor = f"{etq_base} · {etiqueta_fuente}"

    prevs = est.get("intervenciones", [])
    analisis = analizar_intervencion(
        txt, esp, est.get("contexto", ""), prevs,
        modo_turno="sala", actor=actor,
    )
    hora = datetime.now().strftime("%H:%M:%S")
    item = {
        "hora": hora,
        "modo": "sala",
        "actor": actor,
        "actor_display": etiqueta_actor,
        "texto_escuchado": txt,
        "analisis_argumento": analisis.get("analisis_argumento", ""),
        "diagnostico": analisis.get("diagnostico", ""),
        "posibles_respuestas": analisis.get("posibles_respuestas", []),
        "que_decir": analisis.get("que_decir", ""),
        "nota_clave": analisis.get("nota_clave", ""),
    }
    prevs.append(item)
    est["activo"] = True
    est["intervenciones"] = prevs
    _guardar_estado(est)
    _publicar_en_chat_avatar(item, len(prevs))


def interceptar_chat(texto, origen="chat"):
    t = _norm(texto)
    if not t:
        return None
    if not _cargar_estado().get("activo") and re.match(
        r"^(?:que es|que significa|que hace|como\b|explicame|explica|"
        r"cuentame|dime como|cual\b|cuales\b|por que|para que)\b",
        t.lstrip("¿¡ "),
    ):
        return None
    _es_ext, _ = extraer_consulta_externa(texto)
    if _es_ext:
        return None
    if any(k in t for k in ("modo companero", "modo compañero", "companero de pantalla", "compañero de pantalla")):
        return None
    if not any(d in t for d in ("copiloto", "debater", "testigo", "juez", "contraparte", "sala")) and any(
        k in t for k in (
            "salir del modo estudio", "modo estudio", "temporizador", "pomodoro",
            "genera un memorial", "redactame un memorial", "redacta un memorial", "redacta una tutela",
            "revisa los procesos", "revisa mis procesos", "como van los procesos", "como van mis procesos",
            "informe de procesos", "informe de los procesos", "cuadro de procesos", "mis procesos", "los procesos",
            "publicaciones procesales", "computo de terminos", "control de terminos", "terminos procesales",
            "audita el memorial", "auditar memorial", "revisa el memorial",
            "acta de conciliacion", "constancia de inasistencia", "constancia de no acuerdo",
            "bitacora", "informe de gestion", "agrega el radicado", "registra el radicado",
            "control cachyos", "narracion", "que has aprendido",
        )
    ):
        return None

    if any(k in t for k in (
        "exporta el copiloto", "guarda el copiloto", "finaliza y guarda el copiloto", "cerrar y exportar copiloto",
    )):
        return detener_copiloto(exportar=True)

    if any(k in t for k in (
        "apaga el copiloto", "apagar copiloto", "cierra el copiloto", "cerrar copiloto",
        "desactiva el copiloto", "desactivar copiloto", "salir del copiloto",
        "deten el copiloto", "detén el copiloto", "termina el copiloto", "finaliza el copiloto",
    )):
        detener_copiloto(exportar=False)
        return "Copiloto apagado. Escucha detenida e historial guardado en Copiloto_Audiencia_En_Vivo.docx."

    if any(k in t for k in (
        "pausa la escucha del copiloto", "pausar escucha del copiloto", "pausa el copiloto", "copiloto en pausa",
    )):
        est = _cargar_estado()
        if est.get("activo"):
            est["escucha_pausada"] = True
            _escribir_estado_atomico(est)
            return "Escucha automática del copiloto en pausa. Puedes seguir consultándome manualmente cuando quieras."

    if any(k in t for k in (
        "reanuda la escucha del copiloto", "reanudar escucha del copiloto", "reanuda el copiloto", "activa la escucha del copiloto",
    )):
        est = _cargar_estado()
        if est.get("activo"):
            est["escucha_pausada"] = False
            _escribir_estado_atomico(est)
            return "Escucha automática del copiloto reanudada."

    if "cambia el copiloto a modo debate" in t or "pasa el copiloto a modo debate" in t:
        est = _cargar_estado()
        if est.get("activo"):
            est["especialidad"] = "debate"
            _guardar_estado(est)
            return "Copiloto cambiado a modo DEBATE."
        return iniciar_copiloto("activa el copiloto de debate")

    if "cambia el copiloto a modo juridico" in t or "pasa el copiloto a modo juridico" in t:
        est = _cargar_estado()
        if est.get("activo"):
            est["especialidad"] = "juridico"
            _guardar_estado(est)
            return "Copiloto cambiado a modo JURÍDICO."
        return iniciar_copiloto("activa el copiloto de audiencia")

    if any(k in t for k in (
        "abre el word del copiloto", "abrir word del copiloto",
        "abre el word de audiencia", "muestra el word del copiloto",
    )):
        actualizar_word_copiloto(_cargar_estado(), abrir=True)
        return "Word del copiloto abierto en ONLYOFFICE."

    disparadores = (
        "activa el copiloto", "activar copiloto", "copiloto de audiencia",
        "copiloto en vivo", "modo copiloto", "modo debate",
        "copiloto de debate", "copiloto debate", "copiloto juridico",
        "copiloto jurídico", "copiloto manual", "asistente en vivo", "asistente de debate",
    )
    if any(d in t for d in disparadores):
        return iniciar_copiloto(texto)

    est = _cargar_estado()
    participantes = est.get("participantes") or {}

    m_reg = re.match(
        r"^(?:(?:el|la|los|las)\s+)?(?P<rol>debater\s*1|debater\s*2|orador\s*1|orador\s*2|juez|jueza|jueces|jurado|panel)\s+"
        r"(?:es|son|se\s+llama|se\s+llaman)\s+(?P<nombres>.+)$",
        texto.strip(),
        re.I,
    )
    m_reg_inv = re.match(
        r"^(?P<nombres>[A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9 _.-]{2,40}?)\s+(?:es|son)\s+(?:el\s+|la\s+|los\s+|las\s+)?"
        r"(?P<rol>debater\s*1|debater\s*2|orador\s*1|orador\s*2|juez|jueza|jueces|jurado|panel)\s*$",
        texto.strip(),
        re.I,
    )
    if est.get("activo") and (m_reg or m_reg_inv):
        m_r = m_reg or m_reg_inv
        rol_raw = re.sub(r"\s+", " ", m_r.group("rol").lower().strip()).replace("debater1", "debater 1").replace("debater2", "debater 2")
        rol_norm = "juez" if any(k in rol_raw for k in ("juez", "jurado", "panel")) else rol_raw
        lista_n = [n.strip(" .") for n in re.split(r",|\by\b|\be\b", m_r.group("nombres")) if n.strip(" .")]
        for nom in lista_n:
            participantes[_norm(nom)] = {"nombre": nom, "rol": rol_norm}
        est["participantes"] = participantes
        _guardar_estado(est)
        return f"✅ Registrado en debate: {', '.join(lista_n)} → {rol_norm.upper()}."

    parsed = _parsear_consulta_manual(texto, participantes)
    if parsed or est.get("activo"):
        if parsed:
            modo_turno = parsed["modo_turno"]
            actor = parsed["actor"]
            etiqueta_actor = parsed["actor_display"]
            dicho = parsed["dicho"]
            pide_preguntas = parsed["pide_preguntas"]
        else:
            modo_turno = "instruccion"
            actor = "usuario"
            etiqueta_actor = "Usuario"
            dicho = texto.strip()
            pide_preguntas = bool(re.search(r"\b(pregunta|preguntas|contrainterrog|poi)\b", t))

        # Si el copiloto estaba apagado y entra por consulta manual natural, iniciar sesión manual silenciosa
        if not est.get("activo"):
            esp_init = _detectar_especialidad(texto)
            caso_init, ctx_init = _buscar_contexto(texto, esp_init)
            est = {
                "activo": True,
                "especialidad": esp_init,
                "caso": caso_init,
                "contexto": ctx_init,
                "modo_fuente": "manual",
                "escucha_pausada": False,
                "participantes": participantes,
                "intervenciones": [],
            }

        esp = est.get("especialidad") or _detectar_especialidad(texto)
        if actor in ("juez", "jueza", "despacho") and esp != "debate":
            esp = "juridico"

        prevs = est.get("intervenciones", [])
        analisis = analizar_intervencion(
            dicho, esp, est.get("contexto", ""), prevs,
            modo_turno=modo_turno, actor=actor, pide_preguntas=pide_preguntas,
        )
        hora = datetime.now().strftime("%H:%M:%S")
        item = {
            "hora": hora,
            "modo": modo_turno,
            "actor": actor,
            "actor_display": etiqueta_actor,
            "texto_escuchado": dicho,
            "analisis_argumento": analisis.get("analisis_argumento", ""),
            "diagnostico": analisis.get("diagnostico", ""),
            "posibles_respuestas": analisis.get("posibles_respuestas", []),
            "que_decir": analisis.get("que_decir", ""),
            "nota_clave": analisis.get("nota_clave", ""),
        }
        prevs.append(item)
        est["activo"] = True
        est["intervenciones"] = prevs
        _guardar_estado(est)

        if origen == "voz_vivo":
            return _formatear_respuesta_chat(item, len(prevs), modo_origen="vivo")

        resp_chat = _formatear_respuesta_chat(item, len(prevs), modo_origen="manual")
        return resp_chat + "\n\n📄 Actualizado también en Copiloto_Audiencia_En_Vivo.docx."

    return None

if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--worker-vivo":
        esp_arg = sys.argv[2] if len(sys.argv) > 2 else "debate"
        caso_arg = sys.argv[3] if len(sys.argv) > 3 else ("DEBATE EN VIVO" if esp_arg == "debate" else "AUDIENCIA EN VIVO")
        ctx_arg = sys.argv[4] if len(sys.argv) > 4 else caso_arg
        modo_arg = sys.argv[5] if len(sys.argv) > 5 else "ambos"
        _worker_vivo(esp_arg, caso_arg[:140], ctx_arg[:350], modo_arg)
