"""Reconoce si en el video alguien habla y dónde están las pausas, para cortar sin comerse palabras."""
import subprocess

import numpy as np

from . import video

HZ = 16000
PASO = .02
HOP = int(HZ * PASO)


def sonido(ruta, segundos=900):
    r = subprocess.run([video.exe(), "-v", "error", "-t", str(segundos), "-i", str(ruta), "-vn", "-ac", "1", "-ar", str(HZ),
                        "-f", "s16le", "-"], capture_output=True, timeout=600, creationflags=video.VENTANA)
    return np.frombuffer(r.stdout[:len(r.stdout) // 2 * 2], np.int16).astype(np.float32) / 32768


def _energia(x):
    """dB por cada 20 ms, en la banda de la voz."""
    n = len(x) // HOP
    if n < 10:
        return np.zeros(0)
    v = np.lib.stride_tricks.sliding_window_view(np.pad(x[:n * HOP], (HOP // 2, HOP // 2)), 2 * HOP)[::HOP][:n]
    f = np.abs(np.fft.rfft(v * np.hanning(2 * HOP), axis=1)) ** 2
    hz = np.fft.rfftfreq(2 * HOP, 1 / HZ)
    db = 10 * np.log10(f[:, (hz > 120) & (hz < 4000)].sum(1) + 1e-6)
    return np.maximum(db, np.percentile(db, 95) - 40)      # un silencio perfecto no debe pesar más que la voz


def _tono(x, n):
    """(fuerza, frecuencia) del tono en cada paso: la voz tiene tono, y ese tono se mueve."""
    v = np.lib.stride_tricks.sliding_window_view(np.pad(x[:n * HOP], (0, 640)), 640)[::HOP][:n]
    fuerza, hz = np.zeros(n), np.zeros(n)
    for i in range(0, n, 2000):
        t = v[i:i + 2000] - v[i:i + 2000].mean(1, keepdims=True)
        e = np.fft.irfft(np.abs(np.fft.rfft(t, 2048, axis=1)) ** 2, axis=1)
        e = e / (e[:, :1] + 1e-9) / (1 - np.arange(e.shape[1]) / 640).clip(.3, 1)
        k = e[:, 45:210].argmax(1) + 45        # 76 a 355 Hz
        fuerza[i:i + 2000], hz[i:i + 2000] = e[np.arange(len(k)), k], HZ / k
    return fuerza, hz


def hay_habla(x):
    db = _energia(x)
    if not len(db) or db.max() < -25:
        return False
    alto = np.percentile(db, 95)
    activo = db > max(alto - 28, np.percentile(db, 5) + 6)
    if activo.sum() * PASO < 1.5:
        return False
    fuerza, hz = _tono(x, len(db))
    con_tono = activo & (fuerza > .5)
    parte = con_tono.sum() / activo.sum()
    # Sílabas: subidas y bajadas de volumen, unas 2 a 7 por segundo.
    s = np.convolve(db, np.ones(4) / 4, "same")
    m = np.abs(np.fft.rfft((s - s.mean()) * np.hanning(len(s)))) ** 2
    f = np.fft.rfftfreq(len(s), PASO)
    silabas = m[(f >= 1.5) & (f <= 8)].sum() / (m[(f >= .3) & (f <= 20)].sum() + 1e-9)
    # El tono de la voz se desliza de a poco; una nota musical se queda fija y salta.
    a, b = hz[:-1], hz[1:]
    juntos = con_tono[:-1] & con_tono[1:]
    d = np.abs(12 * np.log2(b[juntos] / a[juntos])) if juntos.sum() > 20 else np.zeros(1)
    desliza = ((d > .08) & (d < 2.5)).mean()
    return bool(.22 < parte < .99 and silabas > .3 and desliza > .4 and s[activo].std() > 2.2)


def frases(x, corte=.45):
    """[(inicio, fin)] en segundos de lo que se dice, sin las pausas de más de `corte` segundos."""
    largo, db = len(x) / HZ, _energia(x)
    if not len(db):
        return [(0., largo)]
    alto, piso = np.percentile(db, 95), np.percentile(db, 8)
    if alto - piso < 12:           # mucho ruido de fondo: mejor no cortar que cortar mal
        return [(0., largo)]
    activo = np.convolve(db > piso + max(5, .2 * (alto - piso)), np.ones(3), "same") >= 2
    orillas = np.flatnonzero(np.diff(np.r_[0, activo.astype(int), 0]))
    tramos = [(a * PASO, b * PASO) for a, b in zip(orillas[::2], orillas[1::2])]
    antes, despues = .2, .24      # las consonantes suaves del borde casi no se ven en el volumen
    juntas = []
    for a, b in tramos:
        a, b = max(0, a - antes), min(largo, b + despues)
        if juntas and a - juntas[-1][1] < max(.05, corte - antes - despues):
            juntas[-1][1] = b
        else:
            juntas.append([a, b])
    return [(a, b) for a, b in juntas if b - a > .5] or [(0., largo)]


def recortar(trozos, maximo):
    """Lo que cabe en `maximo` segundos, terminando siempre en una pausa."""
    salen, suma = [], 0
    for a, b in trozos:
        if salen and suma + b - a > maximo:
            break
        salen.append((a, min(b, a + maximo)))
        suma += salen[-1][1] - a
    return salen
