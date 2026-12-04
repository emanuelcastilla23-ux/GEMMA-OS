#!/usr/bin/env python3
"""
Parche de "conocimiento integral" del avatar.

Qué hace (todo con respaldo previo, y si algo no coincide NO escribe nada):
  1. Reemplaza _extraer_reglas_usuario por un detector que:
       - no aprende preguntas (frases con "?") como si fueran reglas,
       - separa reglas durables ("preferencia") de datos puntuales ("contexto")
         y correcciones ("correccion"),
       - guarda una instrucción limpia y corta, no el mensaje entero.
  2. contexto_integral(): las preferencias durables se inyectan siempre; los datos
     puntuales y las correcciones solo si se parecen a la consulta actual.
  3. contexto_integral(): recorta las respuestas en límite de palabra (con "…")
     y quita duplicados de la bitácora.
  4. Limpia las reglas ya guardadas en conocimiento_integral.json.

Uso:  cd ~/avatar && python3 parche_conocimiento.py
"""
import importlib.util
import json
import os
import re
import shutil
import sys
from datetime import datetime

AQUI = os.path.dirname(os.path.abspath(__file__))
MOD = os.path.join(AQUI, "aprendizaje_autonomo.py")
SELLO = datetime.now().strftime("%Y%m%d-%H%M%S")

NUEVO_EXTRACTOR = r'''# --- parche_conocimiento: detector de reglas v2 ---
_RE_DURABLE = (
    r"\b(?:de\s+ahora\s+en\s+adelante|a\s+partir\s+de\s+ahora|en\s+adelante)\b",
    r"\b(?:siempre\s+que|cada\s+vez\s+que|cada\s+que|cuando\s+te\s+pida|cuando\s+te\s+pido)\b",
    r"\b(?:prefiero\s+que|me\s+gusta\s+que|quiero\s+que\s+siempre|usa\s+siempre|pon\s+siempre|haz\s+siempre|responde\s+siempre)\b",
    r"\bsiempre\s+(?:usa|pon|haz|responde|redacta|incluye|cita|escribe|empieza|termina|genera)\b",
    r"\b(?:nunca|jamas)\s+(?:uses|pongas|hagas|incluyas|escribas|menciones|digas|cites)\b",
    r"\b(?:no\s+vuelvas\s+a|evita\s+siempre|prohibido\s+que|no\s+quiero\s+que\s+(?:vuelvas|pongas|uses|incluyas))\b",
    r"\bno\s+uses\s+(?:(?:ese|este|el|un)\s+)?formato\b",
)
_RE_CORRECCION = (
    r"\b(?:te\s+equivocaste|eso\s+esta\s+mal|asi\s+no\s+es|corrige\s+eso|te\s+dije\s+que)\b",
)
_RE_CONTEXTO = (
    r"\b(?:ten\s+en\s+cuenta\s+que|no\s+olvides\s+que|recuerda\s+que)\b",
    r"\ben\s+realidad\s+(?:es|son|se\s+llama)\b",
    r"\bse\s+llama(?:n)?\b",
)
_RE_RELLENO = re.compile(r"^(?:oye|mira|ok|vale|bueno|listo|entonces|bien|por\s+favor)[\s,:.\-]+", re.I)
_RE_ANCLA_CONTEXTO = re.compile(r"(?:ten\s+en\s+cuenta\s+que|no\s+olvides\s+que|recuerda\s+que)", re.I)


def _tipo_regla(frag):
    """'preferencia' (regla durable), 'correccion', 'contexto' (dato puntual) o ''."""
    f = _norm(frag)
    if any(re.search(p, f) for p in _RE_DURABLE):
        return "preferencia"
    if any(re.search(p, f) for p in _RE_CORRECCION):
        return "correccion"
    if any(re.search(p, f) for p in _RE_CONTEXTO):
        return "contexto"
    return ""


def _recortar(txt, n):
    """Recorta en límite de palabra y marca el corte con …"""
    s = re.sub(r"\s+", " ", str(txt or "")).strip()
    if len(s) <= n:
        return s
    corte = s[:n]
    sp = corte.rfind(" ")
    if sp > n // 2:
        corte = corte[:sp]
    return corte.rstrip(" ,;:") + "…"


def _limpiar_regla(frag, tipo):
    s = re.sub(r"\s+", " ", frag).strip(" .;")
    if tipo == "contexto":
        m = _RE_ANCLA_CONTEXTO.search(s)
        if m:
            s = s[m.start():]
    previo = None
    while previo != s:
        previo = s
        s = _RE_RELLENO.sub("", s)
    return _recortar(s, 220)


def _bitacora_unica(evs, n=3):
    """Últimos n eventos de bitácora sin repetir (acción, cliente, detalle)."""
    vistos, out = set(), []
    for ev in reversed(evs[-40:]):
        if not isinstance(ev, dict):
            continue
        clave = (ev.get("accion"), ev.get("cliente"), ev.get("detalle"))
        if clave in vistos:
            continue
        vistos.add(clave)
        out.append(ev)
        if len(out) >= n:
            break
    return list(reversed(out))


def _extraer_reglas_usuario(texto):
    """Detecta reglas durables, correcciones y datos puntuales. Devuelve [(tipo, texto_corto)]."""
    raw = (texto or "").strip()
    if not raw or (len(raw) < 12 and not _es_correccion_explicita(raw)):
        return []
    # Una pregunta no es una regla
    if "?" in raw and not _es_correccion_explicita(raw):
        return []
    if re.search(r"^(?:por\s+favor\s+)?(?:olvida|borra)\s+(?:la\s+)?regla\b", _norm(raw)):
        return []
    fragmentos = [f.strip() for f in re.split(r"[\n;]+|(?<=[.!])\s+", raw) if len(f.strip()) >= 12]
    encontradas = []
    for frag in fragmentos:
        tipo = _tipo_regla(frag)
        if not tipo:
            continue
        limpia = _limpiar_regla(frag, tipo)
        if limpia and all(limpia != x for _, x in encontradas):
            encontradas.append((tipo, limpia))
    return encontradas[:3]
# --- fin parche_conocimiento ---


'''

