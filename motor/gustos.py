"""Lo que a cada uno le gusta: tipografías, canciones y enlaces de referencia. Alimenta las propuestas nuevas.

Los enlaces (Spotify, Instagram, TikTok, YouTube) son solo referencia: se guarda el título, nunca se baja el audio ni el video.
"""
import json
import re
import struct
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

FABRICA = Path(__file__).parent / "letras"
# clave: (nombre a la vista, archivo, cómo la llama el dibujante de subtítulos)
BASE = {"inter": ("Inter", "InterDisplay-Bold.otf", r"\fnInter Display\b1\i0"), "poppins": ("Poppins", "Estudio-Poppins.ttf", r"\fnEstudio Poppins\b0\i0"),
        "montserrat": ("Montserrat", "Estudio-Montserrat.ttf", r"\fnEstudio Montserrat\b0\i0"), "archivo": ("Archivo Black", "Estudio-ArchivoBlack.ttf", r"\fnEstudio Archivo Black\b0\i0"),
        "anton": ("Anton", "Estudio-Anton.ttf", r"\fnEstudio Anton\b0\i0"), "bitter": ("Bitter", "Estudio-Bitter.ttf", r"\fnEstudio Bitter\b0\i0")}
ACENTO = {"crimson": ("Crimson", "CrimsonText-SemiBoldItalic.ttf", r"\fnCrimson Text SemiBold\b0\i1"), "lora": ("Lora", "Estudio-LoraCursiva.ttf", r"\fnEstudio Lora Cursiva\b0\i0"),
          "bitterc": ("Bitter cursiva", "Estudio-BitterCursiva.ttf", r"\fnEstudio Bitter Cursiva\b0\i0"), "poppinsc": ("Poppins cursiva", "Estudio-PoppinsCursiva.ttf", r"\fnEstudio Poppins Cursiva\b0\i0"),
          "montserratc": ("Montserrat cursiva", "Estudio-MontserratCursiva.ttf", r"\fnEstudio Montserrat Cursiva\b0\i0")}
SITIOS = {"open.spotify.com": ("Spotify", "https://open.spotify.com/oembed?url="), "www.youtube.com": ("YouTube", "https://www.youtube.com/oembed?format=json&url="),
          "youtube.com": ("YouTube", "https://www.youtube.com/oembed?format=json&url="), "youtu.be": ("YouTube", "https://www.youtube.com/oembed?format=json&url="),
          "www.tiktok.com": ("TikTok", "https://www.tiktok.com/oembed?url="), "www.instagram.com": ("Instagram", ""), "instagram.com": ("Instagram", "")}


def leer(cuenta):
    try:
        d = json.loads((cuenta.dir / "gustos.json").read_text("utf-8"))
    except (OSError, ValueError):
        d = {}
    return dict(base="inter", acento="crimson", mia=True, letras=[], enlaces=[]) | d


def _guardar(cuenta, d):
    tmp = cuenta.dir / "gustos.tmp"
    tmp.write_text(json.dumps(d, ensure_ascii=False), "utf-8")
    tmp.replace(cuenta.dir / "gustos.json")


def _suyas(cuenta):
    return cuenta.dir / "letras"


def ver(cuenta):
    d = leer(cuenta)
    suyas = [[x["id"], x["nombre"], x["archivo"]] for x in d["letras"]]
    d["bases"], d["acentos"] = ([[k, v[0], v[1]] for k, v in t.items()] + suyas for t in (BASE, ACENTO))
    return d


def elegidas(cuenta):
    """(estilo base, estilo de acento, archivos propios que hay que llevar). Si una ya no está, la de siempre."""
    d, llevar = leer(cuenta), []

    def estilo(k, tabla, defecto):
        if k in tabla:
            return tabla[k][2]
        x = next((x for x in d["letras"] if x["id"] == k), None)
        if not x or not (_suyas(cuenta) / x["archivo"]).is_file():
            return tabla[defecto][2]
        llevar.append(_suyas(cuenta) / x["archivo"])
        return rf"\fn{x['interno']}\b0\i0"
    return estilo(d["base"], BASE, "inter"), estilo(d["acento"], ACENTO, "crimson"), llevar


def archivos(cuenta):
    """(principal, destacada): los archivos que usa la app para dibujar el texto encima del video."""
    d = leer(cuenta)
    de = lambda k, tabla, defecto: tabla[k][1] if k in tabla else next((x["archivo"] for x in d["letras"] if x["id"] == k), tabla[defecto][1])
    salen = [de(d["base"], BASE, "inter"), de(d["acento"], ACENTO, "crimson")]
    return [[a, _alto(ruta_letra(cuenta, a) / a)] for a in salen]


_ALTOS = {}


def _alto(r):
    """El video mide la letra por su alto total y el navegador por su cuerpo: esta es la diferencia."""
    if str(r) not in _ALTOS:
        try:
            b = r.read_bytes()
            t = {b[12 + i * 16:16 + i * 16]: struct.unpack(">I", b[20 + i * 16:24 + i * 16])[0] for i in range(struct.unpack(">H", b[4:6])[0])}
            _ALTOS[str(r)] = round(struct.unpack(">H", b[t[b"head"] + 18:t[b"head"] + 20])[0] / sum(struct.unpack(">HH", b[t[b"OS/2"] + 74:t[b"OS/2"] + 78])), 3)
        except (OSError, KeyError, struct.error, ZeroDivisionError):
            _ALTOS[str(r)] = .82
    return _ALTOS[str(r)]


