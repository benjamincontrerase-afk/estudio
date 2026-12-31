"""Qué cambió entre lo que propuso Estudio y lo que terminaron publicando. De ahí salen las costumbres que usan las propuestas nuevas."""
import json
import re
import subprocess
import time
import zipfile
from statistics import median

import numpy as np

from . import prueba, video

MIN = 2      # con un solo video no hay costumbre


def _ruta(cuenta):
    return prueba.original(cuenta).dir / "ediciones.json"


def leer(cuenta):
    try:
        return json.loads(_ruta(cuenta).read_text("utf-8"))
    except (OSError, ValueError):
        return []


def _guardar(cuenta, clave, x):
    xs = [y for y in leer(cuenta) if y["clave"] != clave][-59:] + [x | dict(clave=clave, fecha=time.time())]
    tmp = _ruta(cuenta).with_suffix(".tmp")
    tmp.write_text(json.dumps(xs, ensure_ascii=False), "utf-8")
    tmp.replace(_ruta(cuenta))
    d = prueba.original(cuenta).dir / "claude"
    if d.is_dir():      # lo que lee Claude antes de proponer
        tmp = d / "ediciones.tmp"
        tmp.write_text(json.dumps(dict(costumbres=costumbres(cuenta), videos=[{k: v for k, v in y.items() if k not in ("clave", "fecha")} for y in xs[-15:]]), ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(d / "ediciones.json")


# ---------- desde el proyecto de CapCut ----------
def proyecto(d):
    """Lo que importa de un proyecto: tomas en orden, música, textos y adornos."""
    m, U = d["materials"], 1e6
    vs, au = {x["id"]: x for x in m.get("videos", [])}, {x["id"]: x for x in m.get("audios", [])}
    tomas, musica, capt = [], [], []
    for t in d["tracks"]:
        for s in t["segments"]:
            a = s["target_timerange"]
            if t["type"] == "video" and s["material_id"] in vs:
                f = s.get("source_timerange") or a
                x = vs[s["material_id"]]
                tomas.append(dict(clip=str(x.get("material_name") or x.get("path", "")).replace("\\", "/").rsplit("/", 1)[-1], a=round(f["start"] / U, 2), b=round((f["start"] + f["duration"]) / U, 2),
                                  en=round(a["start"] / U, 2), dura=round(a["duration"] / U, 2), v=round(s.get("speed") or 1, 2)))
            elif t["type"] == "audio" and s["material_id"] in au:
                n = str(au[s["material_id"]].get("name") or "")
                if not re.match(r"voz_\d+", n):
                    musica.append(n[:60])
    textos = {x["id"]: x for x in m.get("texts", [])}
    for t in d["tracks"]:
        if t["type"] == "text":
            for s in t["segments"]:
                x = textos.get(s["material_id"])
                if x and s.get("visible", True):
                    try:
                        c = json.loads(x["content"])["text"]
                    except (ValueError, KeyError, TypeError):
                        continue
                    capt.append(dict(palabras=len(c.split()), alto=round(((s.get("clip") or {}).get("transform") or {}).get("y", 0), 2), caption=x.get("type") == "subtitle" or bool(x.get("recognize_type"))))
    if any(c["caption"] for c in capt):
        capt = [c for c in capt if c["caption"]]
    tomas.sort(key=lambda x: x["en"])
    return dict(dura=round(max((x["en"] + x["dura"] for x in tomas), default=0), 1), tomas=tomas, musica=sorted(set(musica)), captions=capt,
                transiciones=len(m.get("transitions") or []), efectos=len(m.get("video_effects") or []) + sum(e.get("type") == "filter" for e in m.get("effects") or []), stickers=len(m.get("stickers") or []))


def _calza(p, f):
    if p["clip"].rsplit(".", 1)[0].lower() != f["clip"].rsplit(".", 1)[0].lower():
        return 0
    junto = min(p["b"], f["b"]) - max(p["a"], f["a"])
    return junto / max(.1, min(p["b"] - p["a"], f["b"] - f["a"]))


def _diferencias(p, f):
    """p y f: lo que da proyecto()."""
    usadas, pares = set(), []
    for i, x in enumerate(p["tomas"]):
        j = max((j for j in range(len(f["tomas"])) if j not in usadas), key=lambda j: _calza(x, f["tomas"][j]), default=None)
        if j is not None and _calza(x, f["tomas"][j]) > .3:
            usadas.add(j)
            pares.append((i, j))
    quedan = {i for i, _ in pares}
    orden = [j for _, j in pares]
    movidas = len(orden) - _creciente(orden)
    clips = {x["clip"].rsplit(".", 1)[0].lower() for x in p["tomas"]}
    nuevas = [x for j, x in enumerate(f["tomas"]) if j not in usadas]
    n = len(p["tomas"]) or 1
    return dict(propuesto=dict(segundos=p["dura"], tomas=len(p["tomas"]), por_toma=round(p["dura"] / n, 2)),
                final=dict(segundos=f["dura"], tomas=len(f["tomas"]), por_toma=round(f["dura"] / max(1, len(f["tomas"])), 2), primera=f["tomas"][0]["dura"] if f["tomas"] else 0),
                sacadas=[dict(clip=x["clip"], desde=x["a"], hasta=x["b"], lugar=round(i / n, 2)) for i, x in enumerate(p["tomas"]) if i not in quedan],
                nuevas=[dict(clip=x["clip"], desde=x["a"], hasta=x["b"], de_afuera=x["clip"].rsplit(".", 1)[0].lower() not in clips) for x in nuevas], movidas=movidas,
                mas_cortas=sum(f["tomas"][j]["dura"] < p["tomas"][i]["dura"] * .85 for i, j in pares), mas_largas=sum(f["tomas"][j]["dura"] > p["tomas"][i]["dura"] * 1.15 for i, j in pares),
                otra_velocidad=sum(abs(f["tomas"][j]["v"] - p["tomas"][i]["v"]) > .08 for i, j in pares))


def _creciente(xs):
    mejor = []
    for i, x in enumerate(xs):
        mejor.append(1 + max((mejor[k] for k in range(i) if xs[k] < x), default=0))
    return max(mejor, default=0)


def de_capcut(cuenta_, pid, ex, d):
    """Compara el proyecto que salió de Estudio con el mismo proyecto ya ajustado."""
    r = cuenta_.listos / str(pid) / "capcut.zip"
    if not r.is_file():
        return None
    with zipfile.ZipFile(r) as z:
        n = next(n for n in z.namelist() if n.count("/") == 1 and n.endswith("/draft_info.json"))
        p = proyecto(json.loads(z.read(n)))
    f = proyecto(d)
    if not f["tomas"] or not any(_calza(x, y) > .3 for x in p["tomas"] for y in f["tomas"]):
        return None
    x = _diferencias(p, f) | dict(titulo=ex["titulo"], visto_en="CapCut", musica=f["musica"], transiciones=f["transiciones"], efectos=f["efectos"], stickers=f["stickers"])
    if f["captions"]:
        x["captions"] = dict(palabras=median(c["palabras"] for c in f["captions"]), alto=median(c["alto"] for c in f["captions"]), propuse=median(c["palabras"] for c in p["captions"]) if p["captions"] else 0)
    _guardar(cuenta_, f"p{pid}", x)
    return x


# ---------- desde el video publicado ----------
def _cuadros(ruta, cada=.5):
    """Cuadros muy chicos, sin la franja de los captions, para reconocer la misma toma."""
    r = subprocess.run([video.exe(), "-v", "error", "-i", str(ruta), "-vf", f"fps={1 / cada},scale=18:32,format=rgb24", "-f", "rawvideo", "-"], capture_output=True, timeout=300, creationflags=video.VENTANA)
    x = np.frombuffer(r.stdout[:len(r.stdout) // 1728 * 1728], np.uint8).reshape(-1, 32, 18, 3).astype(np.float32)
    x = np.concatenate([x[:, 9:20], x[:, 25:]], 1).reshape(len(x), -1)      # fuera el título y los captions
    x -= x.mean(1, keepdims=True)
    return x / (np.linalg.norm(x, axis=1, keepdims=True) + 1e-6)


def de_publicado(cuenta, pid, ex, ruta, mide):
    """El mismo cálculo mirando los dos videos, cuando no se pasó por CapCut desde Estudio."""
    if any(y["clave"] == f"p{pid}" for y in leer(cuenta)):
        return next(y for y in leer(cuenta) if y["clave"] == f"p{pid}")
    casa = cuenta.listos / str(pid)
    mio = sorted((d for d in casa.iterdir() if d.name.isdigit() and (d / "1.mp4").is_file()), key=lambda d: int(d.name)) if casa.is_dir() else []
    if not mio:
        return None
    A, B = _cuadros(mio[-1] / "1.mp4"), _cuadros(ruta)
    if len(A) < 6 or len(B) < 6:
        return None
    S = B @ A.T
    cual, bien = S.argmax(1), S.max(1) > .86
    usados = np.zeros(len(A), bool)
    for c in cual[bien]:
        usados[max(0, c - 1):c + 2] = True
    if bien.mean() < .25:
        return None
    va = [int(c) for c in cual[bien]]
    x = dict(titulo=ex["titulo"], visto_en="Instagram", propuesto=dict(segundos=round(len(A) * .5, 1)), final=dict(segundos=mide.get("segundos"), tomas=mide.get("tomas"), por_toma=mide.get("toma"), primera=mide.get("primera")),
             saque=[dict(desde=a, hasta=b) for a, b in _tramos(~usados)], material_nuevo=round(float((~bien).sum()) * .5, 1), movidas=int(sum(b < a - 4 for a, b in zip(va, va[1:]))))
    x["propuesto"]["tomas"] = ex.get("info", {}).get("cortes")
    if x["propuesto"]["tomas"]:
        x["propuesto"]["por_toma"] = round(x["propuesto"]["segundos"] / x["propuesto"]["tomas"], 2)
    _guardar(cuenta, f"p{pid}", x)
    return x


def _tramos(m):
    salen, i = [], 0
    while i < len(m):
        if m[i]:
            j = i
            while j < len(m) and m[j]:
                j += 1
            if j - i >= 2:
                salen.append((round(i * .5, 1), round(j * .5, 1)))
            i = j
        i += 1
    return salen


# ---------- costumbres ----------
def costumbres(cuenta):
    """Frases cortas, solo con lo que se repite."""
    xs = leer(cuenta)[-12:]
    salen = []
    if len(xs) < MIN:
        return salen
    N = len(xs)

    def casi(ys):      # la mayoría clara
        return len(ys) >= max(MIN, round(N * .6))
    r = [x["final"]["segundos"] / x["propuesto"]["segundos"] for x in xs if x["final"].get("segundos") and x["propuesto"].get("segundos")]
    if casi([y for y in r if y < .92]):
        salen.append(f"Los dejan más cortos que mi propuesta: cerca de un {round((1 - median(r)) * 100)} % menos.")
    elif casi([y for y in r if y > 1.08]):
        salen.append(f"Los dejan más largos que mi propuesta: cerca de un {round((median(r) - 1) * 100)} % más.")
    t = [(x["final"]["por_toma"], x["propuesto"]["por_toma"]) for x in xs if x["final"].get("por_toma") and x["propuesto"].get("por_toma")]
    if casi([1 for a, b in t if a < b * .88]) or casi([1 for a, b in t if a > b * 1.12]):
        salen.append(f"Cada toma dura unos {str(round(median(a for a, _ in t), 1)).replace('.', ',')} segundos. Yo propongo {str(round(median(b for _, b in t), 1)).replace('.', ',')}.")
    cc = [x for x in xs if x["visto_en"] == "CapCut"]
    if len(cc) >= MIN:
        may = lambda f: sum(map(bool, map(f, cc))) >= max(MIN, round(len(cc) * .6))
        nu = [c for x in cc for c in x["sacadas"]]
        if may(lambda x: x["sacadas"]):
            salen.append(f"Sacan unas {round(median(len(x['sacadas']) for x in cc))} tomas por video" + (", casi siempre del final." if nu and median(c["lugar"] for c in nu) > .66 else ", casi siempre del comienzo." if nu and median(c["lugar"] for c in nu) < .3 else "."))
        if may(lambda x: any(c["de_afuera"] for c in x["nuevas"])):
            salen.append("Agregan tomas que yo no había usado.")
        if may(lambda x: x["movidas"]):
            salen.append("Cambian el orden de algunas tomas.")
        if may(lambda x: x["musica"]):
            salen.append("Le ponen música en CapCut.")
        if may(lambda x: x["transiciones"]):
            salen.append("Usan transiciones entre tomas.")
        elif not any(x["transiciones"] for x in cc):
            salen.append("Cortan directo, sin transiciones.")
        cs = [x["captions"] for x in cc if x.get("captions")]
        if len(cs) >= MIN and abs(median(c["palabras"] for c in cs) - median(c["propuse"] for c in cs)) >= 1:
            salen.append(f"Sus captions llevan unas {round(median(c['palabras'] for c in cs))} palabras. Los míos, {round(median(c['propuse'] for c in cs))}.")
    return salen


def con_notas(cuenta, pid, notas):
    """Lo que Claude vio al comparar los cuadros."""
    xs = leer(cuenta)
    x = next((y for y in xs if y["clave"] == f"p{pid}"), None)
    if x:
        clave = x.pop("clave")
        x.pop("fecha", None)
        _guardar(cuenta, clave, x | dict(notas=[str(n).strip()[:200] for n in notas if str(n).strip()][:6]))
