"""Lo que se dice dentro de cada clip. Escucharlo no significa usarlo: entra a un video solo si la persona lo elige."""
import json
import re
import subprocess
import threading
import time

from . import corrige, oir, video

_cola, _cerrojo, _hilo = [], threading.Lock(), [None]
TOPE = 180
# lo que el transcriptor escribe cuando solo hay ruido o música
INVENTA = r"(suscr[ií]bete al canal|suscr[ií]bete|suscr[ií]bete al|al canal|canal|m[uú]sica|gracias por ver.*|subt[ií]tulos.*|aplausos|risas)"


def _ruta(cuenta, sha):
    return cuenta.dir / "dichos" / f"{sha}.json"


def leer(cuenta, sha, crudo=False):
    """[[palabra, desde, hasta]], vacío si no se dice nada, o None si todavía no se escucha."""
    try:
        ps = json.loads(_ruta(cuenta, sha).read_text("utf-8"))["palabras"]
    except (OSError, ValueError, KeyError):
        return None
    return ps if crudo else [list(x) for x in corrige.aplicar(cuenta, ps)]


def escuchar(cuenta, sha, archivo):
    ya = leer(cuenta, sha)
    if ya is not None:
        return ya
    d = cuenta.dir / "dichos"
    d.mkdir(exist_ok=True)
    wav = d / f"{sha[:16]}-{time.time_ns()}.wav"
    try:
        r = subprocess.run([video.exe(), "-v", "error", "-y", "-t", str(TOPE), "-i", str(archivo), "-vn", "-ac", "1", "-ar", "16000", str(wav)], capture_output=True, timeout=180, creationflags=video.VENTANA)
        ps = [[w, round(a, 2), round(b, 2)] for w, a, b in oir.palabras(wav)] if not r.returncode and wav.is_file() else []
    except ValueError as e:
        print(f"[{cuenta.id}] escuchar {sha[:8]}: {e}")
        ps = []
    finally:
        wav.unlink(missing_ok=True)
    tmp = _ruta(cuenta, sha).with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(palabras=ps), ensure_ascii=False), "utf-8")
    tmp.replace(_ruta(cuenta, sha))
    return ps


def frases(ps):
    """[[desde, hasta, texto]]: pedazos que se entienden solos, sin cortar una idea."""
    salen, hay = [], []

    def cierra():
        if hay:
            salen.append([hay[0][1], hay[-1][2], " ".join(w for w, _, _ in hay)])
            hay.clear()
    for w, a, b in ps:
        if hay and (a - hay[-1][2] > .7 or hay[-1][0][-1] in ".?!…" or b - hay[0][1] > 12):
            cierra()
        hay.append((w, a, b))
    cierra()
    salen = [f for f in salen if re.search(r"\w", f[2]) and len(f[2].split()) / max(.3, f[1] - f[0]) > .45]
    llano = lambda t: re.sub(r"[^a-záéíóúñ ]", "", t.lower()).strip()
    return [] if re.fullmatch(INVENTA, llano(" ".join(f[2] for f in salen))) else [f for f in salen if not re.fullmatch(INVENTA, llano(f[2]))]


def tramo(ps, a, b):
    """Las palabras entre a y b, contadas desde a."""
    return [(w, max(0, x - a), min(b - a, y - a)) for w, x, y in ps if a - .05 <= (x + y) / 2 <= b + .05]


def pedir(cuenta, pares, antes=True):
    """pares: [(sha, archivo)]. Se escuchan de a uno, en otro hilo."""
    if not oir.listo():
        return
    with _cerrojo:
        estan = {(c.id, s) for c, s, _ in _cola}
        nuevos = [(cuenta, s, r) for s, r in pares if leer(cuenta, s) is None and (cuenta.id, s) not in estan and r.is_file()]
        _cola[:] = nuevos + _cola if antes else _cola + nuevos
        if _cola and not (_hilo[0] and _hilo[0].is_alive()):
            _hilo[0] = threading.Thread(target=_trabaja, daemon=True)
            _hilo[0].start()


def _trabaja():
    while True:
        with _cerrojo:
            if not _cola:
                _hilo[0] = None
                return
            cuenta, sha, r = _cola.pop(0)
        try:
            escuchar(cuenta, sha, r)
            if not _cola:
                exportar(cuenta)
        except Exception as e:      # un clip malo no detiene a los demás
            print(f"[{cuenta.id}] escuchar {sha[:8]}: {type(e).__name__} {e}")


def exportar(cuenta):
    """Para Claude: qué se dice en cada clip y cuándo."""
    d = cuenta.dir / "claude"
    if not (d / "catalogo.json").is_file():
        return
    x = {r.stem: f for r in sorted((cuenta.dir / "dichos").glob("*.json")) if (f := frases(leer(cuenta, r.stem) or []))}
    tmp = d / "dichos.tmp"
    tmp.write_text(json.dumps(x, ensure_ascii=False), "utf-8")
    tmp.replace(d / "dichos.json")


def de_fondo(cuenta):
    """Cuando no hay nada más que hacer, deja escuchados los clips donde alguien habla."""
    if not oir.listo() or _cola or not (cuenta.dir / "claude" / "catalogo.json").is_file():
        return
    with cuenta.db() as con:
        ms = con.execute("SELECT sha,archivo FROM medios WHERE tipo='video' AND habla=1 AND sin_original=0 AND estado<>'error' ORDER BY (SELECT count(*) FROM posts p WHERE p.estado='propuesto' AND instr(p.receta, medios.sha)>0) DESC, id").fetchall()
    faltan = [(m["sha"], cuenta.originales / m["archivo"]) for m in ms if leer(cuenta, m["sha"]) is None and (cuenta.originales / m["archivo"]).is_file()]
    if faltan:
        pedir(cuenta, faltan[:1], antes=False)
