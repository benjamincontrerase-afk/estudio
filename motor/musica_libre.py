"""Canciones de uso libre para partir: catálogo de Kevin MacLeod (Creative Commons BY 4.0). Pide nombrar al autor; la app agrega el crédito al caption."""
import json
import random
import time
import urllib.parse
import urllib.request

from . import base, ritmo

CATALOGO = "https://incompetech.com/music/royalty-free/pieces.json"
ARCHIVOS = "https://incompetech.com/music/royalty-free/mp3-royaltyfree/"
ANIMOS = dict(alegre=("Alegre", {"Bouncy", "Bright"}, 95, 145), divertida=("Divertida", {"Humorous", "Bouncy"}, 90, 180), ritmo=("Con ritmo", {"Grooving", "Driving"}, 90, 130),
              tranquila=("Tranquila", {"Relaxed", "Calming"}, 60, 110), aventura=("Aventura", {"Uplifting", "Epic", "Action"}, 85, 150))
NO = ("christmas", "waltz", "adeste", "horror", "dark", "funeral", "loop")
_memoria = {}


def _leer(url, tope):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Estudio)"}), timeout=60) as r:
        d = r.read(tope + 1)
    if len(d) > tope:
        raise ValueError("Ese archivo es demasiado grande")
    return d


def catalogo():
    if _memoria.get("hasta", 0) > time.time():
        return _memoria["lista"]
    r = base.CUENTAS / "_canciones.json"
    try:
        if not r.is_file() or time.time() - r.stat().st_mtime > 30 * 86400:
            tmp = r.with_suffix(".tmp")
            datos = _leer(CATALOGO, 8 * 2 ** 20)
            json.loads(datos)
            tmp.write_bytes(datos)
            tmp.replace(r)
    except (OSError, ValueError):
        if not r.is_file():
            raise ValueError("No pude traer la lista de canciones. Revisa el internet del PC.") from None
    salen = []
    for x in json.loads(r.read_text("utf-8")):
        try:
            h, m, s = (int(q) for q in str(x["length"]).split(":"))
            salen.append(dict(nombre=x["title"], archivo=x["filename"], pulso=int(float(x["bpm"] or 0)), animo={q.strip() for q in (x["feel"] or "").split(",")}, segundos=h * 3600 + m * 60 + s, fecha=str(x.get("uploaded") or "")))
        except (KeyError, ValueError, TypeError):
            continue
    _memoria.update(lista=salen, hasta=time.time() + 86400)
    return salen


def url(archivo):
    return ARCHIVOS + urllib.parse.quote(archivo)


def buscar(animo, vuelta=0, n=6):
    """n canciones de ese ánimo, distintas en cada vuelta."""
    if animo not in ANIMOS:
        raise ValueError("Ese ánimo no existe")
    _, quiere, lento, rapido = ANIMOS[animo]
    xs = [x for x in catalogo() if lento <= x["pulso"] <= rapido and 60 <= x["segundos"] <= 420 and x["animo"] & quiere and not x["animo"] & {"Dark", "Eerie", "Unnerving", "Somber", "Aggressive"}
          and not any(q in x["nombre"].lower() for q in NO)]
    xs.sort(key=lambda x: (-len(x["animo"] & quiere), x["nombre"]))
    random.Random(7).shuffle(xs)
    xs.sort(key=lambda x: -len(x["animo"] & quiere))
    i = vuelta * n % max(1, len(xs))
    return [dict(nombre=x["nombre"], archivo=x["archivo"], pulso=x["pulso"], segundos=x["segundos"], url=url(x["archivo"])) for x in (xs + xs)[i:i + min(n, len(xs))]]


def traer(cuenta, archivo):
    """Baja una del catálogo y mide sus golpes. Devuelve la canción ya guardada."""
    x = next((q for q in catalogo() if q["archivo"] == archivo), None)
    if not x:
        raise ValueError("Esa canción no está en la lista")
    ya = next((c for c in ritmo.lista(cuenta) if c["nombre"] == x["nombre"] and c.get("credito")), None)
    if ya:
        return ya
    tmp = cuenta.dir / f"musica-libre-{int(time.time() * 1000)}.mp3"
    try:
        tmp.write_bytes(_leer(url(archivo), 40 * 2 ** 20))
        return ritmo.agregar(cuenta, tmp, x["nombre"], f"Música: \"{x['nombre']}\", Kevin MacLeod (incompetech.com), CC BY 4.0")
    except OSError:
        raise ValueError("No pude bajar esa canción. Prueba con otra.") from None
    finally:
        tmp.unlink(missing_ok=True)
