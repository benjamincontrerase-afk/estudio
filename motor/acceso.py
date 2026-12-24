"""Código para entrar (una vez por dispositivo), clave de Claude y llave para el Atajo."""
import hmac
import os
import secrets
import time

from .base import RAIZ

_fallos = []


def _archivo(nombre, crear):
    ruta = RAIZ / nombre
    if not ruta.is_file():
        fd = os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(crear())
    return ruta.read_text().strip()


def codigo():
    return _archivo("codigo.txt", lambda: f"{secrets.randbelow(10 ** 8):08}")


def sesion():
    return _archivo("sesion.txt", lambda: secrets.token_urlsafe(32))


def llave_subida():
    return _archivo("llave_subida.txt", lambda: secrets.token_urlsafe(18))


def igual(a, b):
    return hmac.compare_digest(str(a or "").encode(), b.encode())


def entrar(intento):
    ahora = time.time()
    _fallos[:] = [t for t in _fallos if ahora - t < 900]
    if len(_fallos) >= 8:
        raise ValueError("Demasiados intentos. Espera 15 minutos.")
    if not igual("".join(c for c in str(intento) if c.isdigit()), codigo()):
        _fallos.append(ahora)
        raise ValueError("Ese código no es. Está en la ventana de la app en el PC.")
    return sesion()


def guardar_clave(clave):
    clave = clave.strip()
    if clave and not clave.startswith("sk-ant-"):
        raise ValueError("La clave de Claude empieza con sk-ant-")
    ruta = RAIZ / "clave.txt"
    if not clave:
        ruta.unlink(missing_ok=True)
        return
    fd = os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(clave)


def clave_claude():
    ruta = RAIZ / "clave.txt"
    return ruta.read_text().strip() if ruta.is_file() else os.environ.get("ANTHROPIC_API_KEY", "")
