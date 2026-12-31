"""Tomas de mapa animado para los videos de viaje: se acerca al lugar, traza la ruta y muestra una foto en cada parada.

En el plan, un corte puede ser {"mapa": {...}} en vez de un clip. Se dibuja aquí y queda como un clip más.
Las costas y fronteras son de Natural Earth, de dominio público (naturalearthdata.com).
"""
import functools
import hashlib
import json
import math
import re
import subprocess
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import color, edicion, video

AQUI = Path(__file__).parent
W, H, FPS, COLA = 1080, 1920, 30, 3.      # COLA: segundos de más, por si el texto necesita quedarse
VERSION = 1      # sube si cambia el dibujo
MAR, ORILLA, TIERRA, PAIS, BORDE, LINEA, OJO = (13, 44, 58), (22, 66, 80), (39, 78, 62), (88, 134, 84), (19, 54, 50), (118, 160, 108), (255, 222, 89)
MEDIOS = ("avion", "auto", "barco", "pie")


def _y(lat):
    return math.degrees(math.log(math.tan(math.pi / 4 + math.radians(max(-80, min(80, lat))) / 2)))


@functools.lru_cache(1)
def _datos():
    z = np.load(AQUI / "mapa.npz")
    x = np.cumsum(z["d"], axis=0) / 2000
    x[:, 1] = np.degrees(np.log(np.tan(np.pi / 4 + np.radians(np.clip(x[:, 1], -80, 80)) / 2)))
    fin = np.cumsum(z["n"])
    ps = [x[f - n:f] for f, n in zip(fin, z["n"])]
    caja = np.array([[*p.min(0), *p.max(0)] for p in ps])
    return ps, caja, z["c"], [q[0] for q in json.loads(str(z["paises"]))]


def entiende(m):
    """Solo lo que se puede dibujar, siempre escrito igual: el mismo mapa no se dibuja dos veces."""
    ps = []
    for p in m["puntos"][:6]:
        lat, lon = float(p["lat"]), float(p["lon"])
        if not (-75 <= lat <= 78 and -180 <= lon <= 180):
            raise ValueError("el mapa tiene un punto imposible")
        q = dict(nombre=str(p.get("nombre") or "").strip()[:28], dato=str(p.get("dato") or "").strip()[:28], lat=round(lat, 5), lon=round(lon, 5))
        if p.get("foto"):
            if not re.fullmatch(r"[0-9a-f]{64}", p["foto"]):
                raise ValueError("la foto del mapa no se entiende")
            q["foto"] = p["foto"]
        ps.append(q)
    if not ps:
        raise ValueError("el mapa no tiene puntos")
    return dict(v=VERSION, puntos=ps, ruta=bool(m.get("ruta")) and len(ps) > 1, medio=m.get("medio") if m.get("medio") in MEDIOS else "auto",
                desde=min(70., max(3., float(m.get("desde") or 26))), cerca=min(40., max(.7, float(m.get("cerca") or 2.4))), dura=min(9., max(2., float(m.get("dura") or 4))))


@functools.lru_cache(4)
def _nivel(k):
    """De lejos no hace falta cada entrada de la costa: así se dibuja en segundos."""
    ps, caja, c, _ = _datos()
    if not k:
        return ps, caja, c
    eps = (0, .012, .05, .12)[k]
    si = [i for i in range(len(ps)) if max(caja[i, 2] - caja[i, 0], caja[i, 3] - caja[i, 1]) > eps * 4 and (c[i] != -2 or k < 2) and caja[i, 3] > -65]
    return [cv2.approxPolyDP(ps[i].astype(np.float32).reshape(-1, 1, 2), eps, c[i] != -2).reshape(-1, 2).astype(float) for i in si], caja[si], c[si]


def _dentro(p, x, y):
    return cv2.pointPolygonTest(p.astype(np.float32).reshape(-1, 1, 2), (float(x), float(y)), False) >= 0


def _suave(t):
    t = max(0., min(1., t))
    return t * t * t * (t * (6 * t - 15) + 10)


def _salta(t):
    """Aparece pasándose un poquito, y se asienta."""
    t = max(0., min(1., t))
    return 1 + 2.4 * (t - 1) ** 3 + 1.4 * (t - 1) ** 2


