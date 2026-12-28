import hashlib, json, os, re, shutil, signal, sys, tempfile, time, unicodedata
import persistencia_json
import plataforma
import subprocess_compat as subprocess
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_ESTADO = os.path.join(BASE, "estado_companero.json")
RUTA_ESTADO_COPILOTO = os.path.join(BASE, "estado_copiloto.json")
RUTA_COLA_GLOBO = os.path.join(BASE, "cola_companero.txt")
RUTA_LOG = os.path.join(BASE, "companero_debug.log")
RUTA_PID = os.path.join(BASE, ".companero_pantalla.pid")
RUTA_MPV_PID = os.path.join(BASE, ".companero_mpv.pid")
ENFRIAMIENTO_OBSERVACION_S = 120

def _log(msg, nivel="INFO"):
    try:
        import bitacora_ejecucion
        limpio = bitacora_ejecucion.sanitizar_texto(msg)
        niv = bitacora_ejecucion.normalizar_nivel(nivel)
        with bitacora_ejecucion.bloqueo_bitacora(RUTA_LOG) as dest:
            prev = b""
            if os.path.isfile(dest):
                with open(dest, "rb") as f_in:
                    prev = f_in.read()
            linea = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] [{niv}] {limpio}\n".encode("utf-8")
            if prev and (len(prev) + len(linea) > 512 * 1024):
                bitacora_ejecucion._rotar_bajo_bloqueo(dest, 2)
                prev = b""
            bitacora_ejecucion.escribir_bytes_atomico(dest, prev + linea)
        bitacora_ejecucion.registrar(niv, "companero_pantalla", limpio, evento="companero")
    except Exception:
        pass

def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

def _cargar_estado():
    datos, _ = persistencia_json.leer_json_seguro(
        RUTA_ESTADO,
        lambda: {"activo": False, "tema": "", "historial": [], "ultimo_hablado_ts": 0.0},
        tipo_esperado=dict,
        respaldar_corrupto=True,
    )
    return datos

def _guardar_estado(data):
    persistencia_json.escribir_json_atomico(RUTA_ESTADO, data, usar_lock=True)


def _copiloto_activo():
    try:
        with open(RUTA_ESTADO_COPILOTO, encoding="utf-8") as f:
            return bool(json.load(f).get("activo"))
    except (OSError, ValueError, AttributeError):
        return False


def _permite_observacion(estado_copiloto):
    return not bool((estado_copiloto or {}).get("activo"))


def _ceder_a_copiloto():
    if not _copiloto_activo():
        return False
    estado = _cargar_estado()
    estado["activo"] = False
    estado["pausa_por"] = "copiloto_audiencia"
    _guardar_estado(estado)
    parar_voz_companero()
    return True

def capturar_pantalla(ruta_salida):
    """Captura silenciosamente la pantalla en KDE Plasma / Wayland / X11."""
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    env.setdefault("WAYLAND_DISPLAY", "wayland-0")
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")

    if shutil.which("spectacle"):
        r = subprocess.run(
            ["spectacle", "-b", "-n", "-o", ruta_salida],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
            env=env,
        )
        if r.returncode == 0 and os.path.exists(ruta_salida) and os.path.getsize(ruta_salida) > 1000:
            return True
        _log(f"spectacle fallo ({r.returncode}): {r.stderr.strip()}")

    for cmd in (
        ["grim", ruta_salida],
        ["scrot", "-o", ruta_salida],
        ["import", "-window", "root", ruta_salida],
    ):
        if shutil.which(cmd[0]):
            r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, env=env)
            if r.returncode == 0 and os.path.exists(ruta_salida) and os.path.getsize(ruta_salida) > 1000:
                return True

    try:
        from PIL import ImageGrab
        im = ImageGrab.grab()
        im.save(ruta_salida)
        if os.path.exists(ruta_salida) and os.path.getsize(ruta_salida) > 1000:
            return True
    except Exception as e:
        _log(f"ImageGrab fallo: {e}")

    return False

