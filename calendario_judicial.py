"""Motor de calendario de días hábiles judiciales de Colombia.

Cubre:
- Fines de semana (sábados y domingos).
- Festivos nacionales de Colombia (fijos, Ley 51 de 1983 / Ley Emiliani y móviles de Pascua).
- Vacancia judicial configurable (Ley 270 de 1996 art. 146: fin de año 20 dic - 10 ene y Semana Santa,
  más rangos adicionales, suspensiones extraordinarias de términos y excepciones habilitadas).
- Cálculo exacto de vencimientos en días, meses y años (Art. 118 CGP y Ley 2213 de 2022 art. 8).
"""

import calendar
import copy
import json
import os
import plataforma
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache

try:
    from zoneinfo import ZoneInfo
    TZ_BOGOTA = ZoneInfo("America/Bogota")
except Exception:
    TZ_BOGOTA = timezone(timedelta(hours=-5))


def ahora_bogota():
    """Retorna datetime aware actual en zona horaria America/Bogota."""
    return datetime.now(TZ_BOGOTA)


def hoy_bogota():
    """Retorna date actual en zona horaria America/Bogota."""
    return ahora_bogota().date()

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_CONFIG_VACANCIA = os.path.join(BASE, "vacancia_judicial.json")
ENV_VACANCIA_CONFIG = "GEMMA_VACANCIA_CONFIG"
ENV_VACANCIA_JSON = "GEMMA_VACANCIA_JSON"
ENV_VACANCIA_ACTIVA = "GEMMA_VACANCIA_ACTIVA"
ENV_VACANCIA_SEMANA_SANTA = "GEMMA_VACANCIA_SEMANA_SANTA"

DEFAULT_CONFIG_VACANCIA = {
    "activa": True,
    "fin_de_anio": True,
    "inicio_fin_anio": [12, 20],
    "fin_fin_anio": [1, 10],
    "semana_santa": True,
    "rangos_adicionales": [],
    "suspensiones": [],
    "fechas_habilitadas": [],
}

_TIPOS_NOTIF_ELECTRONICA = {"personal_electronica", "ley_2213", "electronica"}


def a_fecha(valor):
    """Convierte date, datetime o cadena ISO YYYY-MM-DD en datetime.date."""
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    if isinstance(valor, str):
        txt = valor.strip()
        if len(txt) >= 10:
            return date.fromisoformat(txt[:10])
        raise ValueError(f"Fecha ISO inválida: {valor!r}")
    raise TypeError(f"Tipo de fecha no soportado: {type(valor).__name__}")


def _parsear_bool_env(valor):
    if valor is None:
        return None
    t = str(valor).strip().lower()
    if t in {"0", "false", "no", "off"}:
        return False
    if t in {"1", "true", "si", "sí", "on"}:
        return True
    return None


def _normalizar_mes_dia(valor, defecto):
    if isinstance(valor, (list, tuple)) and len(valor) == 2:
        try:
            mes, dia = int(valor[0]), int(valor[1])
            if 1 <= mes <= 12 and 1 <= dia <= 31:
                return [mes, dia]
        except (TypeError, ValueError):
            pass
    return list(defecto)


def _normalizar_rangos(items, motivo_defecto=""):
    salida = []
    if not isinstance(items, (list, tuple)):
        return salida
    for item in items:
        ini_raw = fin_raw = None
        motivo = motivo_defecto
        if isinstance(item, dict):
            ini_raw = item.get("inicio")
            fin_raw = item.get("fin") or ini_raw
            motivo = str(item.get("motivo") or motivo_defecto).strip()
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            ini_raw, fin_raw = item[0], item[1]
            if len(item) >= 3 and item[2]:
                motivo = str(item[2]).strip()
        if not ini_raw:
            continue
        try:
            f_ini = a_fecha(ini_raw)
            f_fin = a_fecha(fin_raw)
        except (TypeError, ValueError):
            continue
        if f_fin < f_ini:
            f_ini, f_fin = f_fin, f_ini
        salida.append({
            "inicio": f_ini.isoformat(),
            "fin": f_fin.isoformat(),
            "motivo": motivo,
        })
    return salida


