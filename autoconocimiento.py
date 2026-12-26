"""Autoconocimiento interno ligero del asistente: manifiesto compacto cacheado e inyección bajo demanda (0 tokens en uso normal)."""

import ast
import json
import os
import platform
import re
import unicodedata

import persistencia_json
import plataforma

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_MANIFIESTO = os.path.join(BASE, "sistema_manifiesto.json")

_MODULOS_CLAVE = (
    "avatar.py", "ui_html.py", "motor.py", "themis.py", "themis_calculos.py",
    "themis_base.py", "enrutador_intenciones.py", "vigilancia_rama.py",
    "revisar_rama.py", "descargar_rama.py", "terminos_rama.py",
    "gestion_radicados.py", "casos.py", "acciones_ia.py", "generar_memorial.py",
    "conciliacion.py", "copiloto_audiencia.py", "companero_pantalla.py",
    "memoria_agente.py", "doctor_avatar.py", "autoconocimiento.py",
)

_RE_CMD_SISTEMA = re.compile(
    r"^\s*(?:/sistema\b|/autodiagnostico\b|estado\s+interno\s+del\s+sistema\b)\s*$",
    re.I,
)
_RE_PREGUNTA_SISTEMA = re.compile(
    r"\b(?:"
    r"qu[eé]\s+(?:puedes|sabes)\s+hacer|"
    r"c[oó]mo\s+(?:funcionas|est[aá]s\s+(?:hech[oa]|construid[oa]|estructurad[oa]))|"
    r"qu[eé]\s+(?:m[oó]dulos|motores|botones|comandos|pesta[nñ]as|herramientas|funciones|rutas)\s+(?:tienes|usas|hay|existen|incluyes)|"
    r"c[oó]mo\s+funciona\s+(?:tu|el)\s+(?:sistema|vigilancia|rama|themis|enrutador|interfaz|asistente)|"
    r"d[oó]nde\s+(?:guardas|se\s+guardan)\s+(?:los\s+)?(?:memoriales|excels?|pdf|pdfs|casos|radicados|archivos)|"
    r"expl[ií]came\s+tu\s+(?:arquitectura|sistema|estructura|funcionamiento)|"
    r"cu[aá]l\s+es\s+tu\s+(?:arquitectura|estado\s+actual|versi[oó]n|ruta|socket)|"
    r"autoconocimiento|manifiesto\s+del\s+sistema"
    r")\b",
    re.I,
)

_cache_mem = {"firma": None, "datos": None}


