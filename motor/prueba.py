"""Modo de prueba: una copia de la cuenta para tocar todo sin perder nada. Lo real no se modifica nunca; al salir, la copia se borra.

Cada persona tiene la suya. El nombre empieza con guion bajo, así ninguna tarea de fondo la toma como una cuenta más.
"""
import json
import os
import shutil
import sqlite3
import threading
import time

from . import base

INICIO = "_prueba-"
FUERA = {"entrada", "llegando"}                          # lo que está entrando
ENLAZA = {"originales", "minis", "muestras", "ig"}       # nunca se reescriben: comparten el espacio con los reales
SIN = ("instagram", "buffer", "perfil.toml", "estudio.db")      # sin accesos: desde la copia no se puede publicar
_uno = threading.Lock()


def es(id_):
    return str(id_).startswith(INICIO)


def _ficha(id_):
    try:
        return json.loads((base.CUENTAS / id_ / "prueba.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def original(cuenta):
    return base.Cuenta(_ficha(cuenta.id)["de"]) if es(cuenta.id) else cuenta


def activas():
    return sorted(p.parent.name for p in base.CUENTAS.glob(f"{INICIO}*/perfil.toml"))


def de(persona):
    """La copia abierta de esta persona, o None."""
    for i in activas():
        f = _ficha(i)
        if i.startswith(f"{INICIO}{persona['id']}-") and f.get("de"):
            return dict(id=i, de=f["de"], desde=f["desde"])
    return None


def _copiar(a, b):
    try:
        os.link(a, b)
    except OSError:      # otro disco, o un formato que no lo permite
        shutil.copy2(a, b)
    return b


def entrar(persona, id_):
    with _uno:
        salir(persona)
        cuenta = base.Cuenta(id_).preparar()
        id_nueva = f"{INICIO}{persona['id']}-{int(time.time())}"
        armando = base.CUENTAS / f"_armando-{id_nueva}"
        armando.mkdir()
        try:
            for x in cuenta.dir.iterdir():
                if x.name in FUERA or x.name.startswith(SIN) or x.name.endswith((".tmp", "-wal", "-shm", "-journal")):
                    continue
                if x.is_dir():
                    shutil.copytree(x, armando / x.name, copy_function=_copiar if x.name in ENLAZA else shutil.copy2,
                                    ignore=shutil.ignore_patterns("*.tmp", "armando*", "muestras_ig"))
                elif x.is_file():
                    shutil.copy2(x, armando / x.name)
            with cuenta.db() as con:
                copia = sqlite3.connect(armando / "estudio.db")
                try:
                    con.backup(copia)
                finally:
                    copia.close()
            copia = sqlite3.connect(armando / "estudio.db")
            try:
                with copia:
                    copia.execute("DELETE FROM albumes")
                    for pid, r in copia.execute("SELECT id,receta FROM posts WHERE receta LIKE '%\"externa\"%'").fetchall():      # para no confundirlo en CapCut
                        r = json.loads(r)
                        if r["externa"].get("capcut") and not r["externa"].get("alta"):
                            r["externa"]["capcut"] = f"Prueba {r['externa']['capcut']}"[:48]
                            copia.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), pid))
            finally:
                copia.close()
            (armando / "prueba.json").write_text(json.dumps(dict(de=cuenta.id, desde=time.time())), "utf-8")
            shutil.copy2(cuenta.dir / "perfil.toml", armando / "perfil.toml")
            armando.replace(base.CUENTAS / id_nueva)
        except Exception:
            shutil.rmtree(armando, ignore_errors=True)
            raise
        return de(persona)


def _borrar(d):
    # primero deja de ser una cuenta; si Windows tiene un archivo abierto, el resto se borra en otra vuelta
    (d / "perfil.toml").unlink(missing_ok=True)
    shutil.rmtree(d, ignore_errors=True)


def salir(persona):
    d = de(persona)
    if d:
        _borrar(base.CUENTAS / d["id"])
    return d


def limpiar():
    for d in base.CUENTAS.glob(f"{INICIO}*"):
        if not (d / "perfil.toml").is_file() or time.time() - _ficha(d.name).get("desde", time.time()) > 7 * 86400:
            _borrar(d)
    for d in base.CUENTAS.glob("_armando-*"):
        if time.time() - d.stat().st_mtime > 3600:
            shutil.rmtree(d, ignore_errors=True)


def publicar(cuenta):
    """Lo que saldría a Instagram, aquí solo se marca."""
    with cuenta.db() as con:
        con.execute("UPDATE posts SET estado='publicado', publicado=?, pedido=0, aviso='' WHERE estado IN ('aprobado','listo') AND (pedido=1 OR programado<=?)", (time.time(), time.time()))