def _ventana_activa():
    for cmd in (["kdotool", "getactivewindow", "getwindowname"], ["xdotool", "getactivewindow", "getwindowname"]):
        if shutil.which(cmd[0]):
            try:
                return subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=1.5).decode("utf-8", "ignore").strip()
            except Exception:
                continue
    return ""


def _clasificar_ventana(ventana):
    titulo = _norm(ventana)
    if any(x in titulo for x in (
        "rama judicial", "publicaciones procesales", "consulta de procesos",
        "ramajudicial", "tyba", "samai",
    )):
        return "rama_judicial"
    if any(x in titulo for x in (
        "memorial", "demanda", "contestacion", "contestación", "escrito juridico",
        "escrito jurídico", "consultorio juridico", "consultorio jurídico",
    )):
        return "documento_juridico"
    if any(x in titulo for x in (
        "onlyoffice", "libreoffice writer", "microsoft word", "word -",
        "writer -", "writer —", "documento jurídico", "documento juridico",
    )):
        return "editor_documento"
    if any(x in titulo for x in (
        "~/avatar", "/avatar/", "avatar -", "visual studio code", "vscode",
        "pycharm", "nvim", "vim -", "kate", "konsole", "alacritty",
        "terminal",
    )):
        return "codigo_terminal"
    return "general"


def _contexto_juridico_memoria():
    partes = []
    try:
        ruta = os.path.join(BASE, "radicados.json")
        with open(ruta, encoding="utf-8") as f:
            procesos = json.load(f).get("procesos", [])
        fichas = []
        for proceso in procesos:
            if not isinstance(proceso, dict):
                continue
            nombre = str(proceso.get("nombre", "")).strip()
            radicado = str(proceso.get("radicado", "")).strip()
            despacho = str(proceso.get("despacho", "")).strip()
            if nombre or radicado:
                fichas.append(
                    f"- Parte/proceso: {nombre or 'sin nombre'}; radicado: {radicado or 'no registrado'}; "
                    f"despacho: {despacho or 'no registrado'}"
                )
        if fichas:
            partes.append("Radicados registrados (referencia confidencial, usa solo el que coincida con lo visible):\n" + "\n".join(fichas))
    except (OSError, ValueError, AttributeError):
        pass
    return "\n\n".join(partes)


def _huella_observacion(ventana, comentario):
    contenido = _norm(ventana) + "\n" + _norm(comentario)
    return hashlib.sha256(contenido.encode("utf-8")).hexdigest()


def _observacion_duplicada(estado, huella, ahora=None):
    estado = estado or {}
    if huella in (estado.get("observaciones_hash") or []):
        return True
    ahora = time.time() if ahora is None else ahora
    ultima = float(estado.get("ultimo_hablado_ts", 0.0) or 0.0)
    return bool(ultima and ahora - ultima < ENFRIAMIENTO_OBSERVACION_S)


def _formatear_observacion(texto, contexto, espontanea=True):
    salida = re.sub(r"^[\"«]|[\"»]$", "", (texto or "")).strip()
    if not salida or salida.upper() == "SILENCIO":
        return "SILENCIO"
    salida = re.sub(r"[`*_#>]", "", salida)
    salida = re.sub(r"[ \t]+", " ", salida).strip()
    if contexto != "documento_juridico":
        return salida[:700]
    if re.search(r"(?i)\b(?:sin omisiones|no veo omisiones|no observo omisiones|cumple con el protocolo|no falta ning[uú]n dato)\b", salida):
        return "SILENCIO"
    if espontanea and not re.search(
        r"(?i)\b(?:falta|faltan|omisi[oó]n|omitid[oa]s?|ausente|no aparece|no se ve|no consta|pendiente|incompleto)\b",
        salida,
    ):
        return "SILENCIO"
    frases = re.split(r"(?:\s*\n\s*|(?<=[.!?])\s+|(?=OMISI[ÓO]N:))", salida, flags=re.I)
    omisiones = []
    for frase in frases:
        frase = re.sub(r"^\s*(?:[-•*]|\d+[.)])\s*", "", frase).strip(" -•;:")
        frase = re.sub(r"(?i)^OMISI[ÓO]N:\s*", "", frase).strip()
        if not frase:
            continue
        if not re.search(r"(?i)\b(?:falta|faltan|omisi[oó]n|omitid[oa]s?|ausente|no aparece|no se ve|no consta|pendiente|incompleto)\b", frase):
            continue
        omisiones.append("- " + frase[:220])
        if len(omisiones) == 4:
            break
    return "\n".join(omisiones) if omisiones else "SILENCIO"

