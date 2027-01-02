"""El acabado de la voz en off: limpia, cálida o con un poco de sala. Se aplica al armar el video, sobre toda la voz junta; la grabación no se toca nunca.

El porqué de cada número está en docs/PROMPT-ACABADO-VOZ.md. Nada aquí cambia el largo ni el momento de una palabra.
"""
import hashlib
import json
import re
import shutil
import subprocess
import threading
import time
import wave

import numpy as np

from . import montaje, video, voz

HZ = 48000
TIPOS = ("natural", "clara", "calida", "espacio")
FUERZA = {1: .6, 2: 1., 3: 1.5}
TECHO = -1.5      # dB: el pico más alto
_uno = threading.Lock()


def limpio(d):
    """Lo que llega de la pantalla, o None si no se entiende."""
    if not isinstance(d, dict) or d.get("t") not in TIPOS:
        return None
    try:
        f = int(d.get("f") or 2)
    except (TypeError, ValueError):
        f = 2
    return dict(t=d["t"], f=f if f in FUERZA else 2)


def _ruta(cuenta):
    return cuenta.dir / "acabado.json"


def de_siempre(cuenta):
    """El que eligió para todos: lo lleva también lo que se grabe después."""
    try:
        return limpio(json.loads(_ruta(cuenta).read_text("utf-8"))) or dict(t="natural", f=2)
    except (OSError, ValueError):
        return dict(t="natural", f=2)


def guardar(cuenta, d):
    tmp = _ruta(cuenta).with_suffix(".tmp")
    tmp.write_text(json.dumps(d), "utf-8")
    tmp.replace(_ruta(cuenta))


def de(cuenta, plan):
    return limpio(plan.get("acabado")) or de_siempre(cuenta)


