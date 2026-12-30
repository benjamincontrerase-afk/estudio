"""Arma propuestas con lo disponible y las reparte en los horarios del perfil."""
import math
import time
from collections import defaultdict
from datetime import datetime, timedelta

from . import aprendizaje, instagram, variar

MINIMO = {"carrusel": 3, "reel": 4, "historia": 1}


TOPE = {"carrusel": 14, "reel": 14, "historia": 35}
HORAS = {"carrusel": ("12:30", "19:30", "08:00"), "reel": ("18:30", "12:00", "21:30"),
         "historia": ("09:00", "13:30", "20:30", "11:00", "16:00")}


def semanal(cuenta):
    """Cuántas de cada formato por semana: lo que elegiste en la app o, si no, el ritmo del perfil."""
    elegido = instagram.ajustes(cuenta).get("semanal")
    if elegido:
        return {f: int(elegido.get(f, 0)) for f in MINIMO}
    return {f: min(TOPE[f], 7 * sum(h["formato"] == f for h in cuenta.perfil["horarios"])) for f in MINIMO}


def elegir_semana(cuenta, pedido):
    n = {}
    for f in MINIMO:
        n[f] = int(pedido.get(f, 0))
        if not 0 <= n[f] <= TOPE[f]:
            raise ValueError(f"El máximo es {TOPE[f]} por semana")
    instagram.guardar_ajustes(cuenta, semanal=n)
    with cuenta.db() as con:      # si bajaste el ritmo, sobran propuestas: se sueltan las que no has tocado
        for f in MINIMO:
            hay = con.execute("SELECT count(*) FROM posts WHERE formato=? AND estado IN ('propuesto','aprobado')", (f,)).fetchone()[0]
            for (pid,) in con.execute("SELECT id FROM posts WHERE formato=? AND estado='propuesto' AND tocado=0 ORDER BY id DESC LIMIT ?",
                                      (f, max(0, hay - n[f]))).fetchall():
                con.execute("DELETE FROM post_medios WHERE post_id=?", (pid,))
                con.execute("DELETE FROM posts WHERE id=?", (pid,))
    return n


def plan(cuenta):
    """{formato: [(día de la semana, hora)]}, repartido parejo y sin que dos formatos caigan a la misma hora."""
    propias = {f: [h["hora"] for h in cuenta.perfil["horarios"] if h["formato"] == f] for f in MINIMO}
    usadas, res = {h for v in propias.values() for h in v}, {}
    for corre, (f, n) in enumerate(semanal(cuenta).items()):
        horas = propias[f] + [h for h in HORAS[f] if h not in usadas]
        usadas.update(horas)
        por_dia = [n // 7] * 7
        for i in range(n % 7):
            por_dia[(i * 7 // (n % 7) + corre) % 7] += 1
        res[f] = [(d, h) for d in range(7) for h in sorted(horas[:por_dia[d]])]
    return res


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
    por_semana = {f: n for f, n in semanal(cuenta).items() if n}
    dias = 7 if instagram.ajustes(cuenta).get("semanal") else cuenta.perfil.get("dias_de_colchon", 3)
    creados = []
    with cuenta.db() as con:
        falta = {}
        for formato, n in por_semana.items():
            hay = con.execute("SELECT count(*) FROM posts WHERE formato=? AND estado IN ('propuesto','aprobado')",
                              (formato,)).fetchone()[0]
            falta[formato] = math.ceil(n * dias / 7) - hay
        while any(v > 0 for v in falta.values()):
            avance = False
            for formato in por_semana:
                if falta[formato] <= 0:
                    continue
                medios = _elegir(cuenta, con, formato)
                if not medios:
                    falta[formato] = 0
                    continue
                tipo = con.execute("SELECT tipo FROM medios WHERE id=?", (medios[0],)).fetchone()[0]
                pid = con.execute("INSERT INTO posts(formato,estado,angulo,receta) VALUES(?,'propuesto',?,?)",
                                  (formato, "" if formato == "historia" else aprendizaje.elegir_angulo(con),
                                   variar.elegir(cuenta, con, formato, tipo))).lastrowid
                con.executemany("INSERT INTO post_medios VALUES(?,?,?)", [(pid, m, i) for i, m in enumerate(medios)])
                creados.append(pid)
                falta[formato] -= 1
                avance = True
            if not avance:
                break
    return creados


def siguiente_turno(cuenta, con, formato, ahora=None):
    ahora = datetime.fromtimestamp(ahora or time.time())
    turnos = plan(cuenta)[formato]
    if not turnos:      # aprobaste algo de un formato que ya no está en tu semana
        turnos = [(d, HORAS[formato][0]) for d in range(7)]
    ocupados = {r[0] for r in con.execute("SELECT programado FROM posts WHERE estado IN ('aprobado','listo')")}
    for d in range(366):
        dia = ahora + timedelta(days=d)
        for _, hora in (x for x in turnos if x[0] == dia.weekday()):
            h, m = map(int, hora.split(":"))
            t = dia.replace(hour=h, minute=m, second=0, microsecond=0)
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
    gasto = sum(n * tamano(cuenta, f) for f, n in semanal(cuenta).items())
    with cuenta.db() as con:
        libres = len(_libres(con, "foto"))
        videos = len(_libres(con, "video"))
    return dict(fotos=libres, videos=videos, gasto_semanal=gasto, dias=round(7 * libres / gasto, 1) if gasto else 0)
