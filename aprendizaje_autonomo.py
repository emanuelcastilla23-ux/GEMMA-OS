import hashlib, json, os, re, threading, time, unicodedata
import persistencia_json
import subprocess_compat as subprocess
from datetime import date, datetime

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_MEMORIA = os.path.join(os.environ.get("GEMMA_MEMORIA_DIR") or BASE, "memoria_aprendizaje.json")
RUTA_CACHE_IA = os.path.join(os.environ.get("GEMMA_MEMORIA_DIR") or BASE, "cache_redaccion_ia.json")
RUTA_CONOCIMIENTO = os.path.join(os.environ.get("GEMMA_MEMORIA_DIR") or BASE, "conocimiento_integral.json")
RUTA_RADICADOS = os.path.join(BASE, "radicados.json")
RUTA_TERMINOS = os.path.join(BASE, "terminos.json")
RUTA_BITACORA = os.path.expanduser("~/Documentos/Asistente/Bitacora/bitacora_gestion.json")

_LOCK = threading.RLock()

MODULOS_PERMITIDOS = {
    "bitacora_consultorio",
    "enrutador_intenciones",
    "reglas_permanentes",
    "conciliacion",
    "companero_pantalla",
    "copiloto_audiencia",
    "guion_audiencia",
    "gestion_radicados",
    "terminos_rama",
    "vigilancia_rama",
    "auditor_memorial",
    "generar_memorial",
    "temporizadores",
    "control_cachyos",
    "mezclador_narracion",
    "modo_estudio",
}

MODULOS_SIN_VIA_RAPIDA = {"companero_pantalla", "reglas_permanentes", "conciliacion", "enrutador_intenciones", "vigilancia_rama"}

_TRIVIALES = {
    "hola", "buenas", "buenos dias", "buenas tardes", "buenas noches",
    "gracias", "muchas gracias", "ok", "dale", "listo", "vale", "perfecto",
    "si", "no", "basta", "ya basta", "que opinas", "como ves",
}

_PATRONES_CORRECCION = (
    r"\b(?:eso\s+est[aá]\s+mal|as[ií]\s+no\s+es|te\s+equivocaste|corrige\s+eso)\b",
    r"\bte\s+dije\s+que\b",
)

_PATRONES_EXCEPCION_PUNTUAL = (
    r"\bno\s+uses\s+(?:(?:ese|este|el|un)\s+)?formato\b",
    r"\bsin\s+(?:(?:ese|este|el|un)\s+)?formato\b",
    r"\bformato\s+(?:minimalista|libre)\b",
    r"\bsolo\s+(?:por\s+)?esta\s+vez\b",
    r"\bpor\s+esta\s+vez\b",
)

_RE_HISTORIAL_MEMORIA = re.compile(
    r"\[Contexto:\s*conversaci[oó]n reciente\..*?\[Mensaje actual\]\s*",
    re.S | re.I,
)


def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()


def _es_excepcion_puntual(texto):
    t = _norm(texto)
    return any(re.search(p, t) for p in _PATRONES_EXCEPCION_PUNTUAL)


def _es_correccion_explicita(texto):
    t = _norm(texto)
    if _es_excepcion_puntual(t):
        return False
    return any(re.search(p, t) for p in _PATRONES_CORRECCION)


def _sugerencia_regla_permanente(texto):
    raw = re.sub(r"\s+", " ", (texto or "")).strip().rstrip(".!? ")
    patron = re.search(r"(?i)\bte\s+dije\s+que\s+(.+)$", raw)
    if patron and len(patron.group(1).strip()) >= 8:
        regla = patron.group(1).strip()
    else:
        patron = re.search(r"(?i)\b(?:eso\s+est[aá]\s+mal|as[ií]\s+no\s+es|te\s+equivocaste|corrige\s+eso)\b[,;:]?\s*(.*)$", raw)
        regla = patron.group(1).strip(" ,.;:") if patron else ""
    if len(regla) < 8:
        regla = "Verifica el dato señalado y pregunta qué corrección concreta debo aplicar si no está clara"
    return "Sugerencia: puedes fijarlo con «Regla permanente: " + regla[:200] + "»."


def _firma_intencion(texto):
    t = _norm(texto)
    t = re.sub(r"\b\d{6,23}\b", "#NUM#", t)
    palabras = [w for w in re.findall(r"[a-z0-9#]+", t) if len(w) >= 3 or w in ("no", "ni", "sin")]
    return " ".join(palabras[:10])


def _cargar_json(ruta, defecto):
    with _LOCK:
        tipo = type(defecto) if defecto is not None else None
        datos, _ = persistencia_json.leer_json_seguro(
            ruta,
            lambda: json.loads(json.dumps(defecto)),
            tipo_esperado=tipo,
            respaldar_corrupto=True,
            usar_lock=True,
        )
        return datos


def _guardar_json(ruta, data):
    with _LOCK:
        persistencia_json.escribir_json_atomico(ruta, data, usar_lock=True)


def _es_ruta_rapida_valida(firma, modulo):
    if modulo in MODULOS_SIN_VIA_RAPIDA:
        return False
    if not firma or firma in _TRIVIALES:
        return False
    palabras = firma.split()
    if len(palabras) < 3 and len(firma) < 15:
        return False
    # No almacenar negaciones ni correcciones como vías rápidas
    if any(w in ("no", "ni", "sin", "nunca", "porque", "por") for w in palabras):
        return False
    # Evitar almacenar turnos narrativos de audiencia o preguntas conversacionales libres
    if modulo == "copiloto_audiencia" and any(
        firma.startswith(p) for p in ("contraparte ", "juez ", "testigo ", "dame preguntas", "entiendes ", "escuchas ")
    ):
        return False
    if modulo == "auditor_memorial" and not any(
        k in firma for k in ("audita", "auditar", "revisa", "verifica", "errores", "memorial", "demanda", "subsanacion", "anexos")
    ):
        return False
    return True


