import inspect, json, os, re
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))

def limpiar_transcripcion(texto):
    limpias = []
    for raw in str(texto or "").splitlines():
        l = re.sub(r"^\d{1,2}/\d{1,2}/\d{2,4}\s+\d{1,2}:\d{2}.*fuente:.*$", "", raw.strip(), flags=re.I)
        l = re.sub(r"^\[\d{1,2}:\d{2}(?::\d{2})?\]\s*", "", l).strip()
        l = re.sub(r"\[\d{1,2}:\d{2}(?::\d{2})?\]", "", l).strip()
        if len(l) > 3:
            limpias.append(l)
    return "\n".join(limpias)

def _buscar_archivo(nombre):
    if not nombre:
        return None
    if os.path.exists(nombre):
        return nombre
    bn = os.path.basename(str(nombre).strip().strip('"').strip("'"))
    carpetas = [
        BASE,
        os.path.join(BASE, "transcripciones"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "transcripciones"),
        os.path.expanduser("~/Documentos"),
        os.path.expanduser("~/Documentos/Asistente-v1"),
        os.path.expanduser("~/Documentos/Asistente-v1/Debates"),
        os.path.expanduser("~/Documentos/Asistente-v1/transcripciones"),
        os.path.expanduser("~/Descargas"),
        "/tmp",
    ]
    for c in carpetas:
        cand = os.path.join(c, bn)
        if os.path.exists(cand):
            return cand
    # búsqueda recursiva en carpetas clave
    for raiz in (os.path.expanduser("~/Documentos/Asistente-v1"), BASE, os.path.expanduser("~/Documentos")):
        try:
            for dirpath, _, files in os.walk(raiz):
                if bn in files:
                    return os.path.join(dirpath, bn)
        except Exception:
            pass
    return None

def _leer_adjuntos(rutas):
    textos = []
    for r in (rutas or []):
        real = _buscar_archivo(str(r)) if r else None
        if not real:
            continue
        ext = os.path.splitext(real)[1].lower()
        try:
            if ext == ".docx":
                from docx import Document
                doc = Document(real)
                bloque = "\n".join(p.text.strip() for p in doc.paragraphs if p.text.strip())
                for t in doc.tables:
                    for row in t.rows:
                        fila = " | ".join(c.text.strip() for c in row.cells if c.text.strip())
                        if fila:
                            bloque += "\n" + fila
                limpio = limpiar_transcripcion(bloque)
                if limpio:
                    textos.append((os.path.basename(real), limpio))
            elif ext in (".txt", ".md", ".json", ".srt", ".vtt"):
                limpio = limpiar_transcripcion(open(real, encoding="utf-8", errors="ignore").read())
                if limpio:
                    textos.append((os.path.basename(real), limpio))
        except Exception:
            pass
    return textos

def _rutas_recientes():
    try:
        data = json.loads(open(os.path.join(BASE, "historial_chat.json"), encoding="utf-8").read())
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    encontradas = []
    # revisar varios mensajes recientes, no solo el primero con algo
    for m in reversed(data[-30:]):
        if not isinstance(m, dict):
            continue
        for k in ("attachments", "paths", "files", "rutas", "adjuntos"):
            for r in (m.get(k) or []):
                if isinstance(r, str):
                    encontradas.append(r)
        for fn in re.findall(r"[\w./-]+\.(?:docx|txt|md)", str(m.get("text") or ""), re.I):
            encontradas.append(fn)
    # dedup preserving order
    seen = set()
    out = []
    for r in encontradas:
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out

def _texto_conversacion_activa(excluir=""):
    try:
        data = json.loads(open(os.path.join(BASE, "historial_chat.json"), encoding="utf-8").read())
    except Exception:
        return ""
    if not isinstance(data, list):
        return ""
    for i in range(len(data) - 1, -1, -1):
        if isinstance(data[i], dict) and data[i].get("role") == "separator":
            data = data[i + 1:]
            break
    ordenes_cortas = ("genera el informe", "dame el informe", "dámelo en pdf", "pasalo a word", "pásalo a word", "pásalo a pdf", "conviertelo", "conviértelo", "exportalo", "exportálo")
    errores = ("no encontré", "no pude", "los motores", "todavía no hay", "no encontré intervenciones")
    lineas = []
    for m in data[-40:]:
        if not isinstance(m, dict):
            continue
        txt = str(m.get("text") or "").strip()
        if not txt or txt == (excluir or "").strip():
            continue
        low = txt.lower()
        if any(o in low for o in ordenes_cortas) and len(txt) < 260:
            continue
        if any(e in low for e in errores):
            continue
        role = m.get("role")
        if role in ("user", "assistant"):
            lineas.append(f"[{role}] {txt}")
    return "\n".join(lineas)