NUEVO_BLOQUE_REGLAS = r'''    # 1. Reglas y preferencias aprendidas del usuario
    reglas = con.get("preferencias_reglas", [])
    if reglas:
        t_norm = _norm(texto)
        puntuadas = []
        for r in reglas:
            txt_r = r.get("texto", "")
            if not txt_r:
                continue
            sim = _similitud_tokens(txt_r, t_norm)
            es_durable = r.get("tipo", "preferencia") == "preferencia"
            # Las durables siempre; los datos puntuales y correcciones solo si vienen al caso
            if es_durable or sim >= 0.25:
                puntuadas.append((sim, int(r.get("usos", 1)), r))
        puntuadas.sort(key=lambda x: (x[0], x[1]), reverse=True)
        lineas_r = [f"- {_recortar(r.get('texto', ''), 220)}" for _, _, r in puntuadas[:6]]
        if lineas_r:
            partes.append("Reglas y datos que Emanuel ya te indicó (aplícalos si vienen al caso):\n" + "\n".join(lineas_r))

'''


def fallar(msg):
    print("✗ " + msg)
    print("No se modificó nada.")
    sys.exit(1)


def main():
    if not os.path.exists(MOD):
        fallar(f"No encuentro {MOD}. Ejecuta el parche desde ~/avatar.")
    src = open(MOD, encoding="utf-8").read()
    if "_tipo_regla" in src:
        fallar("El parche ya está aplicado en este archivo.")

    # 1. Extractor de reglas
    pat_ext = re.compile(r"def _extraer_reglas_usuario\(texto\):.*?(?=\ndef _similitud_tokens\()", re.S)
    if not pat_ext.search(src):
        fallar("No encontré _extraer_reglas_usuario seguida de _similitud_tokens.")
    nuevo = pat_ext.sub(lambda m: NUEVO_EXTRACTOR.rstrip("\n") + "\n\n", src, count=1)

    # 2. Bloque 1 de contexto_integral
    pat_b1 = re.compile(r"    # 1\. Reglas y preferencias aprendidas del usuario\n.*?(?=    # 2\. Ficha viva del caso)", re.S)
    if not pat_b1.search(nuevo):
        fallar("No encontré el bloque '# 1. Reglas y preferencias aprendidas' en contexto_integral.")
    nuevo = pat_b1.sub(lambda m: NUEVO_BLOQUE_REGLAS, nuevo, count=1)

    # 3. Recorte limpio de resultados y bitácora sin duplicados
    a1 = "{e.get('resultado', '')[:110]}"
    b1 = "{_recortar(e.get('resultado', ''), 110)}"
    if nuevo.count(a1) != 1:
        fallar("No encontré (o hay más de una) la línea de episodios con [:110].")
    nuevo = nuevo.replace(a1, b1)

    a2 = "for ev in evs[-3:]]"
    b2 = "for ev in _bitacora_unica(evs)]"
    if nuevo.count(a2) != 1:
        fallar("No encontré (o hay más de una) la línea de bitácora con evs[-3:].")
    nuevo = nuevo.replace(a2, b2)

    try:
        compile(nuevo, MOD, "exec")
    except SyntaxError as e:
        fallar(f"El resultado no compila: {e}")

    resp_mod = f"{MOD}.bak-parche-{SELLO}"
    shutil.copy2(MOD, resp_mod)
    with open(MOD, "w", encoding="utf-8") as f:
        f.write(nuevo)
    print(f"✓ aprendizaje_autonomo.py parchado (respaldo: {os.path.basename(resp_mod)})")

    # 4. Limpiar el JSON ya guardado
    spec = importlib.util.spec_from_file_location("aprendizaje_autonomo_nuevo", MOD)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ruta_json = mod.RUTA_CONOCIMIENTO
    if not os.path.exists(ruta_json):
        print("(no hay conocimiento_integral.json que limpiar)")
        return
    con = json.load(open(ruta_json, encoding="utf-8"))
    resp_json = f"{ruta_json}.bak-parche-{SELLO}"
    shutil.copy2(ruta_json, resp_json)
    limpias = []
    for r in con.get("preferencias_reglas", []):
        t = r.get("texto", "")
        if "?" in t and not mod._es_correccion_explicita(t):
            print(f"  - descartada (era una pregunta): {t[:90]}")
            continue
        tipo = mod._tipo_regla(t) or "contexto"
        nuevo_t = mod._limpiar_regla(t, tipo)
        if tipo != r.get("tipo") or nuevo_t != t:
            print(f"  ~ {r.get('tipo')} → {tipo}: {nuevo_t[:90]}")
        r["tipo"], r["texto"] = tipo, nuevo_t
        limpias.append(r)
    con["preferencias_reglas"] = limpias
    con["total_aprendizajes"] = len(limpias)
    with open(ruta_json, "w", encoding="utf-8") as f:
        json.dump(con, f, ensure_ascii=False, indent=1)
    print(f"✓ conocimiento_integral.json limpiado (respaldo: {os.path.basename(resp_json)})")
    print("Reinicia el avatar para que cargue el módulo nuevo.")


if __name__ == "__main__":
    main()
