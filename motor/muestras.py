"""Mide cómo editas tus videos: ritmo de cortes, transiciones, duración y color. Guarda una copia liviana de cada ejemplo."""
import io
import json
import shutil
import subprocess
import threading
import time
import uuid

import cv2
import numpy as np
from PIL import Image

from . import color, estilo, subidas, video

MINIMO = 1      # tú decides cuántos subes
MAXIMO = 500
VIDEOS = {".mp4", ".mov", ".m4v"}
CORTES_FPS = 12
_cerrojo = threading.Lock()


def carpeta(cuenta):
    d = cuenta.dir / "muestras"
    d.mkdir(exist_ok=True)
    return d


def cuadros(ruta, fps, lado, segundos=120, previo=""):
    """Cuadros RGB de lado x lado (deformados: solo sirven para medir)."""
    r = subprocess.run([video.exe(), "-v", "error", "-t", str(segundos), "-i", str(ruta), "-an", "-vf",
                        f"fps={fps},scale={lado}:{lado}:flags=area{previo},format=rgb24", "-f", "rawvideo", "-"],
                       capture_output=True, timeout=600, creationflags=video.VENTANA)
    n = len(r.stdout) // (lado * lado * 3)
    if not n:
        raise ValueError("video ilegible")
    return np.frombuffer(r.stdout[:n * lado * lado * 3], np.uint8).reshape(n, lado, lado, 3)


