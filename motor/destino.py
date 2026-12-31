"""Qué conviene hacer con cada momento de una carpeta: post, carrusel, reel, o nada.

Claude mira cada foto y clip y le pone nota en claude/catalogo.json ("ojo"). Aquí se juntan por momento y se pesan con lo que ya
funcionó en la cuenta. Sin esa mirada no hay veredicto: las medidas solas no saben si algo es interesante.
"""
import json
import time
from collections import defaultdict

from . import kpis

PAUSA = 90 * 60      # más de esto sin fotos ni videos: es otro momento
SIRVE = 5            # de 10: por debajo, no agrega valor
FORMAS = ("reel", "carrusel", "post")


def historia(cuenta):
    """{forma: peso} según el interés que despertó cada formato. Con pocas publicaciones casi no se mueve de 1."""
    ms = [m for m in kpis.leer(cuenta).get("medios", {}).values() if (m.get("alcance") or 0) >= 30 and time.time() - m["publicado"] > 2 * kpis.DIA]
    if len(ms) < 8:
        return {k: dict(peso=1, n=0) for k in FORMAS}
    vale = lambda m: m["alcance"] + 6 * (m.get("envios") or 0) + 4 * (m.get("guardados") or 0) + 4 * (m.get("comentarios") or 0) + 15 * (m.get("seguidores") or 0)
    mitad = lambda xs: sorted(xs)[len(xs) // 2]
    normal, por = mitad([vale(m) for m in ms]) or 1, defaultdict(list)
    for m in ms:
        por[dict(foto="post", video="reel").get(m["formato"], m["formato"])].append(vale(m) / normal)
    return {k: dict(peso=round(max(.85, min(1.2, (sum(min(2, x) for x in por[k]) + 8) / (len(por[k]) + 8))), 2), n=len(por[k])) for k in FORMAS}


def _ojo(x):
    o = x.get("ojo")
    if not isinstance(o, dict):
        return None
    try:
        return {k: max(0., min(10., float(o.get(k) or 0))) for k in ("impacto", "historia", "accion")} | dict(porque=str(o.get("porque") or "")[:160])
    except (TypeError, ValueError):
        return None


def momentos(cuenta, carpeta=None):
    """Los momentos en orden, cada uno con su veredicto y sus mejores piezas."""
    try:
        cat = {x["sha"]: x for x in json.loads((cuenta.dir / "claude" / "catalogo.json").read_text("utf-8"))}
    except (OSError, ValueError, KeyError, TypeError):
        cat = {}
    try:
        iguales = json.loads((cuenta.dir / "claude" / "iguales.json").read_text("utf-8"))
    except (OSError, ValueError):
        iguales = {}
    with cuenta.db() as con:
        ms = [dict(m) for m in con.execute("SELECT m.id,m.sha,m.tipo,m.tomada,m.segundos,m.lugar,m.carpeta,c.nombre AS donde, EXISTS(SELECT 1 FROM post_medios x JOIN posts p ON p.id=x.post_id WHERE x.medio_id=m.id AND p.estado='publicado') AS salio"
                                           " FROM medios m LEFT JOIN carpetas c ON c.id=m.carpeta WHERE m.estado='disponible' AND (? IS NULL OR m.carpeta=?) ORDER BY m.carpeta,m.tomada,m.id", (carpeta, carpeta))]
    pesos, grupos = historia(cuenta), []
    for m in ms:
        a = grupos and grupos[-1][-1]
        if a and a["carpeta"] == m["carpeta"] and (m["tomada"] or 0) - (a["tomada"] or 0) < PAUSA:
            grupos[-1].append(m)
        else:
            grupos.append([m])
    res = []
    for g in grupos:
        ve = [(m, _ojo(cat.get(m["sha"], {}))) for m in g if m["sha"] not in iguales and not m["salio"]]
        vistos = [(m, o) for m, o in ve if o]
        bien = lambda o: max(o["impacto"], o["historia"], o["accion"]) >= SIRVE
        fotos = sorted((x for x in vistos if x[0]["tipo"] == "foto" and bien(x[1])), key=lambda x: -(x[1]["impacto"] + .5 * x[1]["historia"]))
        clips = sorted((x for x in vistos if x[0]["tipo"] == "video" and bien(x[1])), key=lambda x: -(x[1]["accion"] + .7 * x[1]["historia"] + .5 * x[1]["impacto"]))
        medio = lambda xs, k, n: sum(o[k] for _, o in xs[:n]) / n      # si faltan piezas, baja
        nota = dict(reel=max(medio(clips, "accion", 3) * .55 + medio(clips, "historia", 3) * .45, clips and max(o["accion"] * .6 + o["historia"] * .4 for m, o in clips if (m["segundos"] or 0) >= 6 or m is clips[0][0]) * .85 or 0),
                    carrusel=(medio(fotos, "impacto", 4) * .5 + medio(fotos, "historia", 4) * .5) if len(fotos) >= 3 else 0,
                    post=fotos[0][1]["impacto"] * .9 if fotos else 0)
        nota = {k: round(v * pesos[k]["peso"], 1) for k, v in nota.items()}
        orden = sorted(nota, key=lambda k: -nota[k])
        lugares = [m["lugar"] for m in g if m["lugar"]]
        fuera = [dict(sha=m["sha"], porque=o["porque"]) for m, o in vistos if not bien(o)]
        # fotos y videos no compiten: de un buen momento pueden salir un reel y un carrusel
        van = [k for k in orden if nota[k] >= SIRVE][:1]
        van += [k for k in orden if van and nota[k] >= 6 and k not in van and (k == "reel") != (van[0] == "reel")][:1]
        res.append(dict(carpeta=g[0]["donde"] or "General", desde=time.strftime("%Y-%m-%d %H:%M", time.localtime(g[0]["tomada"] or 0)), hasta=time.strftime("%H:%M", time.localtime(g[-1]["tomada"] or 0)),
                        lugar=max(set(lugares), key=lugares.count) if lugares else "", archivos=len(g), por_mirar=len(ve) - len(vistos), destinos=van, notas=nota,
                        fotos=[dict(sha=m["sha"], porque=o["porque"]) for m, o in fotos[:8]], clips=[dict(sha=m["sha"], porque=o["porque"]) for m, o in clips[:10]], fuera=fuera, repetidas=sum(m["sha"] in iguales for m in g)))
    return res


def escribir(cuenta):
    """claude/destinos.json: lo que lee Claude antes de proponer. Solo cambia si cambió algo."""
    r = cuenta.dir / "claude" / "destinos.json"
    if not r.parent.is_dir():
        return
    t = json.dumps(dict(pesos=historia(cuenta), momentos=[{**m, "fuera": len(m["fuera"])} for m in momentos(cuenta)]), ensure_ascii=False, indent=1)
    if not r.is_file() or r.read_text("utf-8") != t:
        r.write_text(t, "utf-8")
