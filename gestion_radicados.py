import json, os, re, sys, unicodedata
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_JSON = os.path.join(BASE, "radicados.json")

def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

def cargar_db():
    if not os.path.exists(RUTA_JSON):
        return {"procesos": []}
    try:
        data = json.load(open(RUTA_JSON, encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("procesos"), list):
            return data
        if isinstance(data, list):
            return {"procesos": data}
    except Exception:
        pass
    return {"procesos": []}

def guardar_db(data):
    os.makedirs(os.path.dirname(RUTA_JSON), exist_ok=True)
    tmp = RUTA_JSON + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, RUTA_JSON)

def _extraer_radicado(texto):
    # Permite radicado de 23 dígitos incluso si fue dictado con espacios o guiones
    solo_dig = re.sub(r"[\s-]+", "", texto)
    m = re.search(r"(\d{23})", solo_dig)
    return m.group(1) if m else ""

def _extraer_despacho(texto):
    m = re.search(
        r"\b(juzgado\s+[a-z0-9áéíóúñ°ºª.\- ]{3,95}?)(?=\s*(?:,|;|\.|radicado|demandante|cliente|para|de\s+[A-ZÁÉÍÓÚÑ]|$))",
        texto,
        re.I,
    )
    if m:
        desp = re.sub(r"\s+", " ", m.group(1)).strip(" ,.;:-").upper()
        return desp
    return ""

def _extraer_nombre(texto, radicado, despacho):
    # 1. Etiqueta explícita: cliente: X / demandante: X / nombre: X
    m_etiq = re.search(
        r"(?:cliente|demandante|demandantes|nombre|proceso\s+de)\s*[:=-]\s*([^\n,;]+)",
        texto,
        re.I,
    )
    if m_etiq:
        cand = m_etiq.group(1).strip(" .;-")
        if desp_pos := re.search(r"\b(?:en\s+el\s+)?juzgado\b", cand, re.I):
            cand = cand[:desp_pos.start()].strip(" ,.;-")
        if len(cand) >= 3:
            return cand.upper()

    # 2. Patrón natural: "... radicado ... de/para Nombre Apellido en el Juzgado ..."
    limpio = texto
    if radicado:
        limpio = re.sub(r"[\d\s-]{23,30}", " ", limpio)
    if despacho:
        limpio = re.sub(re.escape(despacho), " ", limpio, flags=re.I)

    m_nat = re.search(
        r"\b(?:de|para|a\s+nombre\s+de)\s+([A-ZÁÉÍÓÚÑa-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+){1,4})(?=\s*(?:en\s+el\s+juzgado|juzgado|radicado|,|;|\.|$))",
        limpio,
        re.I,
    )
    if m_nat:
        cand = m_nat.group(1).strip(" ,.;:-")
        t_c = _norm(cand)
        if not any(w in t_c for w in ("radicado", "expediente", "proceso", "juzgado", "familia", "civil", "penal", "laboral", "cartagena")):
            return cand.upper()

    return ""

def _inferir_anio(radicado):
    if len(radicado) == 23:
        anio = radicado[12:16]
        if anio.isdigit() and 1990 <= int(anio) <= 2035:
            return anio
    return str(datetime.now().year)

