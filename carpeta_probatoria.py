"""Gestor de carpeta probatoria por proceso/radicado.

Organiza autos, adjuntos de actuaciones, pruebas, memoriales, correos y otros
documentos dentro de la carpeta local del expediente con índice atómico
(`indice_probatorio.json`), deduplicación por contenido SHA-256 y trazabilidad
completa de referencias sin duplicar archivos físicos en disco.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import unicodedata
import uuid

import plataforma


CATEGORIAS_PROBATORIAS = {
    "autos": "Autos",
    "adjuntos": "Adjuntos",
    "pruebas": "Pruebas",
    "memoriales": "Memoriales",
    "correos": "Correos",
    "otros": "Otros",
}

SUBCARPETAS_ESCANEABLES = (
    "Autos",
    "Adjuntos",
    "Pruebas",
    "Providencias",
    "Memoriales",
    "Correos",
    "Otros",
)

_ALIAS_CATEGORIA = {
    "auto": "autos",
    "autos": "autos",
    "providencia": "autos",
    "providencias": "autos",
    "sentencia": "autos",
    "sentencias": "autos",
    "fallo": "autos",
    "adjunto": "adjuntos",
    "adjuntos": "adjuntos",
    "adjunto_actuacion": "adjuntos",
    "actuacion": "adjuntos",
    "actuaciones": "adjuntos",
    "prueba": "pruebas",
    "pruebas": "pruebas",
    "evidencia": "pruebas",
    "evidencias": "pruebas",
    "dictamen": "pruebas",
    "anexo": "pruebas",
    "anexos": "pruebas",
    "memorial": "memoriales",
    "memoriales": "memoriales",
    "recurso": "memoriales",
    "correo": "correos",
    "correos": "correos",
    "email": "correos",
    "otro": "otros",
    "otros": "otros",
}

_SUBCARPETA_A_CATEGORIA = {
    "Autos": "autos",
    "Providencias": "autos",
    "Adjuntos": "adjuntos",
    "Pruebas": "pruebas",
    "Memoriales": "memoriales",
    "Correos": "correos",
    "Otros": "otros",
}

_KW_AUTOS = (
    "auto", "sentencia", "fallo", "providencia", "mandamiento", "admite",
    "inadmite", "rechaza", "resuelve", "decreta", "traslado", "interlocutorio",
    "sustanciacion", "avoca", "requiere", "fija fecha", "nulidad",
)
_KW_MEMORIALES = (
    "memorial", "impulso", "solicitud", "peticion", "recurso", "reposicion",
    "apelacion", "contestacion", "excepciones", "subsanacion", "alegatos",
    "desistimiento", "sustitucion", "liquidacion",
)
_KW_CORREOS = (
    "correo", "email", "acuse", "reparto", "tyba", "notificacion electronica",
    "ventanilla virtual",
)
_KW_PRUEBAS = (
    "prueba", "evidencia", "dictamen", "peritaje", "historia clinica",
    "contrato", "pagare", "letra", "factura", "escritura", "registro civil",
    "certificado", "camara de comercio", "testimonio", "cedula", "anexo",
    "poder", "constancia", "extracto", "recibo", "fotografia", "foto",
)

NOMBRE_INDICE = "indice_probatorio.json"
VERSION_ESQUEMA = 1
_LOCK_MEMORIA = threading.RLock()


class IndiceProbatorioCorruptoError(RuntimeError):
    """Error controlado cuando indice_probatorio.json está corrupto y se respalda sin sobrescribir."""

    def __init__(self, ruta, respaldo="", detalle=""):
        self.ruta = ruta
        self.respaldo = respaldo
        self.detalle = detalle
        msg = f"El índice probatorio ({os.path.basename(ruta)}) está corrupto y no fue sobrescrito"
        if respaldo:
            msg += f"; se creó respaldo automático en {respaldo}"
        if detalle:
            msg += f" ({detalle})"
        super().__init__(msg)


def _norm(txt):
    t = unicodedata.normalize("NFD", str(txt or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _ahora_utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _nombre_seguro(nombre, defecto="documento"):
    limpio = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "_", str(nombre or "").strip())
    limpio = re.sub(r"\s+", " ", limpio).strip(" ._")
    return limpio.encode("utf-8")[:200].decode("utf-8", "ignore").rstrip(" ._") or defecto


def _resolver_raiz_casos(raiz_casos=None):
    if raiz_casos:
        return os.path.abspath(str(raiz_casos))
    env_dir = os.environ.get("GEMMA_PROBATORIA_DIR")
    if env_dir:
        return os.path.abspath(env_dir)
    try:
        import casos
        return os.path.abspath(casos.CARPETA_CASOS)
    except Exception:
        base = os.environ.get("GEMMA_CASOS_DIR") or os.path.expanduser("~/Documentos/Asistente")
        return os.path.abspath(os.path.join(base, "Casos"))


def clave_radicado_carpeta(radicado):
    """Devuelve una clave de carpeta segura para radicados estándar de 23d o atípicos."""
    crudo = str(radicado or "").strip()
    if not crudo:
        raise ValueError("El radicado es obligatorio para gestionar la carpeta probatoria.")
    digs = re.sub(r"\D", "", crudo)
    if len(digs) == 23 or (digs and re.fullmatch(r"[\d\s\-./]+", crudo)):
        return digs
    try:
        import radicado_flexible
        norm = radicado_flexible.normalizar_radicado_flexible(crudo)
        if norm:
            crudo = norm
    except Exception:
        pass
    seguro = re.sub(r"[^A-Za-z0-9_-]+", "_", crudo).strip("_")
    return seguro[:80] or digs or "SIN_RADICADO"


def normalizar_categoria(categoria):
    if not categoria:
        return None
    clave = _norm(categoria).replace(" ", "_")
    if clave in _ALIAS_CATEGORIA:
        return _ALIAS_CATEGORIA[clave]
    clave_sin_sep = clave.replace("_", "")
    return _ALIAS_CATEGORIA.get(clave_sin_sep)


def clasificar_categoria_probatoria(nombre="", texto="", fuente="", categoria=None):
    """Determina la categoría probatoria canónica (autos, adjuntos, pruebas, memoriales, correos, otros)."""
    cat_expl = normalizar_categoria(categoria)
    if cat_expl:
        return cat_expl

    ext = os.path.splitext(str(nombre or ""))[1].lower()
    if ext in (".eml", ".msg"):
        return "correos"

    base_txt = _norm(f"{nombre} {str(texto or '')[:500]}")
    compact = base_txt.replace(" ", "")
    tokens = set(base_txt.split())

    def _hit(kws):
        for kw in kws:
            if " " in kw:
                if kw.replace(" ", "") in compact:
                    return True
            elif len(kw) >= 6:
                if kw in compact:
                    return True
            else:
                if any(t.startswith(kw) and not t.startswith(("autori", "automa", "automo")) for t in tokens):
                    return True
        return False

    if _hit(_KW_CORREOS):
        return "correos"
    if _hit(_KW_AUTOS):
        return "autos"
    if _hit(_KW_MEMORIALES):
        return "memoriales"
    if _hit(_KW_PRUEBAS):
        return "pruebas"

    fuente_n = _norm(fuente)
    if any(k in fuente_n for k in ("actuacion", "adjunto", "cpnu", "portal", "rama")):
        return "adjuntos"
    return "otros"


def ruta_carpeta_probatoria(radicado, crear=True, raiz_casos=None):
    """Retorna la ruta absoluta de la carpeta probatoria del proceso."""
    raiz = _resolver_raiz_casos(raiz_casos)
    carpeta = os.path.join(raiz, clave_radicado_carpeta(radicado))
    if crear:
        os.makedirs(carpeta, exist_ok=True)
        for sub in CATEGORIAS_PROBATORIAS.values():
            os.makedirs(os.path.join(carpeta, sub), exist_ok=True)
    return carpeta


def _ruta_indice(carpeta):
    return os.path.join(carpeta, NOMBRE_INDICE)


@contextmanager
def _bloqueo_carpeta(carpeta):
    os.makedirs(carpeta, exist_ok=True)
    ruta_lock = os.path.join(carpeta, ".indice_probatorio.lock")
    with _LOCK_MEMORIA:
        with open(ruta_lock, "a+", encoding="utf-8") as lock_f:
            plataforma.bloquear(lock_f)
            try:
                yield
            finally:
                plataforma.desbloquear(lock_f)


def _sha256_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def _sha256_archivo(ruta):
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _respaldar_indice_corrupto(ruta):
    carpeta = os.path.dirname(ruta) or "."
    nombre = os.path.basename(ruta)
    try:
        with open(ruta, "rb") as f:
            crudo = f.read()
    except OSError:
        crudo = b""
    h8 = _sha256_bytes(crudo)[:8]
    sufijo = f"_{h8}.corrupto.json"
    try:
        for ex in sorted(os.listdir(carpeta)):
            if ex.startswith(nombre + ".") and ex.endswith(sufijo):
                return os.path.join(carpeta, ex)
    except OSError:
        pass
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    respaldo = os.path.join(carpeta, f"{nombre}.{ts}{sufijo}")
    shutil.copy2(ruta, respaldo)
    return respaldo


def _indice_vacio(radicado, clave):
    ahora = _ahora_utc()
    return {
        "version": VERSION_ESQUEMA,
        "radicado": str(radicado or "").strip(),
        "clave_radicado": clave,
        "creado_en": ahora,
        "actualizado_en": ahora,
        "documentos": [],
    }


def _leer_indice_locked(carpeta, radicado, clave):
    ruta_idx = _ruta_indice(carpeta)
    if not os.path.exists(ruta_idx):
        return _indice_vacio(radicado, clave)
    try:
        with open(ruta_idx, encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
        respaldo = _respaldar_indice_corrupto(ruta_idx)
        raise IndiceProbatorioCorruptoError(ruta_idx, respaldo=respaldo, detalle=str(exc)) from exc
    if not isinstance(data, dict) or not isinstance(data.get("documentos"), list):
        respaldo = _respaldar_indice_corrupto(ruta_idx)
        raise IndiceProbatorioCorruptoError(
            ruta_idx,
            respaldo=respaldo,
            detalle="estructura raíz inválida (se esperaba objeto con lista 'documentos')",
        )
    data.setdefault("version", VERSION_ESQUEMA)
    data.setdefault("radicado", str(radicado or "").strip())
    data.setdefault("clave_radicado", clave)
    return data


def _guardar_indice_locked(carpeta, data):
    ruta_idx = _ruta_indice(carpeta)
    data["actualizado_en"] = _ahora_utc()
    fd, tmp = tempfile.mkstemp(prefix=".indice_prob_", suffix=".tmp", dir=carpeta)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        plataforma.reemplazar_atomico(tmp, ruta_idx)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise
    return ruta_idx


def _escribir_archivo_atomico(carpeta_sub, nombre_archivo, raw_bytes, sha):
    os.makedirs(carpeta_sub, exist_ok=True)
    limpio = _nombre_seguro(nombre_archivo, defecto="documento")
    destino = os.path.join(carpeta_sub, limpio)
    if os.path.exists(destino):
        try:
            if _sha256_archivo(destino) == sha:
                return destino
        except OSError:
            pass
        stem, ext = os.path.splitext(limpio)
        destino = os.path.join(carpeta_sub, f"{stem}_{sha[:8]}{ext}")
    fd, tmp = tempfile.mkstemp(prefix=".prob_", suffix=".tmp", dir=carpeta_sub)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw_bytes)
            f.flush()
            os.fsync(f.fileno())
        plataforma.reemplazar_atomico(tmp, destino)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise
    return destino


def _sincronizar_archivos_disco_locked(carpeta, data):
    """Adopta en el índice archivos ya presentes en subcarpetas sin duplicarlos."""
    modificado = False
    por_sha = {d.get("sha256"): d for d in data["documentos"] if isinstance(d, dict) and d.get("sha256")}
    por_rel = {d.get("ruta_relativa"): d for d in data["documentos"] if isinstance(d, dict) and d.get("ruta_relativa")}

    for sub in SUBCARPETAS_ESCANEABLES:
        dir_sub = os.path.join(carpeta, sub)
        if not os.path.isdir(dir_sub):
            continue
        for nombre in sorted(os.listdir(dir_sub)):
            ruta_abs = os.path.join(dir_sub, nombre)
            if not os.path.isfile(ruta_abs) or nombre.startswith("."):
                continue
            rel = os.path.relpath(ruta_abs, carpeta).replace("\\", "/")
            if rel in por_rel:
                continue
            try:
                sha = _sha256_archivo(ruta_abs)
                tam = os.path.getsize(ruta_abs)
            except OSError:
                continue
            if sha in por_sha:
                continue
            ahora = _ahora_utc()
            cat = _SUBCARPETA_A_CATEGORIA.get(sub, "otros")
            reg = {
                "id": uuid.uuid4().hex[:12],
                "radicado": data.get("radicado") or data.get("clave_radicado"),
                "nombre_original": nombre,
                "nombre_archivo": nombre,
                "categoria": cat,
                "subcarpeta": sub,
                "ruta_relativa": rel,
                "sha256": sha,
                "tamano_bytes": tam,
                "creado_en": ahora,
                "actualizado_en": ahora,
                "actuaciones_vinculadas": [],
                "fuente_inicial": "sincronizacion_disco",
                "descripcion": "",
                "metadata": {},
                "trazabilidad": [{
                    "fecha_evento": ahora,
                    "evento": "adoptado_en_indice",
                    "fuente": "sincronizacion_disco",
                    "actuacion_id": "",
                    "fecha_actuacion": "",
                    "nombre_reportado": nombre,
                    "descripcion": f"Archivo existente indexado desde {sub}",
                }],
            }
            data["documentos"].append(reg)
            por_sha[sha] = reg
            por_rel[rel] = reg
            modificado = True
    return modificado


def _contar_categorias(documentos):
    conteo = {k: 0 for k in CATEGORIAS_PROBATORIAS}
    for d in documentos or []:
        cat = d.get("categoria") or _SUBCARPETA_A_CATEGORIA.get(d.get("subcarpeta"), "otros")
        conteo[cat] = conteo.get(cat, 0) + 1
    return conteo


def registrar_documento(
    radicado,
    origen,
    nombre="",
    categoria=None,
    actuacion_id="",
    fecha_actuacion="",
    fuente="manual",
    descripcion="",
    metadata=None,
    mover=False,
    subcarpeta_forzada=None,
    raiz_casos=None,
):
    """Registra un documento (ruta o bytes) en la carpeta probatoria sin duplicar archivos físicos."""
    clave = clave_radicado_carpeta(radicado)
    carpeta = ruta_carpeta_probatoria(radicado, crear=True, raiz_casos=raiz_casos)

    ruta_origen = None
    if isinstance(origen, (bytes, bytearray)):
        raw_bytes = bytes(origen)
        nombre_base = nombre or "documento.bin"
    else:
        ruta_origen = os.path.abspath(str(origen))
        if not os.path.isfile(ruta_origen):
            raise FileNotFoundError(f"No existe el archivo de origen: {ruta_origen}")
        with open(ruta_origen, "rb") as f:
            raw_bytes = f.read()
        nombre_base = nombre or os.path.basename(ruta_origen)

    sha = _sha256_bytes(raw_bytes)
    tam = len(raw_bytes)
    act_id = str(actuacion_id or "").strip()
    fecha_act = str(fecha_actuacion or "").strip()
    fuente_txt = str(fuente or "manual").strip()
    desc_txt = str(descripcion or "").strip()
    meta_dict = dict(metadata) if isinstance(metadata, dict) else {}

    cat = clasificar_categoria_probatoria(nombre=nombre_base, texto=desc_txt, fuente=fuente_txt, categoria=categoria)
    subcarpeta = subcarpeta_forzada if subcarpeta_forzada in SUBCARPETAS_ESCANEABLES else CATEGORIAS_PROBATORIAS[cat]

    with _bloqueo_carpeta(carpeta):
        data = _leer_indice_locked(carpeta, radicado, clave)
        _sincronizar_archivos_disco_locked(carpeta, data)

        existente = next((d for d in data["documentos"] if d.get("sha256") == sha), None)
        if existente is not None:
            ruta_ex = os.path.join(carpeta, existente["ruta_relativa"])
            if os.path.isfile(ruta_ex):
                ahora = _ahora_utc()
                existente["actualizado_en"] = ahora
                if act_id and act_id not in existente.setdefault("actuaciones_vinculadas", []):
                    existente["actuaciones_vinculadas"].append(act_id)
                if meta_dict:
                    existente.setdefault("metadata", {}).update(meta_dict)
                existente.setdefault("trazabilidad", []).append({
                    "fecha_evento": ahora,
                    "evento": "referencia_vinculada",
                    "fuente": fuente_txt,
                    "actuacion_id": act_id,
                    "fecha_actuacion": fecha_act,
                    "nombre_reportado": nombre_base,
                    "descripcion": desc_txt or "Archivo ya indexado por SHA-256; se evitó duplicación física.",
                })
                _guardar_indice_locked(carpeta, data)
                if mover and ruta_origen and os.path.realpath(ruta_origen) != os.path.realpath(ruta_ex):
                    try:
                        os.remove(ruta_origen)
                    except OSError:
                        pass
                return {
                    "ok": True,
                    "duplicado": True,
                    "sha256": sha,
                    "tamano_bytes": tam,
                    "categoria": existente["categoria"],
                    "subcarpeta": existente["subcarpeta"],
                    "ruta": ruta_ex,
                    "carpeta_probatoria": carpeta,
                    "registro": dict(existente),
                }
            # El registro existía pero faltaba el archivo físico: restaurarlo en su ubicación original
            destino = os.path.join(carpeta, existente["ruta_relativa"])
            destino = _escribir_archivo_atomico(os.path.dirname(destino), os.path.basename(destino), raw_bytes, sha)
            ahora = _ahora_utc()
            existente["ruta_relativa"] = os.path.relpath(destino, carpeta).replace("\\", "/")
            existente["actualizado_en"] = ahora
            existente.setdefault("trazabilidad", []).append({
                "fecha_evento": ahora,
                "evento": "archivo_restaurado",
                "fuente": fuente_txt,
                "actuacion_id": act_id,
                "fecha_actuacion": fecha_act,
                "nombre_reportado": nombre_base,
                "descripcion": desc_txt,
            })
            _guardar_indice_locked(carpeta, data)
            if mover and ruta_origen and os.path.realpath(ruta_origen) != os.path.realpath(destino):
                try:
                    os.remove(ruta_origen)
                except OSError:
                    pass
            return {
                "ok": True,
                "duplicado": False,
                "sha256": sha,
                "tamano_bytes": tam,
                "categoria": existente["categoria"],
                "subcarpeta": existente["subcarpeta"],
                "ruta": destino,
                "carpeta_probatoria": carpeta,
                "registro": dict(existente),
            }

        dir_sub = os.path.join(carpeta, subcarpeta)
        destino = _escribir_archivo_atomico(dir_sub, nombre_base, raw_bytes, sha)
        rel = os.path.relpath(destino, carpeta).replace("\\", "/")
        ahora = _ahora_utc()
        registro = {
            "id": uuid.uuid4().hex[:12],
            "radicado": str(radicado or "").strip() or clave,
            "nombre_original": nombre_base,
            "nombre_archivo": os.path.basename(destino),
            "categoria": cat,
            "subcarpeta": subcarpeta,
            "ruta_relativa": rel,
            "sha256": sha,
            "tamano_bytes": tam,
            "creado_en": ahora,
            "actualizado_en": ahora,
            "actuaciones_vinculadas": [act_id] if act_id else [],
            "fuente_inicial": fuente_txt,
            "descripcion": desc_txt,
            "metadata": meta_dict,
            "trazabilidad": [{
                "fecha_evento": ahora,
                "evento": "registro_inicial",
                "fuente": fuente_txt,
                "actuacion_id": act_id,
                "fecha_actuacion": fecha_act,
                "nombre_reportado": nombre_base,
                "descripcion": desc_txt,
            }],
        }
        data["documentos"].append(registro)
        _guardar_indice_locked(carpeta, data)
        if mover and ruta_origen and os.path.realpath(ruta_origen) != os.path.realpath(destino):
            try:
                os.remove(ruta_origen)
            except OSError:
                pass
        return {
            "ok": True,
            "duplicado": False,
            "sha256": sha,
            "tamano_bytes": tam,
            "categoria": cat,
            "subcarpeta": subcarpeta,
            "ruta": destino,
            "carpeta_probatoria": carpeta,
            "registro": dict(registro),
        }


def obtener_indice(radicado, sincronizar=True, raiz_casos=None):
    """Lee (y opcionalmente sincroniza con disco) el índice probatorio del proceso."""
    clave = clave_radicado_carpeta(radicado)
    carpeta = ruta_carpeta_probatoria(radicado, crear=sincronizar, raiz_casos=raiz_casos)
    if not os.path.isdir(carpeta):
        vacio = _indice_vacio(radicado, clave)
        vacio["ruta_carpeta"] = carpeta
        vacio["uri"] = Path(carpeta).as_uri()
        vacio["total_documentos"] = 0
        vacio["por_categoria"] = _contar_categorias([])
        return vacio

    with _bloqueo_carpeta(carpeta):
        data = _leer_indice_locked(carpeta, radicado, clave)
        if sincronizar and _sincronizar_archivos_disco_locked(carpeta, data):
            _guardar_indice_locked(carpeta, data)
        docs = []
        for d in data["documentos"]:
            copia = dict(d)
            copia["ruta"] = os.path.join(carpeta, d["ruta_relativa"])
            docs.append(copia)
        return {
            "version": data.get("version", VERSION_ESQUEMA),
            "radicado": data.get("radicado") or str(radicado or "").strip(),
            "clave_radicado": clave,
            "ruta_carpeta": carpeta,
            "uri": Path(carpeta).as_uri(),
            "ruta_indice": _ruta_indice(carpeta),
            "creado_en": data.get("creado_en", ""),
            "actualizado_en": data.get("actualizado_en", ""),
            "total_documentos": len(docs),
            "por_categoria": _contar_categorias(docs),
            "documentos": docs,
        }


def buscar_documentos(radicado, categoria=None, texto="", actuacion_id="", raiz_casos=None):
    """Filtra documentos indexados por categoría, texto libre o id de actuación."""
    idx = obtener_indice(radicado, sincronizar=True, raiz_casos=raiz_casos)
    cat_obj = normalizar_categoria(categoria) if categoria else None
    q = _norm(texto)
    act_obj = str(actuacion_id or "").strip()
    out = []
    for d in idx["documentos"]:
        if cat_obj and d.get("categoria") != cat_obj:
            continue
        if act_obj and act_obj not in (d.get("actuaciones_vinculadas") or []):
            continue
        if q:
            haystack = _norm(
                f"{d.get('nombre_original', '')} {d.get('nombre_archivo', '')} "
                f"{d.get('descripcion', '')} {d.get('subcarpeta', '')}"
            )
            if q not in haystack:
                continue
        out.append(d)
    return out


def mover_documento(radicado, sha256_o_ruta, nueva_categoria, subcarpeta_forzada=None, raiz_casos=None):
    """Mueve un documento indexado a otra categoría actualizando ruta relativa y trazabilidad."""
    clave = clave_radicado_carpeta(radicado)
    carpeta = ruta_carpeta_probatoria(radicado, crear=True, raiz_casos=raiz_casos)
    cat_dest = normalizar_categoria(nueva_categoria)
    if not cat_dest:
        raise ValueError(f"Categoría probatoria no válida: {nueva_categoria}")
    sub_dest = subcarpeta_forzada if subcarpeta_forzada in SUBCARPETAS_ESCANEABLES else CATEGORIAS_PROBATORIAS[cat_dest]
    objetivo = str(sha256_o_ruta or "").strip()
    objetivo_real = os.path.realpath(objetivo) if objetivo else ""

    with _bloqueo_carpeta(carpeta):
        data = _leer_indice_locked(carpeta, radicado, clave)
        _sincronizar_archivos_disco_locked(carpeta, data)
        reg = None
        for d in data["documentos"]:
            ruta_d = os.path.join(carpeta, d["ruta_relativa"])
            if d.get("sha256") == objetivo or d.get("id") == objetivo or os.path.realpath(ruta_d) == objetivo_real:
                reg = d
                break
        if reg is None:
            raise FileNotFoundError(f"Documento no encontrado en el índice probatorio: {objetivo}")

        ruta_actual = os.path.join(carpeta, reg["ruta_relativa"])
        if not os.path.isfile(ruta_actual):
            raise FileNotFoundError(f"El archivo físico no existe: {ruta_actual}")

        dir_dest = os.path.join(carpeta, sub_dest)
        os.makedirs(dir_dest, exist_ok=True)
        destino = os.path.join(dir_dest, os.path.basename(ruta_actual))
        if os.path.realpath(ruta_actual) != os.path.realpath(destino):
            if os.path.exists(destino):
                stem, ext = os.path.splitext(os.path.basename(ruta_actual))
                destino = os.path.join(dir_dest, f"{stem}_{reg['sha256'][:8]}{ext}")
            shutil.move(ruta_actual, destino)

        sub_prev = reg["subcarpeta"]
        ahora = _ahora_utc()
        reg["categoria"] = cat_dest
        reg["subcarpeta"] = sub_dest
        reg["nombre_archivo"] = os.path.basename(destino)
        reg["ruta_relativa"] = os.path.relpath(destino, carpeta).replace("\\", "/")
        reg["actualizado_en"] = ahora
        reg.setdefault("trazabilidad", []).append({
            "fecha_evento": ahora,
            "evento": "reclasificado",
            "fuente": "carpeta_probatoria",
            "actuacion_id": "",
            "fecha_actuacion": "",
            "nombre_reportado": reg["nombre_archivo"],
            "descripcion": f"Movido de {sub_prev} a {sub_dest}",
        })
        _guardar_indice_locked(carpeta, data)
        copia = dict(reg)
        copia["ruta"] = destino
        return copia


def eliminar_documento(radicado, sha256_o_ruta, borrar_archivo=True, raiz_casos=None):
    """Elimina un documento del índice (y opcionalmente de disco)."""
    clave = clave_radicado_carpeta(radicado)
    carpeta = ruta_carpeta_probatoria(radicado, crear=False, raiz_casos=raiz_casos)
    if not os.path.isdir(carpeta):
        return False
    objetivo = str(sha256_o_ruta or "").strip()
    objetivo_real = os.path.realpath(objetivo) if objetivo else ""

    with _bloqueo_carpeta(carpeta):
        data = _leer_indice_locked(carpeta, radicado, clave)
        nuevos = []
        eliminado = False
        for d in data["documentos"]:
            ruta_d = os.path.join(carpeta, d["ruta_relativa"])
            if d.get("sha256") == objetivo or d.get("id") == objetivo or os.path.realpath(ruta_d) == objetivo_real:
                eliminado = True
                if borrar_archivo and os.path.isfile(ruta_d):
                    try:
                        os.remove(ruta_d)
                    except OSError:
                        pass
                continue
            nuevos.append(d)
        if eliminado:
            data["documentos"] = nuevos
            _guardar_indice_locked(carpeta, data)
        return eliminado


def verificar_integridad(radicado, raiz_casos=None):
    """Verifica existencia física y hash SHA-256 de todos los documentos indexados."""
    idx = obtener_indice(radicado, sincronizar=False, raiz_casos=raiz_casos)
    faltantes = []
    alterados = []
    integros = 0
    for d in idx["documentos"]:
        ruta = d["ruta"]
        if not os.path.isfile(ruta):
            faltantes.append({"id": d["id"], "nombre": d["nombre_archivo"], "ruta_relativa": d["ruta_relativa"]})
            continue
        actual = _sha256_archivo(ruta)
        if actual != d.get("sha256"):
            alterados.append({
                "id": d["id"],
                "nombre": d["nombre_archivo"],
                "sha256_esperado": d.get("sha256"),
                "sha256_actual": actual,
            })
        else:
            integros += 1
    return {
        "ok": not faltantes and not alterados,
        "radicado": idx["radicado"],
        "ruta_carpeta": idx["ruta_carpeta"],
        "total": len(idx["documentos"]),
        "integros": integros,
        "faltantes": faltantes,
        "alterados": alterados,
    }


def resumen_carpeta_probatoria(radicado, crear=False, raiz_casos=None):
    """Resumen ligero para consultas, reportes y vistas UI sin crear carpetas innecesarias."""
    clave = clave_radicado_carpeta(radicado)
    carpeta = ruta_carpeta_probatoria(radicado, crear=crear, raiz_casos=raiz_casos)
    existe = os.path.isdir(carpeta)
    ruta_idx = _ruta_indice(carpeta)
    docs = []
    if existe:
        try:
            idx = obtener_indice(radicado, sincronizar=False, raiz_casos=raiz_casos)
            docs = idx.get("documentos") or []
            if not docs and not os.path.exists(ruta_idx):
                # Conteo rápido en disco si existen archivos aún no sincronizados
                for sub in SUBCARPETAS_ESCANEABLES:
                    dsub = os.path.join(carpeta, sub)
                    if not os.path.isdir(dsub):
                        continue
                    for nom in sorted(os.listdir(dsub)):
                        p = os.path.join(dsub, nom)
                        if os.path.isfile(p) and not nom.startswith("."):
                            docs.append({
                                "nombre_archivo": nom,
                                "categoria": _SUBCARPETA_A_CATEGORIA.get(sub, "otros"),
                                "subcarpeta": sub,
                                "actualizado_en": "",
                            })
        except Exception:
            docs = []
    por_cat = _contar_categorias(docs)
    ultimo = docs[-1]["nombre_archivo"] if docs else ""
    return {
        "radicado": str(radicado or "").strip() or clave,
        "clave_radicado": clave,
        "ruta": carpeta,
        "uri": Path(carpeta).as_uri(),
        "existe": existe,
        "ruta_indice": ruta_idx,
        "total_documentos": len(docs),
        "por_categoria": por_cat,
        "ultimo_documento": ultimo,
    }
