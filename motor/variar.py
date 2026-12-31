"""Pruebas de edición: cada propuesta parte de tu estilo y, la mitad de las veces, cambia UNA sola cosa.

Así, cuando algo rinde distinto, se sabe por qué. Se compara dentro del mismo tipo de contenido.
"""
import json
import random
from collections import Counter

from . import aprendizaje, carpetas, instagram

NOMBRES = dict(ritmo="Ritmo", union="Paso entre tomas", movimiento="Movimiento", duracion="Duración", color="Color")
GRUPOS = dict(foto="Reels de fotos", video="Reels visuales", habla="Reels hablados", carrusel="Carruseles")
TEXTO = dict(rapido="Más rápido", lento="Más lento", cortes="Con cortes", corte="Corte seco", fundido="Fundido",
             acercar="Acercarse", alejar="Alejarse", quieto="Quieto", corta="Más corta", intenso="Más intenso", acercado="Con acercamientos", plano="Sin acercamientos", completa="Completa")
PROBAR = .5
GANA = .15


def grupo(formato, tipo, habla=0, receta=None):
    if formato != "reel":
        return "carrusel" if formato == "carrusel" else ""
    if tipo != "video":
        return "foto"
    modo = (receta or {}).get("modo") or ("habla" if habla else "visual")
    return "habla" if modo == "habla" else "video"


def opciones(cuenta, g, carpeta=0):
    """{parámetro: valores}. El primero es tu forma habitual."""
    e = carpetas.estilos(cuenta, carpeta)[0]
    una = not e or e["una_toma"]
    union = (e or {}).get("union") if e and not una else "fundido" if g == "foto" else "corte"
    uniones = [union, "corte" if union == "fundido" else "fundido"]
    color = ["base", "intenso"]
    return {"foto": dict(ritmo=["base", "rapido", "lento"], union=uniones, movimiento=["acercar", "alejar", "quieto"], color=color),
            "video": (dict(ritmo=["base", "cortes"]) if una else dict(ritmo=["base", "rapido", "lento"], union=uniones))
            | dict(duracion=["base", "corta"], color=color),
            "habla": dict(ritmo=["base", "rapido"], movimiento=["acercado", "plano"], duracion=["base", "corta"], color=color),
            "carrusel": dict(color=color)}.get(g, {})


def nombre(valor):
    return TEXTO.get(valor, "Como tú")


def para_pantalla(cuenta):
    base = dict(habla=dict(ritmo="Natural", duracion="Hasta 90 s"))
    return {g: [dict(clave=k, nombre=NOMBRES[k], valores=[[v, base.get(g, {}).get(k, nombre(v)) if v == "base" else nombre(v)]
                                                          for v in vs + (["completa"] if (g, k) == ("habla", "duracion") else [])])
                for k, vs in opciones(cuenta, g).items()] for g in GRUPOS}


def permitidos(cuenta):
    apagados = instagram.ajustes(cuenta).get("sin_variar", [])
    return [k for k in NOMBRES if k not in apagados]


def _receta(texto):
    try:
        return {k: v for k, v in json.loads(texto or "{}").items() if k not in ("externa", "pensado")}      # las pensadas con guion no entran a los experimentos
    except ValueError:
        return {}


def _medidas(con, g, ops):
    """{parámetro: {valor: {efecto, n}}} con lo publicado y medido."""
    ps = [p | {k: p["receta"].get(k, vs[0]) for k, vs in ops.items()}
          for p in (x | dict(receta=_receta(x["receta"])) for x in aprendizaje.resultados(con)) if grupo(p["formato"], p["tipo"], p["habla"], p["receta"]) == g]
    return {k: aprendizaje.efectos(ps, k) for k in ops}