def _cargar_memoria():
    defecto = {
        "autonomia_activa": True,
        "rutas_rapidas": {},
        "habitos": {},
        "secuencias": {},
        "ultima_accion": None,
        "total_optimizaciones": 0,
        "tiempo_ahorrado_seg": 0.0,
        "procesos_inteligencia": {
            "consultas_totales": 0,
            "consultas_instantaneas": 0,
            "descargas_omitidas": 0,
            "horas_publicacion_despachos": {},
            "actividad_radicados": {},
            "ultimo_excel_listo": "",
            "ultimo_chequeo_ts": 0.0,
            "ultima_fecha_terminos": "",
        },
    }
    mem = _cargar_json(RUTA_MEMORIA, defecto)
    for k, v in defecto.items():
        if isinstance(v, dict):
            mem.setdefault(k, {})
            for sub_k, sub_v in v.items():
                mem[k].setdefault(sub_k, sub_v)
        else:
            mem.setdefault(k, v)

    # Purgar rutas rápidas contaminadas o ambiguas
    rr = mem.get("rutas_rapidas", {})
    if isinstance(rr, dict):
        limpias = {
            f: info for f, info in rr.items()
            if isinstance(info, dict) and _es_ruta_rapida_valida(f, info.get("modulo", ""))
        }
        if len(limpias) != len(rr):
            mem["rutas_rapidas"] = limpias
            _guardar_json(RUTA_MEMORIA, mem)
    return mem


def _cargar_conocimiento():
    defecto = {
        "preferencias_reglas": [],
        "casos_entidades": {},
        "episodios_recientes": [],
        "temas_frecuentes": {},
        "total_aprendizajes": 0,
    }
    con = _cargar_json(RUTA_CONOCIMIENTO, defecto)
    for k, v in defecto.items():
        if isinstance(v, dict) and not isinstance(con.get(k), dict):
            con[k] = dict(v)
        elif isinstance(v, list) and not isinstance(con.get(k), list):
            con[k] = list(v)
        elif k not in con:
            con[k] = v
    return con


def _sync_agentmemory_async(contenido, conceptos):
    txt = (contenido or "").strip()
    if len(txt) < 12 and "correccion" not in (conceptos or []):
        return

    def _run():
        try:
            import memoria_agente
            if memoria_agente.disponible():
                memoria_agente.guardar_memoria(txt, conceptos)
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


def _extraer_reglas_usuario(texto):
    """Detecta preferencias durables, instrucciones de formato o correcciones explícitas."""
    raw = (texto or "").strip()
    if not raw or (len(raw) < 12 and not _es_correccion_explicita(raw)):
        return []
    t = _norm(raw)

    if _es_excepcion_puntual(t):
        return []

    patrones_regla = (
        r"\b(?:de\s+ahora\s+en\s+adelante|a\s+partir\s+de\s+ahora|en\s+adelante)\b",
        r"\b(?:siempre\s+que|cada\s+vez\s+que|cuando\s+te\s+pida)\b",
        r"\b(?:prefiero\s+que|me\s+gusta\s+que|quiero\s+que\s+siempre|usa\s+siempre|pon\s+siempre)\b",
        r"\b(?:nunca\s+uses|nunca\s+pongas|no\s+vuelvas\s+a|evita\s+siempre|prohibido\s+que)\b",
        r"\b(?:ten\s+en\s+cuenta\s+que|no\s+olvides\s+que|recuerda\s+que)\b",
        r"\b(?:te\s+equivocaste|eso\s+est[aá]\s+mal|as[ií]\s+no\s+es|corrige\s+eso|en\s+realidad\s+(?:es|son|se\s+llama))\b",
        r"\bte\s+dije\s+que\b",
    )
    es_regla = any(re.search(p, t) for p in patrones_regla)
    if not es_regla:
        return []

    # Evitar guardar peticiones puntuales de acción ("recuerda revisar los procesos", etc.) como regla permanente
    if re.search(r"^(?:por\s+favor\s+)?(?:olvida|borra)\s+(?:la\s+)?regla\b", t):
        return []

    fragmentos = [f.strip(" .;\n") for f in re.split(r"[\n;]+", raw) if len(f.strip()) >= 12]
    encontradas = []
    for frag in fragmentos:
        fn = _norm(frag)
        if _es_excepcion_puntual(fn):
            continue
        if any(re.search(p, fn) for p in patrones_regla):
            limpia = re.sub(r"\s+", " ", frag).strip()[:280]
            tipo = "correccion" if re.search(r"\b(equivocaste|mal|asi no|corrige|en realidad|te dije)\b", fn) else "preferencia"
            encontradas.append((tipo, limpia))
    if not encontradas and len(raw) <= 280 and not _es_excepcion_puntual(t):
        tipo = "correccion" if re.search(r"\b(equivocaste|mal|asi no|corrige|en realidad|te dije)\b", t) else "preferencia"
        encontradas.append((tipo, re.sub(r"\s+", " ", raw).strip()))
    return encontradas[:3]


def _similitud_tokens(a, b):
    ta = {w for w in re.findall(r"[a-z0-9]{4,}", _norm(a))}
    tb = {w for w in re.findall(r"[a-z0-9]{4,}", _norm(b))}
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(1, min(len(ta), len(tb)))


