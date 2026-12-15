"""Memoria persistente local en Python puro + SQLite (FTS5, modo WAL, sin npx/Node)."""

from datetime import datetime, timezone
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import unicodedata

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RUTA_DB = os.path.join(BASE_DIR, "memoria_agente.db")

_LOCK = threading.RLock()
_DB_LISTAS = {}  # ruta_abs -> bool (tiene_fts5)

_STOPWORDS = {
    "el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del", "al",
    "a", "en", "con", "por", "para", "sin", "sobre", "entre", "hasta", "desde",
    "que", "como", "cual", "cuales", "quien", "quienes", "donde", "cuando",
    "cuanto", "este", "esta", "estos", "estas", "ese", "esa", "esos", "esas",
    "aquel", "aquella", "mi", "mis", "tu", "tus", "su", "sus", "nuestro",
    "nuestra", "me", "te", "se", "nos", "le", "les", "lo", "y", "o", "u",
    "ni", "pero", "aunque", "si", "no", "es", "son", "fue", "ser", "estar",
    "estan", "hay", "tiene", "tienen", "hacer", "hace", "hola", "favor",
    "dime", "puedes", "quiero", "necesito", "buenos", "buenas", "gracias",
}

_RUTAS_LEGADO_DEFECTO = (
    os.path.join(os.path.expanduser("~"), ".local", "share", "agentmemory", "state_store.db", "mem%3Amemories.bin"),
    os.path.join(os.path.expanduser("~"), ".agentmemory", "state_store.db", "mem%3Amemories.bin"),
    os.path.join(os.path.expanduser("~"), ".agentmemory", "memories.json"),
    os.path.join(os.path.expanduser("~"), ".local", "share", "agentmemory", "memories.json"),
)


def _norm(texto):
    t = unicodedata.normalize("NFD", str(texto or "").casefold())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", t).strip()


def _huella(texto):
    return hashlib.sha256(_norm(texto).encode("utf-8")).hexdigest()


def _normalizar_conceptos(conceptos):
    if not conceptos:
        return []
    if isinstance(conceptos, str):
        conceptos = [conceptos]
    vistos = set()
    salida = []
    for c in conceptos:
        limpio = re.sub(r"\s+", " ", str(c or "").strip())
        if not limpio:
            continue
        clave = _norm(limpio)
        if not clave or clave in vistos:
            continue
        vistos.add(clave)
        salida.append(limpio[:64])
        if len(salida) >= 20:
            break
    return salida


def _tokens_consulta(consulta):
    crudos = re.findall(r"[a-z0-9]{2,}", _norm(consulta))
    if not crudos:
        return []
    filtrados = []
    vistos = set()
    for tok in crudos:
        if tok in _STOPWORDS or tok in vistos:
            continue
        vistos.add(tok)
        filtrados.append(tok)
        if len(filtrados) >= 12:
            break
    return filtrados


def _ruta_db_activa(ruta_db=None):
    ruta = ruta_db or os.environ.get("GEMMA_MEMORIA_DB") or RUTA_DB
    return os.path.abspath(str(ruta))