def normalizar_config_vacancia(cfg=None):
    """Normaliza y valida la configuración de vacancia judicial sobre los valores por defecto."""
    base = copy.deepcopy(DEFAULT_CONFIG_VACANCIA)
    if isinstance(cfg, dict):
        for clave in ("activa", "fin_de_anio", "semana_santa"):
            if clave in cfg and cfg[clave] is not None:
                base[clave] = bool(cfg[clave])
        if "inicio_fin_anio" in cfg:
            base["inicio_fin_anio"] = _normalizar_mes_dia(
                cfg["inicio_fin_anio"], DEFAULT_CONFIG_VACANCIA["inicio_fin_anio"]
            )
        if "fin_fin_anio" in cfg:
            base["fin_fin_anio"] = _normalizar_mes_dia(
                cfg["fin_fin_anio"], DEFAULT_CONFIG_VACANCIA["fin_fin_anio"]
            )
        if "rangos_adicionales" in cfg:
            base["rangos_adicionales"] = _normalizar_rangos(cfg["rangos_adicionales"])
        if "suspensiones" in cfg:
            base["suspensiones"] = _normalizar_rangos(cfg["suspensiones"])
        if "fechas_habilitadas" in cfg and isinstance(cfg["fechas_habilitadas"], (list, tuple, set)):
            habilitadas = set()
            for f in cfg["fechas_habilitadas"]:
                try:
                    habilitadas.add(a_fecha(f).isoformat())
                except (TypeError, ValueError):
                    continue
            base["fechas_habilitadas"] = sorted(habilitadas)
    return base


def cargar_config_vacancia(ruta=None):
    """Carga configuración de vacancia judicial desde archivo opcional y variables de entorno.

    Nunca crea ni modifica archivos en disco.
    """
    datos = copy.deepcopy(DEFAULT_CONFIG_VACANCIA)
    destino = ruta or os.environ.get(ENV_VACANCIA_CONFIG) or RUTA_CONFIG_VACANCIA
    if destino and os.path.isfile(destino):
        try:
            with open(destino, encoding="utf-8") as f:
                leido = json.load(f)
            if isinstance(leido, dict):
                datos.update(leido)
        except Exception as exc:
            print(
                f"[calendario_judicial] Error leyendo configuración de vacancia: {exc.__class__.__name__}: {exc}",
                file=sys.stderr,
            )

    raw_json = os.environ.get(ENV_VACANCIA_JSON, "").strip()
    if raw_json:
        try:
            extra = json.loads(raw_json)
            if isinstance(extra, dict):
                datos.update(extra)
        except Exception as exc:
            print(
                f"[calendario_judicial] Error parseando {ENV_VACANCIA_JSON}: {exc.__class__.__name__}: {exc}",
                file=sys.stderr,
            )

    env_activa = _parsear_bool_env(os.environ.get(ENV_VACANCIA_ACTIVA))
    if env_activa is not None:
        datos["activa"] = env_activa

    env_ss = _parsear_bool_env(os.environ.get(ENV_VACANCIA_SEMANA_SANTA))
    if env_ss is not None:
        datos["semana_santa"] = env_ss

    return normalizar_config_vacancia(datos)


def guardar_config_vacancia(cfg, ruta=None):
    """Guarda la configuración normalizada de vacancia judicial de forma atómica."""
    destino = os.path.abspath(ruta or os.environ.get(ENV_VACANCIA_CONFIG) or RUTA_CONFIG_VACANCIA)
    carpeta = os.path.dirname(destino)
    os.makedirs(carpeta, exist_ok=True)
    datos = normalizar_config_vacancia(cfg)
    fd, tmp_path = tempfile.mkstemp(prefix=".vacancia_", suffix=".tmp", dir=carpeta)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        plataforma.reemplazar_atomico(tmp_path, destino)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    return destino


@lru_cache(maxsize=64)
def pascua(anio):
    """Calcula el Domingo de Pascua usando el algoritmo gregoriano de Butcher-Meeus."""
    anio = int(anio)
    a = anio % 19
    b, c = anio // 100, anio % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = ((h + l - 7 * m + 114) % 31) + 1
    return date(anio, mes, dia)