def _detectar_archivo_en_texto(salida):
    m = re.search(r"((?:/home/|/Users/|[A-Za-z]:[\\/])[^\s\n\"']+\.(?:docx|xlsx|pdf|md))", salida or "", re.I)
    if m:
        return m.group(1)
    m2 = re.search(r"(~/[^\s\n\"']+\.(?:docx|xlsx|pdf|md))", salida or "", re.I)
    return os.path.expanduser(m2.group(1)) if m2 else ""


def _identificar_casos_mencionados(texto, salida=""):
    """Busca procesos de radicados.json mencionados en la consulta o resultado."""
    if not os.path.exists(RUTA_RADICADOS):
        return []
    try:
        datos_rad, _ = persistencia_json.leer_json_seguro(
            RUTA_RADICADOS, dict, tipo_esperado=dict, respaldar_corrupto=True
        )
        procesos = datos_rad.get("procesos", [])
    except Exception:
        return []
    combinado = _norm(f"{texto} {salida}")
    rads_en_texto = set(re.findall(r"\d{23}", re.sub(r"[\s-]+", "", f"{texto} {salida}")))
    hallados = []
    for p in procesos:
        rad = str(p.get("radicado", "")).strip()
        nom = _norm(p.get("nombre", ""))
        tokens = [w for w in nom.split() if len(w) >= 4]
        coincide_rad = bool(rad and rad in rads_en_texto)
        coincide_nom = bool(tokens and sum(1 for w in tokens if w in combinado) >= min(2, len(tokens)))
        if coincide_rad or coincide_nom:
            hallados.append(p)
    return hallados


def registrar_interaccion(texto_usuario, salida, modulo="motor_general"):
    """
    Aprende automáticamente de cada turno (módulos o motor general):
    - Consolida preferencias, reglas y correcciones del usuario.
    - Enriquece fichas de casos/clientes activos.
    - Registra episodios transversales entre módulos y sincroniza hitos con agentmemory.
    """
    txt = (texto_usuario or "").strip()
    out = (salida or "").strip()
    if not txt:
        return

    t_norm = _norm(txt)
    if t_norm in _TRIVIALES and len(out) < 80:
        return

    with _LOCK:
        con = _cargar_conocimiento()
        cambio = False

        # 1. Extraer y consolidar preferencias/reglas/correcciones
        nuevas_reglas = _extraer_reglas_usuario(txt)
        reglas = con.get("preferencias_reglas", [])
        ahora_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        for tipo_r, texto_r in nuevas_reglas:
            reemplazada = False
            for idx, r_ex in enumerate(reglas):
                if _similitud_tokens(r_ex.get("texto", ""), texto_r) >= 0.72:
                    reglas[idx] = {
                        "tipo": tipo_r,
                        "texto": texto_r,
                        "actualizado": ahora_str,
                        "usos": int(r_ex.get("usos", 1)) + 1,
                    }
                    reemplazada = True
                    break
            if not reemplazada:
                reglas.append({
                    "tipo": tipo_r,
                    "texto": texto_r,
                    "actualizado": ahora_str,
                    "usos": 1,
                })
                _sync_agentmemory_async(f"[{tipo_r.upper()}] {texto_r}", [tipo_r, "aprendizaje-integral"])
            con["total_aprendizajes"] = int(con.get("total_aprendizajes", 0)) + 1
            cambio = True
        con["preferencias_reglas"] = reglas[-30:]

        # 2. Actualizar fichas de casos/procesos mencionados
        archivo_gen = _detectar_archivo_en_texto(out)
        casos = _identificar_casos_mencionados(txt, out)
        for p in casos:
            clave = str(p.get("radicado") or p.get("nombre") or "").strip()
            if not clave:
                continue
            ficha = con["casos_entidades"].get(clave, {
                "nombre": p.get("nombre", ""),
                "radicado": p.get("radicado", ""),
                "despacho": p.get("despacho", ""),
                "notas": [],
            })
            if p.get("nombre"):
                ficha["nombre"] = p["nombre"]
            if p.get("despacho"):
                ficha["despacho"] = p["despacho"]
            ficha["ultimo_modulo"] = modulo
            ficha["ultima_actividad"] = ahora_str
            resumen_act = re.sub(r"\s+", " ", txt)[:140]
            ficha["ultima_solicitud"] = resumen_act
            if archivo_gen:
                ficha["ultimo_archivo"] = archivo_gen
            nota = f"[{datetime.now().strftime('%m-%d %H:%M')} · {modulo}] {resumen_act}"
            notas = [n for n in ficha.get("notas", []) if n != nota]
            notas.append(nota)
            ficha["notas"] = notas[-6:]
            con["casos_entidades"][clave] = ficha
            cambio = True

        # 3. Registrar episodio transversal si hubo acción o respuesta sustancial
        resumen_out = re.sub(r"\s+", " ", out).strip()
        if len(txt) >= 6 and (archivo_gen or len(resumen_out) >= 35 or modulo != "motor_general"):
            episodio = {
                "ts": time.time(),
                "fecha": ahora_str,
                "modulo": modulo,
                "solicitud": re.sub(r"\s+", " ", txt)[:160],
                "resultado": resumen_out[:200],
                "archivo": archivo_gen,
            }
            eps = con.get("episodios_recientes", [])
            # Evitar duplicar exactamente la misma interacción consecutiva
            if not (eps and eps[-1].get("solicitud") == episodio["solicitud"] and eps[-1].get("modulo") == modulo):
                eps.append(episodio)
                con["episodios_recientes"] = eps[-25:]
                cambio = True

            # Sincronizar hitos relevantes a agentmemory
            es_hito = modulo in ("generar_memorial", "auditor_memorial", "conciliacion", "guion_audiencia", "gestion_radicados") or bool(archivo_gen)
            if es_hito and "error" not in _norm(resumen_out[:40]):
                mem_txt = f"Actuación ({modulo}, {ahora_str}): Usuario pidió «{episodio['solicitud']}». Resultado: {episodio['resultado']}"
                if archivo_gen:
                    mem_txt += f" Archivo: {archivo_gen}"
                _sync_agentmemory_async(mem_txt, ["episodio", modulo])

        # 4. Perfil de temas frecuentes
        temas_kw = {
            "derecho_procesal": ("memorial", "demanda", "tutela", "subsanacion", "reposicion", "apelacion", "radicado", "juzgado", "audiencia", "conciliacion"),
            "debate_argumentacion": ("debate", "falacia", "premisa", "mocion", "refutacion", "poi", "debater"),
            "programacion_linux": ("python", "bash", "cachyos", "codigo", "script", "error", "bug", "html", "js"),
            "ajedrez": ("ajedrez", "lichess", "stockfish", "apertura", "gambito", "jaque"),
        }
        for tema, kws in temas_kw.items():
            if any(k in t_norm for k in kws):
                tf = con.get("temas_frecuentes", {})
                tf[tema] = int(tf.get(tema, 0)) + 1
                con["temas_frecuentes"] = tf
                cambio = True

        if cambio:
            _guardar_json(RUTA_CONOCIMIENTO, con)


