"""Escribe lo que se dice en la voz en off, palabra por palabra y con su momento. Todo en este PC, gratis: whisper.cpp y su modelo turbo."""
import difflib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
import urllib.request
import zipfile

from . import base, video, voz

CASA = base.CUENTAS / "_oido"
LANZAMIENTOS = "https://api.github.com/repos/ggml-org/whisper.cpp/releases?per_page=10"
MODELO = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin"
PESO = 574_000_000
BAJANDO = {}
_uno = threading.Lock()


def programa():
    otro = os.environ.get("ESTUDIO_OIDO")      # para probar fuera de Windows
    return otro or next((str(r) for r in CASA.rglob("whisper-cli.exe")), "")


def _modelo():
    return CASA / "modelo.bin"


def listo():
    return bool(programa()) and _modelo().is_file()


def estado():
    return dict(listo=listo(), baja=BAJANDO.get("t", ""), hecho=BAJANDO.get("hecho", 0), total=BAJANDO.get("total", 0), error=BAJANDO.get("error", ""))


def _pide(url, desde=0):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Estudio"} | ({"Range": f"bytes={desde}-"} if desde else {})), timeout=60)


def _baja(url, destino, texto):
    """Con reanudación: si se corta, sigue donde iba."""
    tmp = destino.with_suffix(".parte")
    for intento in range(6):
        try:
            ya = tmp.stat().st_size if tmp.is_file() else 0
            with _pide(url, ya) as r:
                if ya and r.status != 206:
                    ya = 0
                BAJANDO.update(t=texto, hecho=ya, total=ya + int(r.headers.get("Content-Length") or 0))
                with open(tmp, "ab" if ya else "wb") as f:
                    while b := r.read(2 ** 20):
                        f.write(b)
                        BAJANDO["hecho"] += len(b)
            if not BAJANDO["total"] or BAJANDO["hecho"] >= BAJANDO["total"]:
                tmp.replace(destino)
                return
        except OSError as e:
            if intento == 5:
                raise
            print(f"oído: {type(e).__name__}, reintento")
            time.sleep(4 * (intento + 1))
    raise OSError("se cortó la descarga")


def instalar():
    if BAJANDO and not BAJANDO.get("error"):
        raise ValueError("Ya se está activando")
    if shutil.disk_usage(base.CUENTAS).free < 3 * 2 ** 30:
        raise ValueError("Hacen falta 3 GB libres en el PC")
    BAJANDO.clear()
    BAJANDO.update(t="Buscando el programa")
    threading.Thread(target=_instalar, daemon=True).start()


def al_abrir():
    """El dueño pidió dejarlo listo: se activa solo la primera vez, sin tocar nada."""
    if os.name == "nt" and not listo():
        try:
            instalar()
        except ValueError as e:
            print(f"oído: {e}")


def _instalar():
    try:
        CASA.mkdir(exist_ok=True)
        if not programa():
            with _pide(LANZAMIENTOS) as r:
                url = next((a["browser_download_url"] for l in json.load(r) for a in l["assets"] if a["name"] == "whisper-bin-x64.zip"), "")
            if not url.startswith("https://github.com/ggml-org/whisper.cpp/"):
                raise OSError("no encontré el programa")
            _baja(url, CASA / "programa.zip", "Bajando el programa")
            with zipfile.ZipFile(CASA / "programa.zip") as z:
                z.extractall(CASA / "programa")
            (CASA / "programa.zip").unlink(missing_ok=True)
        r = subprocess.run([programa(), "--help"], capture_output=True, timeout=60, creationflags=video.VENTANA)
        if b"--output-json" not in r.stdout + r.stderr:
            print(f"oído: el programa no abre, código {r.returncode}")
            raise OSError("el programa no abre en este PC")
        if not _modelo().is_file():
            _baja(MODELO, _modelo(), "Bajando el modelo")
            if _modelo().stat().st_size < PESO * .9:
                _modelo().unlink()
                raise OSError("el modelo llegó incompleto")
        BAJANDO.clear()
        print("oído: listo")
    except (OSError, ValueError, KeyError, StopIteration, zipfile.BadZipFile, subprocess.SubprocessError) as e:
        print(f"oído: {type(e).__name__} {e}")
        BAJANDO.update(error=f"No se pudo activar: {e}. Toca Activar para seguir donde quedó.")