def lunes_emiliani(d):
    """Traslada una fecha al lunes siguiente si no cae lunes (Ley 51 de 1983)."""
    f = a_fecha(d)
    return f if f.weekday() == 0 else f + timedelta(days=(7 - f.weekday()))


@lru_cache(maxsize=64)
def _festivos_colombia_cache(anio):
    anio = int(anio)
    p = pascua(anio)
    pares = [
        # Fijos nacionales
        (date(anio, 1, 1), "Año Nuevo"),
        (date(anio, 5, 1), "Día del Trabajo"),
        (date(anio, 7, 20), "Día de la Independencia"),
        (date(anio, 8, 7), "Batalla de Boyacá"),
        (date(anio, 12, 8), "Inmaculada Concepción"),
        (date(anio, 12, 25), "Navidad"),
        # Ley 51 de 1983 (Ley Emiliani)
        (lunes_emiliani(date(anio, 1, 6)), "Reyes Magos"),
        (lunes_emiliani(date(anio, 3, 19)), "Día de San José"),
        (lunes_emiliani(date(anio, 6, 29)), "San Pedro y San Pablo"),
        (lunes_emiliani(date(anio, 8, 15)), "Asunción de la Virgen"),
        (lunes_emiliani(date(anio, 10, 12)), "Día de la Raza"),
        (lunes_emiliani(date(anio, 11, 1)), "Todos los Santos"),
        (lunes_emiliani(date(anio, 11, 11)), "Independencia de Cartagena"),
        # Móviles relativos a Pascua
        (p - timedelta(days=3), "Jueves Santo"),
        (p - timedelta(days=2), "Viernes Santo"),
        (lunes_emiliani(p + timedelta(days=39)), "Ascensión del Señor"),
        (lunes_emiliani(p + timedelta(days=60)), "Corpus Christi"),
        (lunes_emiliani(p + timedelta(days=68)), "Sagrado Corazón de Jesús"),
    ]
    detalles = {}
    for fecha, nombre in pares:
        if fecha in detalles:
            detalles[fecha] = f"{detalles[fecha]} / {nombre}"
        else:
            detalles[fecha] = nombre
    return tuple(sorted(detalles.items()))


def festivos_colombia_detallados(anio):
    """Devuelve dict {date: nombre_festivo} con los festivos oficiales de Colombia para el año."""
    return dict(_festivos_colombia_cache(int(anio)))


def festivos_colombia(anio):
    """Devuelve conjunto de fechas festivas oficiales de Colombia para el año."""
    return set(festivos_colombia_detallados(anio).keys())


def _en_rango_fin_anio(d, ini_md, fin_md):
    md = (d.month, d.day)
    ini = (int(ini_md[0]), int(ini_md[1]))
    fin = (int(fin_md[0]), int(fin_md[1]))
    if ini <= fin:
        return ini <= md <= fin
    return md >= ini or md <= fin


def _buscar_en_rangos(d, rangos):
    for r in rangos:
        f_ini = a_fecha(r["inicio"])
        f_fin = a_fecha(r["fin"])
        if f_ini <= d <= f_fin:
            return r.get("motivo") or ""
    return None


def motivo_inhabil(d, incluir_vacancia=True, config=None):
    """Devuelve el motivo por el cual la fecha es inhábil judicial, o None si es día hábil."""
    f = a_fecha(d)
    cfg = normalizar_config_vacancia(config) if config is not None else cargar_config_vacancia()

    if f.isoformat() in cfg["fechas_habilitadas"]:
        return None
    if f.weekday() >= 5:
        return "fin_de_semana"

    festivo = festivos_colombia_detallados(f.year).get(f)
    if festivo:
        return f"festivo ({festivo})"

    motivo_susp = _buscar_en_rangos(f, cfg["suspensiones"])
    if motivo_susp is not None:
        return f"suspension ({motivo_susp or 'cierre judicial'})"

    if incluir_vacancia and cfg["activa"]:
        if cfg["fin_de_anio"] and _en_rango_fin_anio(f, cfg["inicio_fin_anio"], cfg["fin_fin_anio"]):
            return "vacancia_judicial (fin de año)"
        if cfg["semana_santa"]:
            p = pascua(f.year)
            if (p - timedelta(days=6)) <= f <= (p - timedelta(days=1)):
                return "vacancia_judicial (Semana Santa)"
        motivo_vac = _buscar_en_rangos(f, cfg["rangos_adicionales"])
        if motivo_vac is not None:
            return f"vacancia_judicial ({motivo_vac or 'rango configurado'})"

    return None