def contexto_integral(texto="", modo="general", limite_chars=2200):
    """
    Construye un bloque compacto de conocimiento integral transversal para el motor principal
    y los módulos especializados (preferencias aprendidas, ficha del caso mencionado y actividad reciente).
    """
    con = _cargar_conocimiento()
    partes = []

    # 1. Reglas y preferencias aprendidas del usuario
    reglas = con.get("preferencias_reglas", [])
    if reglas:
        t_norm = _norm(texto)
        ordenadas = sorted(
            reglas,
            key=lambda r: (_similitud_tokens(r.get("texto", ""), t_norm), int(r.get("usos", 1))),
            reverse=True,
        )
        top_reglas = ordenadas[:6]
        lineas_r = [f"- ({r.get('tipo', 'regla')}) {r.get('texto', '')}" for r in top_reglas if r.get("texto")]
        if lineas_r:
            partes.append("Preferencias y correcciones aprendidas de Emanuel:\n" + "\n".join(lineas_r))

    # 2. Ficha viva del caso o proceso si la consulta menciona alguno
    casos_menc = _identificar_casos_mencionados(texto)
    if casos_menc:
        lineas_c = []
        # Cargar alertas de términos si existen
        alertas_term = {}
        if os.path.exists(RUTA_TERMINOS):
            try:
                td, _ = persistencia_json.leer_json_seguro(
                    RUTA_TERMINOS, dict, tipo_esperado=dict, respaldar_corrupto=True
                )
                for item in (td.get("todos_los_terminos_activos") or td.get("terminos") or []):
                    if isinstance(item, dict) and item.get("radicado"):
                        alertas_term[str(item["radicado"])] = item
            except Exception:
                pass
        for p in casos_menc[:2]:
            rad = str(p.get("radicado") or "").strip()
            nom = p.get("nombre", "")
            desp = p.get("despacho", "")
            ficha = con.get("casos_entidades", {}).get(rad) or con.get("casos_entidades", {}).get(nom) or {}
            desc = f"• {nom} ({rad})" + (f" | Despacho: {desp}" if desp else "")
            if rad in alertas_term:
                at = alertas_term[rad]
                desc += f" | Término: {at.get('concepto', '')} vence {at.get('fecha_vencimiento', '')} ({at.get('dias_restantes', '?')} días)"
            if ficha.get("ultimo_archivo"):
                desc += f" | Último doc generado: {ficha['ultimo_archivo']}"
            if ficha.get("notas"):
                desc += f" | Notas recientes: {'; '.join(ficha['notas'][-2:])}"
            lineas_c.append(desc)
        if lineas_c:
            partes.append("Contexto integral del caso mencionado:\n" + "\n".join(lineas_c))

    # 3. Episodios recientes entre módulos (continuidad real entre lo que pide y hace)
    eps = con.get("episodios_recientes", [])
    if eps:
        ahora_ts = time.time()
        recientes = [e for e in eps if (ahora_ts - float(e.get("ts", 0))) <= 14400][-5:]
        if not recientes:
            recientes = eps[-3:]
        lineas_e = []
        for e in recientes:
            arch = f" [Archivo: {e['archivo']}]" if e.get("archivo") else ""
            lineas_e.append(f"- [{e.get('fecha', '')} · {e.get('modulo', '')}] Pidió: «{e.get('solicitud', '')}» → {e.get('resultado', '')[:110]}{arch}")
        if lineas_e:
            partes.append("Actividad reciente entre módulos (continuidad):\n" + "\n".join(lineas_e))

    # 4. Últimos hitos de bitácora si la consulta o el modo trata sobre gestión jurídica
    if modo in ("general", "memorial") and any(k in _norm(texto) for k in ("bitacora", "gestion", "memorial", "audiencia", "conciliacion", "consultorio")):
        if os.path.exists(RUTA_BITACORA):
            try:
                evs, _ = persistencia_json.leer_json_seguro(
                    RUTA_BITACORA, list, tipo_esperado=list, respaldar_corrupto=True
                )
                if isinstance(evs, list) and evs:
                    ult = [f"- [{ev.get('fecha')} {ev.get('hora')}] {ev.get('accion')} ({ev.get('cliente') or 'N/A'}): {ev.get('detalle')}" for ev in evs[-3:]]
                    partes.append("Últimos registros en bitácora del Consultorio:\n" + "\n".join(ult))
            except Exception:
                pass

    if not partes:
        return ""
    bloque = "[CONOCIMIENTO INTEGRAL Y APRENDIZAJE ACUMULADO]\n" + "\n\n".join(partes) + "\n[FIN CONOCIMIENTO INTEGRAL]\n\n"
    if len(bloque) > limite_chars:
        bloque = bloque[:limite_chars - 30] + "\n[...]\n[FIN CONOCIMIENTO INTEGRAL]\n\n"
    return bloque