def _huella_visual(ruta_img):
    try:
        from PIL import Image
        im = Image.open(ruta_img).convert("L").resize((48, 27))
        return list(im.getdata())
    except Exception:
        try:
            data = open(ruta_img, "rb").read()
            paso = max(1, len(data) // 512)
            return hashlib.sha256(data[::paso]).hexdigest()
        except Exception:
            return ""

def _diferencia_visual(h1, h2):
    if not h1 or not h2:
        return 1.0
    if isinstance(h1, list) and isinstance(h2, list) and len(h1) == len(h2):
        return sum(abs(a - b) for a, b in zip(h1, h2)) / (len(h1) * 255.0)
    return 0.0 if h1 == h2 else 1.0

def _pantalla_oscura(h):
    if isinstance(h, list) and h:
        return (sum(h) / len(h)) < 4.0
    return False

def parar_voz_companero():
    if os.path.exists(RUTA_MPV_PID):
        try:
            pid = int(open(RUTA_MPV_PID, encoding="utf-8").read().strip())
            os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
        try:
            os.remove(RUTA_MPV_PID)
        except Exception:
            pass

def _publicar_en_globo_y_voz(texto):
    """Publica comentarios como texto plano en el HUD; Compañero no usa voz."""
    if not texto or texto.strip().upper() == "SILENCIO":
        return
    if _ceder_a_copiloto():
        return

    texto = re.sub(r"[`*_#>]", "", texto).strip()
    tmp_cola = ""
    try:
        carpeta = os.path.dirname(os.path.abspath(RUTA_COLA_GLOBO)) or "."
        os.makedirs(carpeta, exist_ok=True)
        fd, tmp_cola = tempfile.mkstemp(prefix=".cola_companero.", suffix=".tmp", dir=carpeta)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(texto)
            f.flush()
            os.fsync(f.fileno())
        plataforma.reemplazar_atomico(tmp_cola, RUTA_COLA_GLOBO)
        tmp_cola = ""
    except Exception as e:
        _log(f"Error escribiendo cola_companero: {e}")
    finally:
        if tmp_cola and os.path.exists(tmp_cola):
            try:
                os.unlink(tmp_cola)
            except OSError:
                pass

def analizar_pantalla_como_amigo(ruta_img, tema, historial, pregunta_directa="", ventana=""):
    if BASE not in sys.path:
        sys.path.insert(0, BASE)
    import motor

    categoria = _clasificar_ventana(ventana)
    texto_contexto = f"{tema or ''} {pregunta_directa or ''}"
    juridico = categoria in ("documento_juridico", "editor_documento") or any(
        x in _norm(texto_contexto)
        for x in ("memorial", "demanda", "contestacion", "recurso", "juzgado", "radicado", "consultorio juridico")
    )
    reglas = ""
    try:
        import reglas_permanentes
        reglas = reglas_permanentes.como_texto()
    except Exception:
        pass
    contexto_caso = _contexto_juridico_memoria() if juridico else ""
    sys_prompt = (
        "Eres el Compañero de Pantalla de Emanuel. Responde en español, con texto plano y de forma breve. "
        "La captura y el título de ventana son la única evidencia de lo que está abierto; no inventes texto ni datos. "
        "No ejecutes herramientas ni crees, edites o guardes archivos. No generes documentos .md o .docx. "
        "No uses voz. Si la ventana cambia a un contexto de Rama Judicial, código/terminal o uso general, adapta el comentario a ese contexto.\n"
        f"Tipo estimado por título: {categoria}.\n"
        "Si la captura muestra un escrito jurídico, revisa silenciosamente encabezado institucional del Consultorio Jurídico y Centro de Conciliación USB Cartagena, radicado de 23 dígitos, despacho, partes y firma del usuario según su perfil. "
        "Compara con las reglas y fichas de radicados provistas, sin inventar. Señala únicamente omisiones concretas que sean visibles o comprobables; no marques como ausente un dato que pueda estar fuera de la parte visible. "
        "Devuelve de una a cuatro líneas, cada una con el formato OMISION: descripción concreta. Si no hay omisiones claras, responde exactamente SILENCIO.\n"
        "Si no es un escrito jurídico, responde con una observación natural, breve y relacionada con la ventana. "
        "No repitas comentarios recientes."
    )

    hist_txt = "\n".join(
        f"- [{h.get('hora', '')}] Dijiste: {h.get('comentario', '')}"
        for h in (historial or [])[-6:]
    ) or "Inicio de charla."

    info_win = f"Ventana activa: {ventana}\nContexto estimado: {categoria}\n" if ventana else f"Contexto estimado: {categoria}\n"
    ctx_integral = ""
    try:
        import aprendizaje_autonomo
        ctx_integral = aprendizaje_autonomo.contexto_integral(f"{tema} {pregunta_directa}", modo="companero", limite_chars=800)
    except Exception:
        pass

    info_persistente = ""
    if reglas:
        info_persistente += "\nReglas permanentes vigentes:\n" + reglas
    if contexto_caso:
        info_persistente += "\nContexto jurídico registrado:\n" + contexto_caso

    if pregunta_directa:
        usr_prompt = (
            f"{info_persistente}{ctx_integral}{info_win}"
            f"Contexto o plan: {tema or 'Lo que estamos viendo juntos'}\n"
            f"Lo que ya comentaste hace poco (no lo repitas):\n{hist_txt}\n"
            f"Emanuel te dice: «{pregunta_directa}»\n"
            "Mira la captura actual y respóndele directo como su amiga hablando con él."
        )
    else:
        usr_prompt = (
            f"{info_persistente}{ctx_integral}{info_win}"
            f"Contexto o plan: {tema or 'Acompañando a Emanuel en su pantalla'}\n"
            f"Lo que ya dijiste hace poco (no repitas):\n{hist_txt}\n"
            "Acabas de notar actividad o llevas un rato mirando su pantalla con él. Suelta un comentario espontáneo, una reacción natural o una sugerencia concreta sobre lo que está haciendo."
        )

    try:
        r = motor.ejecutar(usr_prompt, [ruta_img], sys_prompt)
        out = (getattr(r, "stdout", "") or "").strip()
        err = (getattr(r, "stderr", "") or "").strip()
        if not out and err:
            _log(f"motor.ejecutar sin stdout. stderr: {err[:300]}")
        out = re.sub(r"^[\"«]|[\"»]$", "", out).strip()
        if not out:
            return "SILENCIO"
        if not pregunta_directa and "SILENCIO" in out.upper() and len(out.split()) <= 3:
            return "SILENCIO"
        contexto_salida = "documento_juridico" if juridico or "OMISION:" in out.upper() else categoria
        return _formatear_observacion(out, contexto_salida, espontanea=not bool(pregunta_directa))
    except Exception as e:
        _log(f"Excepcion en motor.ejecutar: {e}")
        return "SILENCIO"

def _worker_observador(tema):
    if _ceder_a_copiloto():
        return
    with open(RUTA_PID, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))

    estado = _cargar_estado()
    estado.update({
        "activo": True,
        "tema": tema,
        "inicio": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "historial": [],
        "ultimo_hablado_ts": 0.0,
        "ultimo_analisis_ts": 0.0,
        "observaciones_hash": [],
    })
    _guardar_estado(estado)
    _log(f"Worker companero iniciado. Tema: {tema}")

    def _salir(signum, frame):
        parar_voz_companero()
        est = _cargar_estado()
        est["activo"] = False
        _guardar_estado(est)
        sys.exit(0)

    signal.signal(signal.SIGTERM, _salir)
    signal.signal(signal.SIGINT, _salir)

    huella_anterior = ""
    ventana_anterior = ""

    with tempfile.TemporaryDirectory() as tmp:
        ruta_cap = os.path.join(tmp, "pantalla_viva.png")

        # Primera observación inmediata al activarse
        if capturar_pantalla(ruta_cap):
            huella_anterior = _huella_visual(ruta_cap)
            ventana_anterior = _ventana_activa()
            if not _pantalla_oscura(huella_anterior):
                est = _cargar_estado()
                est["ultimo_analisis_ts"] = time.time()
                _guardar_estado(est)
                primer_comentario = analizar_pantalla_como_amigo(
                    ruta_cap,
                    tema,
                    [],
                    pregunta_directa="Acabas de sentarte conmigo a ver lo que tengo abierto. Reacciona natural y dime qué ves o qué se te ocurre.",
                    ventana=ventana_anterior,
                )
                if _copiloto_activo():
                    _ceder_a_copiloto()
                    return
                if primer_comentario and primer_comentario.upper() != "SILENCIO":
                    est = _cargar_estado()
                    huella_aviso = _huella_observacion(ventana_anterior, primer_comentario)
                    if est.get("activo", False) and not _observacion_duplicada(est, huella_aviso):
                        est["historial"].append({
                            "hora": datetime.now().strftime("%H:%M:%S"),
                            "comentario": primer_comentario,
                        })
                        est["ultimo_hablado_ts"] = time.time()
                        est["observaciones_hash"] = (est.get("observaciones_hash", []) + [huella_aviso])[-12:]
                        _guardar_estado(est)
                        _publicar_en_globo_y_voz(primer_comentario)

        while True:
            time.sleep(5)
            if _ceder_a_copiloto():
                break
            est = _cargar_estado()
            if not est.get("activo", False):
                break

            ultima_actividad = max(
                float(est.get("ultimo_hablado_ts", 0.0) or 0.0),
                float(est.get("ultimo_analisis_ts", 0.0) or 0.0),
            )
            desde_ultimo = time.time() - ultima_actividad
            if desde_ultimo < ENFRIAMIENTO_OBSERVACION_S:
                continue

            if not capturar_pantalla(ruta_cap):
                continue

            huella_actual = _huella_visual(ruta_cap)
            if _pantalla_oscura(huella_actual):
                continue

            ventana_actual = _ventana_activa()
            cambio = _diferencia_visual(huella_anterior, huella_actual)
            cambio_ventana = bool(ventana_actual and ventana_actual != ventana_anterior)
            toca_checkin = desde_ultimo >= ENFRIAMIENTO_OBSERVACION_S

            if not cambio_ventana and cambio < 0.014 and not toca_checkin:
                continue

            huella_anterior = huella_actual
            ventana_anterior = ventana_actual
            est["ultimo_analisis_ts"] = time.time()
            _guardar_estado(est)
            comentario = analizar_pantalla_como_amigo(
                ruta_cap, est.get("tema", tema), est.get("historial", []), ventana=ventana_actual
            )
            if _copiloto_activo():
                _ceder_a_copiloto()
                break
            if comentario and comentario.upper() != "SILENCIO":
                est = _cargar_estado()
                if not est.get("activo", False):
                    break
                huella_aviso = _huella_observacion(ventana_actual, comentario)
                if _observacion_duplicada(est, huella_aviso):
                    continue
                hist = est.get("historial") or []
                hist.append({
                    "hora": datetime.now().strftime("%H:%M:%S"),
                    "comentario": comentario,
                })
                est["historial"] = hist[-15:]
                est["ultimo_hablado_ts"] = time.time()
                est["observaciones_hash"] = (est.get("observaciones_hash", []) + [huella_aviso])[-12:]
                _guardar_estado(est)
                _publicar_en_globo_y_voz(comentario)