def palabras(wav, pista=""):
    """[(palabra, desde, hasta)] en segundos. En Windows el programa no lee bien los acentos de la pista: va sin ella."""
    salida = wav.with_suffix("")
    with _uno:
        r = subprocess.run([programa(), "-m", str(_modelo().resolve()), "-f", str(wav.resolve()), "-l", "es", "-ml", "1", "-sow", "-sns", "-oj", "-of", str(salida.resolve()), "-np",
                            "-t", str(max(2, min(8, (os.cpu_count() or 4) // 2))), *(["--prompt", pista[-600:]] if pista and os.name != "nt" else [])],
                           capture_output=True, timeout=1800, creationflags=video.VENTANA | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
    j = salida.with_suffix(".json")
    try:
        if r.returncode or not j.is_file():
            raise ValueError("no pude escuchar la voz: " + r.stderr.decode(errors="replace")[-200:])
        d = json.loads(j.read_text("utf-8", errors="replace"))
    finally:
        j.unlink(missing_ok=True)
    salen = []
    for s in d["transcription"]:
        t = s["text"].strip()
        if not t or re.fullmatch(r"[\[(*♪].*|\W+", t):      # [Música], signos sueltos
            if t and salen and re.fullmatch(r"[.,;:!?…]+", t):
                salen[-1] = (salen[-1][0] + t, *salen[-1][1:])
            continue
        salen.append((t, s["offsets"]["from"] / 1000, s["offsets"]["to"] / 1000))
    return salen


def _llana(w):
    return re.sub(r"\W", "", unicodedata.normalize("NFD", w.lower()).encode("ascii", "ignore").decode())


def sin_texto(ps, x):
    """El pedazo más largo, en segundos, donde se oye voz y no quedó ninguna palabra. x: el sonido de esa parte."""
    peor = 0.
    for a, b in voz.frases(x):
        en = a
        for _, u, v in sorted(ps, key=lambda w: w[1]):
            v = min(v, u + 1)      # cuando se salta una frase, estira la palabra de al lado para taparla
            if v <= a or u >= b:
                continue
            peor, en = max(peor, u - en), max(en, v)
        peor = max(peor, b - en)
    return peor


def _cabe(ps, a, b):
    """Las palabras de una parte, contadas desde su comienzo. Lo que quedó marcado un poco afuera se trae adentro para que no se pierda."""
    dura, salen = b - a, []
    for w, x, y in ps:
        x = max(0., min(x - a, dura - .3))
        salen.append((w, x, max(x + .1, min(dura, y - a))))
    return salen


def dentro(ps, a, b):
    return _cabe([p for p in ps if a - .5 <= (p[1] + p[2]) / 2 < b + .5], a, b)


def repartir(ps, donde, borradores):
    """{parte: palabras}. En el silencio entre dos partes, la hora de una palabra no dice de cuál es: la primera de una a veces queda pegada al final de la anterior. Lo decide el borrador."""
    partes, cortes = list(donde), [0]
    llanas = [_llana(w) for w, _, _ in ps]
    guion = [[x for x in map(_llana, borradores[i].replace("*", "").split()) if x] for i in partes]

    def calza(i, k, lado):      # cuánto se parecen las palabras de este lado del corte a las del borrador
        suyas, suma = (guion[i][-4:][::-1], 0) if lado < 0 else (guion[i][:4], 0)
        hay = llanas[max(0, k - 5):k][::-1] if lado < 0 else llanas[k:k + 5]
        for n, g in enumerate(suyas):
            d = next((abs(m - n) for m, h in enumerate(hay) if h == g), None)
            suma += 0 if d is None else (1 if d == 0 else .35) / (1 + n * .5)
        return suma
    for i in range(len(partes) - 1):
        medio = (donde[partes[i]][1] + donde[partes[i + 1]][0]) / 2
        base_ = sum((x + y) / 2 < medio for _, x, y in ps)
        cerca = [k for k in range(max(cortes[-1], base_ - 4), min(len(ps), base_ + 4) + 1)
                 if k == base_ or all(abs((ps[j][1] + ps[j][2]) / 2 - medio) < 1.8 for j in range(min(k, base_), max(k, base_)))]
        cortes.append(max(cerca or [max(base_, cortes[-1])], key=lambda k: calza(i, k, -1) + calza(i + 1, k, 1) - abs(k - base_) * .12))
    cortes.append(len(ps))
    return {p: _cabe(ps[u:v], *donde[p]) for p, u, v in zip(partes, cortes, cortes[1:])}


def alinear(ps, guiones):
    """A qué segundo termina cada parte en una toma de corrido, según las palabras. None si lo que se dijo casi no se parece al guion."""
    dicho, guion, fines = [_llana(w) for w, _, _ in ps], [], []
    for g in guiones:
        guion += [x for x in map(_llana, g.replace("*", "").split()) if x]
        fines.append(len(guion))
    pares = [(b.a + k, b.b + k) for b in difflib.SequenceMatcher(None, guion, dicho, autojunk=False).get_matching_blocks() for k in range(b.size)]
    if len(pares) < .35 * max(1, len(guion)):
        return None
    sal, desde = [], 1
    for f in fines[:-1]:
        antes, luego = max((p for p in pares if p[0] < f), default=(-1, -1)), min((p for p in pares if p[0] >= f), default=(len(guion), len(ps)))
        a, b = max(desde, antes[1] + 1), max(desde, luego[1])
        meta = min(b, a + max(0, f - antes[0] - 1))
        k = max(range(a, min(b, len(ps) - 1) + 1) or [min(a, len(ps) - 1)], key=lambda k: (ps[k - 1][0][-1] in ".!?…") * .8 + min(1, max(0, ps[k][1] - ps[k - 1][2])) - abs(k - meta) * .25)
        sal.append((ps[k - 1][2] + ps[k][1]) / 2)
        desde = k + 1
    return sal


def en_trozos(ps, borrador=""):
    """Las palabras en pedazos de 2 a 4, cada uno justo cuando se dice. Las que iban destacadas en el borrador siguen destacadas."""
    fuertes = {_llana(w) for x in re.findall(r"\*([^*]+)\*", borrador) for w in x.split() if len(_llana(w)) > 3}
    salen, hay = [], []

    def cierra():
        if hay:
            t = " ".join(f"*{w.rstrip('.,;:!?…')}*{w[len(w.rstrip('.,;:!?…')):]}" if _llana(w) in fuertes else w for w, _, _ in hay).rstrip(".,;: ")
            salen.append([t, round(hay[0][1], 2), round(hay[-1][2], 2)])
            hay.clear()
    for w, a, b in ps:
        if hay and (len(hay) >= 4 or len(" ".join(x[0] for x in hay) + " " + w) > 24 or a - hay[-1][2] > .4 or hay[-1][0][-1] in ".,;:!?…"):
            cierra()
        hay.append((w, a, b))
    cierra()
    for x, y in zip(salen, salen[1:]):      # sin parpadeos entre uno y otro
        x[2] = y[1] if y[1] - x[2] < .35 else min(y[1], x[2] + .15)
    return salen