def cortes(f):
    """(cortes secos, fundidos) en cuadros. Un fundido se reconoce porque el cuadro del medio es la mezcla de ambos lados."""
    g = np.stack([cv2.GaussianBlur(cv2.cvtColor(x, cv2.COLOR_RGB2GRAY), (0, 0), 1.5) for x in f]).astype(np.float32)
    d = np.abs(np.diff(g, axis=0)).mean((1, 2))
    secos = []
    for t in range(len(d)):
        cerca = np.delete(d[max(0, t - 6):t + 7], min(t, 6))
        if len(cerca) and d[t] > max(16, 3 * float(np.median(cerca)) + 6) and (not secos or t + 1 - secos[-1] >= 3):
            secos.append(t + 1)
    suaves, w = [], 6
    t = 0
    while t + w < len(g):
        lejos = float(np.abs(g[t + w] - g[t]).mean())
        mezcla = float(np.abs(g[t + w // 2] - (g[t] + g[t + w]) / 2).mean())
        if lejos > 16 and mezcla < .3 * lejos and not any(t - 1 <= s <= t + w + 1 for s in secos):
            suaves.append(t + w // 2)
            t += w * 2
        else:
            t += 1
    return secos, suaves


def medir(ruta):
    i = video.info(ruta)
    secos, suaves = cortes(cuadros(ruta, CORTES_FPS, 96))
    marcas = sorted(secos + suaves)
    vistos = min(i["segundos"], 120)
    tomas = np.diff([0, *(m / CORTES_FPS for m in marcas), vistos])
    muestra = cuadros(ruta, 1 if vistos <= 16 else .25, 200, previo=video.a_normal(i))[:16]
    return dict(primera=round(float(tomas[0]), 1), segundos=round(i["segundos"], 1), tomas=len(tomas), toma=round(float(np.median(tomas)), 2),
                secos=len(secos), suaves=len(suaves), color=estilo.medir(np.concatenate(list(muestra))))


def _leer(cuenta):
    try:
        return dict(fotos=[]) | json.loads((cuenta.dir / "estilo_video.json").read_text("utf-8"))
    except (OSError, ValueError):
        return dict(lista=[], malos=0, fotos=[])


def _guardar(cuenta, d):
    tmp = cuenta.dir / "estilo_video.tmp"
    tmp.write_text(json.dumps(d), "utf-8")
    tmp.replace(cuenta.dir / "estilo_video.json")


def procesar(cuenta):
    hubo = False
    for ruta in sorted(carpeta(cuenta).iterdir()):
        if ruta.suffix == ".parcial":
            if time.time() - ruta.stat().st_mtime > 3600:
                ruta.unlink(missing_ok=True)
            continue
        subidas.marcar(cuenta, ruta.stem, "revisando")
        try:
            foto = ruta.suffix not in VIDEOS
            m = estilo.medir(np.asarray(color.normal(Image.open(ruta)))) if foto else medir(ruta)
        except Exception as e:
            print(f"[{cuenta.id}] no pude medir una referencia: {e}")
            m = None
        if m:      # nombre y miniatura, para que puedas reconocerlo y quitarlo
            m |= dict(fecha=time.time(), id=ruta.stem, nombre=subidas.nombre_de(cuenta, ruta.stem) or ("Foto" if foto else "Video"))
            _miniatura(cuenta, ruta, foto)
            m["copia"] = _copia(cuenta, ruta, foto)
        with _cerrojo:
            if ruta.exists():        # si tocaste "Olvidar" mientras tanto, no cuenta
                d = _leer(cuenta)
                if m and foto:
                    d["fotos"] = [*d["fotos"], m][-MAXIMO:]
                elif m:
                    d["lista"] = [*d["lista"], m][-MAXIMO:]
                else:
                    d["malos"] += 1
                _guardar(cuenta, d)
                if m:
                    ruta.unlink(missing_ok=True)
                    subidas.marcar(cuenta, ruta.stem, "aprendido")
                else:      # no se pudo leer: nunca se pierde, vuelve a la carpeta de donde salió
                    subidas.marcar(cuenta, ruta.stem, "recibido")
                    shutil.move(str(ruta), str(cuenta.entrada / f"subida-{ruta.stem}-c{subidas.origen_de(cuenta, ruta.stem)}-{ruta.name}"))
                hubo = True
    if hubo:
        f = _leer(cuenta)["fotos"]
        if len(f) >= estilo.MINIMO:
            _look_de(cuenta, f)
        if leer(cuenta):
            rehacer(cuenta)


def _look_de(cuenta, f):
    estilo.guardar(cuenta, [{k: v for k, v in m.items() if k not in ("id", "nombre", "copia", "fecha")} for m in f], "fotos")


def _ejemplos(cuenta):
    d = cuenta.dir / "ejemplos"
    d.mkdir(exist_ok=True)
    return d


def tapa(cuenta, id_):
    return _ejemplos(cuenta) / f"{id_}.jpg"


def _miniatura(cuenta, ruta, foto):
    try:
        img = color.normal(Image.open(ruta)) if foto else Image.open(io.BytesIO(video.fotos(ruta, 1, 360)[0]))
        img = img.convert("RGB")
        img.thumbnail((360, 360))
        img.save(tapa(cuenta, ruta.stem), quality=80)
    except Exception as e:
        print(f"[{cuenta.id}] ejemplo sin miniatura: {e}")


def _copia(cuenta, ruta, foto):
    """Copia liviana, con sonido, para poder volver a estudiar el ejemplo sin que lo subas otra vez."""
    destino = _ejemplos(cuenta) / f"{ruta.stem}.{'g.jpg' if foto else 'mp4'}"
    try:
        if foto:
            img = color.normal(Image.open(ruta)).convert("RGB")
            img.thumbnail((1280, 1280))
            img.save(destino, quality=85)
        else:
            subprocess.run([video.exe(), "-v", "error", "-y", "-t", "600", "-i", str(ruta), "-map", "0:v:0", "-map", "0:a:0?", "-vf",
                            "scale=640:640:force_original_aspect_ratio=decrease:force_divisible_by=2,fps=30" + video.a_normal(video.info(ruta)),
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k",
                            "-movflags", "+faststart", str(destino)], check=True, capture_output=True, timeout=1800, creationflags=video.VENTANA)
        return True
    except Exception as e:
        destino.unlink(missing_ok=True)
        print(f"[{cuenta.id}] ejemplo sin copia: {e}")
        return False


def ejemplos(cuenta):
    """Lo que hay en Training, lo más nuevo primero."""
    with _cerrojo:
        d = _leer(cuenta)
        sin = [m for m in d["lista"] + d["fotos"] if "id" not in m]
        for m in sin:      # los que aprendió antes de guardar nombres
            m["id"] = uuid.uuid4().hex
        if sin:
            _guardar(cuenta, d)
    return [dict(id=m["id"], tipo=t, nombre=m.get("nombre", ""), copia=m.get("copia", False), segundos=m.get("segundos"), tapa=tapa(cuenta, m["id"]).is_file())
            for t, xs in (("video", d["lista"]), ("foto", d["fotos"])) for m in reversed(xs)]


def cambiar(cuenta, elegidos, destino=None):
    """Quita ejemplos, o los pasa a otra carpeta, y vuelve a calcular el estilo de ambas."""
    elegidos, n = set(elegidos), 0
    with _cerrojo:
        d = _leer(cuenta)
        otro = _leer(destino) if destino else None
        for campo in ("lista", "fotos"):
            van = [m for m in d[campo] if m.get("id") in elegidos]
            d[campo] = [m for m in d[campo] if m.get("id") not in elegidos]
            n += len(van)
            if destino:
                otro[campo] = [*otro[campo], *van][-MAXIMO:]
            for m in van:
                for fin in ("jpg", "g.jpg", "mp4"):
                    a = _ejemplos(cuenta) / f"{m['id']}.{fin}"
                    if destino and a.is_file():
                        a.replace(_ejemplos(destino) / a.name)
                    a.unlink(missing_ok=True)
        if destino:
            _guardar(destino, otro)
        _guardar(cuenta, d)
    if not destino:      # así puedes volver a subirlo
        with cuenta.db() as con:
            con.executemany("DELETE FROM subidas WHERE clave=? AND clave NOT LIKE 'i%'", [(x,) for x in elegidos])
    for c in (cuenta, destino) if destino else (cuenta,):
        f = _leer(c)["fotos"]
        if len(f) >= estilo.MINIMO:
            _look_de(c, f)
        elif (estilo.leer(c) or {}).get("origen") == "fotos":
            estilo.olvidar(c)
        rehacer(c)
    return n


def fotos(cuenta):
    return dict(vistas=len(_leer(cuenta)["fotos"]), minimo=estilo.MINIMO)


def olvidar(cuenta):
    with _cerrojo:
        for r in carpeta(cuenta).iterdir():
            r.unlink(missing_ok=True)
        for r in _ejemplos(cuenta).iterdir():
            r.unlink(missing_ok=True)
        (cuenta.dir / "estilo_video.json").unlink(missing_ok=True)
    with cuenta.db() as con:      # así puedes volver a subir las mismas
        con.execute("DELETE FROM subidas WHERE referencia=1 AND carpeta=? AND clave NOT LIKE 'i%'", (getattr(cuenta, "carpeta", 0),))
    rehacer(cuenta)


def rehacer(cuenta):
    with cuenta.db() as con:
        con.execute("UPDATE posts SET version=version+1, render='pendiente' WHERE estado='propuesto' AND formato='reel'"
                    " AND (?1=0 OR carpeta=?1 OR carpeta IN (SELECT id FROM carpetas WHERE tipo=?2))",
                    (getattr(cuenta, "carpeta", 0), cuenta.dir.name if getattr(cuenta, "carpeta", 0) < 0 else "-"))


def _tipico(ms, campo):
    """Mediana donde lo reciente pesa más: un ejemplo vale la mitad que uno 4 meses más nuevo. Así el training viejo se va apagando solo."""
    nuevo = max(m.get("fecha", 0) for m in ms)
    orden = sorted(ms, key=lambda m: m[campo])
    pesos = np.cumsum([.5 ** ((nuevo - m["fecha"]) / (120 * 86400)) if m.get("fecha") else .5 if nuevo else 1. for m in orden])
    return float(np.mean([orden[int(np.searchsorted(pesos, pesos[-1] / 2, s))][campo] for s in ("left", "right")]))


def leer(cuenta):
    """Tu forma de editar, o None si aún hay pocos ejemplos."""
    lista = _leer(cuenta)["lista"]
    if len(lista) < MINIMO:
        return None
    con_cortes = [m for m in lista if m["tomas"] > 1]
    una = len(con_cortes) * 2 < len(lista)
    secos, suaves = sum(m["secos"] for m in lista), sum(m["suaves"] for m in lista)
    return dict(n=len(lista), una_toma=una, toma=None if una else float(np.clip(_tipico(con_cortes, "toma"), .8, 4)),
                union="fundido" if suaves > secos else "corte", segundos=float(np.clip(_tipico(lista, "segundos"), 6, 30)),
                color=estilo.combinar([m["color"] for m in lista]))


def resumen(cuenta):
    d, e = _leer(cuenta), leer(cuenta)
    faltan = sum(r.suffix != ".parcial" for r in carpeta(cuenta).iterdir())
    r = dict(n=len(d["lista"]), malos=d["malos"], midiendo=faltan, minimo=MINIMO, listo=bool(e))
    if e:
        r |= {k: e[k] for k in ("una_toma", "toma", "union", "segundos")}
    return r
