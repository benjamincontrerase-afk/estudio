"""Cuida el disco del PC: borra lo que ya cumplió, avisa de lo que no se usa y no toca nada que aún sirva."""
import json
import shutil
import time

from . import base, edicion, instagram

VIEJO = 60          # días sin usarse para preguntar
GB = 1024 ** 3
OPCIONES = dict(reserva=(5, 10, 20, 50), tope=(0, 20, 50, 100), dias=(1, 7, 30))      # tope 0: sin límite
_ultima, _memoria, _todo = {}, {}, dict(fecha=0, bytes=0)


def _archivo():
    return base.CUENTAS / "_espacio.json"      # el disco es uno solo: vale para todas las cuentas


def limites():
    try:
        d = json.loads(_archivo().read_text("utf-8"))
    except (OSError, ValueError):
        d = {}
    return dict(reserva=10, tope=0, dias=7) | {k: v for k, v in d.items() if v in OPCIONES.get(k, ())}


def poner_limite(clave, valor):
    if clave not in OPCIONES or valor not in OPCIONES[clave]:
        raise ValueError("Ese límite no existe")
    _archivo().write_text(json.dumps(limites() | {clave: valor}), "utf-8")
    _memoria.clear()
    _ultima.clear()


def ocupado():
    """Lo que pesan todas las cuentas de Estudio en el disco."""
    if time.time() - _todo["fecha"] > 30:
        _todo.update(bytes=sum(_peso(f) for f in base.CUENTAS.rglob("*") if f.is_file() and not f.relative_to(base.CUENTAS).parts[0].startswith(("_prueba-", "_armando-"))), fecha=time.time())
    return _todo["bytes"]


def impide(cuenta, tam, minimo=None):
    """Por qué no cabe un archivo de ese tamaño, o ''."""
    x = limites()
    reserva = x["reserva"] if minimo is None else minimo
    if shutil.disk_usage(cuenta.dir).free < tam + reserva * GB:
        return f"quedan menos de {reserva} GB libres en el PC"
    if x["tope"] and ocupado() + tam > x["tope"] * GB:
        return f"Estudio llegó a su límite de {x['tope']} GB"
    return ""


def activo(cuenta):
    return bool(instagram.ajustes(cuenta).get("limpiar", True))


def _peso(ruta):
    try:
        return ruta.stat().st_size
    except OSError:
        return 0


def limpiar(cuenta, forzar=False):
    """Una vez por hora. Devuelve los bytes liberados."""
    if not activo(cuenta) or (not forzar and time.time() - _ultima.get(cuenta.id, 0) < 3600):
        return 0
    _ultima[cuenta.id] = time.time()
    libres, dias = 0, limites()["dias"]
    with cuenta.db() as con:
        posts = {p["id"]: p for p in con.execute("SELECT id,estado,version,render,publicado FROM posts")}
        usados = con.execute("SELECT m.id,m.archivo,x.post_id FROM medios m JOIN post_medios x ON x.medio_id=m.id WHERE m.sin_original=0").fetchall()
    # 1. originales de lo que ya se publicó, solo si el resultado final existe
    for m in usados:
        p = posts[m["post_id"]]
        if p["estado"] != "publicado" or not p["publicado"] or time.time() - p["publicado"] < dias * 86400 or not edicion.archivos(cuenta, p):
            continue
        ruta = cuenta.originales / m["archivo"]
        n = _peso(ruta)
        try:
            ruta.unlink(missing_ok=True)
        except OSError:      # Windows: en uso, queda para la próxima
            continue
        libres += n
        with cuenta.db() as con:
            con.execute("UPDATE medios SET sin_original=1 WHERE id=?", (m["id"],))
    # 2. versiones de edición que ya fueron reemplazadas, y las de propuestas que ya no existen
    for d in cuenta.listos.iterdir():
        p = posts.get(int(d.name)) if d.name.isdigit() and d.is_dir() else None
        if not p:
            continue
        sobra = [d] if p["estado"] == "rechazado" else [v for v in d.iterdir() if v.is_dir() and v.name != str(p["version"])] \
            if p["render"] == "listo" and p["estado"] != "publicando" and edicion.archivos(cuenta, p) else []
        for v in sobra:
            antes = sum(_peso(f) for f in v.rglob("*") if f.is_file())
            shutil.rmtree(v, ignore_errors=True)
            libres += antes if not v.exists() else 0
    if libres:
        instagram.guardar_ajustes(cuenta, liberado=instagram.ajustes(cuenta).get("liberado", 0) + libres)
        _memoria.pop(cuenta.id, None)
        print(f"[{cuenta.id}] espacio: liberé {libres / 1024 ** 2:.0f} MB")
    return libres


def viejos(cuenta):
    """Lo que lleva mucho tiempo aquí y no está en ninguna publicación."""
    with cuenta.db() as con:
        return [dict(r) for r in con.execute(
            "SELECT id,sha,tipo,archivo,segundos FROM medios m WHERE estado NOT IN ('error','mapa') AND creada<?"
            " AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=m.id) ORDER BY creada LIMIT 600", (time.time() - VIEJO * 86400,))]


def resumen(cuenta):
    hecho = _memoria.get(cuenta.id)
    if hecho and time.time() - hecho["fecha"] < 60:
        return hecho
    v = viejos(cuenta) if instagram.ajustes(cuenta).get("viejos_hasta", 0) < time.time() else []
    disco = shutil.disk_usage(cuenta.dir)
    _memoria[cuenta.id] = r = dict(
        fecha=time.time(), libre=disco.free, disco=disco.total, estudio=ocupado(), limites=limites(), opciones=OPCIONES, originales=sum(_peso(f) for f in cuenta.originales.iterdir()),
        listos=sum(_peso(f) for f in cuenta.listos.rglob("*") if f.is_file()), liberado=instagram.ajustes(cuenta).get("liberado", 0),
        viejos=len(v), pesan=sum(_peso(cuenta.originales / m["archivo"]) for m in v), activo=activo(cuenta))
    return r


def olvidar(cuenta):
    _memoria.pop(cuenta.id, None)
    _ultima.pop(cuenta.id, None)
    _todo["fecha"] = 0
