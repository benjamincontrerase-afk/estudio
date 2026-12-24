"""Arma propuestas con lo disponible y las reparte en los horarios del perfil."""
import time
from collections import defaultdict
from datetime import datetime, timedelta

from . import aprendizaje

MINIMO = {"carrusel": 3, "reel": 4, "historia": 1}


def tamano(cuenta, formato):
    p = cuenta.perfil
    return {"carrusel": max(3, min(10, p.get("fotos_por_carrusel", 5))),
            "reel": max(4, min(10, p.get("fotos_por_reel", 5))), "historia": 1}[formato]


def _libres(con, tipo):
    return con.execute(
        "SELECT * FROM medios m WHERE tipo=? AND estado='disponible'"
        " AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=m.id)"
        " ORDER BY rechazos, calidad DESC", (tipo,)).fetchall()


def _elegir(cuenta, con, formato):
    if formato == "reel":
        videos = _libres(con, "video")
        if videos:
            return [videos[0]["id"]]
    grupos = defaultdict(list)
    for f in _libres(con, "foto"):
        grupos[aprendizaje.tema(f["especie"], f["salida"])].append(f)
    n = tamano(cuenta, formato)
    aptos = {k: g for k, g in grupos.items() if len(g) >= MINIMO[formato]}
    if not aptos and formato != "historia":     # fotos sueltas de distintos días: una selección variada
        todas = sorted((f for g in grupos.values() for f in g), key=lambda f: (f["rechazos"], -f["calidad"]))
        return [f["id"] for f in todas[:n]] if len(todas) >= MINIMO[formato] else []
    if not aptos:
        return []
    menos = min(g[0]["rechazos"] for g in aptos.values())   # lo ya rechazado queda para el final
    aptos = {k: g for k, g in aptos.items() if g[0]["rechazos"] == menos}
    grupo = aptos[aprendizaje.elegir_tema(con, list(aptos))]
    # Las historias usan lo más modesto: lo mejor se guarda para el feed.
    return [grupo[-1]["id"]] if formato == "historia" else [f["id"] for f in grupo[:n]]


def proponer(cuenta):
    """Mantiene un colchón de días por revisar o ya aprobados. Devuelve los ids creados."""
    por_dia = defaultdict(int)
    for h in cuenta.perfil["horarios"]:
        por_dia[h["formato"]] += 1
    dias = cuenta.perfil.get("dias_de_colchon", 3)
    creados = []
    with cuenta.db() as con:
        falta = {}
        for formato, n in por_dia.items():
            hay = con.execute("SELECT count(*) FROM posts WHERE formato=? AND estado IN ('propuesto','aprobado')",
                              (formato,)).fetchone()[0]
            falta[formato] = n * dias - hay
        while any(v > 0 for v in falta.values()):
            avance = False
            for formato in por_dia:
                if falta[formato] <= 0:
                    continue
                medios = _elegir(cuenta, con, formato)
                if not medios:
                    falta[formato] = 0
                    continue
                pid = con.execute("INSERT INTO posts(formato,estado,angulo) VALUES(?,'propuesto',?)",
                                  (formato, "" if formato == "historia" else aprendizaje.elegir_angulo(con))).lastrowid
                con.executemany("INSERT INTO post_medios VALUES(?,?,?)", [(pid, m, i) for i, m in enumerate(medios)])
                creados.append(pid)
                falta[formato] -= 1
                avance = True
            if not avance:
                break
    return creados


def siguiente_turno(cuenta, con, formato, ahora=None):
    ahora = datetime.fromtimestamp(ahora or time.time())
    horas = sorted(h["hora"] for h in cuenta.perfil["horarios"] if h["formato"] == formato)
    if not horas:
        raise ValueError(f"El perfil no tiene horarios para {formato}")
    ocupados = {r[0] for r in con.execute("SELECT programado FROM posts WHERE estado IN ('aprobado','listo')")}
    for d in range(366):
        for hora in horas:
            h, m = map(int, hora.split(":"))
            t = (ahora + timedelta(days=d)).replace(hour=h, minute=m, second=0, microsecond=0)
            if t > ahora and t.timestamp() not in ocupados:
                return t.timestamp()
    raise ValueError("No hay turnos libres")


def vencidos(cuenta):
    """Lo aprobado cuya hora llegó pasa a 'listo'. Aquí se conectará la publicación automática."""
    with cuenta.db() as con:
        return con.execute("UPDATE posts SET estado='listo' WHERE estado='aprobado' AND programado<=?",
                           (time.time(),)).rowcount


def material(cuenta):
    """Cuántos días alcanzan las fotos libres al ritmo actual."""
    gasto = sum(tamano(cuenta, h["formato"]) for h in cuenta.perfil["horarios"])
    with cuenta.db() as con:
        libres = len(_libres(con, "foto"))
        videos = len(_libres(con, "video"))
    return dict(fotos=libres, videos=videos, gasto_diario=gasto, dias=round(libres / gasto, 1) if gasto else 0)
