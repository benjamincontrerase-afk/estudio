"""De dónde es cada foto, según su GPS. Solo un lugar general: nunca coordenadas en un caption."""
import json
import re
import time
import urllib.parse
import urllib.request

from . import base

URL = "https://nominatim.openstreetmap.org/reverse"     # datos © colaboradores de OpenStreetMap
PAUSA = 15              # segundos entre consultas: es un servicio gratuito y compartido
_ultima = [0, 0]        # última consulta y hasta cuándo esperar si falla


def de_foto(img):
    """(lat, lon) redondeadas a cerca de 1 km, o None."""
    try:
        g = img.getexif().get_ifd(0x8825)
        lat, lon = (float(d) + float(m) / 60 + float(s) / 3600 for d, m, s in (g[2], g[4]))
        lat, lon = lat * (-1 if g.get(1) == "S" else 1), lon * (-1 if g.get(3) == "W" else 1)
    except (KeyError, TypeError, ValueError, ZeroDivisionError, AttributeError):
        return None
    return _valida(lat, lon)


def de_texto(t):
    """El formato de los videos del iPhone: +08.9824-079.5199+010/"""
    m = re.match(r"([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)", t or "")
    return _valida(float(m[1]), float(m[2])) if m else None


def _valida(lat, lon):
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (abs(lat) < .01 and abs(lon) < .01):
        return None
    return round(lat, 2), round(lon, 2)


def nombre(lat, lon):
    """Consulta una vez por zona y la recuerda. Se envía solo la zona aproximada."""
    ruta = base.RAIZ / "lugares.json"
    try:
        sabidos = json.loads(ruta.read_text("utf-8"))
    except (OSError, ValueError):
        sabidos = {}
    clave = f"{lat:.2f},{lon:.2f}"
    if clave in sabidos:
        return sabidos[clave]
    if time.time() < _ultima[1] or time.time() - _ultima[0] < PAUSA:
        return None
    _ultima[0] = time.time()
    q = urllib.parse.urlencode({"lat": f"{lat:.2f}", "lon": f"{lon:.2f}", "format": "jsonv2", "zoom": 12, "accept-language": "es"})
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{URL}?{q}", headers={
                "User-Agent": "Estudio/1 (app personal; github.com/benjamincontrerase-afk/estudio)"}), timeout=20) as r:
            d = json.load(r)
    except (OSError, ValueError):
        _ultima[1] = time.time() + 1800
        return None
    a, partes = d.get("address") or {}, []
    for claves in (("town", "city", "village", "municipality", "suburb", "county"), ("state", "province", "region"), ("country",)):
        x = next((a[k] for k in claves if a.get(k)), "")
        if x and x not in partes:
            partes.append(x)
    sabidos[clave] = ", ".join(partes)
    ruta.write_text(json.dumps(sabidos, ensure_ascii=False), "utf-8")
    return sabidos[clave]


def esperando():
    return time.time() >= _ultima[1]


def completar(cuenta):
    """Pone nombre a las fotos con GPS que aún no lo tienen."""
    with cuenta.db() as con:
        zonas = con.execute("SELECT DISTINCT lat,lon FROM medios WHERE lat IS NOT NULL AND lugar IS NULL LIMIT 20").fetchall()
    for z in zonas:
        n = nombre(z["lat"], z["lon"])
        if n is None:
            return
        with cuenta.db() as con:
            con.execute("UPDATE medios SET lugar=? WHERE lat=? AND lon=? AND lugar IS NULL", (n, z["lat"], z["lon"]))