def es_dia_habil(d, incluir_vacancia=True, config=None):
    """Indica si una fecha es día hábil judicial en Colombia."""
    return motivo_inhabil(d, incluir_vacancia=incluir_vacancia, config=config) is None


def siguiente_dia_habil(d, incluir_vacancia=True, config=None):
    """Devuelve el siguiente día hábil judicial estrictamente posterior a d."""
    cur = a_fecha(d) + timedelta(days=1)
    while not es_dia_habil(cur, incluir_vacancia=incluir_vacancia, config=config):
        cur += timedelta(days=1)
    return cur


def ajustar_si_inhabil(d, incluir_vacancia=True, config=None):
    """Devuelve d si ya es hábil; de lo contrario, el primer día hábil judicial siguiente."""
    f = a_fecha(d)
    if es_dia_habil(f, incluir_vacancia=incluir_vacancia, config=config):
        return f
    return siguiente_dia_habil(f, incluir_vacancia=incluir_vacancia, config=config)


def sumar_dias_habiles(fecha_base, dias_habiles, incluir_vacancia=True, config=None):
    """Avanza (o retrocede si negativo) n días hábiles judiciales a partir de fecha_base."""
    cur = a_fecha(fecha_base)
    n = int(dias_habiles)
    if n == 0:
        return cur
    paso = 1 if n > 0 else -1
    objetivo = abs(n)
    contados = 0
    while contados < objetivo:
        cur += timedelta(days=paso)
        if es_dia_habil(cur, incluir_vacancia=incluir_vacancia, config=config):
            contados += 1
    return cur


def _dias_gracia_efectivos(tipo_notificacion, dias_gracia_notificacion):
    if dias_gracia_notificacion:
        return max(0, int(dias_gracia_notificacion))
    if str(tipo_notificacion or "").strip().lower() in _TIPOS_NOTIF_ELECTRONICA:
        return 2
    return 0


def calcular_vencimiento(
    fecha_notificacion_iso,
    dias_habiles,
    incluir_vacancia=True,
    config=None,
    dias_gracia_notificacion=0,
    tipo_notificacion="estado",
):
    """Calcula (inicio_computo_iso, fecha_vencimiento_iso) según Art. 118 CGP y Ley 2213/2022."""
    f_notif = a_fecha(fecha_notificacion_iso)
    n_dias = int(dias_habiles)
    gracia = _dias_gracia_efectivos(tipo_notificacion, dias_gracia_notificacion)
    f_efectiva = (
        sumar_dias_habiles(f_notif, gracia, incluir_vacancia=incluir_vacancia, config=config)
        if gracia > 0
        else f_notif
    )
    if n_dias <= 0:
        return f_efectiva.isoformat(), f_efectiva.isoformat()
    primer_dia = siguiente_dia_habil(f_efectiva, incluir_vacancia=incluir_vacancia, config=config)
    venc = sumar_dias_habiles(primer_dia, n_dias - 1, incluir_vacancia=incluir_vacancia, config=config)
    return primer_dia.isoformat(), venc.isoformat()