def activar_companero(texto):
    detener_companero(silencioso=True)
    if _copiloto_activo():
        return "Copiloto está activo; Compañero permanecerá apagado durante la audiencia o el debate."
    tema = re.sub(
        r"^(?:por\s+favor\s+)?(?:activa|activame|actívame|enciende|prende|arranca|inicia|pon|abre|sientate|siéntate|acompaname|acompáñame|mira|observa)\s*"
        r"(?:el\s+)?(?:modo\s+companero|modo\s+compañero|modo\s+amigo|conmigo|en\s+pantalla|mi\s+pantalla)?\s*"
        r"(?:y\s+opina|y\s+analiza|en\s+vivo)?\s*(?:sobre|con|en|para|a)?\s*",
        "",
        texto.strip(),
        flags=re.I,
    ).strip(" .:-")
    if _norm(tema) in ("acompaname", "modo companero", "modo amigo", "mi pantalla", "en pantalla"):
        tema = ""

    _guardar_estado({
        "activo": True,
        "tema": tema,
        "inicio": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "historial": [],
        "ultimo_hablado_ts": 0.0,
        "ultimo_analisis_ts": 0.0,
        "observaciones_hash": [],
    })

    # Usar el intérprete actual del entorno (sin rutas rígidas de Linux).
    py_bin = sys.executable
    env = os.environ.copy()
    if sys.platform.startswith("linux"):
        env.setdefault("DISPLAY", ":0")
        env.setdefault("WAYLAND_DISPLAY", "wayland-0")
        if hasattr(os, "getuid"):
            uid = os.getuid()
            env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
            env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{uid}/bus")

    popen_kwargs = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "env": env,
    }
    if sys.platform.startswith("win"):
        popen_kwargs.update(subprocess.kwargs_subproceso_oculto(sys.platform))
    else:
        popen_kwargs["start_new_session"] = True

    subprocess.Popen(
        [py_bin, os.path.abspath(__file__), "--worker", tema],
        **popen_kwargs,
    )
    foco = f" con foco en «{tema}»" if tema else ""
    return (
        f"Dale, ya me siento aquí contigo a mirar tu pantalla{foco}. "
        f"En un momento te digo qué veo y te voy comentando."
    )