def instalar_cache_motor():
    try:
        import motor
    except Exception:
        return
    if getattr(motor, "_cache_aprendizaje_instalado", False):
        return

    ejecutar_original = motor.ejecutar

    def ejecutar_con_cache(
        prompt, rutas=None, sistema="", *, previo=None,
        modo_forzado=None, solo_lectura=False,
    ):
        contexto = sistema if previo is None else previo

        def ejecutar_sin_cache():
            opciones = {}
            if modo_forzado is not None:
                opciones["modo_forzado"] = modo_forzado
            if solo_lectura:
                opciones["solo_lectura"] = True
            return ejecutar_original(prompt, rutas, contexto, **opciones)

        if _es_correccion_explicita(prompt):
            resultado = ejecutar_sin_cache()
            respuesta = (getattr(resultado, "stdout", "") or "").strip()
            if respuesta and getattr(resultado, "returncode", 1) == 0:
                resultado.stdout = respuesta + "\n\n" + _sugerencia_regla_permanente(prompt)
            return resultado

        if modo_forzado is not None or solo_lectura:
            return ejecutar_sin_cache()

        mem = _cargar_memoria()
        p_low = (prompt or "").lower()
        es_pedido_complejo = (
            len(prompt or "") > 420
            or any(k in p_low for k in (
                "y ademas", "y además", "adicionalmente", "por otro lado",
                "analiza", "compara", "explica", "desglosa", "paso a paso",
                "en orden", "integramente", "íntegramente", "sin omitir",
            ))
        )
        # Solo usar caché en consultas cortas y estáticas cuando autonomía esté activa y no haya pedido complejo
        if mem.get("autonomia_activa", True) and not rutas and not es_pedido_complejo and len(prompt or "") <= 280:
            contexto_sin_historial = _RE_HISTORIAL_MEMORIA.sub("", contexto or "")
            contexto_estable = re.sub(r"\s+", " ", contexto_sin_historial).strip()
            huella_reglas = hashlib.sha256(contexto_estable.encode("utf-8")).hexdigest()[:16]
            perfil = ""
            modo_fn = getattr(motor, "modo", None)
            if callable(modo_fn):
                try:
                    perfil = str(modo_fn() or "").strip()
                except Exception:
                    perfil = ""
            clave_raw = f"v2||{perfil}||{huella_reglas}||{_norm(prompt)}"
            h = hashlib.sha256(clave_raw.encode("utf-8")).hexdigest()[:24]
            cache = _cargar_json(RUTA_CACHE_IA, {})
            if h in cache and isinstance(cache[h], dict) and cache[h].get("stdout"):
                entrada = dict(cache[h])
                entrada["usos"] = int(entrada.get("usos", 1)) + 1
                entrada["ultimo_uso"] = time.time()
                cache[h] = entrada
                _guardar_json(RUTA_CACHE_IA, cache)
                mem["total_optimizaciones"] = int(mem.get("total_optimizaciones", 0)) + 1
                mem["tiempo_ahorrado_seg"] = round(float(mem.get("tiempo_ahorrado_seg", 0.0)) + 8.5, 1)
                _guardar_json(RUTA_MEMORIA, mem)
                return subprocess.CompletedProcess(
                    args=["cache_aprendizaje"],
                    returncode=0,
                    stdout=entrada["stdout"],
                    stderr="",
                )

            t0 = time.time()
            res = ejecutar_sin_cache()
            dur = time.time() - t0
            out = (getattr(res, "stdout", "") or "").strip()
            if getattr(res, "returncode", 1) == 0 and len(out) >= 20 and "error" not in out.lower()[:40]:
                cache[h] = {
                    "stdout": out,
                    "usos": 1,
                    "guardado_en": datetime.now().strftime("%Y-%m-%d %H:%M"),
                    "ultimo_uso": time.time(),
                    "duracion_base": round(dur, 2),
                }
                while len(cache) > 120:
                    victima = min(
                        cache.keys(),
                        key=lambda k: (
                            int((cache.get(k) or {}).get("usos", 1)) if isinstance(cache.get(k), dict) else 1,
                            float((cache.get(k) or {}).get("ultimo_uso", 0.0)) if isinstance(cache.get(k), dict) else 0.0,
                        ),
                    )
                    cache.pop(victima, None)
                _guardar_json(RUTA_CACHE_IA, cache)
            return res

        return ejecutar_sin_cache()

    motor.ejecutar = ejecutar_con_cache
    motor._cache_aprendizaje_instalado = True


