import plataforma
from plataforma import bloquear, desbloquear
import json
import os
import re
import shutil
import subprocess_compat as subprocess
import sys
import tempfile
import time
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_ACTIVOS = os.path.join(BASE, "temporizadores_activos.json")
RUTA_UNIDADES = os.path.expanduser("~/.config/systemd/user")

_MESES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4,
    "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
}


def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()


@contextmanager
def _bloqueo_activos():
    os.makedirs(os.path.dirname(RUTA_ACTIVOS), exist_ok=True)
    with open(RUTA_ACTIVOS + ".lock", "a", encoding="utf-8") as lock:
        bloquear(lock)
        try:
            yield
        finally:
            desbloquear(lock)


@contextmanager
def _bloqueo_ciclo():
    ruta = RUTA_ACTIVOS + ".lifecycle.lock"
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, "a", encoding="utf-8") as lock:
        bloquear(lock)
        try:
            yield
        finally:
            desbloquear(lock)


def _leer_activos():
    if not os.path.exists(RUTA_ACTIVOS):
        return []
    with open(RUTA_ACTIVOS, encoding="utf-8") as f:
        activos = json.load(f)
    if not isinstance(activos, list):
        raise ValueError("El archivo de recordatorios no contiene una lista.")
    return activos


def _guardar_activos_bloqueado(activos):
    fd, temporal = tempfile.mkstemp(
        prefix="temporizadores-", suffix=".json",
        dir=os.path.dirname(RUTA_ACTIVOS),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(activos, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        plataforma.reemplazar_atomico(temporal, RUTA_ACTIVOS)
    except Exception:
        try:
            os.unlink(temporal)
        except OSError:
            pass
        raise


def _cargar_activos():
    with _bloqueo_activos():
        return _leer_activos()


def _guardar_activos(activos):
    with _bloqueo_activos():
        _guardar_activos_bloqueado(activos)


def _obtener_activo(timer_id):
    return next(
        (a for a in _cargar_activos() if a.get("id") == timer_id),
        None,
    )


def _retirar_activo(timer_id):
    with _bloqueo_activos():
        activos = _leer_activos()
        encontrado = next((a for a in activos if a.get("id") == timer_id), None)
        if encontrado:
            _guardar_activos_bloqueado(
                [a for a in activos if a.get("id") != timer_id]
            )
        return encontrado


def _es_linux():
    return sys.platform.startswith("linux") and plataforma.ES_LINUX


def _systemctl(*args):
    if not _es_linux():
        return False
    resultado = subprocess.run(
        ["systemctl", "--user", *args],
        capture_output=True,
        text=True,
        timeout=20,
    )
    if resultado.returncode:
        detalle = (resultado.stderr or resultado.stdout or "").strip()
        raise RuntimeError(detalle or f"systemctl terminó con código {resultado.returncode}")
    return True


def _unidad_registro(timer_id):
    return "avatar-recordatorio-" + timer_id


def _escapar_unidad(texto):
    return '"' + texto.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _escribir_archivo_atomico(ruta, contenido):
    fd, temporal = tempfile.mkstemp(prefix=".avatar-recordatorio-", dir=os.path.dirname(ruta))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(contenido)
            f.flush()
            os.fsync(f.fileno())
        plataforma.reemplazar_atomico(temporal, ruta)
    except Exception:
        try:
            os.unlink(temporal)
        except OSError:
            pass
        raise


def _crear_unidades(recordatorio):
    if not _es_linux():
        return ""
    timer_id = recordatorio["id"]
    unidad = _unidad_registro(timer_id)
    os.makedirs(RUTA_UNIDADES, exist_ok=True)
    ruta_servicio = os.path.join(RUTA_UNIDADES, unidad + ".service")
    ruta_temporizador = os.path.join(RUTA_UNIDADES, unidad + ".timer")
    comando = " ".join((
        _escapar_unidad(sys.executable),
        _escapar_unidad(os.path.abspath(__file__)),
        "--disparar",
        timer_id,
    ))
    servicio = (
        "[Unit]\n"
        "Description=Notificación de recordatorio del asistente\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        "Environment=DISPLAY=:0\n"
        "Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=%t/bus\n"
        "Restart=on-failure\n"
        "RestartSec=30\n"
        f"ExecStart={comando}\n"
    )
    fecha = recordatorio["fin_dt"].strftime("%Y-%m-%d %H:%M:%S")
    temporizador = (
        "[Unit]\n"
        "Description=Alarma programada del asistente\n\n"
        "[Timer]\n"
        f"OnCalendar={fecha}\n"
        "Persistent=true\n"
        "AccuracySec=1s\n"
        f"Unit={unidad}.service\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )
    try:
        _escribir_archivo_atomico(ruta_servicio, servicio)
        _escribir_archivo_atomico(ruta_temporizador, temporizador)
        _systemctl("daemon-reload")
        _systemctl("enable", "--now", unidad + ".timer")
    except Exception:
        if _es_linux():
            try:
                subprocess.run(
                    ["systemctl", "--user", "disable", "--now", unidad + ".timer"],
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
            except Exception:
                pass
        for ruta in (ruta_temporizador, ruta_servicio):
            try:
                os.unlink(ruta)
            except FileNotFoundError:
                pass
        try:
            _systemctl("daemon-reload")
        except Exception:
            pass
        raise
    return unidad


def _eliminar_unidad(unidad):
    if not _es_linux() or not unidad:
        return
    _systemctl("disable", "--now", unidad + ".timer")
    for extension in (".timer", ".service"):
        ruta = os.path.join(RUTA_UNIDADES, unidad + extension)
        try:
            os.unlink(ruta)
        except FileNotFoundError:
            pass
    _systemctl("daemon-reload")


def _notificar(etiqueta):
    notifico = bool(
        plataforma.notificar(
            "⏰ ¡Recordatorio!",
            etiqueta,
            urgente=True,
            app="Temporizador Asistente",
        )
    )
    reprodujo = False
    if sys.platform.startswith("win") or plataforma.ES_WIN:
        sonido_win = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Media", "Alarm01.wav")
        if os.path.isfile(sonido_win):
            reprodujo = plataforma.reproducir(sonido_win) is not None
    elif sys.platform == "darwin" or plataforma.ES_MAC:
        for cand_mac in ("/System/Library/Sounds/Glass.aiff", "/System/Library/Sounds/Ping.aiff"):
            if os.path.isfile(cand_mac):
                reprodujo = plataforma.reproducir(cand_mac) is not None
                break
    elif _es_linux():
        sonido = "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"
        if os.path.exists(sonido):
            reprodujo = plataforma.reproducir(sonido) is not None
    if not notifico and not reprodujo and sys.stdout is not None:
        print(f"[temporizadores] Recordatorio: {etiqueta}", flush=True)


def _disparar_recordatorio(timer_id):
    with _bloqueo_ciclo():
        recordatorio = _obtener_activo(timer_id)
        if not recordatorio:
            return
        _notificar(recordatorio.get("etiqueta") or "Recordatorio programado")
        recordatorio = _retirar_activo(timer_id)
        if recordatorio and recordatorio.get("unidad"):
            try:
                _eliminar_unidad(recordatorio["unidad"])
            except Exception as e:
                print(f"[temporizadores] no se pudo limpiar {recordatorio['unidad']}: {e}", file=sys.stderr)


def _worker_espera(timer_id, segundos, etiqueta):
    time.sleep(max(1, int(segundos)))
    with _bloqueo_ciclo():
        recordatorio = _obtener_activo(timer_id)
        if not recordatorio:
            return
        _notificar(recordatorio.get("etiqueta") or etiqueta)
        _retirar_activo(timer_id)


def _extraer_etiqueta(texto):
    m = re.search(r"\b(?:para|sobre|que)\s+(.+)$", texto.strip(), re.I)
    if m:
        etiqueta = re.sub(r"[\s.,;]+$", "", m.group(1)).strip()
        if etiqueta:
            return etiqueta[:160]
    return "Recordatorio programado"


def _extraer_duracion(texto_normalizado, texto_original=None):
    if "pomodoro" in texto_normalizado:
        if "largo" in texto_normalizado or re.search(r"\b50\b", texto_normalizado):
            return 50 * 60, "Bloque Pomodoro largo (50 minutos) completado — Toma 10 min de descanso"
        if "descanso" in texto_normalizado:
            return 5 * 60, "Descanso Pomodoro (5 minutos) terminado — De vuelta al enfoque"
        return 25 * 60, "Bloque Pomodoro (25 minutos) completado — Toma 5 min de descanso"

    m = re.search(
        r"\b(\d+)\s*(hora|horas|hr|hrs|minuto|minutos|min|mins|segundo|segundos|seg|segs)\b",
        texto_normalizado,
    )
    if not m:
        return None
    cantidad = int(m.group(1))
    unidad = m.group(2)
    factor = 3600 if unidad.startswith("h") else 60 if unidad.startswith("m") else 1
    return cantidad * factor, _extraer_etiqueta(texto_original or texto_normalizado)


def _extraer_fecha(texto_normalizado, ahora):
    if re.search(r"\bmanana\b", texto_normalizado):
        return (ahora + timedelta(days=1)).date(), True
    if re.search(r"\bhoy\b", texto_normalizado):
        return ahora.date(), True

    m = re.search(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)", texto_normalizado)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date(), True
        except ValueError:
            return None, True

    m = re.search(r"(?<!\d)(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?(?!\d)", texto_normalizado)
    if m:
        anio = int(m.group(3)) if m.group(3) else ahora.year
        if anio < 100:
            anio += 2000
        try:
            return datetime(anio, int(m.group(2)), int(m.group(1))).date(), True
        except ValueError:
            return None, True

    nombres_meses = "|".join(_MESES)
    m = re.search(
        rf"\b(?:el\s+)?(\d{{1,2}})\s+de\s+({nombres_meses})(?:\s+de\s+(\d{{4}}))?\b",
        texto_normalizado,
    )
    if m:
        anio = int(m.group(3)) if m.group(3) else ahora.year
        try:
            return datetime(anio, _MESES[m.group(2)], int(m.group(1))).date(), True
        except ValueError:
            return None, True
    return None, False


def _extraer_hora(texto_normalizado):
    m = re.search(
        r"\ba\s+las?\s+(\d{1,2})(?::(\d{2}))?\s*(a\.?\s*m\.?|p\.?\s*m\.?)?\b",
        texto_normalizado,
    )
    if not m:
        return None, False
    hora = int(m.group(1))
    minuto = int(m.group(2) or 0)
    periodo = (m.group(3) or "").replace(".", "").replace(" ", "")
    if minuto > 59 or hora > 23 or (periodo and not 1 <= hora <= 12):
        return "invalida", True
    if periodo.endswith("pm") and hora != 12:
        hora += 12
    elif periodo.endswith("am") and hora == 12:
        hora = 0
    elif not periodo and 1 <= hora <= 12:
        return "ambigua", True
    return (hora, minuto), True


def _resolver_fecha_hora(texto, ahora=None):
    ahora = ahora or datetime.now().astimezone()
    normalizado = _norm(texto)
    fecha, fecha_explicita = _extraer_fecha(normalizado, ahora)
    hora, _ = _extraer_hora(normalizado)
    if fecha_explicita and not fecha:
        return None, "No pude interpretar esa fecha. Usa «mañana» o una fecha como «27/11/2026»."
    if hora == "ambigua":
        return None, "La hora es ambigua; indica a. m./p. m. o usa formato de 24 horas."
    if hora == "invalida":
        return None, "La hora no es válida."
    if hora is None:
        return None, "Indica la hora, por ejemplo «mañana a las 8:30 a. m.»."

    if fecha is None:
        fecha = ahora.date()
        destino = datetime.combine(fecha, datetime.min.time()).replace(
            hour=hora[0], minute=hora[1], tzinfo=ahora.tzinfo
        )
        if destino <= ahora:
            destino += timedelta(days=1)
        return destino, None

    destino = datetime.combine(fecha, datetime.min.time()).replace(
        hour=hora[0], minute=hora[1], tzinfo=ahora.tzinfo
    )
    if destino <= ahora:
        return None, "Esa fecha y hora ya pasó. Indica una hora futura."
    return destino, None


def _persistir_recordatorio(timer_id, etiqueta, fin_dt):
    recordatorio = {
        "id": timer_id,
        "etiqueta": etiqueta,
        "fin_ts": fin_dt.timestamp(),
        "hora_fin": fin_dt.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "fin_dt": fin_dt,
        "unidad": _unidad_registro(timer_id),
    }
    guardado = {k: v for k, v in recordatorio.items() if k != "fin_dt"}
    with _bloqueo_ciclo():
        with _bloqueo_activos():
            activos = _leer_activos()
            activos.append(guardado)
            _guardar_activos_bloqueado(activos)
        try:
            _crear_unidades(recordatorio)
        except Exception:
            _retirar_activo(timer_id)
            raise
    return recordatorio


def _resumen_creacion(recordatorio):
    fin_ts = float(recordatorio["fin_ts"])
    restantes = max(0, int(fin_ts - time.time()))
    if restantes < 60:
        duracion = f"{restantes} seg"
    else:
        duracion = f"{round(restantes / 60, 1)} min"
    return (
        f"Alarma programada ({duracion}) para {recordatorio['hora_fin']}: "
        f"«{recordatorio['etiqueta']}». Se avisará aunque el avatar se cierre; "
        "si el equipo está apagado, avisará al volver a iniciar sesión."
    )


def programar_temporizador(texto):
    normalizado = _norm(texto)
    timer_id = "tm_" + uuid.uuid4().hex

    if "pomodoro" in normalizado:
        duracion = _extraer_duracion(normalizado, texto)
        segundos, etiqueta = duracion
        fin_dt = datetime.now().astimezone() + timedelta(seconds=segundos)
    else:
        duracion = _extraer_duracion(normalizado, texto)
        _, fecha_mencionada = _extraer_fecha(normalizado, datetime.now().astimezone())
        hora, hora_mencionada = _extraer_hora(normalizado)
        if duracion and (fecha_mencionada or hora_mencionada):
            return "La solicitud combina una duración con una hora fija. Indica solo una para evitar programarla mal."
        if duracion:
            segundos, etiqueta = duracion
            if segundos <= 0:
                return "La duración debe ser mayor que cero."
            try:
                fin_dt = datetime.now().astimezone() + timedelta(seconds=segundos)
            except OverflowError:
                return "Esa duración es demasiado larga para programar una alarma."
        else:
            fin_dt, error = _resolver_fecha_hora(texto)
            if error:
                return error
            etiqueta = _extraer_etiqueta(texto)

    if fin_dt <= datetime.now().astimezone():
        return "La alarma debe quedar programada para una fecha y hora futuras."
    try:
        recordatorio = _persistir_recordatorio(timer_id, etiqueta, fin_dt)
    except Exception as e:
        return f"No pude programar la alarma persistente: {e}"
    return _resumen_creacion(recordatorio)


def _cancelar_todos():
    errores = []
    with _bloqueo_ciclo():
        activos = _cargar_activos()
        pendientes = []
        for activo in activos:
            unidad = activo.get("unidad")
            try:
                if unidad:
                    _eliminar_unidad(unidad)
            except Exception as e:
                pendientes.append(activo)
                errores.append(f"{unidad}: {e}")
        _guardar_activos(pendientes)
    if errores:
        return "Cancelé los avisos que pude; estos siguen pendientes porque no se retiraron del sistema: " + "; ".join(errores)
    return f"Se cancelaron {len(activos)} alarma(s) o temporizador(es)."


def interceptar_chat(texto):
    t = _norm(texto)
    if not t:
        return None

    if any(k in t for k in (
        "explicame como funciona", "que significa", "que es una alarma",
        "que es un temporizador", "para que sirve un pomodoro",
    )):
        return None

    if any(k in t for k in (
        "cancela temporizador", "cancela los temporizadores",
        "cancela el temporizador", "cancela todos los temporizadores",
        "deten el temporizador", "borra temporizadores",
        "cancela alarma", "cancela las alarmas", "cancela recordatorio",
        "cancela todas las alarmas", "cancela todos los recordatorios",
        "cancela los recordatorios", "elimina la alarma",
    )):
        return _cancelar_todos()

    if any(k in t for k in (
        "mis temporizadores", "temporizadores activos", "mis alarmas",
        "mis recordatorios", "cuanto falta", "que alarmas tengo",
    )):
        activos = _cargar_activos()
        if not activos:
            return "No tienes alarmas ni temporizadores programados."
        ahora = time.time()
        lineas = ["Avisos programados:"]
        for activo in activos:
            restantes = int(float(activo["fin_ts"]) - ahora)
            if restantes <= 0:
                estado = "pendiente; se avisará cuando el sistema de usuario esté disponible"
            elif restantes < 60:
                estado = f"faltan {restantes} seg"
            else:
                estado = f"faltan ~{max(1, restantes // 60)} min"
            lineas.append(
                f"• {activo.get('etiqueta', 'Recordatorio')} — "
                f"{activo.get('hora_fin', 'hora sin registrar')} ({estado})"
            )
        return "\n".join(lineas)

    disparadores = (
        "temporizador", "pomodoro", "avisame", "recuerdame", "alarma",
        "recordatorio", "cronometro", "advierteme", "notificame",
    )
    if not any(d in t for d in disparadores):
        return None
    return programar_temporizador(texto)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--disparar":
        _disparar_recordatorio(sys.argv[2])
    elif len(sys.argv) >= 5 and sys.argv[1] == "--esperar":
        _worker_espera(sys.argv[2], int(sys.argv[3]), sys.argv[4])
    else:
        print(programar_temporizador(" ".join(sys.argv[1:])))
