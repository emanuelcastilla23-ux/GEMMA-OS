import glob
import os
import re
import shutil
import subprocess_compat as subprocess
import sys
import tempfile
import time

# Solo se intenta con enlaces de sitios de video conocidos
URL = re.compile(
    r"https?://(?:www\.|m\.)?(?:youtube\.com|youtu\.be|vimeo\.com|tiktok\.com|"
    r"x\.com|twitter\.com|facebook\.com|fb\.watch|instagram\.com|twitch\.tv)\S*",
    re.IGNORECASE,
)
HOME = os.path.expanduser("~")
CACHE = os.path.join(HOME, ".cache", "avatar_video")
MAX_CARACTERES = 12000
MAX_MINUTOS = 20          # videos mas largos: solo subtitulos, sin fotogramas ni audio
N_FOTOGRAMAS = 8
TIEMPO_MAX = 900
MODELO_WHISPER = "small"  # tiny / base / small / medium (mas grande = mas lento y preciso)


def _run(cmd, tiempo=TIEMPO_MAX):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=tiempo, **subprocess.kwargs_subproceso_oculto())


def _mmss(s):
    s = int(s)
    return "%d:%02d" % (s // 60, s % 60)


def _limpiar(vtt):
    salida, ultima = [], ""
    for linea in vtt.splitlines():
        linea = linea.strip()
        if not linea or "-->" in linea or linea.startswith(("WEBVTT", "Kind:", "Language:", "NOTE")):
            continue
        linea = re.sub(r"<[^>]+>", "", linea).strip()
        if linea and linea != ultima:
            salida.append(linea)
            ultima = linea
    return " ".join(salida)


def _info(url):
    r = _run(["yt-dlp", "--skip-download", "--no-playlist", "--print",
              "%(title)s\t%(duration)s", url], 120)
    if r.returncode != 0 or not (r.stdout or "").strip():
        return "", 0
    titulo, _, dur = r.stdout.strip().splitlines()[0].partition("\t")
    try:
        return titulo, float(dur)
    except ValueError:
        return titulo, 0


def _subtitulos(url, d):
    _run(["yt-dlp", "--skip-download", "--no-playlist", "--write-subs", "--write-auto-subs",
          "--sub-langs", "es.*,en.*", "--sub-format", "vtt",
          "-o", os.path.join(d, "sub"), url], 120)
    archivos = sorted(glob.glob(os.path.join(d, "sub*.vtt")), key=lambda p: (".es" not in p, p))
    if not archivos:
        return ""
    with open(archivos[0], encoding="utf-8", errors="ignore") as f:
        return _limpiar(f.read())


def _bajar(url, d):
    _run(["yt-dlp", "--no-playlist", "-f", "bv*[height<=480]+ba/b[height<=480]/b",
          "--merge-output-format", "mp4", "-o", os.path.join(d, "video.%(ext)s"), url])
    archivos = glob.glob(os.path.join(d, "video.*"))
    return archivos[0] if archivos else ""


def _audio_a_texto(video, d):
    wav = os.path.join(d, "audio.wav")
    _run(["ffmpeg", "-y", "-i", video, "-vn", "-ac", "1", "-ar", "16000", wav], 300)
    if not os.path.exists(wav):
        return ""
    _run(["whisper-ctranslate2", wav, "--model", MODELO_WHISPER,
          "--output_format", "txt", "--output_dir", d])
    txt = os.path.join(d, "audio.txt")
    if not os.path.exists(txt):
        return ""
    with open(txt, encoding="utf-8", errors="ignore") as f:
        return " ".join(f.read().split())


def _fotogramas(video, dur, destino):
    os.makedirs(destino, exist_ok=True)
    paso = dur / (N_FOTOGRAMAS + 1)
    lista = []
    for i in range(1, N_FOTOGRAMAS + 1):
        t = paso * i
        salida = os.path.join(destino, "f%02d.jpg" % i)
        _run(["ffmpeg", "-y", "-ss", str(int(t)), "-i", video, "-frames:v", "1",
              "-vf", "scale=768:-2", salida], 60)
        if os.path.exists(salida):
            lista.append((salida, t))
    return lista


def _limpiar_cache():
    try:
        for p in glob.glob(os.path.join(CACHE, "*")):
            if time.time() - os.path.getmtime(p) > 86400:
                shutil.rmtree(p, ignore_errors=True)
    except Exception:
        pass


def preparar(texto):
    # Devuelve (texto_para_el_modelo, [rutas_de_fotogramas]) para los enlaces de video del mensaje
    urls = list(dict.fromkeys(URL.findall(texto or "")))
    if not urls:
        return "", []
    os.makedirs(CACHE, exist_ok=True)
    _limpiar_cache()
    bloques, fotos = [], []
    for n, url in enumerate(urls):
        try:
            titulo, dur = _info(url)
            cabecera = "[VIDEO: " + url + (" | " + titulo if titulo else "") + "]\n"
            corto = 0 < dur <= MAX_MINUTOS * 60
            with tempfile.TemporaryDirectory() as d:
                trans = _subtitulos(url, d)
                origen = "subtítulos del video"
                frames = []
                if corto:
                    video = _bajar(url, d)
                    if video:
                        if not trans:
                            trans = _audio_a_texto(video, d)
                            origen = "audio transcrito con Whisper"
                        destino = os.path.join(CACHE, "%d_%d" % (int(time.time()), n))
                        frames = _fotogramas(video, dur, destino)
            cuerpo = cabecera
            if dur:
                cuerpo += "Duración: " + _mmss(dur) + "\n"
            if frames:
                cuerpo += ("Se adjuntan " + str(len(frames)) + " fotogramas del video, en orden: "
                           + ", ".join("%d = %s" % (i + 1, _mmss(t)) for i, (_, t) in enumerate(frames))
                           + ". (Si no puedes ver imágenes, ignóralos.)\n")
                fotos += [p for p, _ in frames]
            if trans:
                cuerpo += "Lo que se dice en el video (" + origen + "):\n" + trans[:MAX_CARACTERES] + "\n"
            else:
                cuerpo += "No se pudo obtener lo que se dice en el video.\n"
            if not corto and dur:
                cuerpo += "(Video largo: sin fotogramas, solo subtítulos si existen.)\n"
            bloques.append(cuerpo + "[FIN DEL VIDEO]\n\n")
        except Exception as e:
            print("[avatar] video: " + str(e), file=sys.stderr)
    return "".join(bloques), fotos