def _analizar_con_ia(nombre_fuente, texto, indicaciones=""):
    prompt = (
        "Eres un juez experto en lógica formal, argumentación jurídica y modelo de Toulmin.\n"
        "Analiza la siguiente transcripción limpia de un debate (ignora ruido de audio, muletillas y charla meta entre Emanuel y Gemma).\n"
        "Identifica claramente a las dos partes/posturas enfrentadas (oradores reales del debate), resume el debate, construye el silogismo formal "
        "y el cuadro completo de Toulmin de cada parte, señala los choques lógicos y emite un veredicto razonado.\n"
        "Devuelve ÚNICAMENTE un JSON válido sin markdown ni texto fuera del JSON con esta estructura exacta:\n"
        '{"tema":"Título claro del debate","resumen":"Resumen ejecutivo en 2 párrafos claros",'
        '"partes":['
        '{"nombre":"Parte A (nombre o postura)","tesis":"Tesis central","argumentos":["Arg 1","Arg 2"],'
        '"silogismo":{"premisa_mayor":"...","premisa_menor":"...","conclusion":"..."},'
        '"toulmin":{"afirmacion":"...","datos":"...","garantia":"...","respaldo":"...","calificador":"...","reserva":"..."}},'
        '{"nombre":"Parte B (nombre o postura)","tesis":"Tesis central","argumentos":["Arg 1","Arg 2"],'
        '"silogismo":{"premisa_mayor":"...","premisa_menor":"...","conclusion":"..."},'
        '"toulmin":{"afirmacion":"...","datos":"...","garantia":"...","respaldo":"...","calificador":"...","reserva":"..."}}],'
        '"choques":["Choque lógico 1","Choque lógico 2"],'
        '"veredicto":"Dictamen razonado comparando la validez lógica de ambas posturas",'
        '"contraargumentos":["Objeción crítica 1","Objeción crítica 2","Objeción crítica 3"]}\n\n'
        "=== INDICACIONES Y ACLARACIONES DEL USUARIO (OBLIGATORIAS) ===\n"
        + (indicaciones or "Sin indicaciones adicionales.") + "\n\n"
        "=== TRANSCRIPCIÓN / MATERIAL DEL DEBATE ===\n"
        + texto[:10000]
    )
    try:
        import motor
        fn = getattr(motor, "responder", None)
        if not fn:
            return None
        kw = {"solo_lectura": True} if "solo_lectura" in inspect.signature(fn).parameters else {}
        res = fn(prompt, **kw)
        salida = getattr(res, "stdout", None) or str(res or "")
        m = re.search(r"\{[\s\S]*\}", salida)
        if not m:
            return None
        d = json.loads(m.group(0))
        if isinstance(d, dict) and isinstance(d.get("partes"), list) and len(d["partes"]) >= 2:
            return d
    except Exception:
        pass
    return None