def calcular_vencimiento_meses_anios(
    fecha_notificacion_iso,
    meses=0,
    anios=0,
    incluir_vacancia=True,
    config=None,
    dias_gracia_notificacion=0,
    tipo_notificacion="estado",
):
    """Calcula (inicio_computo_iso, fecha_vencimiento_iso) para términos de meses o años (Art. 118 inc. 4-5 CGP)."""
    f_notif = a_fecha(fecha_notificacion_iso)
    gracia = _dias_gracia_efectivos(tipo_notificacion, dias_gracia_notificacion)
    f_efectiva = (
        sumar_dias_habiles(f_notif, gracia, incluir_vacancia=incluir_vacancia, config=config)
        if gracia > 0
        else f_notif
    )
    total_meses = int(anios or 0) * 12 + int(meses or 0)
    if total_meses <= 0:
        return f_efectiva.isoformat(), f_efectiva.isoformat()

    primer_dia = siguiente_dia_habil(f_efectiva, incluir_vacancia=incluir_vacancia, config=config)
    mes_idx = (f_efectiva.year * 12 + (f_efectiva.month - 1)) + total_meses
    anio_dest, mes_dest = divmod(mes_idx, 12)
    mes_dest += 1
    ultimo_dia = calendar.monthrange(anio_dest, mes_dest)[1]
    crudo = date(anio_dest, mes_dest, min(f_efectiva.day, ultimo_dia))
    venc = ajustar_si_inhabil(crudo, incluir_vacancia=incluir_vacancia, config=config)
    return primer_dia.isoformat(), venc.isoformat()


def dias_habiles_restantes(fecha_vencimiento_iso, hoy=None, incluir_vacancia=True, config=None):
    """Calcula días hábiles judiciales restantes hasta fecha_vencimiento_iso.

    - 0 si hoy == fecha_vencimiento.
    - Positivo si hoy < fecha_vencimiento.
    - Siempre negativo (< 0) si hoy > fecha_vencimiento (incluso en fin de semana/festivo/vacancia).
    """
    hoy_d = a_fecha(hoy) if hoy is not None else hoy_bogota()
    venc_d = a_fecha(fecha_vencimiento_iso)
    if hoy_d == venc_d:
        return 0
    if hoy_d < venc_d:
        cur = hoy_d
        cuenta = 0
        while cur < venc_d:
            cur += timedelta(days=1)
            if es_dia_habil(cur, incluir_vacancia=incluir_vacancia, config=config):
                cuenta += 1
        return cuenta
    cur = venc_d
    cuenta = 0
    while cur < hoy_d:
        cur += timedelta(days=1)
        if es_dia_habil(cur, incluir_vacancia=incluir_vacancia, config=config):
            cuenta -= 1
    return cuenta if cuenta < 0 else -1


NIVELES_SEMAFORO = ("vencido", "rojo", "amarillo", "verde")
PRIORIDAD_SEMAFORO = {"vencido": 0, "rojo": 1, "amarillo": 2, "verde": 3}
DEFAULT_UMBRALES_SEMAFORO = {"rojo_max": 2, "amarillo_max": 5}


def _resolver_umbrales_semaforo(umbrales=None):
    rojo_max = DEFAULT_UMBRALES_SEMAFORO["rojo_max"]
    amarillo_max = DEFAULT_UMBRALES_SEMAFORO["amarillo_max"]
    env_rojo = os.environ.get("GEMMA_SEMAFORO_ROJO_MAX")
    env_amarillo = os.environ.get("GEMMA_SEMAFORO_AMARILLO_MAX")
    if env_rojo is not None and str(env_rojo).strip() != "":
        try:
            rojo_max = max(0, int(str(env_rojo).strip()))
        except ValueError:
            pass
    if env_amarillo is not None and str(env_amarillo).strip() != "":
        try:
            amarillo_max = max(rojo_max + 1, int(str(env_amarillo).strip()))
        except ValueError:
            pass
    if isinstance(umbrales, dict):
        if "rojo_max" in umbrales and umbrales["rojo_max"] is not None:
            rojo_max = max(0, int(umbrales["rojo_max"]))
        if "amarillo_max" in umbrales and umbrales["amarillo_max"] is not None:
            amarillo_max = max(rojo_max + 1, int(umbrales["amarillo_max"]))
        elif amarillo_max <= rojo_max:
            amarillo_max = rojo_max + 1
    return {"rojo_max": rojo_max, "amarillo_max": amarillo_max}


