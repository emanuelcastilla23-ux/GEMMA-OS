import json, os, re, shutil, sys, unicodedata
import persistencia_json
import subprocess_compat as subprocess

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_SESION = os.path.join(BASE, "estado_estudio.json")

def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

def _cargar_sesion():
    datos, ok = persistencia_json.leer_json_seguro(
        RUTA_SESION,
        lambda: {"activo": False},
        tipo_esperado=dict,
        respaldar_corrupto=True,
    )
    return datos if ok and isinstance(datos, dict) else {"activo": False}

def _guardar_sesion(data):
    persistencia_json.escribir_json_atomico(
        RUTA_SESION,
        data,
        usar_lock=True,
        indent=2,
        ensure_ascii=False,
    )

def _extraer_material_archivo(texto):
    m = re.search(r"((?:~|/)[A-Za-z0-9_./-]+\.(?:pdf|txt|md))", texto, re.I)
    if not m:
        return "", ""
    ruta = os.path.expanduser(m.group(1))
    if not os.path.exists(ruta):
        return "", ""
    try:
        if ruta.lower().endswith(".pdf"):
            contenido = ""
            if shutil.which("pdftotext"):
                try:
                    contenido = subprocess.check_output(["pdftotext", "-layout", ruta, "-"], timeout=15, text=True, errors="ignore", **subprocess.kwargs_subproceso_oculto())
                except Exception:
                    contenido = ""
            if not contenido.strip():
                try:
                    import fitz
                    with fitz.open(ruta) as doc:
                        contenido = "\n".join(page.get_text("text") for page in doc)
                except Exception:
                    return "", ""
        else:
            contenido = open(ruta, encoding="utf-8", errors="ignore").read()
        return os.path.basename(ruta), re.sub(r"\s+", " ", contenido).strip()[:6000]
    except Exception:
        return "", ""

def _generar_pregunta(tema, material, historial, num, total):
    sys.path.insert(0, BASE)
    import motor
    sys_prompt = (
        "Eres un profesor universitario exigente y claro dirigiendo un examen oral.\n"
        "Formula UNA sola pregunta abierta, concreta y directa (sin dar la respuesta todavía).\n"
        "No repitas preguntas previas. Responde únicamente con la pregunta."
    )
    previas = "\n".join(f"- {h['pregunta']}" for h in historial) or "Ninguna"
    usr_prompt = (
        f"Tema: {tema}\n"
        f"Pregunta {num} de {total}.\n"
        f"Preguntas ya realizadas:\n{previas}\n"
        f"Material de estudio base (si aplica): {material or 'Conocimiento general de la materia'}\n"
        "Escribe solo la siguiente pregunta."
    )
    r = motor.ejecutar(usr_prompt, [], sys_prompt)
    q = (getattr(r, "stdout", "") or "").strip()
    return q or f"Explica los elementos fundamentales y el alcance práctico de: {tema}."

def _evaluar_respuesta(tema, material, pregunta, respuesta_usuario):
    sys.path.insert(0, BASE)
    import motor
    sys_prompt = (
        "Eres un evaluador académico universitario en Colombia.\n"
        "Evalúa la respuesta del estudiante frente a la pregunta formulada.\n"
        "Devuelve ÚNICAMENTE un JSON válido:\n"
        '{"correcta": true, "nota": 4.5, "retroalimentacion": "Explicación breve en 2-3 líneas de lo acertado y lo que faltó precisar."}'
    )
    usr_prompt = (
        f"Tema: {tema}\n"
        f"Material base: {material[:3500] if material else 'N/A'}\n"
        f"Pregunta: {pregunta}\n"
        f"Respuesta del estudiante: {respuesta_usuario}\n"
        "Devuelve solo el JSON."
    )
    try:
        r = motor.ejecutar(usr_prompt, [], sys_prompt)
        out = (getattr(r, "stdout", "") or "").strip()
        m = re.search(r"\{[\s\S]*\}", out)
        if m:
            data = json.loads(m.group(0))
            return (
                bool(data.get("correcta", True)),
                float(data.get("nota", 4.0)),
                str(data.get("retroalimentacion", "Respuesta registrada.")).strip(),
            )
    except Exception:
        pass
    return True, 4.0, "Respuesta registrada. Buen enfoque conceptual."

