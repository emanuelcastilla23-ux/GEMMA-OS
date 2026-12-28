import plataforma
import glob, os, re, shutil, sys, tempfile, unicodedata
import subprocess_compat as subprocess
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
CARPETA_AMBIENTES = os.path.join(BASE, "ambientes")
CARPETA_SALIDA = os.path.expanduser("~/Documentos/Asistente/Audios_Narrados")

def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

def _buscar_bin(nombre):
    encontrado = shutil.which(nombre)
    if encontrado:
        return encontrado
    for extra in (
        os.path.expanduser(f"~/.local/bin/{nombre}"),
        os.path.join(BASE, f".venv/bin/{nombre}"),
        os.path.join(os.path.dirname(sys.executable), nombre),
        f"/usr/bin/{nombre}",
    ):
        if os.path.exists(extra):
            return extra
    return ""

def _extraer_guion(texto):
    # Si el usuario indicó ruta de archivo (.txt o .md)
    m_arch = re.search(r"((?:~|/)[A-Za-z0-9_./-]+\.(?:txt|md))", texto, re.I)
    if m_arch:
        r = os.path.expanduser(m_arch.group(1))
        if os.path.exists(r):
            contenido = open(r, encoding="utf-8", errors="ignore").read().strip()
            if contenido:
                return os.path.splitext(os.path.basename(r))[0], contenido

    # Si dictó el texto después de ":" o tras el comando
    if ":" in texto:
        despues = texto.split(":", 1)[1].strip()
        if len(despues.split()) >= 3:
            return "relato_narrado", despues

    limpio = re.sub(
        r"^(?:por\s+favor\s+)?(?:narra|locuta|mezcla|produce\s+el\s+audio|genera\s+(?:un\s+)?audio\s+narrado)\s*"
        r"(?:y\s+mezcla\s+)?(?:con\s+(?:fondo\s+de\s+)?(?:lluvia|tormenta|ambiente|misterio|terror)\s*)?(?:este\s+(?:texto|guion|relato)\s*)?",
        "",
        texto.strip(),
        flags=re.I,
    ).strip(" .:-")
    return "relato_narrado", limpio

def _preparar_ambiente(ffmpeg_bin, tmp_dir, duracion_seg, t_norm):
    os.makedirs(CARPETA_AMBIENTES, exist_ok=True)
    pistas = sorted(
        glob.glob(os.path.join(CARPETA_AMBIENTES, "*.mp3"))
        + glob.glob(os.path.join(CARPETA_AMBIENTES, "*.wav"))
        + glob.glob(os.path.join(CARPETA_AMBIENTES, "*.ogg"))
    )
    if pistas:
        # Elegir pista que coincida con palabra clave o la primera disponible
        for p in pistas:
            if any(w in _norm(os.path.basename(p)) for w in ("lluvia", "tormenta", "noche", "rain") if w in t_norm):
                return p
        return pistas[0]

    # Sintetizar atmósfera realista de lluvia nocturna con ffmpeg si aún no hay archivos en ~/GEMMA-OS/ambientes
    amb_wav = os.path.join(tmp_dir, "lluvia_sintetica.wav")
    total_dur = max(duracion_seg + 4.0, 8.0)
    filtro = (
        f"anoisesrc=d={total_dur}:c=pink:r=44100:a=0.35,"
        "highpass=f=280,lowpass=f=4200,"
        "tremolo=f=0.18:d=0.25,"
        "aecho=0.8:0.7:40:0.25"
    )
    subprocess.run(
        [ffmpeg_bin, "-y", "-f", "lavfi", "-i", filtro, "-ac", "2", amb_wav],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
        **subprocess.kwargs_subproceso_oculto(),
    )
    return amb_wav