def calcular_semaforo_urgencia(
    dias_restantes=None,
    fecha_vencimiento_iso=None,
    hoy=None,
    incluir_vacancia=True,
    config=None,
    umbrales=None,
):
    """Clasifica un término judicial en vencido, rojo, amarillo o verde según días hábiles restantes."""
    if dias_restantes is None:
        if not fecha_vencimiento_iso:
            raise ValueError("Se requiere dias_restantes o fecha_vencimiento_iso para calcular el semáforo.")
        rest = dias_habiles_restantes(
            fecha_vencimiento_iso,
            hoy=hoy,
            incluir_vacancia=incluir_vacancia,
            config=config,
        )
    else:
        rest = int(dias_restantes)

    umb = _resolver_umbrales_semaforo(umbrales)
    if rest < 0:
        nivel = "vencido"
        etiqueta_corta = "VENCIDO"
        etiqueta = f"VENCIDO (hace {abs(rest)} día(s) hábil(es))"
        color_texto = "#C5221F"
        color_fondo = "#FCE8E6"
        es_urgente = True
        es_alerta = True
        vence_hoy = False
    elif rest <= umb["rojo_max"]:
        nivel = "rojo"
        etiqueta_corta = "ROJO"
        etiqueta = (
            "ROJO · ¡VENCE HOY! (antes de las 5:00 p. m.)"
            if rest == 0
            else f"ROJO · Urgente ({rest} día(s) hábil(es))"
        )
        color_texto = "#A50E0E"
        color_fondo = "#FAD2CF"
        es_urgente = True
        es_alerta = True
        vence_hoy = rest == 0
    elif rest <= umb["amarillo_max"]:
        nivel = "amarillo"
        etiqueta_corta = "AMARILLO"
        etiqueta = f"AMARILLO · Próximo ({rest} días hábiles)"
        color_texto = "#B06000"
        color_fondo = "#FEF7E0"
        es_urgente = False
        es_alerta = True
        vence_hoy = False
    else:
        nivel = "verde"
        etiqueta_corta = "VERDE"
        etiqueta = f"VERDE · En término ({rest} días hábiles)"
        color_texto = "#137333"
        color_fondo = "#E6F4EA"
        es_urgente = False
        es_alerta = False
        vence_hoy = False

    return {
        "nivel": nivel,
        "dias_restantes": rest,
        "prioridad": PRIORIDAD_SEMAFORO[nivel],
        "etiqueta": etiqueta,
        "etiqueta_corta": etiqueta_corta,
        "color_texto": color_texto,
        "color_fondo": color_fondo,
        "es_urgente": es_urgente,
        "es_alerta": es_alerta,
        "vence_hoy": vence_hoy,
    }


def resumir_semaforos(items, hoy=None, incluir_vacancia=True, config=None, umbrales=None):
    """Agrega conteos y peor nivel de semáforo para una colección de términos o semáforos."""
    conteos = {
        "total": 0,
        "vencido": 0,
        "rojo": 0,
        "amarillo": 0,
        "verde": 0,
        "vence_hoy": 0,
        "alertas": 0,
        "peor_nivel": "",
        "peor_semaforo": None,
    }
    mejor_clave = None
    for item in items or []:
        if not isinstance(item, dict):
            continue
        sem = None
        if isinstance(item.get("semaforo_detalle"), dict) and item["semaforo_detalle"].get("nivel") in PRIORIDAD_SEMAFORO:
            sem = dict(item["semaforo_detalle"])
        elif item.get("nivel") in PRIORIDAD_SEMAFORO and "dias_restantes" in item:
            sem = dict(item)
        else:
            f_venc = item.get("fecha_vencimiento") or item.get("fecha")
            d_rest = item.get("dias_restantes")
            if d_rest is None:
                d_rest = item.get("restantes")
            if d_rest is None and not f_venc:
                continue
            inc_vac = item.get("incluir_vacancia", incluir_vacancia)
            try:
                sem = calcular_semaforo_urgencia(
                    dias_restantes=d_rest if f_venc is None else None,
                    fecha_vencimiento_iso=f_venc,
                    hoy=hoy,
                    incluir_vacancia=inc_vac,
                    config=config,
                    umbrales=umbrales,
                )
            except Exception as exc:
                print(
                    f"[calendario_judicial] Término omitido en resumir_semaforos: {exc.__class__.__name__}: {exc}",
                    file=sys.stderr,
                )
                continue
        nivel = sem["nivel"]
        conteos["total"] += 1
        conteos[nivel] += 1
        if sem.get("vence_hoy"):
            conteos["vence_hoy"] += 1
        if sem.get("es_alerta"):
            conteos["alertas"] += 1
        rest = int(sem.get("dias_restantes", 0))
        clave = (PRIORIDAD_SEMAFORO[nivel], rest if rest >= 0 else abs(rest))
        if mejor_clave is None or clave < mejor_clave:
            mejor_clave = clave
            conteos["peor_nivel"] = nivel
            conteos["peor_semaforo"] = sem
    return conteos