# ---------- medir ----------
def volumen(ruta):
    """(LUFS, pico en dB). Medido, no adivinado."""
    t = subprocess.run([video.exe(), "-hide_banner", "-nostats", "-i", str(ruta), "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, timeout=300, creationflags=video.VENTANA).stderr.decode(errors="replace")
    i, p = re.findall(r"I:\s+(-?[\d.]+|-inf) LUFS", t), re.findall(r"Peak:\s+(-?[\d.]+|-inf) dBFS", t)
    n = lambda xs: float(xs[-1]) if xs and xs[-1] != "-inf" else -99.
    return n(i), n(p)


def nivelar(entra, sale, meta, mas=(), tope=24.):
    """Una sola ganancia para todo, y un límite suave en los picos. Un nivelador que sube y baja solo levanta las respiraciones y el ruido."""
    i, _ = volumen(entra)
    sube = 0. if i < -60 else min(tope, meta - i)
    montaje._corre(["-i", entra, "-af", f"volume={sube:.2f}dB,alimiter=limit={10 ** (TECHO / 20):.4f}:attack=5:release=60:level=0:latency=1,aresample={HZ}", *mas, sale], espera=300)


def _lee(ruta):
    r = subprocess.run([video.exe(), "-v", "error", "-i", str(ruta), "-ac", "1", "-ar", str(HZ), "-f", "f32le", "-"], capture_output=True, timeout=300, creationflags=video.VENTANA)
    return np.frombuffer(r.stdout[:len(r.stdout) // 4 * 4], np.float32).copy()


def _escribe(x, ruta):
    with wave.open(str(ruta), "wb") as w:
        w.setparams((1, 2, HZ, 0, "NONE", ""))
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())


def tono(x):
    """Qué tan grave es esta voz, en Hz."""
    y = np.interp(np.arange(0, len(x), HZ / voz.HZ), np.arange(len(x)), x).astype(np.float32)
    db = voz._energia(y)
    if not len(db):
        return 130.
    fuerza, hz = voz._tono(y, len(db))
    si = (fuerza > .6) & (db > np.percentile(db, 95) - 20)
    return float(np.clip(np.median(hz[si]), 80, 260)) if si.sum() > 20 else 130.


# ---------- lo que el programa de video no hace con cuidado ----------
N, SALTO = 1024, 256


def _por_cuadros(x, cambia):
    """Transforma la voz de a pedacitos que se encabalgan, y la devuelve del mismo largo exacto."""
    v = np.hanning(N + 1)[:-1].astype(np.float32)
    y = np.pad(x, (N, N + SALTO))
    n = (len(y) - N) // SALTO + 1
    f = np.fft.rfft(np.lib.stride_tricks.sliding_window_view(y, N)[::SALTO][:n] * v, axis=1)
    f = np.fft.irfft(f * cambia(f), N, axis=1).astype(np.float32) * v
    sal, peso = np.zeros(len(y), np.float32), np.zeros(len(y), np.float32)
    for i in range(n):
        sal[i * SALTO:i * SALTO + N] += f[i]
        peso[i * SALTO:i * SALTO + N] += v * v
    return (sal / np.maximum(peso, 1e-3))[N:N + len(x)]


def _suave(g, sube, baja):
    """Que una ganancia no salte: entra en unos cuadros y sale en otros."""
    y, a = np.empty_like(g), g[0] if len(g) else 0
    for i, x in enumerate(g):
        a += (x - a) * (sube if x < a else baja)
        y[i] = a
    return y


def eses_y_pausas(x, eses, pausas):
    """Baja las eses que sobresalen, solo en su zona, y el ruido de la pieza entre frases. eses y pausas: cuántos dB como mucho."""
    hz = np.fft.rfftfreq(N, 1 / HZ)
    zona = np.clip((hz - 3800) / 1200, 0, 1) * np.clip((12500 - hz) / 1500, 0, 1)

    def cambia(f):
        p = np.abs(f) ** 2
        db = lambda y: 10 * np.log10(y + 1e-9)
        todo, alto = db(p.sum(1)), db(p[:, (hz > 4500) & (hz < 11000)].sum(1))
        habla = todo > np.percentile(todo, 95) - 26
        tope = np.percentile(alto[habla], 70) + 1 if habla.any() else 99
        baja = -np.clip((alto - tope) * .75, 0, eses) * habla
        suelo = min(np.percentile(todo, 6), np.percentile(todo, 95) - 27)      # el ruido de la pieza, cuando nadie habla
        quieto = -np.clip((suelo + 12 - todo) / 6, 0, 1) * pausas
        return 10 ** ((_suave(baja, .6, .35)[:, None] * zona + _suave(quieto, .05, .5)[:, None]) / 20)
    return _por_cuadros(x, cambia)


def sala(x, nivel):
    """Una pieza chica y bien tratada, muy por debajo de la voz: reflejos cortos y una cola de 0,3 segundos, sin graves ni agudos."""
    azar, largo = np.random.default_rng(7), int(.34 * HZ)
    t = np.arange(largo) / HZ
    r = azar.standard_normal(largo) * np.exp(-6.9 * t / .3) * (t > .012) * .25
    for ms, g in ((9, .8), (14, -.62), (19, .55), (26, -.44), (33, .36), (43, -.28)):
        r[int(ms * HZ / 1000)] += g * 6
    n = 1 << int(np.ceil(np.log2(len(x) + largo)))
    hz = np.fft.rfftfreq(n, 1 / HZ)
    banda = 1 / np.sqrt((1 + (300 / np.maximum(hz, 1)) ** 4) * (1 + (hz / 5000) ** 4))
    moja = np.fft.irfft(np.fft.rfft(x, n) * np.fft.rfft(r, n) * banda, n)[:len(x)]
    fuerza = lambda y: np.sqrt(np.mean(y * y)) + 1e-9
    return (x + moja * fuerza(x) / fuerza(moja) * 10 ** (nivel / 20)).astype(np.float32)


# ---------- aplicar ----------
def _receta(t, k, hz):
    """(filtros, eses, pausas, calidez, sala). k: cuánto se nota."""
    corte = np.clip(hz * .65, 60, 120)
    graves = f"highpass=f={corte:.0f}:p=2"
    eq = lambda f, g, q: f"equalizer=f={f:.0f}:t=q:w={q}:g={g * k:.2f}"
    comp = lambda razon, umbral: f"acompressor=threshold={umbral}dB:ratio={1 + (razon - 1) * min(k, 1.3):.2f}:attack=12:release=140:knee=6:detection=rms"
    aire = lambda g: f"highshelf=f=9000:t=q:w=.7:g={g * k:.2f}"
    if t == "calida":
        return [graves, eq(hz * 1.35, 2.2, .9), eq(380, -2, 1.1), eq(2800, 1.3, .9), comp(2.6, -22)], 4 + 1.5 * k, 8 + 1.5 * k, .05 * k, None
    if t == "espacio":
        return [graves, eq(300, -2, 1), eq(3200, 1.5, .8), aire(1), comp(2, -21)], 4 + 1.5 * k, 5.5 + 1.2 * k, 0, -23 + 5 * (k - 1)
    return [graves, eq(300, -2.6, 1), eq(3200, 2.3, .8), aire(1.5), comp(2.1, -21)], 5 + 1.5 * k, 6 + 1.2 * k, 0, None


def aplicar(entra, sale, d):
    """De un wav a otro del mismo largo y el mismo volumen."""
    x = _lee(entra)
    filtros, eses, pausas, calidez, moja = _receta(d["t"], FUERZA[d["f"]], tono(x))
    a, b = sale.with_suffix(".a.wav"), sale.with_suffix(".b.wav")
    try:
        montaje._corre(["-i", entra, "-af", ",".join(filtros), "-ac", "1", "-ar", HZ, "-c:a", "pcm_f32le", a], espera=300)
        y = _lee(a)[:len(x)]
        y = np.pad(y, (0, len(x) - len(y)))
        y = eses_y_pausas(y, eses, pausas)
        if calidez:      # armónicos pares, bajo el 1 %: se siente como cuerpo, no como distorsión
            graves = np.convolve(y, np.ones(9, np.float32) / 9, "same")
            y = y + calidez * (graves * graves - np.mean(graves * graves))
        if moja is not None:
            y = sala(y, moja)
        pico = float(np.abs(y).max()) if len(y) else 0
        _escribe(y * min(1, .98 / max(pico, 1e-6)), b)
        nivelar(b, sale, volumen(entra)[0], ("-c:a", "pcm_s16le"))
    finally:
        a.unlink(missing_ok=True)
        b.unlink(missing_ok=True)


def pista(voces, seg, sale):
    """Todas las voces del video en una sola pista, cada una en su lugar. voces: [(archivo, desde)]"""
    ent, fil = [], []
    for k, (r, desde) in enumerate(voces):
        ent += ["-i", r.resolve()]
        fil.append(f"[{k}:a]aresample={HZ},aformat=channel_layouts=mono,adelay={round(desde * HZ)}S:all=1[z{k}]")
    fil.append("".join(f"[z{k}]" for k in range(len(voces))) + f"amix=inputs={len(voces)}:duration=longest:normalize=0,apad=whole_dur={seg:.4f},atrim=0:{seg:.4f}[v]")
    montaje._corre([*ent, "-filter_complex", ";".join(fil), "-map", "[v]", "-c:a", "pcm_s16le", sale], espera=300)


def voz_lista(cuenta, plan, voces, seg, carpeta):
    """La voz entera con su acabado, o None si va natural."""
    d = de(cuenta, plan)
    if d["t"] == "natural" or not voces:
        return None
    base, sale = carpeta / "voz_base.wav", carpeta / "voz_lista.wav"
    pista(voces, seg, base)
    aplicar(base, sale, d)
    return sale


# ---------- escuchar antes de decidir ----------
def _partes(cuenta, pid, plan):
    """[(archivo, desde)] y el largo, tal como están en el video armado."""
    try:
        d = json.loads((cuenta.listos / str(pid) / "linea.json").read_text("utf-8"))
        ns = d["partes"]
    except (OSError, ValueError, KeyError):
        raise ValueError("El video todavía se está armando. Prueba en un momento.")
    sal, t = [], 0
    for i, (p, n) in enumerate(zip(plan["partes"], ns)):
        r = montaje.voz_de(cuenta, pid, i, p)
        if r and r.is_file():
            sal.append((r, t / montaje.FPS))
        t += n
    if not sal:
        raise ValueError("Este video todavía no tiene tu voz")
    return sal, t / montaje.FPS


def muestra(cuenta, pid, plan, d):
    """La voz de este video con ese acabado, para compararla. Queda guardada mientras la voz no cambie."""
    voces, seg = _partes(cuenta, pid, plan)
    casa = cuenta.listos / str(pid) / "acabado"
    clave = hashlib.sha1(json.dumps([[r.name, r.stat().st_mtime_ns, t] for r, t in voces] + [seg, 1]).encode()).hexdigest()[:12]
    sale = casa / f"{clave}_{d['t']}_{d['f']}.m4a"
    with _uno:
        if not sale.is_file():
            casa.mkdir(parents=True, exist_ok=True)
            for viejo in casa.iterdir():
                if not viejo.name.startswith(clave):
                    viejo.unlink(missing_ok=True) if viejo.is_file() else shutil.rmtree(viejo, ignore_errors=True)
            base, listo, tmp = casa / f"{clave}.wav", casa / f"{clave}.lista.wav", casa / f"{clave}.{time.time_ns()}.tmp.m4a"
            try:
                if not base.is_file():
                    pista(voces, seg, base)
                if d["t"] != "natural":
                    aplicar(base, listo, d)
                montaje._corre(["-i", listo if d["t"] != "natural" else base, "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", tmp], espera=120)
                tmp.replace(sale)
            finally:
                listo.unlink(missing_ok=True)
                tmp.unlink(missing_ok=True)
    return sale
