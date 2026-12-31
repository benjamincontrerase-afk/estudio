"""Cada archivo que llega del celular: en trozos, para retomar si se corta, y con su estado a la vista."""
import re
import shutil
import threading
import time
from pathlib import Path

DIAS = 3
_cerrojo = threading.Lock()


def _llegando(cuenta):
    d = cuenta.dir / "llegando"
    d.mkdir(exist_ok=True)
    return d


def anotar(cuenta, clave, nombre, tam, carpeta, referencia=False, estado="subiendo"):
    with cuenta.db() as con:
        con.execute("INSERT OR REPLACE INTO subidas(clave,nombre,tam,carpeta,referencia,estado,creada,movida) VALUES(?,?,?,?,?,?,?,?)",
                    (clave, nombre[:120], tam, carpeta, int(referencia), estado, time.time(), time.time()))


def marcar(cuenta, clave, estado, sha=""):
    with cuenta.db() as con:
        con.execute("UPDATE subidas SET estado=?, sha=CASE WHEN ?='' THEN sha ELSE ? END, movida=? WHERE clave=?",
                    (estado, sha, sha, time.time(), clave))


def avance(cuenta, clave, hay, tam):
    with cuenta.db() as con:
        con.execute("UPDATE subidas SET hay=?, tam=CASE WHEN ?>0 THEN ? ELSE tam END, movida=? WHERE clave=?", (hay, tam, tam, time.time(), clave))


def nombre_de(cuenta, clave):
    with cuenta.db() as con:
        r = con.execute("SELECT nombre FROM subidas WHERE clave=?", (clave,)).fetchone()
    return r[0] if r else ""


def trozo(cuenta, clave, nombre, ext, tam, carpeta, referencia, desde, datos, destino):
    """Agrega un trozo. Devuelve cuánto hay en el PC: el celular sigue desde ahí."""
    if not re.fullmatch(r"[a-z0-9]{8,40}", clave) or not 0 < tam <= 20 * 1024 ** 3:
        raise ValueError("Archivo no válido")
    with _cerrojo:
        with cuenta.db() as con:
            ya = con.execute("SELECT estado FROM subidas WHERE clave=?", (clave,)).fetchone()
        parcial = _llegando(cuenta) / f"{clave}.parcial"
        if ya and ya["estado"] not in ("subiendo", "error"):
            return tam      # ya estaba completo: se perdió la respuesta o lo elegiste de nuevo
        if not ya or ya["estado"] == "error":
            from . import espacio      # aquí para no cruzar las importaciones
            lleno = espacio.impide(cuenta, tam, 1)      # lo que eliges a mano pasa mientras quede 1 GB
            if lleno:
                raise ValueError(f"No cabe: {lleno}. Libera espacio o cambia el límite en Ajustes.")
            parcial.unlink(missing_ok=True)
            anotar(cuenta, clave, nombre, tam, carpeta, referencia)
        hay = parcial.stat().st_size if parcial.is_file() else 0
        if desde != hay or not datos or hay + len(datos) > tam:
            return hay
        with open(parcial, "ab") as f:
            f.write(datos)
        hay += len(datos)
        if hay == tam:
            marcar(cuenta, clave, "recibido")
            parcial.replace(destino)
        else:
            marcar(cuenta, clave, "subiendo")
        return hay


def lista(cuenta):
    with cuenta.db() as con:
        return [dict(r) for r in con.execute(
            "SELECT clave,nombre,tam,carpeta,referencia,estado,sha,creada,movida,hay FROM subidas WHERE creada>? ORDER BY creada DESC LIMIT 300",
            (time.time() - DIAS * 86400,))]


def limpiar(cuenta, todo=False):
    """Olvida lo terminado y, tras unos días, los restos de lo que quedó a medias."""
    viejo = time.time() - DIAS * 86400
    with cuenta.db() as con:
        if todo:
            con.execute("UPDATE subidas SET creada=0 WHERE estado NOT IN ('subiendo','recibido','revisando')"
                        " OR (estado='subiendo' AND movida<? AND clave NOT LIKE 'i%')", (time.time() - 120,))
        con.execute("DELETE FROM subidas WHERE estado='subiendo' AND movida<?", (viejo,))
    for r in _llegando(cuenta).glob("*.parcial"):
        if r.stat().st_mtime < viejo:
            r.unlink(missing_ok=True)


def origen_de(cuenta, clave):
    with cuenta.db() as con:
        r = con.execute("SELECT origen FROM subidas WHERE clave=?", (clave,)).fetchone()
    return max(0, r[0] or 0) if r else 0