def calcular_vencimiento_detallado(
    fecha_notificacion_iso,
    dias_habiles=0,
    meses=0,
    anios=0,
    incluir_vacancia=True,
    config=None,
    dias_gracia_notificacion=0,
    tipo_notificacion="estado",
    hoy=None,
):
    """Devuelve desglose completo y trazable del cómputo de un término procesal."""
    f_notif = a_fecha(fecha_notificacion_iso)
    n_dias = int(dias_habiles or 0)
    n_meses = int(meses or 0)
    n_anios = int(anios or 0)
    gracia = _dias_gracia_efectivos(tipo_notificacion, dias_gracia_notificacion)
    f_efectiva = (
        sumar_dias_habiles(f_notif, gracia, incluir_vacancia=incluir_vacancia, config=config)
        if gracia > 0
        else f_notif
    )

    if (n_meses or n_anios) and not n_dias:
        inicio_iso, venc_iso = calcular_vencimiento_meses_anios(
            f_notif,
            meses=n_meses,
            anios=n_anios,
            incluir_vacancia=incluir_vacancia,
            config=config,
            dias_gracia_notificacion=gracia,
            tipo_notificacion=tipo_notificacion,
        )
    elif (n_meses or n_anios) and n_dias:
        inicio_iso, base_iso = calcular_vencimiento_meses_anios(
            f_notif,
            meses=n_meses,
            anios=n_anios,
            incluir_vacancia=incluir_vacancia,
            config=config,
            dias_gracia_notificacion=gracia,
            tipo_notificacion=tipo_notificacion,
        )
        venc_iso = sumar_dias_habiles(
            base_iso, n_dias, incluir_vacancia=incluir_vacancia, config=config
        ).isoformat()
    else:
        inicio_iso, venc_iso = calcular_vencimiento(
            f_notif,
            n_dias,
            incluir_vacancia=incluir_vacancia,
            config=config,
            dias_gracia_notificacion=gracia,
            tipo_notificacion=tipo_notificacion,
        )

    f_venc = a_fecha(venc_iso)
    inhabiles = []
    cur = f_notif + timedelta(days=1)
    while cur <= f_venc:
        motivo = motivo_inhabil(cur, incluir_vacancia=incluir_vacancia, config=config)
        if motivo is not None:
            inhabiles.append({"fecha": cur.isoformat(), "motivo": motivo})
        cur += timedelta(days=1)

    rest = dias_habiles_restantes(
        venc_iso, hoy=hoy, incluir_vacancia=incluir_vacancia, config=config
    )
    return {
        "fecha_notificacion": f_notif.isoformat(),
        "fecha_notificacion_efectiva": f_efectiva.isoformat(),
        "dias_gracia_notificacion": gracia,
        "tipo_notificacion": tipo_notificacion,
        "inicio_computo": inicio_iso,
        "fecha_vencimiento": venc_iso,
        "dias_habiles": n_dias,
        "meses": n_meses,
        "anios": n_anios,
        "incluir_vacancia": bool(incluir_vacancia),
        "dias_habiles_restantes": rest,
        "semaforo": calcular_semaforo_urgencia(dias_restantes=rest),
        "dias_calendario": (f_venc - f_notif).days,
        "dias_inhabiles_intermedios": inhabiles,
    }