def _en_camino(con, g):
    c = Counter()
    for p in con.execute("SELECT p.receta,p.formato,m.tipo,m.habla FROM posts p JOIN post_medios x ON x.post_id=p.id AND x.orden=0"
                         " JOIN medios m ON m.id=x.medio_id WHERE p.estado<>'rechazado'"
                         " AND NOT EXISTS(SELECT 1 FROM metricas t WHERE t.post_id=p.id)"):
        if grupo(p["formato"], p["tipo"], p["habla"], _receta(p["receta"])) == g:
            c.update(_receta(p["receta"]).items())
    return c


def _mejor(valores, medidas):
    """Tu forma habitual manda hasta que otra la supere con claridad y con suficientes publicaciones de ambas."""
    m, minimo = medidas, aprendizaje.MIN_POSTS
    normal = m.get(valores[0], dict(efecto=0, n=0))
    if normal["n"] < minimo:
        return valores[0]
    buenos = [v for v in valores[1:] if m.get(v, dict(n=0))["n"] >= minimo and m[v]["efecto"] - normal["efecto"] >= GANA]
    return max(buenos, key=lambda v: m[v]["efecto"]) if buenos else valores[0]


def elegir(cuenta, con, formato, tipo, habla=0, carpeta=0, azar=random):
    g = grupo(formato, tipo, habla)
    ops = opciones(cuenta, g, carpeta)
    if not ops:
        return ""
    medidas = _medidas(con, g, ops)
    receta = {k: _mejor(vs, medidas[k]) for k, vs in ops.items()}
    if azar.random() < PROBAR:
        camino = _en_camino(con, g)
        libres = [(k, v) for k, vs in ops.items() if k in permitidos(cuenta) for v in vs if v != receta[k]]
        cuenta_ = {x: medidas[x[0]].get(x[1], dict(n=0))["n"] + camino[x] for x in libres}
        faltan = [x for x in libres if cuenta_[x] < aprendizaje.MIN_POSTS]
        if faltan:        # terminar una prueba antes de empezar otra
            k, v = max(faltan, key=lambda x: cuenta_[x])
        elif libres and azar.random() < aprendizaje.EXPLORAR:     # los gustos cambian: repetir la menos vista
            k, v = min(libres, key=lambda x: cuenta_[x])
        else:
            return json.dumps(receta)
        receta |= {k: v, "prueba": k}
    return json.dumps(receta)


def cambiar(cuenta, post, medio, clave, valor):
    """Cambio a mano en una propuesta. También cuenta al medir."""
    r = _receta(post["receta"])
    if clave == "modo" and post["formato"] == "reel" and medio["tipo"] == "video" and valor in ("habla", "visual"):
        return json.dumps({k: r[k] for k in ("musica", "desde", "vol") if k in r} | dict(modo=valor))      # las opciones de un tipo no sirven para el otro
    g = grupo(post["formato"], medio["tipo"], medio["habla"], r)
    ops = opciones(cuenta, g, post["carpeta"])
    if clave not in ops or valor not in ops[clave] + (["completa"] if (g, clave) == ("habla", "duracion") else []):
        raise ValueError("Ese cambio no existe para este contenido")
    r.pop("prueba", None)
    return json.dumps(r | {clave: valor})


def informe(cuenta, con):
    res = []
    for g in GRUPOS:
        ops = opciones(cuenta, g)
        medidas, camino = _medidas(con, g, ops), _en_camino(con, g)
        for k, vs in ops.items():
            normal, gana = medidas[k].get(vs[0], dict(efecto=0, n=0)), _mejor(vs, medidas[k])
            for v in vs[1:]:
                m = medidas[k].get(v, dict(efecto=0, n=0))
                if not m["n"] and not camino[(k, v)]:
                    continue
                if m["n"] < aprendizaje.MIN_POSTS or normal["n"] < aprendizaje.MIN_POSTS:
                    estado = "probando"
                else:
                    dif = m["efecto"] - normal["efecto"]
                    estado = "adoptado" if gana == v else "peor" if dif <= -GANA else "mejor" if dif >= GANA else "igual"
                res.append(dict(grupo=GRUPOS[g], que=f"{NOMBRES[k]}: {nombre(v).lower()}", n=m["n"], normal=normal["n"], estado=estado))
    return res