def _foto(cuenta, sha, lado=230):
    with cuenta.db() as con:
        m = con.execute("SELECT tipo,archivo,foco_x,foco_y FROM medios WHERE sha=?", (sha,)).fetchone()
    if not m:
        raise ValueError("la foto del mapa no está")
    r = cuenta.originales / m["archivo"]
    if m["tipo"] == "foto":
        with Image.open(r) as i:
            i = color.normal(i).convert("RGB")
    else:
        v = cv2.VideoCapture(str(r))
        v.set(cv2.CAP_PROP_POS_MSEC, 700)
        si, q = v.read()
        v.release()
        if not si:
            raise ValueError("no pude leer el clip del mapa")
        i = Image.fromarray(q[:, :, ::-1])
    k = min(i.width, i.height) * .8
    x, y = (max(0, min(t - k, (.5 if f is None else f) * t - k / 2)) for t, f in ((i.width, m["foco_x"]), (i.height, m["foco_y"])))
    i = i.crop(tuple(map(round, (x, y, x + k, y + k)))).resize((lado, lado), Image.LANCZOS)
    b = 9
    g = Image.new("RGBA", (lado + 2 * b,) * 2)
    grande = Image.new("L", (g.width * 4,) * 2)
    ImageDraw.Draw(grande).ellipse((0, 0, grande.width - 1, grande.width - 1), fill=255)
    g.paste((255, 255, 255, 255), (0, 0), grande.resize(g.size, Image.LANCZOS))
    g.paste(i, (b, b), grande.resize((lado, lado), Image.LANCZOS))
    return g


def _letrero(p):
    f, c = ImageFont.truetype(str(AQUI / "letras" / "Inter-Bold.otf"), 50), ImageFont.truetype(str(AQUI / "letras" / "CrimsonText-SemiBoldItalic.ttf"), 50)
    m = ImageDraw.Draw(Image.new("L", (1, 1)))
    w = max(m.textlength(p["nombre"], f), m.textlength(p["dato"], c))
    g = Image.new("RGBA", (round(w) + 60, 150))
    if p["nombre"] or p["dato"]:
        from PIL import ImageFilter
        s = ImageDraw.Draw(g)
        for tono in (True, False):
            for t, l, y, k in ((p["nombre"], f, 44, "#ffffff"), (p["dato"], c, 100, "#ffde59")):
                s.text((g.width / 2, y), t, "#0b2026" if tono else k, l, "mm", stroke_width=5 if tono else 0, stroke_fill="#0b2026")
            if tono:
                g = g.filter(ImageFilter.GaussianBlur(5))
                s = ImageDraw.Draw(g)
    return g


def _pega(im, q, x, y, k=1., a=1.):
    """Pega una imagen con transparencia centrada en (x, y)."""
    if k <= .02 or a <= 0:
        return
    if abs(k - 1) > .004:
        q = q.resize((max(1, round(q.width * k)), max(1, round(q.height * k))), Image.BILINEAR)
    if a < 1:
        q = q.copy()
        q.putalpha(q.getchannel("A").point(lambda n: round(n * a)))
    im.paste(q, (round(x - q.width / 2), round(y - q.height / 2)), q)


def _acomoda(P, fotos, letras):
    """Dónde va el nombre de cada parada para que ninguno tape a otro: abajo, arriba o al lado."""
    caja = lambda x, y, w, h: (x - w / 2, y - h / 2, x + w / 2, y + h / 2)
    choca = lambda a, b: max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    puestos = [caja(x, y, 50, 50) for x, y in P] + [caja(x, y - 42 - f.height / 2, f.width, f.height) for (x, y), f in zip(P, fotos) if f]
    res = []
    for (x, y), f, l in zip(P, fotos, letras):
        w, alto = l.width - 40, 110
        van = [(0, 84), *([] if f else [(0, -84)]), (w / 2 + 34, 8), (-w / 2 - 34, 8), (0, 160)]
        nota = lambda v: sum(choca(caja(x + v[0], y + v[1], w, alto), b) for b in puestos) + 3 * alto * max(0, abs(x + v[0]) + w / 2 - W / 2 + 20)
        v = min(van, key=nota)
        puestos.append(caja(x + v[0], y + v[1], w, alto))
        res.append(v)
    return res


NAVES = dict(avion=[(0, -34), (6, -14), (36, 8), (36, 16), (6, 7), (4, 24), (13, 32), (13, 37), (0, 33), (-13, 37), (-13, 32), (-4, 24), (-6, 7), (-36, 16), (-36, 8), (-6, -14)],
             barco=[(0, -32), (14, -10), (14, 26), (-14, 26), (-14, -10)], auto=[(0, -26), (22, 22), (0, 11), (-22, 22)])


def _curva(a, b, recta):
    """La ruta entre dos paradas, con una comba suave."""
    a, b = np.array(a), np.array(b)
    d = b - a
    c = (a + b) / 2 + (0 if recta else .2) * np.array([-d[1], d[0]]) * (1 if d[0] < 0 else -1) * -1
    t = np.linspace(0, 1, 90)[:, None]
    return (1 - t) ** 2 * a + 2 * t * (1 - t) * c + t * t * b


