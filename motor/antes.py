"""Antes de bajar un álbum: mira la miniatura de cada archivo y elige la mejor versión de lo que es igual. Lo demás se queda en iCloud.

Ante la duda, baja: si Apple no entrega miniatura o fecha de algo, eso no se descarta.
"""
import json
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from . import ingesta

TOPE = 6 * 1024 ** 2


def _mira(c, abrir, de_apple):
    try:
        if not c.get("mini") or not c.get("fecha") or not de_apple(c["mini"]):
            return None
        with abrir(urllib.request.Request(c["mini"], headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
            g = cv2.imdecode(np.frombuffer(r.read(TOPE), np.uint8), cv2.IMREAD_GRAYSCALE)
        if g is None or min(g.shape) < 60:
            return None
        k = 512 / max(g.shape)
        g = cv2.resize(g, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
        d = cv2.Laplacian(g, cv2.CV_32F)
        quemado = float(((g > 250) | (g < 5)).mean())
        return dict(h=ingesta.huella(g), n=round(float(np.sqrt(cv2.boxFilter(d * d, -1, (64, 64)).max())) * (1 - min(.6, quemado)), 1))
    except Exception:      # sin miniatura no se compara, y se baja igual
        return None


def _iguales(a, b):
    """a y b son seguidas en el tiempo."""
    t, d = b["fecha"] - a["fecha"], (int(a["v"]["h"], 16) ^ int(b["v"]["h"], 16)).bit_count()
    if a["video"] != b["video"]:
        return False
    if a["video"]:      # otra toma no es lo mismo: solo la repetida, o la misma guardada dos veces
        return t <= 120 and d <= 30 and abs((a["dura"] or 0) - (b["dura"] or 0)) <= 3
    return bool(a["rafaga"] and a["rafaga"] == b["rafaga"]) or t <= 4 and d <= 110 or t <= 30 and d <= 85 or t <= 600 and d <= 55


def _cuantas(n):
    return 1 if n <= 4 else 2 if n <= 15 else 3


def elegir(cuenta, cosas, ya, clave, abrir, de_apple, avisa=lambda *a: None):
    """{clave: clave de la que se queda en su lugar} de lo que no vale la pena bajar. ya: {clave: estado} de lo conocido."""
    memoria = cuenta.dir / "antes.json"
    try:
        sabe = json.loads(memoria.read_text("utf-8"))
    except (OSError, ValueError):
        sabe = {}
    nuevas = [c for c in cosas if clave(c) not in sabe]
    if nuevas:
        with ThreadPoolExecutor(8) as g:
            for c, v in zip(nuevas, g.map(lambda c: _mira(c, abrir, de_apple), nuevas)):
                if v:
                    sabe[clave(c)] = v
        memoria.write_text(json.dumps(sabe), "utf-8")
    xs = sorted((c | dict(k=clave(c), v=sabe[clave(c)]) for c in cosas if clave(c) in sabe and c.get("fecha")), key=lambda c: (c["video"], c["fecha"]))
    grupos = []
    for c in xs:
        # se compara con la anterior y con la primera: así una caminata larga no termina siendo "todo igual"
        if grupos and _iguales(grupos[-1][-1], c) and (c["rafaga"] or c["fecha"] - grupos[-1][0]["fecha"] <= 900):
            grupos[-1].append(c)
        else:
            grupos.append([c])
    fuera = {}
    for g in grupos:
        if len(g) < 2:
            continue
        n, t = max(c["v"]["n"] for c in g) or 1, max(c["tam"] for c in g) or 1      # la misma escena pesa más cuando tiene más detalle
        nota = lambda c: c["v"]["n"] / n + .5 * c["tam"] / t + (1 if c["favorita"] else 0) + (.3 * (c["dura"] or 0) / 10 if c["video"] else 0)
        tengo = [c for c in g if ya.get(c["k"], "subiendo") not in ("subiendo", "igual", "no_esta", "error")]
        if any(ya.get(c["k"]) == "pedido" for c in g):
            tengo = [c for c in tengo if ya[c["k"]] != "pedido"]
        quedan = tengo + sorted((c for c in g if c not in tengo), key=nota, reverse=True)[:max(0, _cuantas(len(g)) - len(tengo))]
        for c in g:
            if c not in quedan and ya.get(c["k"]) != "pedido":
                fuera[c["k"]] = quedan[0]["k"]
    return fuera