def ruta_letra(cuenta, archivo):
    if archivo in {v[1] for t in (BASE, ACENTO) for v in t.values()}:
        return FABRICA
    if any(x["archivo"] == archivo for x in leer(cuenta)["letras"]):
        return _suyas(cuenta)
    raise KeyError(archivo)


def _nombres(b):
    """(nombre para mostrar, nombre con que se busca) desde el archivo de la tipografía."""
    if b[:4] not in (b"\0\1\0\0", b"OTTO", b"true"):
        raise ValueError
    tablas = {b[12 + i * 16:16 + i * 16]: struct.unpack(">II", b[20 + i * 16:28 + i * 16]) for i in range(struct.unpack(">H", b[4:6])[0])}
    o, _ = tablas[b"name"]
    _, n, s = struct.unpack(">HHH", b[o:o + 6])
    xs = {}
    for i in range(n):
        p, _, _, que, largo, des = struct.unpack(">6H", b[o + 6 + i * 12:o + 18 + i * 12])
        t = b[o + s + des:o + s + des + largo].decode("mac_roman" if p == 1 else "utf-16-be", "ignore").strip()
        if t and (que not in xs or p == 3):
            xs[que] = t
    interno = xs[6] if b[:4] == b"OTTO" else xs[4]
    if re.search(r"[\\{}]", interno):
        raise ValueError
    return xs.get(4, interno), interno


def sumar_letra(cuenta, archivo):
    b = archivo.read(12 * 2 ** 20 + 1)
    try:
        if len(b) > 12 * 2 ** 20:
            raise ValueError
        nombre, interno = _nombres(b)
    except (ValueError, KeyError, struct.error):
        raise ValueError("Ese archivo no es una tipografía. Tiene que terminar en .ttf u .otf") from None
    d, id_ = leer(cuenta), "l" + uuid.uuid4().hex[:10]
    if any(x["interno"] == interno for x in d["letras"]):
        raise ValueError("Esa tipografía ya está")
    _suyas(cuenta).mkdir(exist_ok=True)
    f = id_ + (".otf" if b[:4] == b"OTTO" else ".ttf")
    (_suyas(cuenta) / f).write_bytes(b)
    d["letras"] = [*d["letras"], dict(id=id_, nombre=nombre[:60], interno=interno, archivo=f)][-30:]
    _guardar(cuenta, d)


def _titulo(url, api):
    try:
        with urllib.request.urlopen(urllib.request.Request(api + urllib.parse.quote(url, safe=""), headers={"User-Agent": "Mozilla/5.0"}), timeout=8) as r:
            x = json.loads(r.read(200_000))
        return " · ".join(str(x[k]) for k in ("title", "author_name") if x.get(k))[:160]
    except (OSError, ValueError, TypeError, AttributeError):
        return ""


def cambiar(cuenta, persona, d):
    x = leer(cuenta)
    propias = {q["id"] for q in x["letras"]}
    if d.get("base") in {*BASE, *propias}:
        x["base"] = d["base"]
    if d.get("acento") in {*ACENTO, *propias}:
        x["acento"] = d["acento"]
    if "mia" in d:
        x["mia"] = d["mia"] is True
    if d.get("enlace"):
        m = re.search(r"https://\S+", str(d["enlace"])[:1000])
        u = urllib.parse.urlsplit(m[0]) if m else None
        if not u or not u.hostname:
            raise ValueError("Pega un enlace que empiece con https")
        sitio, api = SITIOS.get(u.hostname, (u.hostname, ""))
        url = m[0] if "youtu" in u.hostname else urllib.parse.urlunsplit((u.scheme, u.netloc, u.path, "", ""))
        if any(e["url"] == url for e in x["enlaces"]):
            raise ValueError("Ese enlace ya está")
        titulo = _titulo(url, api) if api else ""
        x = leer(cuenta) | {k: x[k] for k in ("base", "acento", "mia")}
        x["enlaces"] = [dict(id=uuid.uuid4().hex[:10], url=url, sitio=sitio, titulo=titulo, nota=str(d.get("nota", "")).strip()[:300], de=persona["nombre"], fecha=time.time()), *x["enlaces"]][:200]
    if d.get("quitar"):
        for q in x["letras"]:
            if q["id"] == d["quitar"]:
                (_suyas(cuenta) / q["archivo"]).unlink(missing_ok=True)
        x["letras"] = [q for q in x["letras"] if q["id"] != d["quitar"]]
        x["enlaces"] = [q for q in x["enlaces"] if q["id"] != d["quitar"]]
        x["base"], x["acento"] = ("inter" if x["base"] == d["quitar"] else x["base"]), ("crimson" if x["acento"] == d["quitar"] else x["acento"])
    _guardar(cuenta, x)