def detener_companero(silencioso=False):
    parar_voz_companero()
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

    if silencioso:
        return ""
    return "Listo, dejé de observar la pantalla en vivo."

def responder_mirando_pantalla(texto):
    """Captura la pantalla en este instante y responde la pregunta mirando el contenido."""
    if _copiloto_activo():
        _ceder_a_copiloto()
        return None
    est = _cargar_estado()
    with tempfile.TemporaryDirectory() as tmp:
        ruta_cap = os.path.join(tmp, "consulta_viva.png")
        if not capturar_pantalla(ruta_cap):
            return "No pude capturar la pantalla en este momento (revisa que spectacle o grim estén disponibles)."
        resp = analizar_pantalla_como_amigo(
            ruta_cap,
            est.get("tema", ""),
            est.get("historial", []),
            pregunta_directa=texto,
        )
        if not resp or resp.upper() == "SILENCIO":
            return "Estoy mirando tu pantalla, pero el motor de visión no devolvió texto (revisa ~/GEMMA-OS/companero_debug.log)."
        hist = est.get("historial") or []
        hist.append({"hora": datetime.now().strftime("%H:%M:%S"), "comentario": resp})
        est["historial"] = hist[-15:]
        est["ultimo_hablado_ts"] = time.time()
        _guardar_estado(est)
        return resp

