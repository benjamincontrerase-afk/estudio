"""Convierte un plan de edición en video. Primero liviano, para decidir; con el visto bueno, en alta y con proyecto de CapCut.

plan: dict(partes=[dict(titulo, guion, cortes=[dict(s=sha, a=segundo, d=peso, v=velocidad, z=[zoom,x,y], mudo)], rotulo=[líneas], alto)], musica=dict(id,desde,vol))
Todo se calcula desde el plan: si cambia la voz, el guion o la canción, los cortes se vuelven a repartir solos.
"""
import hashlib
import functools
import json
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
import time
import wave
from collections import defaultdict
from pathlib import Path

import numpy as np

from . import dichos, edicion, estilo_capcut, gustos, ritmo, video

FPS = 30
A_LA_VEZ = max(1, min(3, (os.cpu_count() or 2) // 2))
LETRAS = Path(__file__).parent / "letras"
PASO = {}      # (cuenta, post) -> lo que está haciendo ahora


def avanza(clave, texto, va=0, de=0):
    """Anota el avance. Con va y de se calcula cuánto falta según lo que ha tardado."""
    x, ya = PASO.get(clave) or {}, time.time()
    ini = x["ini"] if x.get("de") == de and x.get("va", 0) <= va else ya
    PASO[clave] = dict(t=texto, va=va, de=de, ini=ini, total=(ya - ini) / va * de if va >= 2 else None)


def paso(clave):
    x = PASO.get(clave)
    if not x:
        return None
    if not x["total"] or x["total"] < 3:
        return dict(t=x["t"], va=x["va"], de=x["de"], falta=None)
    lleva = time.time() - x["ini"]      # avanza también dentro de un tramo largo
    return dict(t=x["t"], va=round(min(.97, max(lleva / x["total"], x["va"] / x["de"])) * x["de"], 1), de=x["de"], falta=max(5, round((x["total"] - lleva) / 5) * 5))


VOZ_POR_SEGUNDO = 2.55      # palabras: para calcular cuánto dura una parte antes de grabarla


def _corre(args, cwd=None, espera=1800, veces=1):
    """veces: si se queda pegado, se corta y se intenta de nuevo."""
    for k in range(veces):
        try:
            r = subprocess.run([video.exe(), "-nostdin", "-hide_banner", "-v", "error", "-y", *map(str, args)], cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, timeout=espera, creationflags=video.VENTANA)
            break
        except subprocess.TimeoutExpired:
            print(f"ffmpeg se quedó pegado {espera:.0f} s, intento {k + 1} de {veces}: {' '.join(map(str, args))[-300:]}", flush=True)
            if k + 1 == veces:
                raise ValueError("el programa de video se quedó pegado. Toca Rehacer para intentarlo de nuevo") from None
    if r.returncode:
        raise ValueError("ffmpeg: " + r.stderr.decode(errors="replace")[-300:])


def medidas(ruta):
    """(ancho, alto) como se ve, con el giro aplicado."""
    t = subprocess.run([video.exe(), "-hide_banner", "-i", str(ruta)], capture_output=True, timeout=60, creationflags=video.VENTANA).stderr.decode(errors="replace")
    m = re.search(r"Video:.*?, (\d{2,5})x(\d{2,5})", t)
    if not m:
        return 0, 0
    w, h = int(m[1]), int(m[2])
    return (h, w) if re.search(r"rotation of -?(90|270)", t) else (w, h)


def limpio(guion):
    return re.sub(r"\s+", " ", guion.replace("*", "")).strip()


# ---------- voz ----------
def ruta_voz(cuenta, pid, n):
    return cuenta.listos / str(pid) / f"voz{n}.m4a"


def graba(p):
    """Si esta parte espera una voz en off. Las otras usan lo que se dice en el clip, o van sin voz."""
    return bool(p.get("guion")) and p.get("voz", "off") == "off"


def voz_de(cuenta, pid, i, p):
    """El archivo con la voz de esta parte, exista o no; None si va sin voz."""
    if p.get("voz") == "nada":
        return None
    if p.get("voz") == "clip":
        h = p["habla"]
        return cuenta.listos / str(pid) / f"clipvoz_{h['s'][:12]}_{round(h['a'] * 100)}_{round(h['b'] * 100)}.m4a"
    return ruta_voz(cuenta, pid, i)


def sacar_voces(cuenta, pid, plan, rutas):
    """La voz que ya está en el clip: solo se limpia. No se le quita ni un silencio, para que calce con la boca."""
    for i, p in enumerate(plan["partes"]):
        if p.get("voz") != "clip" or (r := voz_de(cuenta, pid, i, p)).is_file():
            continue
        r.parent.mkdir(parents=True, exist_ok=True)
        tmp, h = r.with_suffix(".tmp.m4a"), p["habla"]
        try:
            _corre(["-ss", f"{h['a']:.3f}", "-t", f"{h['b'] - h['a']:.3f}", "-i", rutas[h["s"]].resolve(), "-vn", "-ac", "1", "-af", "highpass=f=80,afftdn=nr=10,acompressor=threshold=-20dB:ratio=2.5:attack=8:release=120,"
                    "loudnorm=I=-16:TP=-1.5:LRA=9,aresample=48000,afade=t=in:d=0.03", "-c:a", "aac", "-b:a", "192k", tmp], espera=180)
            tmp.replace(r)
        finally:
            tmp.unlink(missing_ok=True)


def guardar_voz(cuenta, pid, n, origen):
    """Quita el silencio de los bordes, limpia y empareja el volumen. Devuelve los segundos."""
    destino = ruta_voz(cuenta, pid, n)
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(".tmp.m4a")
    borde = "silenceremove=start_periods=1:start_threshold=-42dB:start_silence=0.08"
    try:
        _corre(["-t", "180", "-i", origen, "-vn", "-ac", "1", "-af", f"highpass=f=80,{borde},areverse,{borde},areverse,afftdn=nr=8,acompressor=threshold=-20dB:ratio=2.5:attack=8:release=120,"
                "loudnorm=I=-16:TP=-1.5:LRA=9,aresample=48000", "-c:a", "aac", "-b:a", "192k", tmp], espera=180)
        s = _segundos(tmp)
        if s < .4:
            raise ValueError("No se escucha voz en esa grabación. Prueba más cerca del micrófono.")
        tmp.replace(destino)
        return s
    finally:
        tmp.unlink(missing_ok=True)


def partir_marcas(cuenta, pid, origen, marcas):
    """La app ya sabe cuándo empezó y terminó cada parte: solo se corta ahí. marcas: [[parte, desde, hasta]]"""
    tmp = cuenta.dir / f"tramo-{pid}.wav"
    try:
        for i, a, b in marcas:
            _corre(["-ss", f"{max(0, a):.2f}", "-t", f"{b - a:.2f}", "-i", origen, "-vn", "-ac", "1", "-ar", "48000", tmp])
            guardar_voz(cuenta, pid, i, tmp)
    finally:
        tmp.unlink(missing_ok=True)
    return len(marcas)


# ---------- voz de corrido: una sola toma para todo el video ----------
HZV = 48000
CUADRO = HZV // FPS      # se corta justo en un cuadro: así las partes quedan pegadas sin hueco ni encime


def _fuerza(x, ms=20):
    """El volumen de cada pedacito, en dB."""
    p = HZV * ms // 1000
    n = len(x) // p
    return 20 * np.log10(np.sqrt((x[:n * p].reshape(n, p).astype(np.float64) ** 2).mean(1)) + 1e-6)


def _habla(x):
    db = _fuerza(x)
    return db > max(-48, np.percentile(db, 95) - 28) if len(db) else np.zeros(0, bool)


def _tramos(si):
    """[(desde, hasta)] de los pedacitos seguidos que son True."""
    b = np.flatnonzero(np.diff(np.r_[False, si, False].astype(np.int8)))
    return list(zip(b[::2], b[1::2]))


def _sin_silencios(x, tope=.7, deja=.25):
    """Una pausa larga queda en medio segundo: se oye como una respiración y no como un corte."""
    p, habla, sal, en = HZV // 50, _habla(x), [], 0
    for a, b in _tramos(~habla):
        if (b - a) * .02 > tope and a and b < len(habla):
            u, v = a * p + int(deja * HZV), b * p - int(deja * HZV)
            sal.append(x[en:u])
            en = v
    sal.append(x[en:])
    k = HZV // 100
    junto = sal[0]
    for y in sal[1:]:      # el empalme cae en silencio y se cruza en una centésima
        if len(junto) > k and len(y) > k:
            r = np.linspace(0, 1, k, dtype=np.float32)
            junto = np.r_[junto[:-k], junto[-k:] * (1 - r) + y[:k] * r, y[k:]]
        else:
            junto = np.r_[junto, y]
    return junto


def _lee_corrida(cuenta, pid):
    with wave.open(str(cuenta.listos / str(pid) / "corrida.wav"), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768


def guardar_corrida(cuenta, pid, plan, origen, cuales):
    """Todo el guion en una sola toma. Se limpia y se nivela entera, y se reparte entre las partes sin quitarle nada: al ponerlas seguidas suena igual que como la grabó."""
    casa = cuenta.listos / str(pid)
    casa.mkdir(parents=True, exist_ok=True)
    tmp, crudo = casa / "corrida.tmp.wav", casa / "corrida.cruda.wav"
    from . import acabado      # aquí para no cruzar las importaciones
    borde = "silenceremove=start_periods=1:start_threshold=-42dB:start_silence=0.08"
    try:
        _corre(["-t", "600", "-i", origen, "-vn", "-ac", "1", "-af", f"highpass=f=80,{borde},areverse,{borde},areverse,afftdn=nr=8,acompressor=threshold=-20dB:ratio=2.5:attack=8:release=120,"
                f"aresample={HZV}", "-c:a", "pcm_f32le", crudo], espera=300)
        acabado.nivelar(crudo, tmp, -16, ("-c:a", "pcm_s16le"), 40)
        with wave.open(str(tmp), "rb") as w:
            x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        if len(x) < HZV * max(1, .5 * len(cuales)) or not _habla(x).any():
            raise ValueError("No se escucha voz en esa grabación. Prueba más cerca del micrófono.")
        x = _sin_silencios(x)
        with wave.open(str(tmp), "wb") as w:
            w.setparams((1, 2, HZV, 0, "NONE", ""))
            w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
        tmp.replace(casa / "corrida.wav")
    finally:
        tmp.unlink(missing_ok=True)
        crudo.unlink(missing_ok=True)
    for i in range(len(plan["partes"])):      # lo que había grabado antes ya no va
        ruta_voz(cuenta, pid, i).unlink(missing_ok=True)
    partir_corrida(cuenta, pid, cuales, _a_ojo(x, [len(limpio(plan["partes"][i].get("borrador") or plan["partes"][i]["guion"]).split()) + 1. for i in cuales]))
    return len(cuales)


def _a_ojo(x, pesos):
    """Dónde termina cada parte, por el largo de los textos y las pausas. Después se afina con las palabras que se escuchan."""
    sal, total = [], len(x) / HZV
    for meta in np.cumsum(pesos)[:-1] / sum(pesos) * total:
        quietos = [(a * .02, b * .02) for a, b in _tramos(~_habla(x)) if b - a >= 6]
        sal.append(max(quietos, key=lambda q: min(q[1] - q[0], 1) * 2 - abs((q[0] + q[1]) / 2 - meta) / max(1.5, total * .08), default=(meta, meta)))
        sal[-1] = sum(sal[-1]) / 2
    return sal


def al_silencio(x, t, radio=.3):
    """El momento más callado cerca de t: cortar una palabra por la mitad se nota."""
    db = np.convolve(_fuerza(x), np.ones(3) / 3, "same")
    a, b = max(0, int((t - radio) / .02)), min(len(db), int((t + radio) / .02) + 1)
    if b - a < 2:
        return t
    lejos = np.abs(np.arange(a, b) * .02 + .01 - t) * 12      # entre dos silencios parecidos, el de más cerca
    return (a + int(np.argmin(np.maximum(db[a:b], -60) + lejos))) * .02 + .01


def partir_corrida(cuenta, pid, cuales, cortes, lista=False):
    """Reparte la toma entre las partes. Devuelve {parte: (desde, hasta)} en segundos de la toma."""
    x, p, casa = _lee_corrida(cuenta, pid), HZV // 50, cuenta.listos / str(pid)
    bordes = [0.] + [max(0., min(len(x) / HZV, c)) for c in cortes] + [len(x) / HZV]
    bordes = np.maximum.accumulate(bordes)
    habla, donde, ficha = _habla(x), {}, {}
    grupos, g = [], [0]
    for k in range(1, len(cuales)):      # las que no están una al lado de la otra llevan algo entre medio: ahí sí se recorta
        if cuales[k] == cuales[k - 1] + 1:
            g.append(k)
        else:
            grupos.append(g)
            g = [k]
    for g in [*grupos, g]:
        u, v = int(bordes[g[0]] * HZV), int(bordes[g[-1] + 1] * HZV)
        si = np.flatnonzero(habla[u // p:max(u // p + 1, v // p)])
        if len(si):
            u, v = max(u, (u // p + int(si[0])) * p - HZV // 12), min(v, (u // p + int(si[-1]) + 1) * p + HZV // 8)
        marcas = [u] + [u + max(0, round((int(bordes[k] * HZV) - u) / CUADRO)) * CUADRO for k in g[1:]] + [v]
        for n, k in enumerate(g):
            a, b = marcas[n], max(marcas[n + 1], marcas[n] + CUADRO * 12)
            if n + 1 < len(g):
                marcas[n + 1] = b
            b = min(b, len(x))
            r = ruta_voz(cuenta, pid, cuales[k])
            crudo, tmp = r.with_suffix(".tmp.wav"), r.with_suffix(".tmp.m4a")
            try:
                with wave.open(str(crudo), "wb") as w:
                    w.setparams((1, 2, HZV, 0, "NONE", ""))
                    w.writeframes((np.clip(x[a:b], -1, 1) * 32767).astype(np.int16).tobytes())
                _corre(["-i", crudo, "-c:a", "aac", "-b:a", "192k", tmp], espera=120)
                tmp.replace(r)
            finally:
                crudo.unlink(missing_ok=True)
                tmp.unlink(missing_ok=True)
            donde[cuales[k]] = (a / HZV, b / HZV)
            ficha[cuales[k]] = dict(n=(b - a) // CUADRO if n + 1 < len(g) else 0, mt=r.stat().st_mtime_ns)
    tmp = casa / "corrida.tmp"
    tmp.write_text(json.dumps(dict(cuales=list(cuales), lista=lista, partes=ficha, en=donde)), "utf-8")
    tmp.replace(casa / "corrida.json")
    return donde


def corrida(cuenta, pid):
    """La ficha de la toma de corrido, o None si no hay o si después se grabó de nuevo alguna parte."""
    try:
        d = json.loads((cuenta.listos / str(pid) / "corrida.json").read_text("utf-8"))
        d["partes"] = {int(i): q for i, q in d["partes"].items()}
        d["bien"] = {i for i, q in d["partes"].items() if (r := ruta_voz(cuenta, pid, i)).is_file() and r.stat().st_mtime_ns == q["mt"]}
        return d
    except (OSError, ValueError, KeyError, TypeError):
        return None


def seguidas(cuenta, pid):
    """{parte: cuadros} de las que pasan a la siguiente sin silencio agregado, porque son la misma toma."""
    d = corrida(cuenta, pid)
    return {i: q["n"] for i, q in d["partes"].items() if q["n"] and {i, i + 1} <= d["bien"]} if d else {}


def juntar_voces(cuenta, pid, cuales, destino):
    """Las partes en un solo wav, con un segundo entre medio. Devuelve {parte: (desde, hasta)}"""
    HZ, sal, donde, t = 16000, [], {}, 0.
    for i in cuales:
        r = subprocess.run([video.exe(), "-v", "error", "-i", str(ruta_voz(cuenta, pid, i)), "-ac", "1", "-ar", str(HZ), "-f", "s16le", "-"], capture_output=True, timeout=120, creationflags=video.VENTANA)
        x = np.frombuffer(r.stdout[:len(r.stdout) // 2 * 2], np.int16)
        donde[i] = (t, t + len(x) / HZ)
        sal += [x, np.zeros(HZ, np.int16)]
        t += len(x) / HZ + 1
    with wave.open(str(destino), "wb") as w:
        w.setparams((1, 2, HZ, 0, "NONE", ""))
        w.writeframes(np.concatenate(sal).tobytes())
    return donde


def _segundos(ruta):
    t = subprocess.run([video.exe(), "-hide_banner", "-i", str(ruta)], capture_output=True, timeout=60, creationflags=video.VENTANA).stderr.decode(errors="replace")
    d = re.search(r"Duration: (\d+):(\d+):([\d.]+)", t)
    return int(d[1]) * 3600 + int(d[2]) * 60 + float(d[3]) if d else 0


# ---------- tiempos ----------
def tiempos(plan, largos, voces, golpes=None, pegadas=None):
    """[(parte, corte, inicio en el clip, velocidad, desde, cuadros)] y [(desde, cuadros, voz)] por parte. Cuadros exactos."""
    salen, partes, t = [], [], 0
    cerca = lambda s, menos, mas: next((g for _, g in sorted((abs(g - s), g) for g in golpes if s - menos <= g <= s + mas)), None) if golpes is not None and len(golpes) else None
    for i, p in enumerate(plan["partes"]):
        habla, fijo = voces.get(i) or 0, all(c.get("fijo") for c in p["cortes"])      # fijo: lo ajustó la persona en la línea del tiempo
        suelta = fijo and not habla and not graba(p)
        dura = habla + .22 if habla else sum(c["d"] for c in p["cortes"]) if suelta else max(float(p.get("min", 0)), len(limpio(p.get("guion", "")).split()) / VOZ_POR_SEGUNDO + .3 if p.get("guion") else sum(c["d"] for c in p["cortes"]))
        g = None if suelta else cerca(t / FPS + dura, 0 if habla else .25, .35)      # la parte termina en un golpe, sin pisar la voz
        n = max(12, round((g - t / FPS if g else dura) * FPS)) if not habla or i not in (pegadas or {}) else pegadas[i]      # la voz sigue de largo: ni un cuadro de más
        pesos = np.array([max(.1, float(c.get("d", 1))) for c in p["cortes"]])
        bordes = [t + round(x * n) for x in np.r_[0, np.cumsum(pesos) / pesos.sum()]]
        for k in range(1, len(bordes) - 1):
            g = None if fijo else cerca(bordes[k] / FPS, .22, .22)
            if g and bordes[k - 1] + 10 <= round(g * FPS) <= bordes[k + 1] - 10:
                bordes[k] = round(g * FPS)
        for c, a, b in zip(p["cortes"], bordes, bordes[1:]):
            q, v, largo = (b - a) / FPS, float(c.get("v") or 1), largos[c["s"]] - .05
            if c.get("sinc") and p.get("voz") == "clip":      # se ve justo cuando lo dice
                salen.append(dict(parte=i, c=c, ini=round(max(0, min(p["habla"]["a"] + (a - t) / FPS, largo - q)), 3), v=1., desde=a, n=b - a))
                continue
            if q * v > largo:      # el clip no alcanza: se ve más lento antes que congelarse
                v = max(.35, largo / q)
            salen.append(dict(parte=i, c=c, ini=round(max(0, min(float(c["a"]), largo - q * v)), 3), v=round(v, 4), desde=a, n=b - a))
        partes.append(dict(desde=t, n=n, voz=habla))
        t += n
    return salen, partes, t


def sin_repetir(cortes, largos, igual=None, sirve=lambda s, a, b: True):
    """Ningún pedazo de un clip se ve dos veces. igual: {sha: clave}, para el mismo video guardado en dos calidades."""
    igual, usado, M = igual or {}, {}, .08
    clave = lambda q: igual.get(q["c"]["s"], q["c"]["s"])
    quieto = lambda q: q["c"].get("sinc") or q["c"].get("fijo")
    dura = lambda q: q["n"] / FPS * q["v"]
    pisa = lambda k, a, b: any(min(b, y) - max(a, x) > .04 for x, y in usado.get(k, []))
    for q in cortes:      # donde se ve hablar, o lo que eligió la persona, no se mueve
        if quieto(q):
            usado.setdefault(clave(q), []).append((q["ini"], q["ini"] + dura(q)))
    i = 0
    while i < len(cortes):
        q, k = cortes[i], clave(cortes[i])
        if quieto(q):
            i += 1
            continue
        j = i + 1      # seguidos del mismo clip, y pegados: es una sola toma que continúa
        while j < len(cortes) and clave(cortes[j]) == k and not quieto(cortes[j]) and cortes[j - 1]["ini"] - .5 < cortes[j]["ini"] < cortes[j - 1]["ini"] + dura(cortes[j - 1]) + .4:
            j += 1
        grupo = cortes[i:j]
        total, largo = sum(dura(g) for g in grupo), largos[q["c"]["s"]] - .05
        if total > largo:
            for g in grupo:
                g["v"] = round(max(.35, g["v"] * largo / total), 4)
            total = sum(dura(g) for g in grupo)
        ini = max(0, min(q["ini"], largo - total))
        if j > i + 1 and not pisa(k, ini, ini + total) and not sirve(q["c"]["s"], ini, ini + total):      # seguida pasaría por un pedazo malo: cada corte por su lado
            j, grupo = i + 1, [q]
            total = dura(q)
            ini = max(0, min(q["ini"], largo - total))
        if pisa(k, ini, ini + total):      # ya se vio: el lugar libre más cercano del mismo clip
            bordes = sorted(usado[k])
            huecos, t = [], 0.
            for a, b in [*bordes, (largo + M, largo + M)]:
                if a - M - t >= total:
                    huecos += [min(max(ini, t), a - M - total), t, a - M - total]
                t = max(t, b + M)
            libres = sorted({round(h, 3) for h in huecos}, key=lambda h: abs(h - ini))
            nuevo = next((h for h in libres if sirve(q["c"]["s"], h, h + total)), None)
            if nuevo is None:      # no queda nada sin usar: la toma de al lado dura más
                for lado in (i - 1, j):
                    if 0 <= lado < len(cortes) and cortes[lado]["parte"] == q["parte"] and not quieto(cortes[lado]) and clave(cortes[lado]) != k:
                        o = cortes[lado]
                        n = sum(g["n"] for g in grupo)
                        fin = o["ini"] + (o["n"] + n) / FPS * o["v"]
                        if fin <= largos[o["c"]["s"]] - .05 and not pisa(clave(o), o["ini"] + dura(o) + .05, fin):
                            o["n"] += n
                            o["desde"] = min(o["desde"], q["desde"])
                            if lado < i:
                                usado[clave(o)] = [(x, max(y, fin)) if abs(x - o["ini"]) < .01 else (x, y) for x, y in usado.get(clave(o), [])]
                            del cortes[i:j]
                            grupo = []
                            break
                if not grupo:
                    continue
            else:
                ini = nuevo
        t = ini
        for g in grupo:
            if abs(t - g["ini"]) > .6 and not g["c"].get("mudo"):      # otro momento: que no se cuele lo que se habla ahí
                g["c"] = dict(g["c"], mudo=True)
            g["ini"] = round(t, 3)
            t += dura(g)
        usado.setdefault(k, []).append((ini, t))
        i = j
    return cortes


@functools.lru_cache(8192)      # el clip nunca cambia: abrir la línea del tiempo no lo mira todo otra vez
def _se_ve(ruta, a, b):
    """Que en ese pedazo haya imagen: ni negro ni tapado."""
    for t in np.linspace(a + .1, max(a + .1, b - .1), max(3, int((b - a) / .6) + 1)):
        r = subprocess.run([video.exe(), "-v", "error", "-ss", f"{max(0, t):.2f}", "-i", str(ruta), "-frames:v", "1", "-vf", "scale=32:32,format=gray", "-f", "rawvideo", "-"], capture_output=True, timeout=60, creationflags=video.VENTANA)
        x = np.frombuffer(r.stdout, np.uint8)
        if len(x) < 1024 or x.mean() < 18 or x.std() < 6:
            return False
    return True


# ---------- texto ----------
def trozos(guion):
    """El guion en pedazos de 2 a 4 palabras, sin partir en las comas."""
    salen = []
    for frase in re.findall(r"[^,.;:!?…]+[,.;:!?…]*", re.sub(r"\s+", " ", guion).strip()):
        ps, hay = re.findall(r"\*[^*]+\*\S*|\S+", frase), []      # lo destacado no se parte
        for w in ps:
            if hay and (len(hay) >= 4 or len(" ".join(hay + [w])) > 24):
                salen.append(" ".join(hay))
                hay = []
            hay.append(w)
        if hay:
            if len(hay) == 1 and len(hay[0]) < 5 and salen and len(ps) > 1:
                salen[-1] += " " + hay[0]
            else:
                salen.append(" ".join(hay))
    return [x.strip().rstrip(".,;:") for x in salen if x.strip(" .,;:")]


def subtitulos(plan, partes):
    """[(texto, desde, hasta, parte)] en segundos, repartidos según lo que demora decirlos."""
    salen = []
    for n, (p, q) in enumerate(zip(plan["partes"], partes)):
        if p.get("dicho") and q["voz"]:      # lo que de verdad se dijo, en su momento
            salen += [(x, q["desde"] / FPS + a, q["desde"] / FPS + min(b, q["voz"]), n, j) for j, (x, a, b) in enumerate(p["dicho"]) if a < q["voz"]]
            continue
        ts = trozos(p.get("guion", ""))
        if not ts or p.get("sin_texto"):
            continue
        pesos = np.array([len(limpio(x)) + 3 for x in ts], float)
        dura = q["voz"] or q["n"] / FPS - .15
        b = q["desde"] / FPS + np.r_[0, np.cumsum(pesos) / pesos.sum()] * dura
        salen += [(x, float(a), float(c), n, None) for x, a, c in zip(ts, b, b[1:])]
    return salen


def lineas(plan, partes):
    """Todo lo que se lee: [{o: como venía, t: como quedó, a, b, y, g: título}]. Los cambios se guardan por texto, así sobreviven a rehacer el video."""
    cambios = plan.get("cambios") or {}
    salen = [dict(o=x, t=x if j is not None else cambios.get(x, x), a=round(a, 2), b=round(b, 2), y=1330, g=False, p=p, j=j) for x, a, b, p, j in subtitulos(plan, partes)]
    for n, (p, q) in enumerate(zip(plan["partes"], partes)):
        a = q["desde"] / FPS
        for i, x in enumerate(p.get("rotulo") or []):
            salen.append(dict(o=x, t=cambios.get(x, x), a=round(a, 2), b=round(min(a + float(p.get("rotulo_dura", 2.6)), a + q["n"] / FPS), 2), y=int(p.get("alto", 430)) + i * 135, g=True, p=n))
    llano = lambda x: re.sub(r"\W", "", x.lower())
    for n, p in enumerate(plan["partes"]):      # si la voz parte leyendo el título, no va dos veces en pantalla
        titulo, dicho = llano("".join(x["t"] for x in salen if x["g"] and x["p"] == n)), ""
        for x in [x for x in salen if not x["g"] and x["p"] == n]:
            dicho += llano(x["t"])
            if not dicho or not titulo.startswith(dicho):
                break
            salen.remove(x)
    return sorted(salen, key=lambda x: (x["a"], not x["g"], x["y"]))


def _hms(s):
    return f"{int(s // 3600)}:{int(s % 3600 // 60):02}:{s % 60:05.2f}"


def _ass(texto, grande, letra):
    """*así* sale en cursiva crema, como en sus videos."""
    limpia = lambda x: x.replace("\\", "").replace("{", "(").replace("}", ")")
    em = 84 if grande else 64      # el mismo tamaño a la vista con cualquier tipografía
    tam = (round(em / letra[2][0]), round(em * 1.2 / letra[2][1]))
    sal = []
    for i, x in enumerate(re.split(r"\*", texto)):
        if x:
            sal.append((f"{{{letra[1]}\\fs{tam[1]}\\c&HBEEEFF&}}" if i % 2 else f"{{{letra[0]}\\fs{tam[0]}\\c&HFFFFFF&}}") + limpia(x))
    return "".join(sal)


def _caption(x, a, b, d, v, letra):
    """Un caption con el estilo de su proyecto de CapCut."""
    q, i = v["acento" if d else "base"], int(d)
    c = q["color"]
    return (f"Dialogue: 0,{_hms(a)},{_hms(b)},C,,0,0,0,,{{\\pos(540,{q['y']})\\blur6{letra[i]}\\fs{round(q['px'] / letra[2][i])}\\fsp{round(q['junto'] * q['px'], 1)}\\c&H{c[5:7]}{c[3:5]}{c[1:3]}&}}"
            + x.replace("\\", "").replace("{", "(").replace("}", ")"))


def escribir_ass(plan, partes, ruta, letra, vista=None):
    L = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 0", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
         "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
         "Style: S,Inter Display,76,&H00FFFFFF,&H00FFFFFF,&H78000000,&H00000000,1,0,0,0,100,100,-1,0,1,3,0,5,90,90,0,1", "Style: C,Inter,84,&H00FFFFFF,&H00FFFFFF,&HB0000000,&HB0000000,1,0,0,0,100,100,-4,0,1,2,3,5,90,90,0,1", "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    linea = lambda a, b, y, x, g=False: L.append(f"Dialogue: 0,{_hms(a)},{_hms(b)},S,,0,0,0,,{{\\pos(540,{y})\\blur5}}{_ass(x, g, letra)}")
    for x in lineas(plan, partes):
        if vista and not x["g"]:
            L += [_caption(*y, vista, letra) for y in estilo_capcut.partir(x["t"], x["a"], x["b"], vista)]
        elif x["t"].strip():
            linea(x["a"], x["b"], x["y"], x["t"], x["g"])
    ruta.write_text("\n".join(L) + "\n", "utf-8")


# ---------- círculos y flechas ----------
def limpia_marcas(xs):
    """[{tipo: circulo|flecha, r: tamaño, s: sha del clip, puntos: [[segundo del clip, x, y]]}]. Van atadas al clip y no al segundo del video: si la voz cambia los tiempos, siguen señalando lo mismo."""
    sal = []
    for m in xs or []:
        ps = sorted([round(max(0., float(e)), 3), round(min(1., max(0., float(x))), 4), round(min(1., max(0., float(y))), 4)] for e, x, y in m["puntos"])
        if not re.fullmatch(r"[0-9a-f]{64}", str(m["s"])) or not 0 < len(ps) <= 40 or not all(np.isfinite(ps).ravel()):
            raise ValueError("No entendí esa marca")
        sal.append(dict(tipo="flecha" if m.get("tipo") == "flecha" else "circulo", r=round(min(.4, max(.04, float(m.get("r") or .12))), 3), s=m["s"], puntos=ps))
    if len(sal) > 12:
        raise ValueError("Son muchas marcas para un video: deja hasta 12")
    return sal


SOLA, ANTES, COLA = 2.5, .15, .6      # segundos que dura una marca de un solo toque, y lo que aparece antes y sigue después de los toques


def marcas_en(plan, cortes):
    """Cuándo y dónde se ve cada marca: [{k, tipo, r, sube, a, b, de: [x, y], a_: [x, y]}] en segundos del video. cortes: [dict(s, ini, v, desde, n)]"""
    sal = []
    for k, m in enumerate(plan.get("marcas") or []):
        ps = m["puntos"]
        es, xs, ys = zip(*ps)
        fin = es[-1] + (SOLA if len(ps) == 1 else COLA)
        donde = lambda e: [round(float(np.interp(e, es, xs)), 4), round(float(np.interp(e, es, ys)), 4)]
        for q in cortes:
            if q["s"] != m["s"]:
                continue
            a, b = max(es[0] - ANTES, q["ini"]), min(fin, q["ini"] + q["n"] / FPS * q["v"])
            if b - a < .1:
                continue
            t = lambda e: round(q["desde"] / FPS + (e - q["ini"]) / q["v"], 3)
            bordes = [a, *(e for e in es if a < e < b), b]
            sal += [dict(k=k, tipo=m["tipo"], r=m["r"], sube=ps[0][2] < .25, a=t(u), b=t(w), de=donde(u), a_=donde(w)) for u, w in zip(bordes, bordes[1:]) if t(w) > t(u)]
    return sal


def _dibujo(m):
    """La forma en el idioma de los subtítulos, en una caja que parte en 0,0, y dónde queda el punto que señala: (trazos, x, y)."""
    R = m["r"] * 1080
    if m["tipo"] == "circulo":
        g, sale = max(7, R * .09), ""
        for r, gira in ((R, 1), (R - g, -1)):      # el de adentro al revés: así queda hueco
            c = r * .5523
            p = [(r, 0), (r, c), (c, r), (0, r), (-c, r), (-r, c), (-r, 0), (-r, -c), (-c, -r), (0, -r), (c, -r), (r, -c), (r, 0)]
            p = [f"{round(x + R)} {round(y * gira + R)}" for x, y in p]
            sale += f"m {p[0]} b {' '.join(p[1:])} "
        return sale.strip(), R, R
    alto, abajo = R * 2, m["sube"]      # la flecha cae desde arriba; muy arriba no cabe, y sube desde abajo
    p = [(.36, 0), (.64, 0), (.64, .55), (1, .55), (.5, 1), (0, .55), (.36, .55)]
    p = [(x * alto * .6, (1 - y if abajo else y) * alto) for x, y in p]
    return "m " + " l ".join(f"{round(x)} {round(y)}" for x, y in p), alto * .3, -24 if abajo else alto + 24


def escribir_marcas(segs, ruta):
    """Suma los círculos y las flechas al archivo de textos."""
    L = []
    for m in segs:
        d, cx, cy = _dibujo(m)
        (x0, y0), (x1, y1) = ((round(x * 1080 - cx, 1), round(y * 1920 - cy, 1)) for x, y in (m["de"], m["a_"]))
        L.append(f"Dialogue: 1,{_hms(m['a'])},{_hms(m['b'])},S,,0,0,0,,{{\\an7\\move({x0},{y0},{x1},{y1})\\1c&H4DD8FF&\\3c&H000000&\\3a&H90&\\bord2\\shad0\\p1}}{d}{{\\p0}}")
    if L:
        with open(ruta, "a", encoding="utf-8") as f:
            f.write("\n".join(L) + "\n")


# ---------- sonido del momento ----------
def callados(cuenta, cortes, todo=False):
    """[True si ese corte va sin su sonido]. Se escucha todo, menos lo que alguien conversa: eso solo entra si la persona lo elige. Con todo=True no se calla nada: el sonido es la gracia del video. cortes: [(sha, desde, segundos, sinc)]"""
    if todo:
        return [bool(c[3]) for c in cortes]
    with cuenta.db() as con:
        habla = {s: con.execute("SELECT habla FROM medios WHERE sha=?", (s,)).fetchone() for s in {c[0] for c in cortes}}
    sale = []
    for s, a, dura, sinc in cortes:
        ps = dichos.leer(cuenta, s, True)
        if ps is None:      # todavía no se escucha: si parece que hablan, espera
            sale.append(bool(sinc or not habla[s] or habla[s][0]))
        else:
            sale.append(bool(sinc or any(a <= y and x <= a + dura for x, y, _ in dichos.frases(ps))))
    return sale


def _nivela(wav, meta=-23.):
    """Cada clip al mismo volumen, sin reventar los golpes ni subir de más lo que casi no suena."""
    with wave.open(str(wav), "rb") as w:
        pars, m = w.getparams(), np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    fuerza = float(np.sqrt(np.mean(m * m))) if len(m) else 0
    if fuerza < 1e-4:
        return
    m = m * min(10 ** (meta / 20) / fuerza, 6.)
    m = np.where(np.abs(m) > .6, np.sign(m) * (.6 + .3 * np.tanh((np.abs(m) - .6) / .3)), m)
    with wave.open(str(wav), "wb") as w:
        w.setparams(pars)
        w.writeframes((m * 32767).astype(np.int16).tobytes())


def _suena(ruta, wav, ini, s, v, silencio):
    """El sonido de un corte, de largo exacto."""
    ent = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono"] if silencio else ["-ss", ini, "-t", f"{s * v + .2:.3f}", "-i", ruta.resolve()]
    _corre([*ent, "-map", "0:a:0", "-af", (f"atempo={max(.5, min(2, v))}," if v != 1 and not silencio else "") + f"aresample=48000,aformat=channel_layouts=mono,highpass=f=90,afade=t=in:d=0.06,apad,atrim=0:{s:.4f},"
            f"afade=t=out:st={max(0, s - .08):.3f}:d=0.08", "-c:a", "pcm_s16le", wav], espera=120)
    if not silencio:
        _nivela(wav)


def con_su_sonido(cuenta, pid, version):
    """A un video ya armado le cambia solo la pista de sonido. La imagen no se toca. Devuelve True si cambió."""
    casa = cuenta.listos / str(pid)
    listo, r = casa / str(version) / "1.mp4", casa / "linea.json"
    if not listo.is_file() or not r.is_file():
        return False
    for viejo in casa.glob("sonido_*"):      # de una vez que se cortó
        shutil.rmtree(viejo, ignore_errors=True)
    x = json.loads(r.read_text("utf-8"))
    cs = x["cortes"]
    quietos = callados(cuenta, [(c["s"], c["a"], c["n"] / FPS * c["v"], c.get("sinc")) for c in cs], not any(c.get("mudo") for c in cs))
    if x.get("callados") == quietos or x["voces"]:
        return False
    with cuenta.db() as con:
        rutas = {s: cuenta.originales / con.execute("SELECT archivo FROM medios WHERE sha=?", (s,)).fetchone()[0] for s in {c["s"] for c in cs}}
    con_audio = {s: q.suffix.lower() in (".mp4", ".mov", ".m4v") and video.info(q)["audio"] for s, q in rutas.items()}
    d = casa / f"sonido_{time.time_ns()}"
    d.mkdir()
    try:
        if any(con_audio[c["s"]] and not k for c, k in zip(cs, quietos)):
            for i, (c, k) in enumerate(zip(cs, quietos)):
                _suena(rutas[c["s"]], d / f"a{i}.wav", c["a"], c["n"] / FPS, c["v"], k or not con_audio[c["s"]])
            (d / "a.txt").write_text("".join(f"file 'a{i}.wav'\n" for i in range(len(cs))), "ascii")
            _corre(["-i", listo.resolve(), "-f", "concat", "-i", "a.txt", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af", "aformat=channel_layouts=stereo", "-t", f"{sum(c['n'] for c in cs) / FPS:.3f}", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "sale.mp4"], cwd=d, espera=120)
            (d / "sale.mp4").replace(listo)      # si justo lo están mirando, Windows no deja: queda para la próxima vuelta
        x["callados"] = quietos
        tmp = r.with_suffix(".tmp")
        tmp.write_text(json.dumps(x), "utf-8")
        tmp.replace(r)
        return True
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------- armar ----------
GUARDADOS = 3 << 30      # cortes ya hechos que se conservan: al cambiar un texto o una toma, el resto no se vuelve a hacer


def _limpia_cortes(casa):
    """Deja los usados hace menos, hasta el tope."""
    xs = sorted(((r.stat().st_mtime, r.stat().st_size, r) for r in casa.glob("*.*")), key=lambda x: -x[0])
    suma = 0
    for t, n, r in xs:
        suma += n
        if suma > GUARDADOS or r.suffix == ".tmp" and time.time() - t > 3600:
            r.unlink(missing_ok=True)


FOTO = 8.      # segundos que puede durar una foto en un reel


def foto_viva(cuenta, m):
    """Una foto como toma: llena la pantalla alrededor de lo importante y se acerca, o se aleja, muy despacio."""
    from PIL import Image, ImageEnhance, ImageFilter
    from . import color
    fx, fy = (.5 if m[k] is None else m[k] for k in ("foco_x", "foco_y"))
    r = cuenta.dir / "fotos_video" / f"{m['sha'][:32]}_{round(fx * 100)}_{round(fy * 100)}_n.mp4"
    if r.is_file():
        return r
    r.parent.mkdir(exist_ok=True)
    j, tmp = r.with_suffix(".jpg"), r.with_suffix(".tmp.mp4")
    try:
        with Image.open(cuenta.originales / m["archivo"]) as i:
            i = color.normal(i)
            w = min(i.width, i.height * 9 / 16)
            h = w * 16 / 9
            x, y = max(0, min(i.width - w, fx * i.width - w / 2)), max(0, min(i.height - h, fy * i.height - h / 2))
            if w >= 900:
                hoja = i.crop(tuple(map(round, (x, y, x + w, y + h)))).resize((2160, 3840), Image.LANCZOS)
            else:      # recortarla para llenar la pantalla la dejaría borrosa: se muestra más ancha, sobre su propio fondo desenfocado
                hoja = i.crop(tuple(map(round, (x, y, x + w, y + h)))).resize((270, 480), Image.BILINEAR).filter(ImageFilter.GaussianBlur(14)).resize((2160, 3840), Image.BICUBIC)
                hoja = ImageEnhance.Brightness(hoja).enhance(.55)
                w = min(i.width, 1000)
                h = min(i.height, w * 16 / 9)
                x, y = max(0, min(i.width - w, fx * i.width - w / 2)), max(0, min(i.height - h, fy * i.height - h / 2))
                foto = i.crop(tuple(map(round, (x, y, x + w, y + h))))
                foto = foto.resize((2160, round(2160 * foto.height / foto.width)), Image.LANCZOS)
                hoja.paste(foto, (0, (3840 - foto.height) // 2))
            hoja.filter(ImageFilter.UnsharpMask(2, 60, 2)).save(j, quality=96, subsampling=0)
        n = round(FOTO * FPS)
        z = f"1+0.09*on/{n}" if int(m["sha"][:2], 16) % 2 else f"1.09-0.09*on/{n}"
        _corre(["-i", j.resolve(), "-vf", f"zoompan=z='{z}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2':d={n}:s=1080x1920:fps={FPS},format=yuv420p", "-frames:v", n, "-c:v", "libx264", "-preset", "fast", "-crf", "12", *edicion.COLOR, tmp], espera=300)
        tmp.replace(r)
    finally:
        j.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)
    return r


def preparar(cuenta, plan):
    """{sha: archivo} de los clips del plan, o un error claro."""
    shas = list(dict.fromkeys([c["s"] for p in plan["partes"] for c in p["cortes"]] + [p["habla"]["s"] for p in plan["partes"] if p.get("voz") == "clip"]))
    with cuenta.db() as con:
        ms = {r["sha"]: r for r in con.execute(f"SELECT sha,tipo,archivo,foco_x,foco_y FROM medios WHERE sha IN ({','.join('?' * len(shas))})", shas)}
    q = {s: r["archivo"] for s, r in ms.items()}
    faltan = [s for s in shas if s not in q or not (cuenta.originales / q[s]).is_file()]
    if faltan:
        raise ValueError(f"Faltan {len(faltan)} de los {len(shas)} clips en el PC. Tráelos de nuevo desde Contenido.")
    with ThreadPoolExecutor(A_LA_VEZ) as grupo:
        return dict(zip(q, grupo.map(lambda s: foto_viva(cuenta, ms[s]) if ms[s]["tipo"] == "foto" else cuenta.originales / q[s], q)))


def calcular(cuenta, pid, plan):
    rutas = preparar(cuenta, plan)
    datos = {s: video.info(r) for s, r in rutas.items()}
    sacar_voces(cuenta, pid, plan, rutas)
    voces = {i: _segundos(r) for i, p in enumerate(plan["partes"]) if (r := voz_de(cuenta, pid, i, p)) and r.is_file()}
    m, golpes, empieza = plan.get("musica") or {}, None, 0
    cancion = ritmo.leer(cuenta, m["id"]) if m.get("id") else None
    if cancion:
        # la de Instagram siempre parte del segundo cero
        empieza, golpes = (0, None if cancion.get("muda") else np.array(cancion["golpes"])) if m.get("ig") else ritmo.desde(cancion, m.get("desde", "inicio"))
    cortes, partes, total = tiempos(plan, {s: d["segundos"] for s, d in datos.items()}, voces, golpes, seguidas(cuenta, pid))
    with cuenta.db() as con:      # el mismo video en baja y en buena calidad es la misma toma
        igual = {r["sha"]: f"{str(r['nombre']).rsplit('.', 1)[0].lower()} {round(r['segundos'] or 0)}" for r in con.execute(f"SELECT sha,nombre,segundos FROM medios WHERE nombre<>'' AND sha IN ({','.join('?' * len(rutas))})", list(rutas))}
    cortes = sin_repetir(cortes, {s: d["segundos"] for s, d in datos.items()}, igual, lambda s, a, b: _se_ve(rutas[s], a, b))
    return dict(rutas=rutas, datos=datos, cancion=cancion, empieza=empieza, cortes=cortes, partes=partes, total=total, voces=voces)


VOLUMEN = dict(bajo=.12, medio=.22, alto=.42)


def mezclar(d, seg, voces, musica=None):
    """El sonido completo en d/mezcla.wav, aparte del video y con todo de largo exacto: juntos, a veces se esperaban el uno al otro para siempre. voces: [(archivo, desde)]; musica: (archivo, desde, volumen)"""
    solo = not voces and not musica      # sin voz ni música el sonido del momento va adelante, ya nivelado clip por clip
    ent, fil, mez, n = ["-f", "concat", "-i", "a.txt"], [f"[0:a]highpass=f=90,volume={1 if solo else .22},aformat=channel_layouts=stereo[amb]"], ["[amb]"], 1
    for k, (r, desde) in enumerate(voces):
        ent += ["-i", r.resolve()]
        fil.append(f"[{n}:a]aresample=48000,adelay={round(desde * 48000)}S:all=1[z{k}]")
        n += 1
    if voces:
        fil.append("".join(f"[z{k}]" for k in range(len(voces))) + f"amix=inputs={len(voces)}:duration=longest:normalize=0,apad=whole_dur={seg:.3f},atrim=0:{seg:.3f},aformat=channel_layouts=stereo" + (",asplit[voz][llave]" if musica else "[voz]"))
        mez.append("[voz]")
    if musica:
        r, desde, vol = musica
        ent += ["-stream_loop", "-1", "-ss", f"{desde:.3f}", "-t", f"{seg + 1:.3f}", "-i", r.resolve()]
        fil.append(f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{seg:.3f},volume={vol * (1.5 if voces else 2.4):.2f},afade=t=out:st={max(0, seg - .8):.2f}:d=0.8[mus]")
        if voces:
            fil.append("[mus][llave]sidechaincompress=threshold=0.03:ratio=6:attack=50:release=380[mus2]")
        mez.append("[mus2]" if voces else "[mus]")
        n += 1
    if not solo:      # un poquito de ruido, que no se oye: nivelar un silencio total da números imposibles y el video no se arma
        ent += ["-f", "lavfi", "-i", f"anoisesrc=a=0.003:c=pink:r=48000:d={seg + 1:.3f}"]
        fil.append(f"[{n}:a]aformat=channel_layouts=stereo[piso]")
        mez.append("[piso]")
    fil.append("".join(mez) + f"amix=inputs={len(mez)}:duration=first:normalize=0" + (",loudnorm=I=-14:TP=-1.5:LRA=11" if musica and not voces else "") + ",aresample=48000[a]")
    _corre([*ent, "-filter_complex", ";".join(fil), "-map", "[a]", "-t", f"{seg:.3f}", "-c:a", "pcm_f32le" if voces else "pcm_s16le", "mezcla0.wav" if voces else "mezcla.wav"], cwd=d, espera=max(120, seg * 4), veces=2)
    if voces:      # una sola ganancia, medida: el nivelador de una pasada subía y bajaba la voz
        from . import acabado
        acabado.nivelar(d / "mezcla0.wav", d / "mezcla.wav", -14, ("-c:a", "pcm_s16le"))


def armar(cuenta, pid, plan, destino, alta=False):
    """Deja el video en destino. Devuelve los tiempos usados. La versión liviana va sin texto: la app lo dibuja encima y así se cambia al instante."""
    x, W, H = calcular(cuenta, pid, plan), *((1080, 1920) if alta else (720, 1280))
    for viejo in destino.parent.glob(f"armando{destino.stem}*"):      # de un armado que se cortó al cerrar la app
        shutil.rmtree(viejo, ignore_errors=True)
    d = destino.parent / f"armando{destino.stem}_{time.time_ns()}"      # nombre propio: la anterior puede seguir tomada un rato
    d.mkdir(parents=True)
    anda = lambda t, va: avanza((cuenta.id, pid), t, va, round(len(x['cortes']) * (2.7 if alta else 1.6), 1))
    try:
        hechos, cual = [], "En alta" if alta else "Armando"

        listos = cuenta.dir / "cortes"      # solo los de la versión liviana
        listos.mkdir(exist_ok=True)

        quietos = callados(cuenta, [(q["c"]["s"], q["ini"], q["n"] / FPS * q["v"], q["c"].get("sinc")) for q in x["cortes"]], not any(q["c"].get("mudo") for q in x["cortes"]))
        x["callados"] = quietos

        def corta(i, q):
            c, dato = q["c"], x["datos"][q["c"]["s"]]
            z, fx, fy = c.get("z") or (1, .5, .5)
            zw, zh = int(W * z / 2) * 2, int(H * z / 2) * 2
            chico = min(medidas(x["rutas"][c["s"]])) < 700
            f = (f"setpts=(PTS-STARTPTS)/{q['v']},fps={FPS},scale={zw}:{zh}:force_original_aspect_ratio=increase:flags={'lanczos' if alta else 'bilinear'},crop={W}:{H}:(iw-{W})*{fx}:(ih-{H})*{fy},setsar=1"
                 + video.a_normal(dato) + (",unsharp=5:5:0.5" if chico else "") + ",eq=saturation=1.05,tpad=stop_mode=clone:stop_duration=1,format=yuv420p")
            silencio = quietos[i] or not dato["audio"]
            clave = hashlib.sha1(repr((x["rutas"][c["s"]].name, q["ini"], q["n"], q["v"], f, bool(silencio), 2)).encode()).hexdigest()
            guardado = [(listos / f"{clave}.mp4", d / f"v{i}.mp4"), (listos / f"{clave}.wav", d / f"a{i}.wav")]
            if not alta and all(a.is_file() for a, _ in guardado):
                try:
                    for a, b in guardado:
                        shutil.copy(a, b)
                        os.utime(a)
                    hechos.append(i)
                    return anda(f"{cual}: {len(hechos)} de {len(x['cortes'])} cortes", len(hechos))
                except OSError:
                    pass
            _corre(["-ss", q["ini"], "-t", f"{q['n'] / FPS * q['v'] + .3:.3f}", "-i", x["rutas"][c["s"]].resolve(), "-map", "0:v:0", "-vf", f, "-frames:v", q["n"], "-an", *edicion.COLOR, "-c:v", "libx264",
                    "-preset", "veryfast", "-crf", "13" if alta else "19", "-r", FPS, d / f"v{i}.mp4"])
            s = q["n"] / FPS
            _suena(x["rutas"][c["s"]], d / f"a{i}.wav", q["ini"], s, q["v"], silencio)
            if not alta:
                for a, b in guardado:
                    shutil.copy(b, a.with_suffix(a.suffix + ".tmp"))
                    a.with_suffix(a.suffix + ".tmp").replace(a)
            hechos.append(i)
            anda(f"{cual}: {len(hechos)} de {len(x['cortes'])} cortes", len(hechos))

        anda(f"{cual}: {len(x['cortes'])} cortes", 0)
        with ThreadPoolExecutor(A_LA_VEZ) as grupo:      # varios a la vez: leer un original en 4K usa un solo núcleo casi todo el rato
            list(grupo.map(corta, range(len(x["cortes"])), x["cortes"]))
        anda("Sumando voz, música y texto", len(x["cortes"]))
        for k in "va":
            (d / f"{k}.txt").write_text("".join(f"file '{k}{i}.{'mp4' if k == 'v' else 'wav'}'\n" for i in range(len(x["cortes"]))), "ascii")
        *letra, propias = gustos.elegidas(cuenta)
        letra.append([x[1] for x in gustos.archivos(cuenta)])
        escribir_ass(plan, x["partes"], d / "texto.ass", letra, estilo_capcut.vista(cuenta))
        x["marcas"] = marcas_en(plan, [dict(s=q["c"]["s"], ini=q["ini"], v=q["v"], desde=q["desde"], n=q["n"]) for q in x["cortes"]])
        escribir_marcas(x["marcas"], d / "texto.ass")
        shutil.copytree(LETRAS, d / "letras")
        for r in propias:
            shutil.copy(r, d / "letras")
        seg = x["total"] / FPS
        suena = x["cancion"] and not x["cancion"].get("muda") and not (alta and (plan["musica"].get("guia") or plan["musica"].get("ig")))      # de guía: calza los cortes, pero se agrega en Instagram
        from . import acabado      # aquí para no cruzar las importaciones
        voces = [(voz_de(cuenta, pid, i, plan["partes"][i]), x["partes"][i]["desde"] / FPS) for i in x["voces"]]
        lista = acabado.voz_lista(cuenta, plan, voces, seg, d)
        mezclar(d, seg, [(lista, 0)] if lista else voces,
                (ritmo.archivo(cuenta, x["cancion"]["id"]), x["empieza"], VOLUMEN.get((plan.get("musica") or {}).get("vol"), .22)) if suena else None)
        _corre(["-f", "concat", "-i", "v.txt", "-i", "mezcla.wav", "-map", "0:v", "-map", "1:a", "-vf", ("ass=texto.ass:fontsdir=letras," if alta else "") + "format=yuv420p", "-t", f"{seg:.3f}", *edicion.COLOR, "-c:v", "libx264",
                "-preset", "medium" if alta else "veryfast", "-crf", "17" if alta else "22", *(["-maxrate", "18M", "-bufsize", "36M"] if alta else ["-maxrate", "5M", "-bufsize", "10M"]),
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "sale.mp4"], cwd=d, espera=max(900, seg * 40) if alta else max(240, seg * 10), veces=2)
        destino.unlink(missing_ok=True)
        (d / "sale.mp4").replace(destino)
        _limpia_cortes(listos)
        return x
    finally:
        shutil.rmtree(d, ignore_errors=True)
        PASO.pop((cuenta.id, pid), None)


# ---------- portada ----------
def tomas(video_, x, prefiere="", n=8):
    """Los mejores momentos para la portada: nítidos y con luz, de tomas distintas. [segundo]"""
    from PIL import Image
    import io
    notas = []
    for q in x["cortes"]:
        for f in (.3, .7):
            t = (q["desde"] + q["n"] * f) / FPS
            r = subprocess.run([video.exe(), "-v", "error", "-ss", f"{t:.2f}", "-i", str(video_), "-frames:v", "1", "-vf", "scale=180:320", "-f", "image2pipe", "-c:v", "png", "-"], capture_output=True, timeout=60, creationflags=video.VENTANA)
            if not r.stdout:
                continue
            g = np.asarray(Image.open(io.BytesIO(r.stdout)).convert("L"), float)
            filo = np.abs(np.diff(g, 2, axis=0))[:, 1:-1].mean() + np.abs(np.diff(g, 2, axis=1))[1:-1].mean()
            luz = g.mean()
            notas.append((filo * min(1, luz / 70) * min(1, (255 - luz) / 60) * (2.5 if q["c"]["s"] == prefiere else 1), round(t, 2), q["c"]["s"], q["desde"]))
    salen, visto = [], defaultdict(int)
    for _, t, s, d in sorted(notas, reverse=True):
        if visto[s] < 2 and all(abs(t - o) > .8 for o in salen):
            visto[s] += 1
            salen.append(t)
    return salen[:n]


def ubica(x, t):
    """El momento t del video, dicho como un punto del clip de origen: sigue siendo el mismo aunque cambien los tiempos."""
    f = max(0, min(x["total"] - 1, int(t * FPS)))
    q = next(q for q in x["cortes"] if q["desde"] <= f < q["desde"] + q["n"])
    return dict(s=q["c"]["s"], e=round(q["ini"] + (f - q["desde"]) / FPS * q["v"], 3), z=q["c"].get("z"))


def cuadro(rutas, datos, u, destino, lado=1080, filtro=""):
    """Ese punto del clip, limpio y en la mejor calidad que haya."""
    W, H = lado, lado * 16 // 9
    z, fx, fy = u.get("z") or (1, .5, .5)
    v = (f"scale={int(W * z / 2) * 2}:{int(H * z / 2) * 2}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H}:(iw-{W})*{fx}:(ih-{H})*{fy},setsar=1" + video.a_normal(datos[u["s"]]) + ",eq=saturation=1.05")
    _corre(["-ss", f"{u['e']:.3f}", "-i", rutas[u["s"]].resolve(), "-map", "0:v:0", "-frames:v", "1", "-vf", v + filtro, "-q:v", "3", destino.resolve()], cwd=destino.parent, espera=120)


def portada(cuenta, plan, rutas, datos, u, destino):
    """El cuadro con el título encima, dentro de lo que se ve en la grilla del perfil."""
    d = destino.parent / "haciendo_portada"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    try:
        *letra, propias = gustos.elegidas(cuenta)
        letra.append([x[1] for x in gustos.archivos(cuenta)])
        rot = next((p for p in plan["partes"] if p.get("rotulo")), None)
        tapa = dict(cambios=plan.get("cambios"), partes=[dict(guion="", rotulo=rot["rotulo"] if rot else [], alto=600, rotulo_dura=9)])
        escribir_ass(tapa, [dict(desde=0, n=9 * FPS, voz=0)], d / "texto.ass", letra)
        shutil.copytree(LETRAS, d / "letras")
        for r in propias:
            shutil.copy(r, d / "letras")
        cuadro(rutas, datos, u, d / "p.jpg", filtro=",setpts=0,ass=texto.ass:fontsdir=letras")
        (d / "p.jpg").replace(destino)
    finally:
        shutil.rmtree(d, ignore_errors=True)