def evaluar_estrategia_procesos(procesos):
    """
    Decide si 'como van los procesos' puede resolverse de forma instantánea (<0.3s)
    o qué subprocesos deben ejecutarse según lo aprendido.
    """
    mem = _cargar_memoria()
    pi = mem["procesos_inteligencia"]
    pi["consultas_totales"] = int(pi.get("consultas_totales", 0)) + 1

    if not mem.get("autonomia_activa", True):
        _guardar_json(RUTA_MEMORIA, mem)
        return {"modo_rapido": False, "correr_descargas": True, "correr_terminos": True, "razon": "autonomia_pausada"}

    ahora = datetime.now()
    ahora_ts = time.time()
    ultimo_ts = float(pi.get("ultimo_chequeo_ts", 0.0))
    antiguedad_seg = ahora_ts - ultimo_ts
    ruta_excel_fija = os.path.expanduser("~/Documentos/Asistente/Informes_Rama/Publicaciones_Procesales_USB.xlsx")
    excel_previo = pi.get("ultimo_excel_listo", "")
    if (not excel_previo or not os.path.exists(excel_previo)) and os.path.exists(ruta_excel_fija):
        excel_previo = ruta_excel_fija
    tiene_excel_valido = bool(excel_previo and os.path.exists(excel_previo))

    # Si se agregó/modificó un proceso en radicados.json después del último chequeo, forzar consulta en vivo
    radicados_cambiaron = False
    try:
        if os.path.exists(RUTA_RADICADOS) and os.path.getmtime(RUTA_RADICADOS) > ultimo_ts:
            radicados_cambiaron = True
    except Exception:
        pass

    if tiene_excel_valido and not radicados_cambiaron and antiguedad_seg < 2700:
        pi["consultas_instantaneas"] = int(pi.get("consultas_instantaneas", 0)) + 1
        mem["total_optimizaciones"] = int(mem.get("total_optimizaciones", 0)) + 1
        mem["tiempo_ahorrado_seg"] = round(float(mem.get("tiempo_ahorrado_seg", 0.0)) + 14.0, 1)
        _guardar_json(RUTA_MEMORIA, mem)
        return {
            "modo_rapido": True,
            "excel_cache": excel_previo,
            "razon": f"revisado hace {max(1, int(antiguedad_seg // 60))} min (sin cambios esperados)",
        }

    es_fin_semana = ahora.weekday() >= 5
    es_madrugada_o_noche = ahora.hour >= 19 or (ahora.hour < 7 or (ahora.hour == 7 and ahora.minute < 30))
    if tiene_excel_valido and not radicados_cambiaron and (es_fin_semana or es_madrugada_o_noche) and antiguedad_seg < 50400:
        pi["consultas_instantaneas"] = int(pi.get("consultas_instantaneas", 0)) + 1
        mem["total_optimizaciones"] = int(mem.get("total_optimizaciones", 0)) + 1
        mem["tiempo_ahorrado_seg"] = round(float(mem.get("tiempo_ahorrado_seg", 0.0)) + 16.0, 1)
        _guardar_json(RUTA_MEMORIA, mem)
        return {
            "modo_rapido": True,
            "excel_cache": excel_previo,
            "razon": "fuera de horario de publicación judicial (último corte vigente)",
        }

    hoy_str = date.today().isoformat()
    correr_terminos = (pi.get("ultima_fecha_terminos") != hoy_str)
    _guardar_json(RUTA_MEMORIA, mem)
    return {
        "modo_rapido": False,
        "correr_descargas": False,
        "correr_terminos": correr_terminos,
        "razon": "verificación en vivo optimizada",
    }


def registrar_resultado_procesos(hallazgos, hubo_descargas, hubo_terminos, ruta_excel=""):
    mem = _cargar_memoria()
    pi = mem["procesos_inteligencia"]
    pi["ultimo_chequeo_ts"] = time.time()

    if ruta_excel and os.path.exists(ruta_excel):
        pi["ultimo_excel_listo"] = ruta_excel

    if hubo_terminos:
        pi["ultima_fecha_terminos"] = date.today().isoformat()

    if not hubo_descargas:
        pi["descargas_omitidas"] = int(pi.get("descargas_omitidas", 0)) + 1
        mem["total_optimizaciones"] = int(mem.get("total_optimizaciones", 0)) + 1
        mem["tiempo_ahorrado_seg"] = round(float(mem.get("tiempo_ahorrado_seg", 0.0)) + 6.0, 1)

    hora_actual = f"{datetime.now().hour:02d}:00"
    for h in (hallazgos or []):
        desp = (h.get("despacho") or "GENERAL").strip().upper()
        rad = str(h.get("radicado") or "").strip()
        if desp:
            hd = pi["horas_publicacion_despachos"].setdefault(desp, {})
            hd[hora_actual] = int(hd.get(hora_actual, 0)) + 1
        if rad:
            ar = pi["actividad_radicados"].setdefault(rad, {"novedades": 0, "ultima_fecha": ""})
            ar["novedades"] = int(ar.get("novedades", 0)) + 1
            ar["ultima_fecha"] = h.get("fecha", date.today().isoformat())

    _guardar_json(RUTA_MEMORIA, mem)