def interceptar_chat(texto):
    t = _norm(texto)
    est_activo = _cargar_estado().get("activo", False)

    if (est_activo and t in ("basta", "ya basta", "basta por ahora")) or any(k in t for k in (
        "deja de mirar", "deja de observar", "apaga el modo companero", "apaga el modo compañero",
        "deten el companero", "detén el compañero", "apaga el modo amigo", "deja de ver mi pantalla",
    )):
        return detener_companero(silencioso=False)

    if t == "acompaname" or t.startswith("acompaname ") or any(k in t for k in (
        "modo companero", "modo compañero", "modo amigo",
        "mira mi pantalla", "observa mi pantalla", "analiza conmigo en vivo",
        "sientate conmigo", "siéntate conmigo", "mira conmigo", "opina en vivo",
    )):
        return activar_companero(texto)

    if _copiloto_activo():
        _ceder_a_copiloto()
        return None

    # Detectar preguntas explícitas sobre lo que está en pantalla sin secuestrar auditorías de documentos/radicados
    pide_doc_o_proceso = any(
        w in t for w in ("memorial", "demanda", "radicado", "expediente", "audita", "auditor", "subsanacion", "subsanación", "conciliacion", "conciliación")
    ) and not any(s in t for s in ("pantalla", "en vivo"))

    disparadores_pantalla = (
        "en pantalla", "en mi pantalla", "ves en mi pantalla", "que ves", "qué ves",
        "mira mi pantalla", "ese apartado", "este apartado", "ese parrafo", "ese párrafo",
        "este parrafo", "este párrafo",
    )
    disparadores_opinion = (
        "que opinas", "qué opinas", "que piensas", "qué piensas",
        "como ves", "cómo ves", "que tal ves", "qué tal ves",
        "revisa lo que", "analiza lo que", "mira lo que",
        "lo valido", "lo válido", "que le agreg", "qué le agreg",
        "esta bien lo que", "está bien lo que", "ves algun error", "ves algún error",
    )
    if any(d in t for d in disparadores_pantalla) or (
        not pide_doc_o_proceso and est_activo and any(d in t for d in disparadores_opinion)
    ):
        return responder_mirando_pantalla(texto)

    return None

