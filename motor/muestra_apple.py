"""Muestras de 30 segundos de Apple, solo para escuchar y decidir.

Condiciones de Apple: se transmiten directo desde sus servidores, no se guardan, no se sincronizan con video, y van con su enlace y crédito.
Por eso aquí nunca se baja el audio ni se le mide el ritmo.
"""
import difflib
import json
import re
import time
import unicodedata
import urllib.parse
import urllib.request

PAISES = ("CL", "US", "MX")
_VISTO = {}


def _limpio(t):
    t = unicodedata.normalize("NFKD", str(t).lower()).encode("ascii", "ignore").decode() or str(t).lower()
    t = re.sub(r"[(\[].*?[)\]]|\b(feat|ft|with|con)\b\.? .*| - .*", " ", t)
    return " ".join(re.findall(r"\w+", t))


def _parecido(a, b):
    a, b = _limpio(a), _limpio(b)
    if not a or not b:
        return 0
    if set(a.split()) <= set(b.split()) or set(b.split()) <= set(a.split()):
        return .95 if a != b else 1
    return difflib.SequenceMatcher(None, a, b).ratio()


def _de_apple(url, fin=("apple.com",)):
    u = urllib.parse.urlsplit(str(url or ""))
    return u.scheme == "https" and any((u.hostname or "").endswith("." + f) for f in fin)


def buscar(nombre, artista="", segundos=0):
    """dict(url, enlace, nombre, artista) o None si no hay una que calce de verdad."""
    k = (_limpio(nombre), _limpio(artista))
    if k in _VISTO and time.time() - _VISTO[k][0] < 3600:
        return _VISTO[k][1]
    primero = re.split(r",| & | feat| ft\.| x ", artista, flags=re.I)[0]
    sale = None
    for pais in PAISES:
        q = urllib.parse.urlencode(dict(term=f"{_limpio(nombre)} {_limpio(primero)}".strip(), country=pais, media="music", entity="song", limit=15))
        try:
            with urllib.request.urlopen(urllib.request.Request("https://itunes.apple.com/search?" + q, headers={"User-Agent": "Mozilla/5.0"}), timeout=12) as r:
                xs = json.load(r).get("results", [])
        except (OSError, ValueError) as e:
            print(f"muestras de Apple: {getattr(e, 'code', '') or type(e).__name__}")
            raise ValueError("No pude hablar con Apple Music. Prueba de nuevo en un minuto.") from None
        buenas = []
        for x in xs:
            t, a = _parecido(nombre, x.get("trackName", "")), _parecido(primero, x.get("artistName", "")) if primero else 1
            if t >= .75 and a >= .7 and _de_apple(x.get("previewUrl")) and _de_apple(x.get("trackViewUrl")):
                buenas.append((t + a - min(abs((x.get("trackTimeMillis") or 0) / 1000 - segundos), 60) / 60 * (.5 if segundos else 0), len(buenas), x))
        if buenas:
            x = max(buenas, key=lambda b: (b[0], -b[1]))[2]
            sale = dict(url=x["previewUrl"], enlace=x["trackViewUrl"], nombre=x["trackName"], artista=x["artistName"])
            break
    if len(_VISTO) > 300:
        _VISTO.clear()
    _VISTO[k] = time.time(), sale
    return sale
