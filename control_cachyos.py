import os, re, shutil, sys, unicodedata
import subprocess_compat as subprocess

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_DND = os.path.join(BASE, ".no_molestar")

def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

def estado_sistema():
    total, usado, libre = shutil.disk_usage("/")
    gb_libre = libre / (1024 ** 3)
    gb_total = total / (1024 ** 3)
    pct_disco = round((usado / total) * 100, 1)

    mem_total_kb, mem_disp_kb = 0, 0
    try:
        for ln in open("/proc/meminfo", encoding="utf-8"):
            if ln.startswith("MemTotal:"):
                mem_total_kb = int(ln.split()[1])
            elif ln.startswith("MemAvailable:"):
                mem_disp_kb = int(ln.split()[1])
    except Exception:
        pass

    ram_tot = round(mem_total_kb / (1024 ** 2), 1)
    ram_usada = round((mem_total_kb - mem_disp_kb) / (1024 ** 2), 1)

    uptime_str = ""
    try:
        seg = float(open("/proc/uptime", encoding="utf-8").read().split()[0])
        hrs = int(seg // 3600)
        mins = int((seg % 3600) // 60)
        uptime_str = f"{hrs}h {mins}m"
    except Exception:
        uptime_str = "N/D"

    dnd = "Activado" if os.path.exists(RUTA_DND) else "Desactivado"
    return (
        f"Estado rápido del sistema:\n"
        f"- Disco raíz (/): {gb_libre:.1f} GB libres de {gb_total:.1f} GB ({pct_disco}% usado)\n"
        f"- Memoria RAM: {ram_usada} GB usados de {ram_tot} GB\n"
        f"- Tiempo encendido: {uptime_str}\n"
        f"- Modo No Molestar: {dnd}"
    )

def limpiar_sistema():
    _, _, libre_antes = shutil.disk_usage("/")
    acciones = []

    if shutil.which("paccache"):
        r = subprocess.run(["paccache", "-rk2"], capture_output=True, text=True)
        if r.returncode == 0:
            acciones.append("Caché antigua de paquetes pacman recortada (se conservaron 2 versiones).")

    thumbs = os.path.expanduser("~/.cache/thumbnails")
    if os.path.isdir(thumbs):
        try:
            shutil.rmtree(thumbs)
            os.makedirs(thumbs, exist_ok=True)
            acciones.append("Caché de miniaturas limpiada.")
        except Exception:
            pass

    _, _, libre_despues = shutil.disk_usage("/")
    mb_ganados = max(0.0, (libre_despues - libre_antes) / (1024 ** 2))
    if not acciones:
        acciones.append("No se encontraron archivos temporales pesados pendientes.")
    return "Mantenimiento rápido de CachyOS completado:\n• " + "\n• ".join(acciones) + f"\nEspacio recuperado: {mb_ganados:.1f} MB."

def alternar_no_molestar(activar):
    if activar:
        open(RUTA_DND, "w", encoding="utf-8").write("1")
        for qbin in ("qdbus6", "qdbus"):
            if shutil.which(qbin):
                subprocess.Popen(
                    [qbin, "org.freedesktop.Notifications", "/org/freedesktop/Notifications", "org.freedesktop.Notifications.Inhibit", "Asistente", "Modo No Molestar", "{}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                break
        if shutil.which("gsettings"):
            subprocess.Popen(["gsettings", "set", "org.gnome.desktop.notifications", "show-banners", "false"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "Modo No Molestar activado (notificaciones silenciadas)."
    else:
        if os.path.exists(RUTA_DND):
            os.remove(RUTA_DND)
        if shutil.which("gsettings"):
            subprocess.Popen(["gsettings", "set", "org.gnome.desktop.notifications", "show-banners", "true"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "Modo No Molestar desactivado (notificaciones restauradas)."

def abrir_actualizacion():
    cmd_upd = "paru -Syu || sudo pacman -Syu; echo '--- Listo. Pulsa Enter para cerrar ---'; read"
    for term in ("konsole", "alacritty", "kitty", "xfce4-terminal", "gnome-terminal"):
        if shutil.which(term):
            args = [term, "-e", "bash", "-c", cmd_upd] if term != "gnome-terminal" else [term, "--", "bash", "-c", cmd_upd]
            subprocess.Popen(args, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return f"Abrí {term} ejecutando la actualización de paquetes de CachyOS."
    return "Ejecuta `paru -Syu` o `sudo pacman -Syu` en tu terminal para actualizar CachyOS."

def interceptar_chat(texto):
    t = _norm(texto)

    if any(k in t for k in ("desactiva no molestar", "desactiva el modo no molestar", "quita no molestar", "quita el modo no molestar")):
        return alternar_no_molestar(False)

    if any(k in t for k in ("no molestar", "silencia notificaciones", "silenciar notificaciones")):
        return alternar_no_molestar(True)

    if any(k in t for k in ("espacio libre", "estado del sistema", "estado de cachyos", "cuanta ram", "cuánta ram", "uso de ram", "disco libre")):
        return estado_sistema()

    if any(k in t for k in ("limpia cache", "limpia la cache", "limpia la caché", "mantenimiento cachyos", "mantenimiento del sistema", "libera espacio")):
        return limpiar_sistema()

    if any(k in t for k in ("actualiza cachyos", "actualiza el sistema", "actualizar sistema", "pacman syu")):
        if not shutil.which("pacman"):
            return "Esta función es solo para Arch/CachyOS. En Debian/ChromeOS usa: sudo apt update && sudo apt upgrade."
        return abrir_actualizacion()

    return None

if __name__ == "__main__":
    print(estado_sistema())
