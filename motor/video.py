"""El programa de video (ffmpeg) viene incluido con la app: no hay que instalar nada aparte."""
import os
import re
import shutil
import subprocess
from datetime import datetime
from functools import lru_cache
from pathlib import Path

VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@lru_cache(maxsize=1)
def _incluido():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def exe():
    r = _incluido() or shutil.which("ffmpeg")
    if not r:
        raise RuntimeError("Falta el programa de video. Cierra y vuelve a abrir iniciar.bat para instalarlo.")
    return r


def cerrar_colgados():
    """Al abrir: termina los que quedaron de la vez anterior. Solo el programa de video que vive en la carpeta de esta app."""
    if os.name != "nt" or not _incluido():
        return
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", "Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -eq $env:ESTUDIO_VIDEO } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"],
                       env=os.environ | {"ESTUDIO_VIDEO": str(Path(_incluido()).resolve())}, capture_output=True, timeout=40, creationflags=VENTANA)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"procesos colgados: {e}")


def funciona():
    try:
        return subprocess.run([exe(), "-version"], capture_output=True, timeout=30, creationflags=VENTANA).returncode == 0
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return False


@lru_cache(maxsize=1)
def _convierte_hdr():
    t = subprocess.run([exe(), "-hide_banner", "-filters"], capture_output=True, timeout=30, creationflags=VENTANA).stdout.decode(errors="replace")
    return " zscale " in t and " tonemap " in t


def a_normal(datos):
    """Filtro que pasa el video HDR del iPhone a color normal; sin él se ve lavado."""
    if not datos["hdr"] or not _convierte_hdr():
        return ""
    return (",zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=mobius:desat=0,"
            "zscale=t=bt709:m=bt709:r=tv,format=yuv420p")


def fotos(ruta, n, lado=768):
    """n cuadros JPEG repartidos en el video, con el giro y el color correctos."""
    d, res = info(ruta), []
    for i in range(n):
        r = subprocess.run([exe(), "-v", "error", "-ss", f"{d['segundos'] * (i + .5) / n:.2f}", "-i", str(ruta), "-frames:v", "1", "-vf",
                            f"scale={lado}:{lado}:force_original_aspect_ratio=decrease:force_divisible_by=2" + a_normal(d), "-f", "image2pipe",
                            "-c:v", "mjpeg", "-q:v", "4", "-"], capture_output=True, timeout=120, creationflags=VENTANA)
        if r.stdout:
            res.append(r.stdout)
    return res


def info(ruta):
    """Duración, si trae sonido y cuándo se grabó."""
    t = subprocess.run([exe(), "-hide_banner", "-i", str(ruta)], capture_output=True, timeout=60,
                       creationflags=VENTANA).stderr.decode(errors="replace")
    d = re.search(r"Duration: (\d+):(\d+):([\d.]+)", t)
    if not d or "Video:" not in t:
        raise ValueError("video ilegible")
    creado = re.search(r"creation_time\s*:\s*(\S+)", t)
    try:
        creado = datetime.fromisoformat(creado[1].replace("Z", "+00:00")).timestamp() if creado else None
    except ValueError:
        creado = None
    gps = re.search(r"location(?:\.ISO6709)?\s*:\s*(\S+)", t)
    return dict(hdr="arib-std-b67" in t or "smpte2084" in t, gps=gps[1] if gps else "", segundos=int(d[1]) * 3600 + int(d[2]) * 60 + float(d[3]), audio="Audio:" in t, creado=creado)
