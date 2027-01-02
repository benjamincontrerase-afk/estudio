"""Cuida el disco del PC: borra lo que ya cumplió, avisa de lo que no se usa y no toca nada que aún sirva."""
import json
import re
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


SHA = re.compile(r"\b[0-9a-f]{64}\b")


def _ya_cumplieron(con, ids):
    """Todo lo que usó algo publicado, también los clips sueltos de un video, menos lo que otra propuesta, historia o turno todavía necesita."""
    if not ids:
        return []
    abiertos = "('propuesto','aprobado','listo','publicando')"
    de = lambda donde: {s for (r,) in con.execute(f"SELECT receta FROM posts WHERE {donde}") for s in SHA.findall(r or "")} | \
        {s for (s,) in con.execute(f"SELECT m.sha FROM post_medios x JOIN medios m ON m.id=x.medio_id JOIN posts p ON p.id=x.post_id WHERE {donde.replace('estado', 'p.estado').replace('id IN', 'p.id IN')}")}
    sobran = de(f"id IN ({','.join(str(int(i)) for i in ids)})") - de(f"estado IN {abiertos}")
    return [m for m in con.execute("SELECT id,sha,archivo FROM medios WHERE sin_original=0 AND estado<>'mapa'").fetchall() if m["sha"] in sobran]


def _avisar_claude(cuenta):
    """claude/sin_original.json: lo que ya se publicó y salió del PC. No sirve para propuestas nuevas."""
    d = cuenta.dir / "claude"
    if d.is_dir():
        with cuenta.db() as con:
            xs = [s for (s,) in con.execute("SELECT sha FROM medios WHERE sin_original=1")]
        try:
            (d / "sin_original.json").write_text(json.dumps(xs), "utf-8")
        except OSError:
            pass


def limpiar(cuenta, forzar=False):
    """Una vez por hora. Devuelve los bytes liberados."""
    if not activo(cuenta) or (not forzar and time.time() - _ultima.get(cuenta.id, 0) < 3600):
        return 0
    _ultima[cuenta.id] = time.time()
    libres, dias = 0, limites()["dias"]
    with cuenta.db() as con:
        posts = {p["id"]: p for p in con.execute("SELECT id,estado,version,render,publicado FROM posts")}
        salidos = [p for p in posts.values() if p["estado"] == "publicado" and p["publicado"] and time.time() - p["publicado"] >= dias * 86400 and edicion.archivos(cuenta, p)]
        usados = _ya_cumplieron(con, [p["id"] for p in salidos])
    # 1. originales de lo que ya se publicó, solo si el resultado final existe y nadie más los espera
    for m in usados:
        ruta = cuenta.originales / m["archivo"]
        n = _peso(ruta)
        try:
            ruta.unlink(missing_ok=True)
        except OSError:      # Windows: en uso, queda para la próxima
            continue
        libres += n
        with cuenta.db() as con:
            con.execute("UPDATE medios SET sin_original=1 WHERE id=?", (m["id"],))
    for p in salidos:      # el proyecto de CapCut y la versión para stickers ya no hacen falta
        casa = cuenta.listos / str(p["id"])
        for f in [casa / "capcut.zip", *(casa / str(p["version"])).glob("limpia.*")]:
            n = _peso(f)
            try:
                f.unlink(missing_ok=True)
                libres += n
            except OSError:
                continue
    if usados:
        _avisar_claude(cuenta)
    # 2. versiones de edición que ya fueron reemplazadas, y las de propuestas que ya no existen
    for d in cuenta.listos.iterdir():
        p = posts.get(int(d.name)) if d.name.isdigit() and d.is_dir() else None
        if not p:
            continue
        sobra = [d] if p["estado"] == "rechazado" else [v for v in d.iterdir() if v.is_dir() and v.name not in (str(p["version"]), "voces_antes")] \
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