def _fondo(cx, cy, gx, suyos):
    """El mapa con el centro y los grados de ancho pedidos."""
    ps, caja, de = _nivel(0 if gx < 6 else 1 if gx < 16 else 2 if gx < 45 else 3)
    e = W / gx
    x0, x1, y0, y1 = cx - gx / 2, cx + gx / 2, cy - H / 2 / e, cy + H / 2 / e
    ve = np.flatnonzero((caja[:, 0] < x1) & (caja[:, 2] > x0) & (caja[:, 1] < y1) & (caja[:, 3] > y0) & (np.maximum(caja[:, 2] - caja[:, 0], caja[:, 3] - caja[:, 1]) * e > 2))
    im = np.full((H, W, 3), MAR, np.uint8)

    def px(i):
        q = np.empty_like(ps[i])
        q[:, 0], q[:, 1] = (ps[i][:, 0] - x0) * e, (y1 - ps[i][:, 1]) * e
        return np.round(np.clip(q, -60000, 60000) * 16).astype(np.int32).reshape(-1, 1, 2)
    tierra, lagos, lineas = ([(i, px(i)) for i in ve if f(de[i])] for f in (lambda c: c >= 0, lambda c: c == -1, lambda c: c == -2))
    cv2.polylines(im, [q for _, q in tierra], True, ORILLA, 34, cv2.LINE_AA, 4)      # el agua baja de la orilla
    for i, q in tierra:
        cv2.fillPoly(im, [q], PAIS if de[i] in suyos else TIERRA, cv2.LINE_AA, 4)
    if gx < 14:
        cv2.polylines(im, [q for _, q in lineas], False, (74, 116, 74), 2, cv2.LINE_AA, 4)
    cv2.polylines(im, [q for i, q in tierra if de[i] not in suyos], True, BORDE, 2, cv2.LINE_AA, 4)
    cv2.polylines(im, [q for i, q in tierra if de[i] in suyos], True, LINEA, 3, cv2.LINE_AA, 4)
    for _, q in lagos:
        cv2.fillPoly(im, [q], MAR, cv2.LINE_AA, 4)
    return im