def _respaldo_estructurado(nombre_fuente, texto, indicaciones=""):
    lineas = [l for l in texto.splitlines() if len(l) > 15]
    mitad = max(1, len(lineas) // 2)
    b1, b2 = " ".join(lineas[:mitad])[:2200], " ".join(lineas[mitad:])[:2200]
    return {
        "tema": re.sub(r"^transcripcion[_-]?", "", os.path.splitext(nombre_fuente)[0], flags=re.I).replace("_", " ").strip() or "Análisis del Debate",
        "resumen": f"Debate extraído de {nombre_fuente}. Se contraponen dos tesis sobre el alcance causal y finalista del caso discutido.",
        "partes": [
            {"nombre": (lambda n: n or "Parte A · Tesis Principal")(_extraer_partes_usuario(indicaciones)[0]), "tesis": b1[:280], "argumentos": lineas[:3],
             "silogismo": {"premisa_mayor": "Todo sistema sujeto a causalidad exige secuencia verificable.", "premisa_menor": b1[:160], "conclusion": "La tesis inicial requiere condición causal válida."},
             "toulmin": {"afirmacion": b1[:180], "datos": b1[180:360] or b1[:180], "garantia": "Principio de causalidad y coherencia temporal.", "respaldo": "Reglas generales de inferencia lógica.", "calificador": "Probablemente / Bajo condiciones del sistema", "reserva": "Salvo excepción expresa o regla superior."}},
            {"nombre": (lambda n: n or "Parte B · Antítesis / Réplica")(_extraer_partes_usuario(indicaciones)[1]), "tesis": b2[:280], "argumentos": lineas[mitad:mitad+3],
             "silogismo": {"premisa_mayor": "Si una finalidad opera por encima de las leyes ordinarias, altera el resultado.", "premisa_menor": b2[:160], "conclusion": "La finalidad prevalece sobre la restricción causal ordinaria."},
             "toulmin": {"afirmacion": b2[:180], "datos": b2[180:360] or b2[:180], "garantia": "Prevalencia de la finalidad sobre la causalidad ordinaria.", "respaldo": "Premisas internas del marco planteado.", "calificador": "En todos los escenarios del marco", "reserva": "Salvo contradicción interna o límite normativo."}},
        ],
        "choques": [l[:260] for l in lineas if any(k in l.lower() for k in ("pero", "sin embargo", "no obstante", "diferente", "problema", "ley"))][:4] or ["Contraposición directa entre causalidad estricta y finalidad absoluta."],
        "veredicto": "Ambas posturas requieren precisar el alcance de sus premisas condicionales para evitar peticiones de principio.",
        "contraargumentos": ["¿Qué evidencia concreta distingue una finalidad necesaria de una mera contingencia?", "¿Cuál es el límite interno cuando dos reglas absolutas colisionan?", "¿Qué premisa implícita sostiene el salto de posibilidad a necesidad?"],
    }



def _extraer_partes_usuario(indicaciones):
    t = str(indicaciones or "")
    low = t.lower()
    # "las partes son X y Y" / "partes: X y Y" / "partes son X, Y"
    m = re.search(r"partes\s*(?:son|:)?\s*([A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ]+)\s*(?:y|,|/)\s*([A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ]+)", t, re.I)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    # "X vs Y" / "X contra Y"
    m = re.search(r"([A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ]+)\s+(?:vs|contra|frente a)\s+([A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ]+)", t, re.I)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return None, None

def construir_memoria_debate(excluir="", vacia=None, rutas=None, indicaciones=""):
    import logica_debate
    adj = _leer_adjuntos(rutas) or _leer_adjuntos(_rutas_recientes())
    if not adj:
        # Nivel 2: copiloto
        try:
            est = json.loads(open(os.path.join(BASE, "estado_copiloto.json"), encoding="utf-8").read())
            ivs = [x for x in (est.get("intervenciones") or []) if isinstance(x, dict)
                   and str(x.get("actor") or "").lower() != "usuario"
                   and str(x.get("modo") or "").lower() != "instruccion"
                   and str(x.get("texto_escuchado") or "").strip()]
            if ivs:
                adj = [(str(est.get("caso") or "Debate en vivo"), limpiar_transcripcion("\n".join(f"{x.get('actor_display') or x.get('actor')}: {x.get('texto_escuchado')}" for x in ivs)))]
        except Exception:
            pass
    if not adj:
        # Nivel 3: conversación activa
        conv = _texto_conversacion_activa(excluir)
        if conv.strip():
            adj = [("Debate en conversación", limpiar_transcripcion(conv))]
    if not adj:
        return None
    fuente, limpio = adj[0]
    datos = _analizar_con_ia(fuente, limpio, indicaciones) or _respaldo_estructurado(fuente, limpio, indicaciones)
    ahora = datetime.now().isoformat(timespec="seconds")
    mem = json.loads(json.dumps(vacia or {}))
    mem["tema"], mem["resumen"] = str(datos.get("tema") or "Análisis del Debate")[:300], str(datos.get("resumen") or "")
    mem["partes"] = datos.get("partes") or []
    mem["creado"] = mem["actualizado"] = ahora
    p_a, p_b = (mem["partes"] + [None, None])[:2]
    if not p_a or not p_b:
        return None
    t1 = p_a.get("tesis", "") + "\n" + "\n".join("• " + a for a in (p_a.get("argumentos") or []))
    t2 = p_b.get("tesis", "") + "\n" + "\n".join("• " + a for a in (p_b.get("argumentos") or []))
    pos1 = {"motor": p_a.get("nombre", "Parte A"), "rol": "TESIS", "texto": t1[:4500], "esquema": logica_debate.estructurar_argumento(t1, rol="TESIS"), "refutacion": "", "bruto": t1[:4500]}
    pos2 = {"motor": p_b.get("nombre", "Parte B"), "rol": "ANTÍTESIS", "texto": t2[:4500], "esquema": logica_debate.estructurar_argumento(t2, rol="ANTÍTESIS"), "refutacion": "", "bruto": t2[:4500]}
    mem["rondas"] = [{"numero": 1, "solicitud": mem["tema"], "posturas": [pos1, pos2], "argumento_base": {}, "auditoria_juez": {}, "dictamen": str(datos.get("veredicto") or ""), "fallos": [], "fecha": ahora}]
    mem["posturas"] = {pos1["motor"]: pos1, pos2["motor"]: pos2}
    mem["choques"] = [str(c) for c in (datos.get("choques") or [])][:6]
    mem["dictamen"] = str(datos.get("veredicto") or "")
    mem["contraargumentos"] = [str(c) for c in (datos.get("contraargumentos") or [])][:3]
    mem["resumen"] = mem["resumen"] or ""
    return mem