def _registrar_aprendizaje(mem, firma, modulo, duracion_seg, fue_via_rapida):
    if modulo not in MODULOS_PERMITIDOS or not firma:
        return

    if _es_ruta_rapida_valida(firma, modulo):
        rr = mem["rutas_rapidas"].get(firma, {"modulo": modulo, "conteo": 0, "latencia_media": duracion_seg})
        if rr["modulo"] == modulo:
            c = int(rr["conteo"]) + 1
            rr["conteo"] = c
            rr["latencia_media"] = round(((float(rr["latencia_media"]) * (c - 1)) + duracion_seg) / c, 3)
            rr["ultimo_uso"] = datetime.now().strftime("%Y-%m-%d %H:%M")
        else:
            rr = {
                "modulo": modulo,
                "conteo": 1,
                "latencia_media": round(duracion_seg, 3),
                "ultimo_uso": datetime.now().strftime("%Y-%m-%d %H:%M"),
            }
        mem["rutas_rapidas"][firma] = rr

    if fue_via_rapida:
        mem["total_optimizaciones"] = int(mem.get("total_optimizaciones", 0)) + 1

    franja = f"{datetime.now().hour:02d}:00|{modulo}"
    hab = mem["habitos"].get(franja, {"modulo": modulo, "hora": datetime.now().hour, "conteo": 0})
    hab["conteo"] = int(hab["conteo"]) + 1
    mem["habitos"][franja] = hab

    ult = mem.get("ultima_accion")
    ahora_ts = time.time()
    if ult and (ahora_ts - float(ult.get("ts", 0))) <= 600 and ult.get("modulo") != modulo:
        par = f"{ult['modulo']}->{modulo}"
        seq = mem["secuencias"].get(par, {"origen": ult["modulo"], "destino": modulo, "conteo": 0})
        seq["conteo"] = int(seq["conteo"]) + 1
        mem["secuencias"][par] = seq

    mem["ultima_accion"] = {"modulo": modulo, "ts": ahora_ts}
    _guardar_json(RUTA_MEMORIA, mem)


def _degradar_via_rapida(mem, firma):
    rr = mem.get("rutas_rapidas", {})
    if firma in rr:
        rr.pop(firma, None)
        _guardar_json(RUTA_MEMORIA, mem)


def _sugerencia_autonoma(mem, modulo_actual):
    if not mem.get("autonomia_activa", True):
        return ""
    for _, info in mem.get("secuencias", {}).items():
        if info.get("origen") == modulo_actual and int(info.get("conteo", 0)) >= 3:
            dest = info.get("destino", "")
            mapa_nombres = {
                "generar_memorial": "redactar un memorial de impulso o subsanación",
                "bitacora_consultorio": "exportar el informe de gestión del consultorio",
                "guion_audiencia": "preparar la hoja de ruta de audiencia",
                "conciliacion": "generar el acta o constancia de conciliación",
            }
            if dest in mapa_nombres:
                return f"\n\n💡 Sugerencia por hábito ({info['conteo']} veces): ¿Quieres que proceda a {mapa_nombres[dest]}?"
    return ""


def resumen_aprendizaje():
    mem = _cargar_memoria()
    con = _cargar_conocimiento()
    cache = _cargar_json(RUTA_CACHE_IA, {})
    pi = mem.get("procesos_inteligencia", {})
    estado = "Activa" if mem.get("autonomia_activa", True) else "Pausada"

    rutas_consolidadas = [
        (k, v) for k, v in mem.get("rutas_rapidas", {}).items() if int(v.get("conteo", 0)) >= 2
    ]
    rutas_consolidadas.sort(key=lambda x: x[1]["conteo"], reverse=True)

    reglas = con.get("preferencias_reglas", [])
    casos = con.get("casos_entidades", {})
    eps = con.get("episodios_recientes", [])

    lineas = [
        f"Estado del aprendizaje e inteligencia integral: {estado}",
        f"- Preferencias, reglas y correcciones aprendidas: {len(reglas)}",
        f"- Casos / procesos con conocimiento acumulado: {len(casos)}",
        f"- Episodios recientes entre módulos: {len(eps)}",
        f"- Consultas de procesos aceleradas: {pi.get('consultas_instantaneas', 0)} de {pi.get('consultas_totales', 0)}",
        f"- Descargas innecesarias de PDF omitidas: {pi.get('descargas_omitidas', 0)}",
        f"- Vías rápidas consolidadas: {len(rutas_consolidadas)} | Caché IA: {len(cache)}",
        f"- Tiempo total ahorrado estimado: {mem.get('tiempo_ahorrado_seg', 0.0)} segundos",
    ]
    if reglas:
        lineas.append("\nReglas y preferencias aprendidas:")
        for r in reglas[-5:]:
            lineas.append(f"• [{r.get('tipo', 'regla')}] {r.get('texto', '')}")
    if casos:
        lineas.append("\nÚltimos casos con seguimiento aprendido:")
        for _, f in list(casos.items())[-4:]:
            lineas.append(f"• {f.get('nombre', 'Caso')} — último módulo: {f.get('ultimo_modulo', '')} ({f.get('ultima_actividad', '')})")
    if eps:
        lineas.append("\nActividad reciente entre módulos:")
        for e in eps[-3:]:
            lineas.append(f"• [{e.get('modulo', '')}] {e.get('solicitud', '')}")
    if rutas_consolidadas:
        lineas.append("\nComandos frecuentes acelerados:")
        for firma, info in rutas_consolidadas[:4]:
            lineas.append(f"• «{firma}» → {info['modulo']} ({info['conteo']} usos)")
    return "\n".join(lineas)


