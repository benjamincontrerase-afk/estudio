"""Abrir la app sola al iniciar sesión en Windows, con un archivo en tu carpeta de Inicio."""
import os
from pathlib import Path

from .base import RAIZ


def _archivo():
    d = os.environ.get("APPDATA")
    return Path(d) / "Microsoft/Windows/Start Menu/Programs/Startup/Estudio.bat" if os.name == "nt" and d else None


def _texto():
    ruta = str(RAIZ / "iniciar.bat").replace("%", "%%")
    return f'@echo off\r\nstart "Estudio" /min cmd /c ""{ruta}""\r\n'


def estado():
    """None si este equipo no es Windows; True solo si apunta a esta misma instalación."""
    a = _archivo()
    if not a:
        return None
    try:
        return a.read_bytes() == _texto().encode("mbcs", "replace")
    except OSError:
        return False


def cambiar(activo):
    a = _archivo()
    if not a:
        raise ValueError("Esto solo funciona en Windows")
    if activo:
        a.parent.mkdir(parents=True, exist_ok=True)
        a.write_bytes(_texto().encode("mbcs", "replace"))
    else:
        a.unlink(missing_ok=True)
