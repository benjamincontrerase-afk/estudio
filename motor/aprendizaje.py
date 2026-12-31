"""Aprende de los resultados sin volverse repetitivo.

Cada post se compara solo con otros del MISMO formato (un reel siempre alcanza distinto que un carrusel).
Con pocos datos el efecto se encoge hacia cero, así una casualidad no manda sobre la estrategia.
"""
import json
import math
import random
import time
from collections import Counter, defaultdict
from statistics import median

ANGULOS = {
    "pregunta": "una pregunta que dé ganas de responder",
    "reto": "un reto visual: encontrar, contar o adivinar",
    "comportamiento": "qué está pasando en la imagen",
    "detalle": "un detalle que casi nadie nota en la foto",
    "humor": "humor ligero sobre la pose o la expresión",
    "contemplativo": "muy pocas palabras, deja hablar a la foto",
}
CAMPOS = ("alcance", "envios", "guardados", "me_gusta", "comentarios")
MIN_POSTS = 4        # menos que esto no se presenta como conclusión
EMPUJE = 7           # cuánto se favorece lo que rinde
EXPLORAR = .25       # 1 de cada 4 propuestas prueba algo distinto a lo que ya gana


def anotar(cuenta, post_id, datos):
    limpio = {}
    for c in CAMPOS:
        if datos.get(c) not in (None, ""):
            n = int(datos[c])
            if n < 0:
                raise ValueError("Los números no pueden ser negativos")
            limpio[c] = n
    if not limpio.get("alcance"):
        raise ValueError("Falta el alcance")
    with cuenta.db() as con:
        if not con.execute("SELECT 1 FROM posts WHERE id=? AND estado='publicado'", (post_id,)).fetchone():
            raise ValueError("Ese contenido no está publicado")
        con.execute("INSERT INTO metricas VALUES(?,?,?)", (post_id, time.time(), json.dumps(limpio)))


def tema(especie, salida):
    return especie.lower() or f"salida {salida}"


def resultados(con):
    """Última lectura de cada post, con su puntaje: 0 = lo normal para su formato, +0.7 = cerca del doble."""
    filas = con.execute(
        "SELECT p.id,p.formato,p.angulo,p.caption,p.publicado,t.datos,m.especie,m.salida,m.sha,m.tipo,m.habla,p.receta FROM posts p"
        " JOIN metricas t ON t.rowid=(SELECT max(rowid) FROM metricas WHERE post_id=p.id)"
        " JOIN post_medios x ON x.post_id=p.id AND x.orden=0 JOIN medios m ON m.id=x.medio_id"
        " WHERE p.estado='publicado' AND p.prueba='' ORDER BY p.publicado")      # los de prueba los ve otro público: no se comparan.fetchall()
    posts = []
    for f in filas:
        d = json.loads(f["datos"])
        a = d["alcance"]
        # Los envíos pesan más: son la señal ligada a llegar a gente nueva.
        interes = (4 * d.get("envios", 0) + 2 * d.get("guardados", 0) + d.get("comentarios", 0) + d.get("me_gusta", 0)) / a
        posts.append(dict(f) | d | dict(interes=interes, tema=tema(f["especie"], f["salida"]),
                                        hora=time.strftime("%H h", time.localtime(f["publicado"]))))
    por_formato = defaultdict(list)
    for p in posts:
        por_formato[p["formato"]].append(p)
    for grupo in por_formato.values():
        ma = median(p["alcance"] for p in grupo)
        mi = median(p["interes"] for p in grupo) or .01
        for p in grupo:
            bruto = .5 * math.log(p["alcance"] / ma) + .5 * math.log(max(p["interes"], mi / 8) / mi)
            p["puntaje"] = max(-1.5, min(1.5, bruto))   # un viral no define todo
    return posts


def efectos(posts, rasgo):
    g = defaultdict(list)
    for p in posts:
        if p[rasgo]:
            g[p[rasgo]].append(p["puntaje"])
    return {k: dict(efecto=sum(v) / (len(v) + 3), n=len(v)) for k, v in g.items()}