def dibujar(cuenta, m, destino):
    ps, caja, de, _ = _datos()
    P = [(p["lon"], _y(p["lat"])) for p in m["puntos"]]
    suyos = {int(de[i]) for x, y in P for i in np.flatnonzero((de >= 0) & (caja[:, 0] <= x) & (caja[:, 2] >= x) & (caja[:, 1] <= y) & (caja[:, 3] >= y)) if _dentro(ps[i], x, y)}
    xs, ys = [p[0] for p in P], [p[1] for p in P]
    # las paradas quedan al centro, entre el título y los textos
    g1 = max(m["cerca"], (max(xs) - min(xs)) / .6, (max(ys) - min(ys)) * W / 520)
    g0 = max(m["desde"], g1 * 1.6)
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    fotos, letras = [p.get("foto") and _foto(cuenta, p["foto"]) for p in m["puntos"]], [_letrero(p) for p in m["puntos"]]
    T = m["dura"]
    N = round((T + COLA) * FPS)
    lugar = _acomoda([((x - cx) * W / g1, (cy - y) * W / g1) for x, y in P], fotos, letras)
    # la cámara llega primero; después, la ruta o las paradas una por una
    llega = T * (.55 if len(P) == 1 else .42)
    if m["ruta"]:
        tramos = [_curva(a, b, m["medio"] == "pie") for a, b in zip(P, P[1:])]
        ini, fin = T * .28, T * .7
        cuando = [ini - .1] + [ini + (fin - ini) * (k + 1) / len(tramos) for k in range(len(tramos))]
    else:
        cuando = [llega * .75] if len(P) == 1 else [T * (.32 + .55 * k / (len(P) - 1)) for k in range(len(P))]
    sombra = np.linspace(-1, 1, H)[:, None, None] ** 4 * .3
    sombra = 1 - np.broadcast_to(sombra, (H, W, 1)).astype(np.float32)
    tmp = destino.with_suffix(".tmp.mp4")
    f = subprocess.Popen([video.exe(), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "17",
                          *edicion.COLOR, str(tmp)], stdin=subprocess.PIPE, creationflags=video.VENTANA)
    try:
        for n in range(N):
            t = n / FPS
            u = _suave(t / llega)
            g = math.exp(math.log(g0) * (1 - u) + math.log(g1) * u) * (1 - .05 * max(0, t - llega) / (T + COLA))      # nunca se queda quieta del todo
            w = (g - g1) / (g0 - g1) if u < 1 else 0
            x, y = cx + w * g0 * .06, cy - w * g0 * .1 - .06 * H / W * g      # el centro de las paradas queda un poco más arriba
            im = Image.fromarray((_fondo(x, y, g, suyos) * sombra).astype(np.uint8))
            e = W / g
            px = lambda q: ((q[0] - x) * e + W / 2, (y - q[1]) * e + H / 2)
            if m["ruta"] and t > ini:
                va = max(0, min(1, (t - ini) / (fin - ini))) * len(tramos)
                capa = np.array(im)
                punta = None
                for k, c in enumerate(tramos):
                    parte = min(1, va - k)
                    if parte <= 0:
                        break
                    q = np.array([px(z) for z in c])
                    largo = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(q, axis=0).T))])
                    hasta, s = largo[-1] * _suave(parte), 0.
                    en = lambda s: (np.interp(s, largo, q[:, 0]), np.interp(s, largo, q[:, 1]))
                    raya = (2, 20) if m["medio"] == "pie" else (24, 18)
                    while s < hasta:
                        a, b = en(s), en(min(s + raya[0], hasta))
                        cv2.line(capa, tuple(round(v * 16) for v in a), tuple(round(v * 16) for v in b), (255, 255, 255), 8, cv2.LINE_AA, 4)
                        s += sum(raya)
                    if parte < 1:
                        (ax, ay), (bx, by) = en(max(0, hasta - 6)), en(min(largo[-1], hasta + 6))
                        punta = *en(hasta), math.atan2(by - ay, bx - ax) + math.pi / 2
                im = Image.fromarray(capa)
                if punta:
                    X, Y, r = punta
                    k = 6
                    nave = Image.new("RGBA", (110 * k // 2, 110 * k // 2))
                    dn = ImageDraw.Draw(nave)
                    mitad, z = nave.width / 2, k / 2 * 1.3
                    if m["medio"] == "pie":
                        dn.ellipse([mitad - 14 * z, mitad - 14 * z, mitad + 14 * z, mitad + 14 * z], fill="#ffde59")
                    else:
                        dn.polygon([(mitad + z * (a * math.cos(r) - b * math.sin(r)), mitad + z * (a * math.sin(r) + b * math.cos(r))) for a, b in NAVES[m["medio"]]], fill="#ffde59")
                    _pega(im, nave.resize((110, 110), Image.LANCZOS), X, Y)
            capa = np.array(im)
            for q, c in zip(P, cuando):
                if t >= c:
                    X, Y = (round(v * 16) for v in px(q))
                    s = (t - c) % 1.6 / 1.6
                    onda = capa.copy()
                    cv2.circle(onda, (X, Y), round((14 + 62 * s) * 16), OJO, 5, cv2.LINE_AA, 4)
                    cv2.addWeighted(onda, 1 - s, capa, s, 0, capa)
                    k = _salta((t - c) / .35)
                    cv2.circle(capa, (X, Y), round(max(0, 21 * k) * 16), (255, 255, 255), -1, cv2.LINE_AA, 4)
                    cv2.circle(capa, (X, Y), round(max(0, 14 * k) * 16), OJO, -1, cv2.LINE_AA, 4)
            im = Image.fromarray(capa)
            for q, c, foto, l, (lx, ly) in zip(P, cuando, fotos, letras, lugar):
                if t >= c:
                    X, Y = px(q)
                    k = _salta((t - c - .1) / .4)
                    if foto:
                        _pega(im, foto, X, Y - 42 - foto.height * k / 2, k)
                    _pega(im, l, max(l.width / 2 + 20, min(W - l.width / 2 - 20, X + lx)), Y + ly, 1, (t - c - .1) / .3)
            f.stdin.write(im.tobytes())
        f.stdin.close()
        if f.wait(120):
            raise RuntimeError("no pude guardar el mapa")
        tmp.replace(destino)
    finally:
        if f.poll() is None:
            f.kill()
            f.wait()
        tmp.unlink(missing_ok=True)


def poner(cuenta, x):
    """Cambia cada mapa del plan por su clip, y lo dibuja si todavía no existe."""
    for q in x["partes"]:
        for c in q["cortes"]:
            if "mapa" not in c:
                continue
            m = entiende(dict(c["mapa"], dura=c["mapa"].get("dura") or c.get("d") or 4))
            sha = hashlib.sha256(json.dumps(m, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            r = cuenta.originales / f"mapa_{sha[:32]}.mp4"
            if not r.is_file():
                r.parent.mkdir(parents=True, exist_ok=True)
                dibujar(cuenta, m, r)
            c.update(s=sha, a=0, mudo=True, v=1)
            c.pop("z", None)
            with cuenta.db() as con:      # carpeta -1: es de este video, no aparece entre sus fotos y videos
                con.execute("INSERT OR IGNORE INTO medios(sha,tipo,archivo,nombre,tomada,ancho,alto,estado,carpeta,segundos,habla,gps) VALUES(?,'video',?,?,unixepoch(),?,?,'mapa',-1,?,0,1)",
                            (sha, r.name, ("Mapa " + ", ".join(p["nombre"] for p in m["puntos"] if p["nombre"]))[:60], W, H, m["dura"] + COLA))