def registrar_proceso(texto):
    radicado = _extraer_radicado(texto)
    despacho = _extraer_despacho(texto)
    nombre = _extraer_nombre(texto, radicado, despacho)

    if not radicado:
        return (
            "Para registrar el expediente necesito el número de radicado completo de 23 dígitos.\n"
            "Ejemplo: «Registra el radicado 13001311000720260057000 de Rita Petrona en el Juzgado 007 de Familia del Circuito de Cartagena»."
        )

    if not nombre:
        return (
            f"Detecté el radicado {radicado}, pero falta el nombre del cliente o demandante.\n"
            f"Dime por ejemplo: «Registra el radicado {radicado} a nombre de [Nombre Completo] en el Juzgado [Nombre del Despacho]»."
        )

    db = cargar_db()
    procesos = db["procesos"]
    existente = next((p for p in procesos if str(p.get("radicado", "")).strip() == radicado), None)

    anio = _inferir_anio(radicado)
    despacho_final = despacho or (existente.get("despacho") if existente else "") or "JUZGADO DE CONOCIMIENTO DE CARTAGENA"

    if existente:
        existente["nombre"] = nombre
        existente["despacho"] = despacho_final
        existente["anio"] = existente.get("anio") or anio
        existente["activo"] = True
        guardar_db(db)
        return (
            f"Actualicé el expediente existente en radicados.json:\n"
            f"- Cliente: {existente['nombre']}\n"
            f"- Radicado: {radicado}\n"
            f"- Despacho: {existente['despacho']}"
        )

    nuevo = {
        "nombre": nombre,
        "radicado": radicado,
        "despacho": despacho_final,
        "anio": anio,
        "desde": datetime.now().strftime("%Y-%m-%d"),
        "ultima_revision": "",
        "activo": True,
        "agregado_en": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "novedades": [],
        "historial_portal": [],
    }
    procesos.append(nuevo)
    guardar_db(db)

    try:
        import bitacora_consultorio
        bitacora_consultorio.registrar_evento(
            modulo="Gestión de Procesos",
            accion="Registro de expediente",
            detalle=f"Despacho: {despacho_final}",
            cliente=nombre,
            radicado=radicado,
        )
    except Exception:
        pass

    return (
        f"Expediente registrado correctamente en radicados.json (ya disponible para consulta de Rama y memoriales):\n"
        f"- Cliente: {nombre}\n"
        f"- Radicado: {radicado}\n"
        f"- Despacho: {despacho_final}\n"
        f"- Año: {anio}"
    )

def listar_procesos():
    db = cargar_db()
    procesos = db["procesos"]
    if not procesos:
        return "Aún no tienes expedientes registrados en radicados.json."
    lineas = [f"Tienes {len(procesos)} expediente(s) registrado(s):"]
    for i, p in enumerate(procesos, 1):
        est = "Activo" if p.get("activo", True) else "Inactivo"
        lineas.append(f"{i}. {p.get('nombre', 'SIN NOMBRE')} — Rad: {p.get('radicado', 'N/A')} — {p.get('despacho', 'Sin despacho')} [{est}]")
    return "\n".join(lineas)

def eliminar_proceso(texto):
    db = cargar_db()
    procesos = db["procesos"]
    rad = _extraer_radicado(texto)
    t = _norm(texto)

    objetivo = None
    if rad:
        objetivo = next((p for p in procesos if str(p.get("radicado", "")).strip() == rad), None)
    if not objetivo:
        for p in procesos:
            nom = _norm(p.get("nombre", ""))
            tokens = [w for w in nom.split() if len(w) >= 3]
            if tokens and all(w in t for w in tokens):
                objetivo = p
                break

    if not objetivo:
        return "No encontré ese expediente en radicados.json. Puedes decir «Lista mis expedientes» para ver los registrados."

    procesos.remove(objetivo)
    guardar_db(db)
    return f"Eliminé el expediente de {objetivo.get('nombre')} (Radicado {objetivo.get('radicado')}) de radicados.json."

def interceptar_chat(texto):
    t = _norm(texto)

    # No confundir con generación de memoriales o demandas
    if any(k in t for k in ("memorial", "impulso", "subsanacion", "reposicion", "sustitucion", "demanda", "acuerdo", "cesacion")):
        return None

    # Listar expedientes
    if any(v in t for v in ("lista", "muestra", "cuales son", "ver", "consulta")) and any(o in t for o in ("radicados", "expedientes", "procesos registrados")):
        return listar_procesos()

    # Eliminar expediente
    if any(v in t for v in ("elimina", "borra", "quita")) and any(o in t for o in ("radicado", "expediente", "proceso")):
        return eliminar_proceso(texto)

    # Registrar / agregar expediente
    verbos_reg = ("registra", "agrega", "anade", "añade", "guarda", "incorpora", "ingresa", "nuevo radicado", "nuevo expediente")
    objetos_reg = ("radicado", "expediente", "proceso", "caso")
    if (any(v in t for v in verbos_reg) and any(o in t for o in objetos_reg)) or (
        any(v in t for v in ("registra", "agrega", "guarda")) and bool(_extraer_radicado(texto))
    ):
        return registrar_proceso(texto)

    return None

if __name__ == "__main__":
    q = " ".join(sys.argv[1:]).strip()
    print(interceptar_chat(q) or listar_procesos())