class CalendarioJudicial:
    """Fachada orientada a objetos con configuración encapsulada de vacancia judicial."""

    def __init__(self, config=None, incluir_vacancia=True):
        self.config = normalizar_config_vacancia(config) if config is not None else cargar_config_vacancia()
        self.incluir_vacancia = bool(incluir_vacancia)

    def festivos(self, anio):
        return festivos_colombia(anio)

    def festivos_detallados(self, anio):
        return festivos_colombia_detallados(anio)

    def motivo_inhabil(self, d, incluir_vacancia=None):
        inc = self.incluir_vacancia if incluir_vacancia is None else bool(incluir_vacancia)
        return motivo_inhabil(d, incluir_vacancia=inc, config=self.config)

    def es_dia_habil(self, d, incluir_vacancia=None):
        inc = self.incluir_vacancia if incluir_vacancia is None else bool(incluir_vacancia)
        return es_dia_habil(d, incluir_vacancia=inc, config=self.config)

    def siguiente_dia_habil(self, d, incluir_vacancia=None):
        inc = self.incluir_vacancia if incluir_vacancia is None else bool(incluir_vacancia)
        return siguiente_dia_habil(d, incluir_vacancia=inc, config=self.config)

    def ajustar_si_inhabil(self, d, incluir_vacancia=None):
        inc = self.incluir_vacancia if incluir_vacancia is None else bool(incluir_vacancia)
        return ajustar_si_inhabil(d, incluir_vacancia=inc, config=self.config)

    def sumar_dias_habiles(self, fecha_base, dias_habiles, incluir_vacancia=None):
        inc = self.incluir_vacancia if incluir_vacancia is None else bool(incluir_vacancia)
        return sumar_dias_habiles(fecha_base, dias_habiles, incluir_vacancia=inc, config=self.config)

    def calcular_vencimiento(
        self,
        fecha_notificacion_iso,
        dias_habiles,
        incluir_vacancia=None,
        dias_gracia_notificacion=0,
        tipo_notificacion="estado",
    ):
        inc = self.incluir_vacancia if incluir_vacancia is None else bool(incluir_vacancia)
        return calcular_vencimiento(
            fecha_notificacion_iso,
            dias_habiles,
            incluir_vacancia=inc,
            config=self.config,
            dias_gracia_notificacion=dias_gracia_notificacion,
            tipo_notificacion=tipo_notificacion,
        )

    def calcular_vencimiento_meses_anios(
        self,
        fecha_notificacion_iso,
        meses=0,
        anios=0,
        incluir_vacancia=None,
        dias_gracia_notificacion=0,
        tipo_notificacion="estado",
    ):
        inc = self.incluir_vacancia if incluir_vacancia is None else bool(incluir_vacancia)
        return calcular_vencimiento_meses_anios(
            fecha_notificacion_iso,
            meses=meses,
            anios=anios,
            incluir_vacancia=inc,
            config=self.config,
            dias_gracia_notificacion=dias_gracia_notificacion,
            tipo_notificacion=tipo_notificacion,
        )

    def calcular_vencimiento_detallado(
        self,
        fecha_notificacion_iso,
        dias_habiles=0,
        meses=0,
        anios=0,
        incluir_vacancia=None,
        dias_gracia_notificacion=0,
        tipo_notificacion="estado",
        hoy=None,
    ):
        inc = self.incluir_vacancia if incluir_vacancia is None else bool(incluir_vacancia)
        return calcular_vencimiento_detallado(
            fecha_notificacion_iso,
            dias_habiles=dias_habiles,
            meses=meses,
            anios=anios,
            incluir_vacancia=inc,
            config=self.config,
            dias_gracia_notificacion=dias_gracia_notificacion,
            tipo_notificacion=tipo_notificacion,
            hoy=hoy,
        )

    def dias_habiles_restantes(self, fecha_vencimiento_iso, hoy=None, incluir_vacancia=None):
        inc = self.incluir_vacancia if incluir_vacancia is None else bool(incluir_vacancia)
        return dias_habiles_restantes(
            fecha_vencimiento_iso, hoy=hoy, incluir_vacancia=inc, config=self.config
        )

    def semaforo_urgencia(
        self,
        fecha_vencimiento_iso=None,
        dias_restantes=None,
        hoy=None,
        incluir_vacancia=None,
        umbrales=None,
    ):
        inc = self.incluir_vacancia if incluir_vacancia is None else bool(incluir_vacancia)
        return calcular_semaforo_urgencia(
            dias_restantes=dias_restantes,
            fecha_vencimiento_iso=fecha_vencimiento_iso,
            hoy=hoy,
            incluir_vacancia=inc,
            config=self.config,
            umbrales=umbrales,
        )
