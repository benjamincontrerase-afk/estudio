"""Personas (código, sesión y llave del Atajo de cada una) y la clave de Claude."""
import hmac
import json
import os
import secrets
import threading
import time

from .base import RAIZ, ids

PERSONAS = RAIZ / "personas.json"
_cerrojo = threading.RLock()
_fallos = []


def _archivo(nombre, crear):
    ruta = RAIZ / nombre
    if not ruta.is_file():
        fd = os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(crear())
    return ruta.read_text().strip()


def _nueva(nombre, cuentas, dueno=False, **ya):
    return dict(dict(id=secrets.token_hex(4), nombre=nombre, codigo=f"{secrets.randbelow(10 ** 8):08}", sesion=secrets.token_urlsafe(32),
                     llave=secrets.token_urlsafe(18), cuentas=cuentas, dueno=dueno), **ya)


def _guardar(lista):
    tmp = PERSONAS.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(lista, f, ensure_ascii=False)
    os.replace(tmp, PERSONAS)


def personas():
    """La primera es quien tiene la app en su PC. Conserva el código y las sesiones de versiones anteriores."""
    with _cerrojo:
        if not PERSONAS.is_file():
            _guardar([_nueva("Yo", ids(), True, codigo=_archivo("codigo.txt", lambda: f"{secrets.randbelow(10 ** 8):08}"),
                             sesion=_archivo("sesion.txt", lambda: secrets.token_urlsafe(32)),
                             llave=_archivo("llave_subida.txt", lambda: secrets.token_urlsafe(18)))])
        return json.loads(PERSONAS.read_text("utf-8"))


def codigo():
    return personas()[0]["codigo"]


def quien(campo, valor):
    """La persona dueña de esa sesión, llave o código, o None."""
    hallada = None
    for p in personas():
        if igual(valor, p[campo]):
            hallada = p
    return hallada


def puede(persona, cuenta):
    if str(cuenta).startswith("_"):      # la copia del modo de prueba es solo de quien la abrió
        return str(cuenta).startswith(f"_prueba-{persona['id']}-")
    return persona["dueno"] or persona.get("todas", False) or cuenta in persona["cuentas"]


def agregar(nombre, cuentas, todas):
    with _cerrojo:
        lista = personas()
        if len(lista) >= 6:
            raise ValueError("Ya hay 6 personas en la app")
        nueva = _nueva(nombre, cuentas, todas=todas)
        while any(p["codigo"] == nueva["codigo"] for p in lista):
            nueva = _nueva(nombre, cuentas, todas=todas)
        _guardar(lista + [nueva])
        return nueva


def quitar(id_):
    """Su sesión, su código y su Atajo dejan de servir de inmediato. Su cuenta y sus fotos no se borran."""
    with _cerrojo:
        lista = personas()
        quedan = [p for p in lista if p["dueno"] or p["id"] != id_]
        if len(quedan) == len(lista):
            raise ValueError("No encuentro a esa persona")
        _guardar(quedan)


def igual(a, b):
    return hmac.compare_digest(str(a or "").encode(), b.encode())


def entrar(intento):
    ahora = time.time()
    _fallos[:] = [t for t in _fallos if ahora - t < 900]
    if len(_fallos) >= 8:
        raise ValueError("Demasiados intentos. Espera 15 minutos.")
    persona = quien("codigo", "".join(c for c in str(intento) if c.isdigit()))
    if not persona:
        _fallos.append(ahora)
        raise ValueError("Ese código no es. Revísalo e intenta de nuevo.")
    return persona["sesion"]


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
