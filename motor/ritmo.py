"""Encuentra los golpes de una canción y calza los cortes con ellos. Sin IA: solo mide el sonido."""
import hashlib
import json
import subprocess

import numpy as np

from . import video

HZ, HOP, N = 22050, 256, 1024
PASO = HOP / HZ
AUDIOS = {".mp3", ".m4a", ".aac", ".wav", ".mp4", ".mov", ".m4v", ".ogg", ".opus"}


def _fuerza(x):
    """Cuánto aparece de golpe en cada instante: ahí están las percusiones y los acentos."""
    x = np.pad(x, (N // 2, N // 2))
    n = 1 + (len(x) - N) // HOP
    ventana, bandas = np.hanning(N), np.unique(np.geomspace(2, N // 2, 41).astype(int))
    antes, f = None, np.zeros(n)
    for i in range(0, n, 4000):
        v = np.lib.stride_tricks.sliding_window_view(x[i * HOP:(min(n, i + 4000) - 1) * HOP + N], N)[::HOP]
        e = np.log1p(200 * np.add.reduceat(np.abs(np.fft.rfft(v * ventana, axis=1)), bandas[:-1], axis=1) / N)
        e = np.vstack([e[:1] if antes is None else antes, e])
        f[i:i + len(v)] = np.maximum(0, np.diff(e, axis=0)).sum(1)
        antes = e[-1:]
    media = np.convolve(f, np.ones(87) / 87, "same")
    f = np.maximum(0, f - media)
    return f / (f.std() + 1e-9)


def golpes(x):
    """(segundos de cada pulso, fuerza de cada uno). Vacío si no hay un ritmo claro."""
    f = _fuerza(x)
    if len(f) < 4 / PASO or not f.any():
        return np.zeros(0), np.zeros(0)
    suave = np.convolve(f, np.hanning(9) / np.hanning(9).sum(), "same")
    s = suave - suave.mean()
    ac = np.fft.irfft(np.abs(np.fft.rfft(s, 2 * len(s))) ** 2)[:len(s)]
    ac /= ac[0] + 1e-9
    k = np.arange(int(60 / 190 / PASO), int(60 / 62 / PASO) + 1)
    k = k[k * 2 < len(ac)]
    # el pulso verdadero también se repite al doble; y la gente suele marcarlo cerca de 115 por minuto
    nota = (ac[k] + .5 * ac[2 * k]) * np.exp(-.5 * (np.log2(60 / (k * PASO) / 115) / .6) ** 2)
    if ac[k].max() < .08:
        return np.zeros(0), np.zeros(0)
    j = int(nota.argmax())
    periodo = float(k[j])
    if 0 < j < len(k) - 1:      # entre dos pasos: afina el pulso para no desfasarse en canciones largas
        a, b, c = nota[j - 1:j + 2]
        periodo += .5 * (a - c) / (a - 2 * b + c + 1e-12)
    # camino que mejor calza con los acentos sin alejarse del pulso
    mejor, viene = suave.copy(), np.full(len(suave), -1)
    pasos = np.arange(-int(2 * periodo), -int(periodo / 2) + 1)
    costo = -100 * np.log(-pasos / periodo) ** 2
    for i in range(-pasos[0], len(suave)):
        c = mejor[i + pasos] + costo
        m = int(c.argmax())
        mejor[i], viene[i] = suave[i] + c[m], i + pasos[m]
    cola = int(2 * periodo)
    i, camino = len(mejor) - cola + int(mejor[-cola:].argmax()), []
    while i >= 0:
        camino.append(i)
        i = viene[i]
    p = np.array(camino[::-1])
    finos = np.array([max(0, i - 3) + int(f[max(0, i - 3):i + 4].argmax()) for i in p])
    return finos * PASO, np.array([suave[max(0, i - 2):i + 3].max() for i in p])


def sonido(ruta):
    r = subprocess.run([video.exe(), "-v", "error", "-t", "420", "-i", str(ruta), "-vn", "-ac", "1", "-ar", str(HZ), "-f", "s16le", "-"],
                       capture_output=True, timeout=300, creationflags=video.VENTANA)
    return np.frombuffer(r.stdout[:len(r.stdout) // 2 * 2], np.int16).astype(np.float32) / 32768


# ---------- canciones de la cuenta ----------
def _carpeta(cuenta):
    d = cuenta.dir / "musica"
    d.mkdir(exist_ok=True)
    return d


def lista(cuenta):
    salen = []
    for r in _carpeta(cuenta).glob("*.json"):
        try:
            d = json.loads(r.read_text("utf-8"))
            salen.append({k: d[k] for k in ("id", "nombre", "segundos", "pulso", "fecha")} | dict(credito=d.get("credito", ""), ig=d.get("ig", ""), muda=d.get("muda", False), inicio=d["golpes"][0], fuerte=d["golpes"][d["fuerte"]]))
        except (OSError, ValueError, KeyError):
            pass
    return sorted(salen, key=lambda d: -d["fecha"])


def leer(cuenta, id_):
    if not str(id_).isalnum():
        return None
    try:
        return json.loads((_carpeta(cuenta) / f"{id_}.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None


def archivo(cuenta, id_):
    return _carpeta(cuenta) / f"{id_}.m4a"


def agregar(cuenta, ruta, nombre, credito=""):
    """Guarda la canción, o la música de un video, y mide su ritmo."""
    import time
    x = sonido(ruta)
    if len(x) < 5 * HZ or np.abs(x).max() < .003:
        raise ValueError("Ese archivo no trae música, o dura menos de 5 segundos")
    t, fuerza = golpes(x)
    if len(t) < 8:
        raise ValueError("No encontré un ritmo claro en esa canción")
    id_ = hashlib.sha256(x[:HZ * 60].tobytes()).hexdigest()[:20]
    r = subprocess.run([video.exe(), "-v", "error", "-y", "-t", "420", "-i", str(ruta), "-vn", "-ac", "2", "-ar", "48000", "-c:a", "aac", "-b:a", "192k",
                        str(archivo(cuenta, id_))], capture_output=True, timeout=300, creationflags=video.VENTANA)
    if r.returncode:
        raise ValueError("No pude leer ese audio")
    # la parte más fuerte: los 15 segundos con más energía que dejen canción por delante
    ancho = max(4, int(15 / np.median(np.diff(t))))
    e = np.array([np.sqrt(np.mean(x[int(a * HZ):int((a + .5) * HZ)] ** 2)) if int(a * HZ) < len(x) else 0 for a in t])
    m = np.convolve(e, np.ones(ancho) / ancho, "valid") if len(e) > ancho else np.zeros(1)
    d = dict(id=id_, nombre=nombre[:80], credito=credito, segundos=round(len(x) / HZ, 1), pulso=round(60 / float(np.median(np.diff(t)))), fecha=time.time(),
             golpes=[round(float(a), 3) for a in t], fuerte=int(m.argmax()))
    (_carpeta(cuenta) / f"{id_}.json").write_text(json.dumps(d), "utf-8")
    return d


def anotar(cuenta, d):
    (_carpeta(cuenta) / f"{d['id']}.json").write_text(json.dumps(d), "utf-8")


def quitar(cuenta, id_):
    if str(id_).isalnum():
        for fin in ("json", "m4a"):
            (_carpeta(cuenta) / f"{id_}.{fin}").unlink(missing_ok=True)


def desde(d, parte):
    """(segundo de la canción donde parte el reel, golpes contados desde ahí)"""
    k = d["fuerte"] if parte == "fuerte" else 0
    return d["golpes"][k], np.array(d["golpes"][k:]) - d["golpes"][k]


# ---------- calzar ----------
def _cerca(g, t):
    return float(g[np.abs(g - t).argmin()])


def calzar_visual(partes, g, info):
    """Alarga o acorta cada toma para que el cambio caiga justo en un golpe. partes: [(archivo, inicio, segundos, lista)]"""
    salen, t = [], 0.
    for i, (o, ini, dura, lista_) in enumerate(partes):
        cabe = info(o)["segundos"] - ini - .04
        meta = _cerca(g, t + dura)
        if meta - t < .45 or meta - t > cabe:
            otros = g[(g - t >= .45) & (g - t <= cabe)]
            meta = _cerca(otros, t + dura) if len(otros) else t + min(dura, cabe)
        salen.append((o, ini, meta - t, lista_))
        t = meta
    return salen


def calzar_voz(trozos, g, fin, parte=0., fps=30, estira=.3, recorta=.12):
    """Mueve el final de cada frase dentro de la pausa que la sigue. Nunca entra en lo que se dice. Cuadros exactos."""
    salen, t = [], round(parte * fps)
    for i, (a, b) in enumerate(trozos):
        libre = (trozos[i + 1][0] if i + 1 < len(trozos) else fin) - b
        meta = round(_cerca(g, (t + b - a) / fps) * fps)
        mueve = meta - (t + b - a)
        if -recorta * fps <= mueve <= min(estira * fps, libre):
            b += mueve
        salen.append((a, b))
        t += b - a
    return salen


def calzar_linea(linea, g, estira=.35):
    """Edición con tramos elegidos: cada final se alarga dentro del silencio que lo sigue hasta el golpe. linea: [(a, b, libre)]"""
    salen, t = [], 0.
    for a, b, libre in linea:
        mueve = _cerca(g, t + b - a) - (t + b - a)
        if -.1 <= mueve <= min(estira, libre) and b - a + mueve > .4:
            b += mueve
        salen.append((a, b))
        t += b - a
    return salen


def en_golpe(cortes, g, tolera=.07):
    return sum(abs(_cerca(g, c) - c) <= tolera for c in cortes)