def _norm(texto):
    t = unicodedata.normalize("NFD", str(texto or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", t).strip()


def _leer_version():
    ruta = os.path.join(BASE, "VERSION")
    try:
        with open(ruta, encoding="utf-8") as f:
            return f.read().strip() or "local"
    except OSError:
        return "local"


def _firma_sistema():
    mtimes = []
    for nombre in _MODULOS_CLAVE:
        p = os.path.join(BASE, nombre)
        if os.path.isfile(p):
            try:
                mtimes.append((nombre, int(os.path.getmtime(p))))
            except OSError:
                pass
    for extra in ("gemma_ui.html", "VERSION"):
        p = os.path.join(BASE, extra)
        if os.path.isfile(p):
            try:
                mtimes.append((extra, int(os.path.getmtime(p))))
            except OSError:
                pass
    return f"{_leer_version()}|{hash(tuple(mtimes))}"


def _resumen_modulo_ast(ruta):
    try:
        with open(ruta, encoding="utf-8", errors="replace") as f:
            src = f.read()
        tree = ast.parse(src)
        doc = (ast.get_docstring(tree) or "").strip().splitlines()
        if doc and doc[0].strip():
            return doc[0].strip()[:110]
        funcs = [n.name for n in tree.body if isinstance(n, ast.FunctionDef) and not n.name.startswith("_")]
        if funcs:
            return "Funciones: " + ", ".join(funcs[:5])
    except Exception:
        pass
    return "Módulo activo"


def _motores_disponibles():
    try:
        import motor
        return [f"{m} ({motor.ETIQUETAS.get(m, m)})" for m in getattr(motor, "MODOS", [])]
    except Exception:
        return ["auto", "codex", "copilot", "antigravity", "opencode", "claude", "themis"]


def _estado_memoria_local():
    try:
        import memoria_agente
        est = memoria_agente.estado_memoria()
        if isinstance(est, dict):
            return {
                "activo": bool(est.get("activo")),
                "motor": str(est.get("motor") or "inactivo"),
                "total_recuerdos": int(est.get("total_recuerdos") or 0),
                "ruta_db": str(est.get("ruta_db") or ""),
            }
    except Exception:
        pass
    return {"activo": False, "motor": "inactivo", "total_recuerdos": 0, "ruta_db": ""}


def _construir_manifiesto(firma):
    es_gemma = getattr(plataforma, "SOCKET_IPC", "") == "gemma-os-ipc"
    modulos = {}
    for nombre in _MODULOS_CLAVE:
        ruta = os.path.join(BASE, nombre)
        if os.path.isfile(ruta):
            modulos[nombre] = _resumen_modulo_ast(ruta)
    est_mem = _estado_memoria_local()

    return {
        "firma": firma,
        "identidad": {
            "nombre": "GEMMA OS" if es_gemma else "Avatar Local",
            "version": _leer_version(),
            "sistema": platform.system(),
            "raiz": BASE,
            "socket_ipc": getattr(plataforma, "SOCKET_IPC", "avatar-opencode"),
            "carpeta_documentos": plataforma.carpeta_asistente(),
        },
        "memoria": {
            "motor": est_mem["motor"],
            "activa": est_mem["activo"],
            "total_recuerdos": est_mem["total_recuerdos"],
            "archivo_db": est_mem["ruta_db"],
        },
        "motores": {
            "modos": _motores_disponibles(),
            "razonamiento": ["low", "medium", "high"],
            "motor_juridico": "Themis (derecho colombiano: CGP, Ley 2213/2022, expediente vinculado, cálculos deterministas y base local)",
        },
        "interfaz": {
            "pestanas": ["Chat", "Procesos", "Ficha del caso", "Agenda", "Historial", "Reglas", "Actualización"],
            "controles": [
                "Micrófono/Escuchar", "Fuente audio (sistema/mic/ambos/conversar)",
                "Escucha activa", "Voz", "Mira (pantalla)", "Compañero", "Copiloto",
                "Olvidar/Deshacer", "Prompt activo", "Modo compacto", "Selector de tema (7)", "Selector de motor y nivel",
            ],
            "acciones_ia": ["clasificar_archivos", "crear_tarea", "agendar_evento", "consultar_rama"],
        },
        "vigilancia_rama": {
            "frecuencia": "automática cada 15 minutos (primera revisión a los 2 min)",
            "niveles_busqueda": ["largo (23 dígitos)", "corto (YYYY-NNNNN con paginación multi-página y filtro partes+despacho)", "nombre de las partes"],
            "salidas": {
                "excel_publicaciones": plataforma.carpeta_asistente("Informes_Rama", "Publicaciones_Procesales_USB.xlsx"),
                "excel_terminos": plataforma.carpeta_asistente("Control_Terminos_Procesales_USB.xlsx"),
                "descargas_pdf": plataforma.carpeta_asistente("Descargas_Rama"),
                "memoriales": plataforma.carpeta_asistente("Memoriales"),
            },
        },
        "comandos": [
            "/sistema", "/motor", "/razonamiento <low|medium|high>", "/grill-me",
            "Regla permanente: ...", "Mis reglas",
            "agrega/pausa/reactiva/elimina/muestra mis radicados",
            "agenda ... en el caso de ...", "tarea: ...", "verifica publicaciones en vivo",
        ],
        "modulos": modulos,
    }


def obtener_manifiesto(forzar=False):
    """Devuelve el manifiesto compacto del sistema, regenerándolo solo si cambió algún archivo."""
    firma = _firma_sistema()
    est_mem = _estado_memoria_local()
    bloque_mem = {
        "motor": est_mem["motor"],
        "activa": est_mem["activo"],
        "total_recuerdos": est_mem["total_recuerdos"],
        "archivo_db": est_mem["ruta_db"],
    }
    if not forzar and _cache_mem["firma"] == firma and _cache_mem["datos"]:
        _cache_mem["datos"]["memoria"] = bloque_mem
        return _cache_mem["datos"]
    if not forzar and os.path.isfile(RUTA_MANIFIESTO):
        try:
            with open(RUTA_MANIFIESTO, encoding="utf-8") as f:
                disco = json.load(f)
            if isinstance(disco, dict) and disco.get("firma") == firma:
                disco["memoria"] = bloque_mem
                _cache_mem.update(firma=firma, datos=disco)
                return disco
        except Exception:
            pass
    datos = _construir_manifiesto(firma)
    datos["memoria"] = bloque_mem
    try:
        persistencia_json.escribir_json_atomico(RUTA_MANIFIESTO, datos, usar_lock=True)
    except OSError:
        pass
    _cache_mem.update(firma=firma, datos=datos)
    return datos


def estado_vivo():
    """Lectura instantánea del estado operativo actual (sin red ni procesos externos)."""
    motor_actual = "auto"
    nivel_raz = "medium"
    try:
        import motor
        motor_actual = motor.modo()
        nivel_raz = motor.obtener_razonamiento(motor_actual)
    except Exception:
        pass

    procs_activos = 0
    try:
        datos_rad, _ = persistencia_json.leer_json_seguro(
            os.path.join(BASE, "radicados.json"), dict, tipo_esperado=dict, respaldar_corrupto=False
        )
        procs = datos_rad.get("procesos", [])
        procs_activos = sum(1 for p in procs if p.get("activo", True) is not False)
    except Exception:
        pass

    terminos_n = 0
    try:
        t_data, _ = persistencia_json.leer_json_seguro(
            os.path.join(BASE, "terminos.json"), (dict, list), tipo_esperado=(dict, list), respaldar_corrupto=False
        )
        t_list = t_data.get("terminos", []) if isinstance(t_data, dict) else (t_data if isinstance(t_data, list) else [])
        terminos_n = len(t_list)
    except Exception:
        pass

    ultima_rev = "sin registro"
    errores_portal = 0
    try:
        ev, _ = persistencia_json.leer_json_seguro(
            os.path.join(BASE, "estado_vigilancia.json"), dict, tipo_esperado=dict, respaldar_corrupto=False
        )
        ultima_rev = ev.get("ultima_revision") or ultima_rev
        errores_portal = int((ev.get("resumen_excel") or {}).get("errores_portal", 0) or 0)
    except Exception:
        pass

    reglas_activas = 0
    try:
        reglas, _ = persistencia_json.leer_json_seguro(
            os.path.join(BASE, "reglas_permanentes.json"), list, tipo_esperado=list, respaldar_corrupto=False
        )
        reglas_activas = sum(1 for r in reglas if isinstance(r, dict) and r.get("activa"))
    except Exception:
        pass

    base_themis = plataforma.carpeta_asistente("Themis", "base")
    docs_themis = 0
    if os.path.isdir(base_themis):
        for _, _, fs in os.walk(base_themis):
            docs_themis += sum(1 for fn in fs if fn.lower().endswith((".md", ".txt")))

    est_mem = _estado_memoria_local()
    return {
        "motor_actual": motor_actual,
        "razonamiento": nivel_raz,
        "procesos_activos": procs_activos,
        "terminos_registrados": terminos_n,
        "ultima_vigilancia": ultima_rev,
        "errores_portal_ultima": errores_portal,
        "reglas_activas": reglas_activas,
        "docs_themis_base": docs_themis,
        "memoria_activa": est_mem["activo"],
        "memoria_motor": est_mem["motor"],
        "memoria_recuerdos": est_mem["total_recuerdos"],
    }


def es_consulta_sistema(texto):
    t = (texto or "").strip()
    if not t:
        return False
    return bool(_RE_CMD_SISTEMA.match(t) or _RE_PREGUNTA_SISTEMA.search(t))


def resumen_compacto():
    """Bloque compacto (~300-420 tokens) para inyección bajo demanda."""
    m = obtener_manifiesto()
    e = estado_vivo()
    ident = m["identidad"]
    vig = m["vigilancia_rama"]
    mods_clave = ", ".join(sorted(m["modulos"].keys())[:16])
    lineas = [
        "[AUTOCONOCIMIENTO DEL SISTEMA]",
        f"App: {ident['nombre']} v{ident['version']} ({ident['sistema']}) | Raíz: {ident['raiz']} | IPC: {ident['socket_ipc']}",
        f"Documentos: {ident['carpeta_documentos']} | Memoriales: {vig['salidas']['memoriales']} | PDFs Rama: {vig['salidas']['descargas_pdf']}",
        f"Estado vivo: motor={e['motor_actual']} (razonamiento={e['razonamiento']}) | procesos activos={e['procesos_activos']} | términos={e['terminos_registrados']} | reglas activas={e['reglas_activas']} | docs Themis={e['docs_themis_base']} | memoria={e['memoria_motor']} ({e['memoria_recuerdos']} recuerdos)",
        f"Vigilancia Rama: {vig['frecuencia']} | niveles: {', '.join(vig['niveles_busqueda'])} | última rev: {e['ultima_vigilancia']} (errores portal: {e['errores_portal_ultima']})",
        f"Motores: {', '.join(m['motores']['modos'])}",
        f"UI pestañas: {', '.join(m['interfaz']['pestanas'])} | Controles: {', '.join(m['interfaz']['controles'])}",
        f"Comandos: {', '.join(m['comandos'])}",
        f"Módulos activos: {mods_clave}",
        "[FIN AUTOCONOCIMIENTO]",
    ]
    return "\n".join(lineas) + "\n"


def contexto_si_aplica(texto):
    """Devuelve el bloque compacto solo si el usuario pregunta por el propio sistema; '' (0 tokens) en caso contrario."""
    try:
        if not es_consulta_sistema(texto):
            return ""
        return "\n" + resumen_compacto()
    except Exception:
        return ""


def interceptar_chat(texto):
    """Responde localmente en <5 ms (0 tokens LLM) al comando explícito /sistema."""
    if not _RE_CMD_SISTEMA.match((texto or "").strip()):
        return None
    m = obtener_manifiesto()
    e = estado_vivo()
    ident = m["identidad"]
    vig = m["vigilancia_rama"]
    return "\n".join([
        f"**{ident['nombre']} v{ident['version']}** ({ident['sistema']})",
        f"- **Raíz / IPC:** `{ident['raiz']}` · socket `{ident['socket_ipc']}`",
        f"- **Motor activo:** `{e['motor_actual']}` (razonamiento `{e['razonamiento']}`) · disponibles: {', '.join(m['motores']['modos'])}",
        f"- **Vigilancia Rama (15 min):** {e['procesos_activos']} expediente(s) activo(s), {e['terminos_registrados']} término(s), última revisión `{e['ultima_vigilancia']}` (errores portal: {e['errores_portal_ultima']})",
        f"- **Niveles vigilancia:** {' → '.join(vig['niveles_busqueda'])}",
        f"- **Themis / Reglas:** {e['docs_themis_base']} documento(s) en base jurídica local · {e['reglas_activas']} regla(s) permanente(s) activa(s)",
        f"- **Memoria persistente:** `{e['memoria_motor']}` ({'activa' if e['memoria_activa'] else 'inactiva'}) · {e['memoria_recuerdos']} recuerdo(s) en base local",
        f"- **Rutas:** Documentos `{ident['carpeta_documentos']}` · Memoriales `{vig['salidas']['memoriales']}`",
        f"- **Módulos cargados ({len(m['modulos'])}):** {', '.join(sorted(m['modulos'].keys()))}",
    ])
