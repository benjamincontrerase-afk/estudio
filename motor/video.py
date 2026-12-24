"""El programa de video (ffmpeg) viene incluido con la app: no hay que instalar nada aparte."""
import re
import shutil
import subprocess
from datetime import datetime
from functools import lru_cache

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


def funciona():
    try:
        return subprocess.run([exe(), "-version"], capture_output=True, timeout=30, creationflags=VENTANA).returncode == 0
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return False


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
    return dict(gps=gps[1] if gps else "", segundos=int(d[1]) * 3600 + int(d[2]) * 60 + float(d[3]), audio="Audio:" in t, creado=creado)