def interceptar_conversacion_activa(texto):
    """Cuando el modo compañero está encendido, cualquier pregunta libre mira la pantalla."""
    if _copiloto_activo():
        _ceder_a_copiloto()
        return None
    est = _cargar_estado()
    if not est.get("activo", False):
        return None
    t = _norm(texto)
    if len(t.split()) < 2:
        return None
    return responder_mirando_pantalla(texto)


def _prueba_en_seco():
    casos = {
        "ONLYOFFICE — Memorial de impulso": "documento_juridico",
        "Rama Judicial — Consulta de Procesos": "rama_judicial",
        "~/avatar — main.py — Visual Studio Code": "codigo_terminal",
        "Firefox — Noticias": "general",
    }
    for titulo, esperado in casos.items():
        obtenido = _clasificar_ventana(titulo)
        assert obtenido == esperado, f"{titulo!r}: {obtenido!r} != {esperado!r}"

    salida = _formatear_observacion(
        "OMISION: falta el radicado.\nOMISION: no aparece el despacho.\n"
        "OMISION: falta una de las partes.\nOMISION: no se ve la firma.",
        "documento_juridico",
    )
    lineas = salida.splitlines()
    assert 1 <= len(lineas) <= 4 and all(linea.startswith("- ") for linea in lineas)
    assert "**" not in salida and "#" not in salida
    assert _formatear_observacion("El documento cumple con el protocolo.", "documento_juridico") == "SILENCIO"
    assert not _permite_observacion({"activo": True})
    assert _permite_observacion({"activo": False})

    huella = _huella_observacion("ONLYOFFICE — Memorial", "- Falta el despacho")
    assert _observacion_duplicada({"observaciones_hash": [huella]}, huella)
    assert _observacion_duplicada({"ultimo_hablado_ts": 1000}, "otra", ahora=1000 + ENFRIAMIENTO_OBSERVACION_S - 1)
    assert not _observacion_duplicada({"ultimo_hablado_ts": 1000}, "otra", ahora=1000 + ENFRIAMIENTO_OBSERVACION_S + 1)
    print("PRUEBA EN SECO: OK (4 ventanas, salida jurídica, pausa Copiloto, deduplicación y enfriamiento; sin captura ni archivos).")

if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--dry-run":
        _prueba_en_seco()
    elif len(sys.argv) >= 2 and sys.argv[1] == "--test":
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "test.png")
            ok_cap = capturar_pantalla(p)
            print("CAPTURA_PANTALLA:", "OK" if ok_cap else "FALLO")
            if ok_cap:
                r = analizar_pantalla_como_amigo(p, "Prueba de visión", [], "Dime en una frase breve qué ventana o aplicación ves abierta ahora mismo en mi pantalla.")
                print("RESPUESTA_VISION:", r)
    elif len(sys.argv) >= 3 and sys.argv[1] == "--worker":
        _worker_observador(sys.argv[2])
    else:
        print(activar_companero(" ".join(sys.argv[1:])))