def _duracion_audio(ffprobe_bin, ruta_audio):
    if not ffprobe_bin:
        return 15.0
    try:
        out = subprocess.check_output(
            [ffprobe_bin, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", ruta_audio],
            text=True,
            **subprocess.kwargs_subproceso_oculto(),
        ).strip()
        return float(out)
    except Exception:
        return 15.0

def producir_narracion(texto):
    edge_bin = _buscar_bin("edge-tts")
    ffmpeg_bin = _buscar_bin("ffmpeg")
    ffprobe_bin = _buscar_bin("ffprobe")

    if not edge_bin or not ffmpeg_bin:
        return {
            "ok": False,
            "mensaje": "Falta edge-tts o ffmpeg en el PATH para producir la narración mezclada.",
        }

    nombre_base, guion = _extraer_guion(texto)
    if len(guion.split()) < 3:
        return {
            "ok": False,
            "mensaje": "Indica el texto a narrar después de dos puntos (ejemplo: «Narra con lluvia: Era una noche cerrada en los Montes de María...») o pasa la ruta de un archivo .txt/.md.",
        }

    os.makedirs(CARPETA_SALIDA, exist_ok=True)
    t_norm = _norm(texto)
    voz = "es-CO-SalomeNeural" if "femenina" in t_norm or "mujer" in t_norm else "es-CO-GonzaloNeural"
    rate = "-8%" if any(k in t_norm for k in ("terror", "misterio", "lento", "tormenta", "suspenso")) else "+0%"

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    ruta_mp3 = os.path.join(CARPETA_SALIDA, f"{nombre_base}_{ts}.mp3")

    with tempfile.TemporaryDirectory() as tmp:
        voz_mp3 = os.path.join(tmp, "voz.mp3")
        txt_file = os.path.join(tmp, "guion.txt")
        open(txt_file, "w", encoding="utf-8").write(guion)

        subprocess.run(
            [edge_bin, "--voice", voz, f"--rate={rate}", "-f", txt_file, "--write-media", voz_mp3],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            **subprocess.kwargs_subproceso_oculto(),
        )

        dur_voz = _duracion_audio(ffprobe_bin, voz_mp3)
        ruta_amb = _preparar_ambiente(ffmpeg_bin, tmp, dur_voz, t_norm)
        dur_final = dur_voz + 3.0

        # Mezcla con entrada suave de ambiente (1.5s antes de hablar), ducking equilibrado y fade out
        filtro_mix = (
            f"[0:a]adelay=1200|1200,apad=pad_dur=1.8,volume=1.15[v];"
            f"[1:a]aloop=loop=-1:size=2e+09,atrim=0:{dur_final:.2f},volume=0.22,"
            f"afade=t=in:st=0:d=1.2,afade=t=out:st={max(dur_final-1.8, 0.5):.2f}:d=1.8[bg];"
            f"[v][bg]amix=inputs=2:duration=first:dropout_transition=2[out]"
        )
        subprocess.run(
            [ffmpeg_bin, "-y", "-i", voz_mp3, "-i", ruta_amb, "-filter_complex", filtro_mix, "-map", "[out]", "-b:a", "192k", ruta_mp3],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            **subprocess.kwargs_subproceso_oculto(),
        )

    return {
        "ok": True,
        "voz": voz,
        "duracion_seg": round(dur_voz + 3.0, 1),
        "archivo_mp3": ruta_mp3,
    }

def interceptar_chat(texto):
    t = _norm(texto)
    disparadores = (
        "mezclador de narracion", "mezclador de narración",
        "narra con lluvia", "narra con tormenta", "narra con ambiente",
        "narra este texto", "narra este relato", "narra el guion",
        "narra el guión", "produce el audio", "genera audio narrado",
        "genera un audio narrado", "mezcla narracion", "mezcla narración",
    )
    if not any(d in t for d in disparadores):
        return None

    res = producir_narracion(texto)
    if not res.get("ok"):
        return res["mensaje"]

    try:
        plataforma.abrir(res["archivo_mp3"])
    except Exception:
        pass

    return (
        f"Listo. Generé y mezclé la narración con pista ambiental de fondo:\n"
        f"- Voz: {res['voz']} | Duración: {res['duracion_seg']} s\n"
        f"- Archivo MP3: {res['archivo_mp3']}\n"
        f"(Puedes guardar tus propias pistas .mp3/.wav en ~/GEMMA-OS/ambientes/ para usarlas automáticamente)."
    )

if __name__ == "__main__":
    print(producir_narracion(" ".join(sys.argv[1:])))