def _recientes(con, n=10):
    """Lo último publicado, agendado o propuesto: es lo que se verá junto en el perfil."""
    return [(r["angulo"], tema(r["especie"], r["salida"])) for r in con.execute(
        "SELECT p.angulo,m.especie,m.salida FROM posts p JOIN post_medios x ON x.post_id=p.id AND x.orden=0"
        " JOIN medios m ON m.id=x.medio_id WHERE p.estado<>'rechazado' ORDER BY p.id DESC LIMIT ?", (n,))]


def _elegir(opciones, efecto, recientes, azar):
    """opciones: claves posibles. Primero variedad, después lo que rinde."""
    recientes = list(recientes)
    vistos = Counter(recientes)
    tope = max(2, len(recientes) * .4)
    aptas = [o for o in opciones if o not in recientes[:2] and vistos[o] < tope] \
        or [o for o in opciones if o not in recientes[:1]] or list(opciones)
    if azar.random() < EXPLORAR:                       # explorar: lo aún sin probar bien, o cualquiera
        nuevas = [o for o in aptas if efecto.get(o, {"n": 0})["n"] < MIN_POSTS]
        return azar.choice(nuevas or aptas)
    pesos = [math.exp(EMPUJE * efecto.get(o, {"efecto": 0})["efecto"]) for o in aptas]
    return azar.choices(aptas, pesos)[0]


def elegir_tema(con, temas, azar=random):
    return _elegir(temas, efectos(resultados(con), "tema"), [t for _, t in _recientes(con)], azar)


def elegir_angulo(con, azar=random):
    return _elegir(list(ANGULOS), efectos(resultados(con), "angulo"), [a for a, _ in _recientes(con)], azar)


def para_redactar(con):
    """Contexto para que el próximo caption aprenda del rendimiento real."""
    ps = [p for p in resultados(con) if p["caption"]]
    if len(ps) < MIN_POSTS * 2:
        return None
    ps.sort(key=lambda p: p["puntaje"])
    return dict(rindieron_mejor=[p["caption"][:300] for p in ps[-3:]], rindieron_peor=[p["caption"][:300] for p in ps[:3]])


def informe(cuenta):
    with cuenta.db() as con:
        ps = resultados(con)
        faltan = [dict(r) for r in con.execute(
            "SELECT p.id,p.formato,p.caption,p.publicado,m.sha FROM posts p JOIN post_medios x ON x.post_id=p.id AND x.orden=0"
            " JOIN medios m ON m.id=x.medio_id WHERE p.estado='publicado' AND p.publicado<? AND p.ig_id=''"
            " AND NOT EXISTS(SELECT 1 FROM metricas t WHERE t.post_id=p.id) ORDER BY p.publicado", (time.time() - 2 * 86400,))]
    bien, mal, pronto = [], [], 0
    for rasgo, nombre in (("tema", "Tema"), ("angulo", "Enfoque"), ("hora", "Hora")):
        for k, e in efectos(ps, rasgo).items():
            if rasgo == "tema" and k.startswith("salida "):
                continue  # sin especie confirmada no dice nada útil
            if e["n"] < MIN_POSTS:
                pronto += 1
            elif abs(e["efecto"]) >= .1:
                (bien if e["efecto"] > 0 else mal).append(dict(que=f"{nombre}: {k}", n=e["n"], efecto=round(e["efecto"], 2)))
    bien.sort(key=lambda x: -x["efecto"])
    mal.sort(key=lambda x: x["efecto"])
    mejores = sorted(ps, key=lambda p: -p["puntaje"])[:3]
    return dict(medidos=len(ps), minimo=MIN_POSTS * 2, bien=bien[:5], mal=mal[:5], pronto=pronto, faltan=faltan,
                mejores=[{k: p.get(k, 0) for k in ("id", "formato", "sha", "caption", *CAMPOS)} for p in mejores])