def _conectar(ruta_abs):
    carpeta = os.path.dirname(ruta_abs)
    if carpeta:
        os.makedirs(carpeta, exist_ok=True)
    con = sqlite3.connect(ruta_abs, timeout=15.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL;")
    con.execute("PRAGMA synchronous=NORMAL;")
    con.execute("PRAGMA busy_timeout=15000;")
    con.execute("PRAGMA foreign_keys=ON;")
    return con


def _parsear_ts_iso(valor, defecto):
    if isinstance(valor, (int, float)) and valor > 0:
        return float(valor)
    txt = str(valor or "").strip()
    if not txt:
        return defecto
    try:
        if txt.endswith("Z"):
            txt = txt[:-1] + "+00:00"
        dt = datetime.fromisoformat(txt)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return defecto


def _leer_registros_archivo_legado(ruta):
    try:
        with open(ruta, "rb") as f:
            raw = f.read()
    except OSError:
        return []
    if not raw:
        return []
    # state_store.db/*.bin guarda JSON UTF-8 seguido de un footer binario de 8 bytes
    fin = raw.rfind(b"}")
    fin_arr = raw.rfind(b"]")
    corte = max(fin, fin_arr)
    if corte >= 0:
        raw = raw[:corte + 1]
    texto = raw.decode("utf-8", errors="replace").strip()
    if not texto:
        return []
    data = None
    try:
        data = json.loads(texto)
    except Exception:
        try:
            data, _ = json.JSONDecoder().raw_decode(texto)
        except Exception:
            return []

    items = []
    if isinstance(data, dict):
        if isinstance(data.get("memories"), list):
            items = data["memories"]
        elif isinstance(data.get("results"), list):
            items = data["results"]
        else:
            items = list(data.values())
    elif isinstance(data, list):
        items = data

    registros = []
    ahora = time.time()
    for reg in items:
        if not isinstance(reg, dict):
            continue
        if reg.get("isLatest", True) is False:
            continue
        contenido = str(
            reg.get("content")
            or reg.get("narrative")
            or reg.get("summary")
            or reg.get("text")
            or reg.get("title")
            or ""
        ).strip()
        if len(contenido) < 3:
            continue
        conceptos = list(reg.get("concepts") or [])
        tipo = str(reg.get("type") or "").strip()
        if tipo:
            conceptos.append(tipo)
        creado_ts = _parsear_ts_iso(reg.get("createdAt") or reg.get("creado_ts"), ahora)
        actualizado_ts = _parsear_ts_iso(reg.get("updatedAt") or reg.get("actualizado_ts"), creado_ts)
        try:
            fuerza = max(1, int(reg.get("strength") or 1))
        except Exception:
            fuerza = 1
        registros.append({
            "contenido": contenido,
            "conceptos": _normalizar_conceptos(conceptos),
            "origen_id": str(reg.get("id") or ""),
            "creado_ts": creado_ts,
            "actualizado_ts": actualizado_ts,
            "fuerza": fuerza,
        })
    return registros


def _insertar_o_actualizar_en_con(con, contenido, conceptos, creado_ts=None, actualizado_ts=None, fuerza=1, origen_id=""):
    limpio = str(contenido or "").strip()
    if len(limpio) < 3:
        return False, "Texto demasiado corto para guardar en memoria.", False
    ahora = time.time()
    ts_creado = float(creado_ts if creado_ts is not None else ahora)
    ts_act = float(actualizado_ts if actualizado_ts is not None else ts_creado)
    huella = _huella(limpio)
    c_norm = _norm(limpio)
    etqs = _normalizar_conceptos(conceptos)

    prev = con.execute(
        "SELECT id, conceptos_json, fuerza, actualizado_ts FROM recuerdos WHERE huella = ?",
        (huella,),
    ).fetchone()
    if prev is not None:
        try:
            anteriores = json.loads(prev["conceptos_json"] or "[]")
        except Exception:
            anteriores = []
        combinados = _normalizar_conceptos(list(anteriores) + etqs)
        comb_norm = _norm(" ".join(combinados))
        nueva_fuerza = max(int(prev["fuerza"] or 1) + 1, int(fuerza or 1))
        nuevo_ts = max(float(prev["actualizado_ts"] or 0.0), ts_act)
        con.execute(
            """
            UPDATE recuerdos
               SET conceptos_json = ?,
                   conceptos_norm = ?,
                   actualizado_ts = ?,
                   fuerza = ?
             WHERE id = ?
            """,
            (json.dumps(combinados, ensure_ascii=False), comb_norm, nuevo_ts, nueva_fuerza, prev["id"]),
        )
        return True, "Memoria actualizada (deduplicada).", False

    etqs_norm = _norm(" ".join(etqs))
    con.execute(
        """
        INSERT INTO recuerdos (
            huella, contenido, contenido_norm, conceptos_json, conceptos_norm,
            origen_id, creado_ts, actualizado_ts, accesos, fuerza
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
        """,
        (
            huella,
            limpio,
            c_norm,
            json.dumps(etqs, ensure_ascii=False),
            etqs_norm,
            str(origen_id or ""),
            ts_creado,
            ts_act,
            max(1, int(fuerza or 1)),
        ),
    )
    return True, "Memoria guardada.", True


def _crear_esquema(con):
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS meta (
            clave TEXT PRIMARY KEY,
            valor TEXT NOT NULL
        );
        """
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS recuerdos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            huella TEXT NOT NULL UNIQUE,
            contenido TEXT NOT NULL,
            contenido_norm TEXT NOT NULL,
            conceptos_json TEXT NOT NULL DEFAULT '[]',
            conceptos_norm TEXT NOT NULL DEFAULT '',
            origen_id TEXT NOT NULL DEFAULT '',
            creado_ts REAL NOT NULL,
            actualizado_ts REAL NOT NULL,
            accesos INTEGER NOT NULL DEFAULT 0,
            fuerza INTEGER NOT NULL DEFAULT 1
        );
        """
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_recuerdos_actualizado ON recuerdos(actualizado_ts DESC);"
    )
    tiene_fts5 = False
    try:
        con.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS recuerdos_fts USING fts5(
                contenido_norm,
                conceptos_norm,
                content='recuerdos',
                content_rowid='id',
                tokenize='unicode61'
            );
            """
        )
        con.execute(
            """
            CREATE TRIGGER IF NOT EXISTS recuerdos_ai AFTER INSERT ON recuerdos BEGIN
                INSERT INTO recuerdos_fts(rowid, contenido_norm, conceptos_norm)
                VALUES (new.id, new.contenido_norm, new.conceptos_norm);
            END;
            """
        )
        con.execute(
            """
            CREATE TRIGGER IF NOT EXISTS recuerdos_ad AFTER DELETE ON recuerdos BEGIN
                INSERT INTO recuerdos_fts(recuerdos_fts, rowid, contenido_norm, conceptos_norm)
                VALUES ('delete', old.id, old.contenido_norm, old.conceptos_norm);
            END;
            """
        )
        con.execute(
            """
            CREATE TRIGGER IF NOT EXISTS recuerdos_au AFTER UPDATE ON recuerdos BEGIN
                INSERT INTO recuerdos_fts(recuerdos_fts, rowid, contenido_norm, conceptos_norm)
                VALUES ('delete', old.id, old.contenido_norm, old.conceptos_norm);
                INSERT INTO recuerdos_fts(rowid, contenido_norm, conceptos_norm)
                VALUES (new.id, new.contenido_norm, new.conceptos_norm);
            END;
            """
        )
        tiene_fts5 = True
    except sqlite3.OperationalError:
        tiene_fts5 = False
    return tiene_fts5


def importar_legado_agentmemory(rutas_origen=None, ruta_db=None):
    """Importa recuerdos previos de agent-memory una sola vez, deduplicando por huella."""
    ruta_abs = _ruta_db_activa(ruta_db)
    fuentes = list(rutas_origen) if rutas_origen is not None else list(_RUTAS_LEGADO_DEFECTO)
    importados = 0
    usadas = []
    with _LOCK:
        con = _conectar(ruta_abs)
        try:
            tiene_fts5 = _crear_esquema(con)
            _DB_LISTAS[ruta_abs] = tiene_fts5
            for src in fuentes:
                if not src or not os.path.isfile(src):
                    continue
                regs = _leer_registros_archivo_legado(src)
                if not regs:
                    continue
                usadas.append(src)
                for reg in regs:
                    _, _, es_nuevo = _insertar_o_actualizar_en_con(
                        con,
                        reg["contenido"],
                        reg["conceptos"],
                        creado_ts=reg["creado_ts"],
                        actualizado_ts=reg["actualizado_ts"],
                        fuerza=reg["fuerza"],
                        origen_id=reg["origen_id"],
                    )
                    if es_nuevo:
                        importados += 1
            resumen = json.dumps(
                {"importados": importados, "fuentes": usadas, "ts": int(time.time())},
                ensure_ascii=False,
            )
            con.execute(
                "INSERT OR REPLACE INTO meta(clave, valor) VALUES ('migracion_agentmemory_v1', ?)",
                (resumen,),
            )
            con.commit()
        finally:
            con.close()
    return importados


def _asegurar_db(ruta_db=None):
    ruta_abs = _ruta_db_activa(ruta_db)
    if ruta_abs in _DB_LISTAS and os.path.isfile(ruta_abs):
        return _DB_LISTAS[ruta_abs]
    with _LOCK:
        con = _conectar(ruta_abs)
        try:
            tiene_fts5 = _crear_esquema(con)
            ya_migrado = con.execute(
                "SELECT valor FROM meta WHERE clave = 'migracion_agentmemory_v1'"
            ).fetchone()
            con.commit()
        finally:
            con.close()
        _DB_LISTAS[ruta_abs] = tiene_fts5

        es_db_principal = (
            ruta_db is None
            and not os.environ.get("GEMMA_MEMORIA_DB")
            and ruta_abs == os.path.abspath(RUTA_DB)
        )
        if ya_migrado is None and es_db_principal and os.environ.get("GEMMA_MEMORIA_NO_MIGRAR") != "1":
            try:
                importar_legado_agentmemory(ruta_db=ruta_abs)
            except Exception:
                pass
        return tiene_fts5


def disponible(ruta_db=None):
    """True si la base local SQLite de memoria persistente está operativa."""
    try:
        _asegurar_db(ruta_db=ruta_db)
        return True
    except Exception:
        return False


def guardar_memoria(texto, conceptos=None, ruta_db=None):
    """Guarda un recuerdo de largo plazo con deduplicación. Devuelve (ok, mensaje)."""
    limpio = str(texto or "").strip()
    if len(limpio) < 3:
        return False, "Texto demasiado corto para guardar en memoria."
    ruta_abs = _ruta_db_activa(ruta_db)
    try:
        _asegurar_db(ruta_db=ruta_abs)
        with _LOCK:
            con = _conectar(ruta_abs)
            try:
                ok, msg, _ = _insertar_o_actualizar_en_con(con, limpio, conceptos)
                con.commit()
                return ok, msg
            finally:
                con.close()
    except Exception as exc:
        return False, f"No pude guardar en memoria local: {exc}"


def consultar_memoria(consulta, limite=5, max_chars_item=420, ruta_db=None):
    """Busca recuerdos por relevancia FTS5, etiquetas y recencia. Devuelve list[str]."""
    try:
        limite = int(limite)
    except Exception:
        limite = 5
    if limite <= 0:
        return []
    tokens = _tokens_consulta(consulta)
    if not tokens:
        return []

    ruta_abs = _ruta_db_activa(ruta_db)
    try:
        tiene_fts5 = _asegurar_db(ruta_db=ruta_abs)
        con = _conectar(ruta_abs)
        try:
            top_k = max(limite * 8, 40)
            filas = []
            if tiene_fts5:
                expr = " OR ".join(f'"{t}"*' for t in tokens)
                filas = con.execute(
                    """
                    SELECT r.id, r.contenido, r.contenido_norm, r.conceptos_norm,
                           r.actualizado_ts, r.fuerza,
                           (-bm25(recuerdos_fts, 1.0, 1.8)) AS bm
                      FROM recuerdos_fts
                      JOIN recuerdos r ON recuerdos_fts.rowid = r.id
                     WHERE recuerdos_fts MATCH ?
                     LIMIT ?
                    """,
                    (expr, top_k),
                ).fetchall()
            else:
                where = " OR ".join("(contenido_norm LIKE ? OR conceptos_norm LIKE ?)" for _ in tokens)
                params = []
                for t in tokens:
                    like = f"%{t}%"
                    params.extend([like, like])
                params.append(top_k)
                filas = con.execute(
                    f"""
                    SELECT id, contenido, contenido_norm, conceptos_norm,
                           actualizado_ts, fuerza, 1.0 AS bm
                      FROM recuerdos
                     WHERE {where}
                     ORDER BY actualizado_ts DESC
                     LIMIT ?
                    """,
                    params,
                ).fetchall()
        finally:
            con.close()
    except Exception:
        return []

    if not filas:
        return []

    ahora = time.time()
    puntuados = []
    for f in filas:
        c_norm = f["contenido_norm"] or ""
        t_norm = f["conceptos_norm"] or ""
        cobertura = sum(1 for tok in tokens if (tok in c_norm or tok in t_norm))
        if cobertura == 0:
            continue
        tag_hits = sum(1 for tok in tokens if tok in t_norm)
        bm = max(0.0, float(f["bm"] or 0.0))
        act_ts = float(f["actualizado_ts"] or 0.0)
        edad_dias = max(0.0, (ahora - act_ts) / 86400.0)
        recencia = 1.6 / (1.0 + edad_dias / 14.0)
        fuerza = min(int(f["fuerza"] or 1), 10)
        score = bm + (cobertura * 2.5) + (tag_hits * 2.0) + recencia + (0.15 * fuerza)
        puntuados.append((score, act_ts, str(f["contenido"] or "").strip()))

    puntuados.sort(key=lambda item: (item[0], item[1]), reverse=True)
    salida = []
    for _, _, txt in puntuados[:limite]:
        if not txt:
            continue
        if max_chars_item and len(txt) > max_chars_item:
            txt = txt[:max_chars_item - 1].rstrip() + "…"
        salida.append(txt)
    return salida


def como_texto(consulta, limite=5, max_chars=1600, ruta_db=None):
    """Bloque compacto de recuerdos relevantes respetando el presupuesto de caracteres/tokens."""
    recuerdos = consultar_memoria(consulta, limite=limite, ruta_db=ruta_db)
    if not recuerdos:
        return ""
    cabecera = "[MEMORIA PREVIA relevante (SQLite local)]\n"
    cierre = "\n[FIN DE LA MEMORIA PREVIA]\n"
    presupuesto = max(200, int(max_chars or 1600) - len(cabecera) - len(cierre))
    lineas = []
    usados = 0
    for r in recuerdos:
        linea = "- " + r
        extra = len(linea) + (1 if lineas else 0)
        if usados + extra > presupuesto:
            if not lineas:
                lineas.append(linea[:presupuesto - 1].rstrip() + "…")
            break
        lineas.append(linea)
        usados += extra
    if not lineas:
        return ""
    return cabecera + "\n".join(lineas) + cierre


def estado_memoria(ruta_db=None):
    """Devuelve estado operativo real del motor local de memoria y total de recuerdos."""
    ruta_abs = _ruta_db_activa(ruta_db)
    try:
        tiene_fts5 = _asegurar_db(ruta_db=ruta_abs)
        con = _conectar(ruta_abs)
        try:
            total = int(con.execute("SELECT COUNT(*) FROM recuerdos").fetchone()[0])
            mig = con.execute(
                "SELECT valor FROM meta WHERE clave = 'migracion_agentmemory_v1'"
            ).fetchone()
        finally:
            con.close()
        return {
            "activo": True,
            "motor": "sqlite3+fts5" if tiene_fts5 else "sqlite3",
            "total_recuerdos": total,
            "migrado_legado": mig is not None,
            "ruta_db": ruta_abs,
        }
    except Exception as exc:
        return {
            "activo": False,
            "motor": "inactivo",
            "total_recuerdos": 0,
            "migrado_legado": False,
            "ruta_db": ruta_abs,
            "error": str(exc),
        }


def asegurar_servidor(esperar=0, ruta_db=None):
    """Inicialización instantánea en Python puro (0 subprocesos npx/Node)."""
    return disponible(ruta_db=ruta_db)


def iniciar_en_segundo_plano():
    """Mantiene compatibilidad con avatar.py; inicializa SQLite local sin procesos externos."""
    if os.environ.get("AGENTMEMORY_NO_AUTOSTART"):
        return
    threading.Thread(target=asegurar_servidor, daemon=True).start()