def iniciar_estudio(texto):
    nom_arch, material = _extraer_material_archivo(texto)
    m_num = re.search(r"\b(\d{1,2})\s+preguntas\b", _norm(texto))
    total = min(max(int(m_num.group(1)), 2), 15) if m_num else 5

    tema = re.sub(
        r"^(?:por\s+favor\s+)?(?:inicia|activa|abre|empieza|hazme|prepara)\s+(?:el\s+|un\s+)?(?:modo\s+estudio|simulacro(?:\s+de\s+examen\s+oral)?|examen\s+oral|quiz)\s*(?:sobre|de|del\s+archivo)?\s*",
        "",
        texto.strip(),
        flags=re.I,
    ).strip(" .:-")
    if nom_arch and not tema:
        tema = nom_arch
    tema = tema or "Derecho Procesal y Constitucional Colombiano"

    pregunta_1 = _generar_pregunta(tema, material, [], 1, total)
    sesion = {
        "activo": True,
        "tema": tema,
        "material": material,
        "pregunta_actual": pregunta_1,
        "numero": 1,
        "total": total,
        "notas": [],
        "historial": [],
    }
    _guardar_sesion(sesion)
    origen = f" (basado en {nom_arch})" if nom_arch else ""
    return (
        f"Modo estudio activado{origen} — Tema: {tema} ({total} preguntas).\n\n"
        f"Pregunta 1/{total}:\n{pregunta_1}\n\n"
        "(Responde directo por voz o texto; di «salir del modo estudio» cuando quieras terminar)."
    )

def interceptar_chat(texto):
    t = _norm(texto)
    sesion = _cargar_sesion()

    if not sesion.get("activo") and re.match(
        r"^(?:que es|que significa|como\b|explicame|explica|cuentame|"
        r"dime como|cual\b|cuales\b|por que|para que)\b",
        t.lstrip("¿¡ "),
    ):
        return None

    if sesion.get("activo") and any(k in t for k in ("salir del modo estudio", "terminar modo estudio", "terminar examen", "cancelar estudio", "detener estudio")):
        notas = sesion.get("notas") or []
        prom = round(sum(notas) / len(notas), 2) if notas else 0.0
        _guardar_sesion({"activo": False})
        return f"Modo estudio finalizado. Respondidas: {len(notas)}/{sesion.get('total', 5)} | Promedio obtenido: {prom}/5.0."

    if any(k in t for k in ("modo estudio", "examen oral", "simulacro oral", "simulacro de examen", "evaluame sobre", "evalúame sobre", "hazme preguntas de", "hazme preguntas sobre")):
        return iniciar_estudio(texto)

    if sesion.get("activo"):
        # No capturar comandos explícitos de otros módulos
        if any(k in t for k in ("memorial", "radicado", "proceso", "procesos", "publicaciones", "rama", "termino", "terminos", "computo", "excel", "conciliacion", "audiencia", "temporizador", "pomodoro", "cachyos", "narracion", "narra", "copiloto", "companero", "compañero", "bitacora", "audita", "escucha")):
            return None

        preg_actual = sesion.get("pregunta_actual", "")
        tema = sesion.get("tema", "")
        material = sesion.get("material", "")
        num = int(sesion.get("numero", 1))
        total = int(sesion.get("total", 5))

        _, nota, retro = _evaluar_respuesta(tema, material, preg_actual, texto)
        notas = sesion.get("notas") or []
        notas.append(nota)
        historial = sesion.get("historial") or []
        historial.append({"pregunta": preg_actual, "respuesta": texto, "nota": nota})

        if num >= total:
            prom = round(sum(notas) / len(notas), 2)
            _guardar_sesion({"activo": False})
            return (
                f"Evaluación ({nota}/5.0): {retro}\n\n"
                f"¡Simulacro completado! Puntaje final en «{tema}»: {prom} / 5.0 ({total} preguntas)."
            )

        sig_num = num + 1
        sig_preg = _generar_pregunta(tema, material, historial, sig_num, total)
        sesion.update({
            "numero": sig_num,
            "pregunta_actual": sig_preg,
            "notas": notas,
            "historial": historial,
        })
        _guardar_sesion(sesion)
        return (
            f"Evaluación ({nota}/5.0): {retro}\n\n"
            f"Pregunta {sig_num}/{total}:\n{sig_preg}"
        )

    return None

if __name__ == "__main__":
    print(iniciar_estudio(" ".join(sys.argv[1:])))
