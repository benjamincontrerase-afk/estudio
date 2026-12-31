"""Un score previsto antes de publicar, sacado de lo que ya publicó la cuenta, y su comparación con el real."""
import json
import math
from statistics import median

from . import analisis, edicion, kpis, muestras, video, voz

MIN = 6       # videos medidos antes de atreverse


def _rasgos(v, hora):
    return dict(dura=math.log(max(2, v["segundos"])), abre=math.log(max(.3, v.get("primera") or 1)), ritmo=math.log(max(.3, v.get("toma") or 1)), habla=float(bool(v.get("habla"))), hora=hora)


def _historia(cuenta):
    r = kpis.resumen(cuenta)
    return [m for m in r["medios"] if m.get("video") and m["analisis"].get("score") is not None and not m["analisis"]["nuevo"]]


def _lejos(a, b):
    h = abs(a["hora"] - b["hora"])
    return ((a["dura"] - b["dura"]) / .5) ** 2 + ((a["abre"] - b["abre"]) / .7) ** 2 + ((a["ritmo"] - b["ritmo"]) / .7) ** 2 + (1.5 * (a["habla"] != b["habla"])) + (min(h, 24 - h) / 5) ** 2


def estimar(x, pasado):
    """Promedio de los parecidos, acercado a 50 cuando hay pocos o no se parecen."""
    pesos = [(math.exp(-_lejos(x, p) / 2), s) for p, s in pasado]
    w = sum(q for q, _ in pesos)
    return (sum(q * s for q, s in pesos) + 50 * 2) / (w + 2), w


def _hora(ts):
    import time
    t = time.localtime(ts)
    return t.tm_hour + t.tm_min / 60


def prever(cuenta, post):
    """{score, rango, confianza, porque} para un reel ya editado, o {espera}."""
    if post["formato"] != "reel":
        return None
    archivos = edicion.archivos(cuenta, post)
    if not archivos:
        return None
    ruta = cuenta.listos / archivos[0]
    x = muestras.medir(ruta)
    v = dict(segundos=x["segundos"], primera=x["primera"], toma=x["toma"], habla=bool(video.info(ruta)["audio"] and voz.hay_habla(voz.sonido(ruta, 120))))
    h = _historia(cuenta)
    if len(h) < MIN:
        return dict(espera=f"Necesito {MIN} videos con sus números para prever. Llevo {len(h)}.", video=v)
    pasado = [(_rasgos(m["video"], _hora(m["publicado"])), m["analisis"]["score"]) for m in h]
    mio = _rasgos(v, _hora(post["programado"]) if post["programado"] else median(p["hora"] for p, _ in pasado))
    s, w = estimar(mio, pasado)
    # qué tan bien habría previsto cada uno de los anteriores sin mirarlo a él
    fallas = [abs(estimar(p, pasado[:i] + pasado[i + 1:])[0] - r) for i, (p, r) in enumerate(pasado)]
    error = max(6, round(sum(fallas) / len(fallas)))
    porque = []
    for k, nombre in (("dura", "duración"), ("abre", "apertura"), ("ritmo", "ritmo de cortes"), ("habla", "hablar a cámara"), ("hora", "hora")):
        otro = dict(mio)
        otro[k] = median(p[k] for p, _ in pasado)
        d = s - estimar(otro, pasado)[0]
        if abs(d) >= 1.5:
            porque.append((abs(d), f"{'A favor' if d > 0 else 'En contra'}: {nombre}"))
    return dict(score=round(s), error=error, confianza="media" if w >= 4 and len(h) >= 15 else "baja", con=len(h), video=v, porque=[t for _, t in sorted(porque, reverse=True)[:3]])


def comparar(cuenta, medios):
    """Une lo que se previó con cómo le fue. {ig_id: {previsto, real}} y qué tan cerca estuvo en promedio."""
    with cuenta.db() as con:
        filas = con.execute("SELECT ig_id, previsto FROM posts WHERE estado='publicado' AND ig_id<>'' AND previsto<>'' AND prueba=''").fetchall()
    por = {r[0]: json.loads(r[1]) for r in filas}
    pares = {}
    for m in medios:
        p, a = por.get(m["id"]), m["analisis"]
        if p and p.get("score") is not None:
            pares[m["id"]] = dict(previsto=p["score"], error=p["error"], porque=p.get("porque", []), real=a.get("score") if not a.get("nuevo") else None)
    listos = [p for p in pares.values() if p["real"] is not None]
    return pares, dict(n=len(listos), falla=round(sum(abs(p["previsto"] - p["real"]) for p in listos) / len(listos))) if listos else None


def parecidos(cuenta, segundos, habla, toma):
    """Cómo les fue a los videos ya publicados que comparten lo grande con este. No adivina: cuenta."""
    h = _historia(cuenta)
    largo = lambda s: 0 if s < 30 else 1 if s < 60 else 2
    iguales = [m["analisis"]["score"] for m in h if bool(m["video"].get("habla")) == bool(habla) and largo(m["video"]["segundos"]) == largo(segundos)]
    if len(iguales) < 4:
        return dict(n=len(iguales))
    resto = [m["analisis"]["score"] for m in h if not (bool(m["video"].get("habla")) == bool(habla) and largo(m["video"]["segundos"]) == largo(segundos))]
    return dict(n=len(iguales), tipico=round(median(iguales)), mejor=max(iguales), buenos=sum(s >= 70 for s in iguales), otros=round(median(resto)) if len(resto) >= 4 else None)