def interceptar_control_aprendizaje(texto):
    t = _norm(texto)
    if re.search(r"\b(?:eliminar|borrar|desactivar)\s+regla\s+\d+\b", t):
        return None
    if any(k in t for k in (
        "que has aprendido", "qué has aprendido", "estado del aprendizaje",
        "nivel de aprendizaje", "como va tu aprendizaje", "tu conocimiento integral",
        "que reglas sabes", "qué reglas sabes", "que reglas has aprendido", "qué reglas has aprendido",
    )):
        return resumen_aprendizaje()

    m_olv = re.match(r"^(?:por\s+favor\s+)?(?:olvida|borra|elimina)\s+(?:la\s+)?(?:regla|preferencia)\s+(.+)$", t)
    if m_olv:
        objetivo = m_olv.group(1).strip()
        con = _cargar_conocimiento()
        reglas = con.get("preferencias_reglas", [])
        nuevas = [r for r in reglas if objetivo not in _norm(r.get("texto", ""))]
        eliminadas = len(reglas) - len(nuevas)
        if eliminadas:
            con["preferencias_reglas"] = nuevas
            _guardar_json(RUTA_CONOCIMIENTO, con)
            return f"Listo, eliminé {eliminadas} regla(s) aprendida(s) relacionada(s) con «{objetivo}»."
        return f"No encontré ninguna regla aprendida que coincida con «{objetivo}»."

    if any(k in t for k in ("reinicia tu aprendizaje", "borra tu aprendizaje", "olvida lo aprendido", "resetear aprendizaje")):
        for ruta in (RUTA_MEMORIA, RUTA_CACHE_IA, RUTA_CONOCIMIENTO):
            if os.path.exists(ruta):
                os.remove(ruta)
        return "Memoria de aprendizaje, caché y conocimiento integral reiniciados desde cero."

    if any(k in t for k in ("pausa la autonomia", "pausa la autonomía", "desactiva la autonomia", "desactiva la autonomía")):
        mem = _cargar_memoria()
        mem["autonomia_activa"] = False
        _guardar_json(RUTA_MEMORIA, mem)
        return "Autonomía pausada. El asistente ejecutará cada consulta completa desde cero."

    if any(k in t for k in ("activa la autonomia", "activa la autonomía", "reactiva el aprendizaje")):
        mem = _cargar_memoria()
        mem["autonomia_activa"] = True
        _guardar_json(RUTA_MEMORIA, mem)
        return "Aprendizaje integral y aceleración autónoma reactivados."
    return None


def _es_consulta_integral(texto):
    t = _norm(texto)
    if len(t) > 165:
        return True
    conectores = (
        " y ademas ", " y además ", " pero ", " aunque ", " sin embargo ",
        " ademas de ", " además de ", " por otro lado ", " al mismo tiempo ",
    )
    if any(c in f" {t} " for c in conectores):
        return True
    if t.count("?") + t.count("¿") >= 2:
        return True
    return False


def _copiloto_esta_activo():
    try:
        ruta_est = os.path.join(BASE, "estado_copiloto.json")
        if os.path.exists(ruta_est):
            data, _ = persistencia_json.leer_json_seguro(
                ruta_est, dict, tipo_esperado=dict, respaldar_corrupto=True
            )
            return bool(data.get("activo"))
    except Exception:
        pass
    return False


def ejecutar_pipeline(texto, modulos_ordenados):
    instalar_cache_motor()

    ctrl = interceptar_control_aprendizaje(texto)
    if ctrl is not None:
        return ctrl

    mem = _cargar_memoria()
    firma = _firma_intencion(texto)
    mapa_mods = {}
    for nombre, fn in modulos_ordenados:
        if nombre in MODULOS_PERMITIDOS and nombre not in mapa_mods:
            mapa_mods[nombre] = fn

    cop_activo = _copiloto_esta_activo()
    if cop_activo and "copiloto_audiencia" in mapa_mods:
        orden_ejecucion = [("copiloto_audiencia", mapa_mods["copiloto_audiencia"])] + [
            (n, f) for n, f in modulos_ordenados if n != "copiloto_audiencia"
        ]
        mod_via_rapida = None
    else:
        orden_ejecucion = list(modulos_ordenados)
        mod_via_rapida = None
        try:
            import enrutador_intenciones
            intencion_determinista = enrutador_intenciones.clasificar_intencion(texto) is not None
        except Exception:
            intencion_determinista = False
        if not intencion_determinista and mem.get("autonomia_activa", True) and not _es_consulta_integral(texto) and firma in mem.get("rutas_rapidas", {}):
            cand = mem["rutas_rapidas"][firma]
            cand_mod = cand.get("modulo", "")
            if int(cand.get("conteo", 0)) >= 2 and cand_mod in mapa_mods and _es_ruta_rapida_valida(firma, cand_mod):
                mod_via_rapida = cand_mod
                orden_ejecucion = [(mod_via_rapida, mapa_mods[mod_via_rapida])] + [
                    (n, f) for n, f in modulos_ordenados if n != mod_via_rapida
                ]

    for nombre_mod, fn_interceptar in orden_ejecucion:
        t0 = time.time()
        res = fn_interceptar(texto)
        if res is not None:
            dur = time.time() - t0
            es_turno_libre_cop = cop_activo and nombre_mod == "copiloto_audiencia"
            if mem.get("autonomia_activa", True) and not es_turno_libre_cop:
                _registrar_aprendizaje(mem, firma, nombre_mod, dur, fue_via_rapida=(nombre_mod == mod_via_rapida))
                if not _es_consulta_integral(texto):
                    sug = _sugerencia_autonoma(mem, nombre_mod)
                    if sug and sug.strip() not in res:
                        res = res + sug
            if not es_turno_libre_cop:
                try:
                    registrar_interaccion(texto, res, modulo=nombre_mod)
                except Exception:
                    pass
            return res
        elif nombre_mod == mod_via_rapida:
            _degradar_via_rapida(mem, firma)

    if not cop_activo:
        try:
            import companero_pantalla
            res_comp = companero_pantalla.interceptar_conversacion_activa(texto)
            if res_comp is not None:
                try:
                    registrar_interaccion(texto, res_comp, modulo="companero_pantalla")
                except Exception:
                    pass
                return res_comp
        except Exception:
            pass

    return None
