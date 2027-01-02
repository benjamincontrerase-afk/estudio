"""Arma propuestas con lo disponible y las reparte en los horarios del perfil."""
import json
import math
import re
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from . import aprendizaje, estilo_capcut, instagram, plan as plan_, variar

MINIMO = {"carrusel": 3, "reel": 4, "historia": 1}


CLIP = 40       # segundos: hasta aquí es un clip que se puede unir con otros
TOPE = {"carrusel": 14, "reel": 14, "historia": 7}
HORAS = {"carrusel": ("12:30", "19:30", "08:00"), "reel": ("18:30", "12:00", "21:30"),
         "historia": ("09:00", "13:30", "20:30", "11:00", "16:00")}


def semanal(cuenta):
    """Cuántas de cada formato por semana: lo que elegiste en la app o, si no, el ritmo del perfil."""
    elegido = instagram.ajustes(cuenta).get("semanal")
    if elegido:
        return {f: int(elegido.get(f, 0)) for f in MINIMO}
    with cuenta.db() as con:
        n = dict(con.execute("SELECT tipo, count(*) FROM medios WHERE estado NOT IN ('error','mapa') GROUP BY tipo").fetchall())
    if n.get("video", 0) > n.get("foto", 0):      # cuenta de videos: el reel manda
        return dict(carrusel=2 if n.get("foto", 0) >= MINIMO["carrusel"] else 0, reel=5, historia=0)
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
                con.execute("UPDATE posts SET estado='rechazado' WHERE id=?", (pid,))      # el número no se reutiliza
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
    return {"carrusel": instagram.ajustes(cuenta).get("fotos_post", 3),
            "reel": max(4, min(10, p.get("fotos_por_reel", 5))), "historia": 1}[formato]


def _libres(con, tipo, carpeta=0):
    return con.execute(
        "SELECT * FROM medios m WHERE tipo=? AND estado='disponible'"
        " AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=m.id)"
        " AND (? IS NULL OR carpeta=? AND retenido=0) ORDER BY rechazos, calidad DESC", (tipo, carpeta, carpeta)).fetchall()


def juntar(videos):
    """Un video hablado o largo va solo. Los clips cortos del mismo momento (los pasos de una receta) se unen en orden."""
    menos = min(v["rechazos"] for v in videos)
    aptos = [v for v in videos if v["rechazos"] == menos]
    primero = aptos[0]
    if primero["habla"] or (primero["segundos"] or 99) > CLIP:
        return [primero]
    grupo = [v for v in aptos if v["salida"] == primero["salida"] and not v["habla"] and (v["segundos"] or 99) <= CLIP]
    return sorted(sorted(grupo, key=lambda v: -v["calidad"])[:8], key=lambda v: v["tomada"])


def _variado(fotos, n):
    """Las mejores que además se vean distintas entre sí. Vienen ordenadas de mejor a peor."""
    lejos = lambda a, b: min((int(a["huella"] or "0", 16) ^ int(b["huella"] or "0", 16)).bit_count(), 256 if abs((a["tomada"] or 0) - (b["tomada"] or 0)) > 40 else 60)
    van, resto = [], list(fotos)
    for minimo in (95, 70, 45, -1):
        for f in list(resto):
            if len(van) < n and all(lejos(f, v) > minimo for v in van):
                van.append(f)
                resto.remove(f)
    return van


def _elegir(cuenta, con, formato, carpeta=0):
    if formato == "reel":
        videos = _libres(con, "video", carpeta)
        if videos:
            clips = juntar(videos)
            if sum(v["segundos"] or 3 for v in clips) >= 3:      # Instagram no acepta reels más cortos
                return [v["id"] for v in clips]
    grupos = defaultdict(list)
    for f in _libres(con, "foto", carpeta):
        grupos[aprendizaje.tema(f["especie"], f["salida"])].append(f)
    n = tamano(cuenta, formato)
    aptos = {k: g for k, g in grupos.items() if len(g) >= min(MINIMO[formato], n)}
    if not aptos and formato != "historia":     # fotos sueltas de distintos días: una selección variada
        todas = sorted((f for g in grupos.values() for f in g), key=lambda f: (f["rechazos"], -f["calidad"]))
        return [f["id"] for f in _variado(todas, n)] if len(todas) >= min(MINIMO[formato], n) else []
    if not aptos and formato == "historia":      # sin fotos, un clip sirve; los hablados se guardan para reels
        clips = [v for v in _libres(con, "video", carpeta) if not v["habla"]]
        return [clips[-1]["id"]] if len(clips) > 3 else []
    if not aptos:
        return []
    menos = min(g[0]["rechazos"] for g in aptos.values())   # lo ya rechazado queda para el final
    aptos = {k: g for k, g in aptos.items() if g[0]["rechazos"] == menos}
    grupo = aptos[aprendizaje.elegir_tema(con, list(aptos))]
    # Las historias usan lo más modesto: lo mejor se guarda para el feed.
    return [grupo[-1]["id"]] if formato == "historia" else [f["id"] for f in _variado(grupo, n)]


def _turno_de_carpetas(cuenta, con):
    """Primero la carpeta que lleva más tiempo sin una propuesta, así ninguna acapara la semana."""
    ultima = dict(con.execute("SELECT carpeta, max(id) FROM posts GROUP BY carpeta").fetchall())
    return sorted([0] * bool(instagram.ajustes(cuenta).get("general_auto", True)) + [r[0] for r in con.execute("SELECT id FROM carpetas WHERE archivada=0 AND auto=1")], key=lambda c: ultima.get(c, 0))


def crear(cuenta, con, formato, medios, carpeta):
    m = con.execute("SELECT tipo,habla FROM medios WHERE id=?", (medios[0],)).fetchone()
    pid = con.execute("INSERT INTO posts(formato,estado,carpeta,angulo,receta) VALUES(?,'propuesto',?,?,?)",
                      (formato, carpeta, "" if formato == "historia" else aprendizaje.elegir_angulo(con),
                       variar.elegir(cuenta, con, formato, m["tipo"], m["habla"], carpeta))).lastrowid
    con.executemany("INSERT INTO post_medios VALUES(?,?,?)", [(pid, x, i) for i, x in enumerate(medios)])
    return pid


def a_mano(cuenta, formato, medios):
    """Tú eliges el material y el orden; la app edita y escribe."""
    if formato not in MINIMO:
        raise ValueError("Formato no válido")
    if not medios or len(set(medios)) != len(medios):
        raise ValueError("Elige al menos una foto o video")
    with cuenta.db() as con:
        filas = {r["id"]: r for r in con.execute(
            f"SELECT id,tipo,carpeta,segundos FROM medios m WHERE id IN ({','.join('?' * len(medios))}) AND estado<>'error'"
            " AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=m.id)", medios)}
        if len(filas) != len(medios):
            raise ValueError("Algo de lo elegido ya está en otra propuesta")
        tipos = {r["tipo"] for r in filas.values()}
        if len(tipos) > 1:
            raise ValueError("Elige solo videos o solo fotos")
        if formato == "carrusel" and (tipos != {"foto"} or len(medios) > 10):
            raise ValueError("Un post lleva entre 1 y 10 fotos")
        if formato == "historia" and len(medios) > 1:
            raise ValueError("Una historia lleva una sola foto o video")
        if formato == "reel" and (len(medios) > 12 or tipos == {"foto"} and len(medios) < 2 or
                                  tipos == {"video"} and sum(r["segundos"] or 3 for r in filas.values()) < 3):
            raise ValueError("Un reel lleva hasta 12 videos, o entre 2 y 12 fotos, y dura al menos 3 segundos")
        con.execute(f"UPDATE medios SET estado='disponible', retenido=0 WHERE id IN ({','.join('?' * len(medios))})", medios)
        return crear(cuenta, con, formato, medios, filas[medios[0]]["carpeta"] or 0)


def proponer(cuenta):
    """Mantiene un colchón de días por revisar o ya aprobados. Devuelve los ids creados."""
    por_semana = {f: n for f, n in semanal(cuenta).items() if n and f != "historia"}      # las historias llegan en series, de Claude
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
                medios = carpeta = None
                for carpeta in _turno_de_carpetas(cuenta, con):
                    medios = _elegir(cuenta, con, formato, carpeta)
                    if medios:
                        break
                if not medios:
                    falta[formato] = 0
                    continue
                pid = crear(cuenta, con, formato, medios, carpeta)
                creados.append(pid)
                falta[formato] -= 1
                avance = True
            if not avance:
                break
    return creados


# Interés típico por hora del PC. Los estudios de Instagram ponen la noche, de 6 a 11, por sobre el resto del día
TIPICO = {h: .85 for h in range(7, 18)} | {12: .95, 18: 1.05, 19: 1.1, 20: 1.08, 21: 1.}


def mejor_hora(cuenta):
    """La hora que mejor le ha ido a esta cuenta. Con pocas publicaciones manda lo típico, y va aprendiendo sola."""
    from . import kpis
    ms = [m for m in kpis.leer(cuenta).get("medios", {}).values() if (m.get("alcance") or 0) >= 30 and time.time() - m["publicado"] > 2 * 86400]
    por, horas = defaultdict(list), defaultdict(list)
    for m in ms:
        por[m["formato"]].append(m["alcance"])
    for m in ms:
        xs = sorted(por[m["formato"]])
        horas[time.localtime(m["publicado"]).tm_hour].append(min(2, m["alcance"] / (xs[len(xs) // 2] or 1)))
    return max(TIPICO, key=lambda h: TIPICO[h] * (sum(horas[h]) + 4) / (len(horas[h]) + 4))


def en_orden(con, titulo):
    """Las partes 1, 2 y 3 de una historia salen en orden, aunque se aprueben al revés."""
    m = re.fullmatch(r"(.+), parte (\d+)", titulo or "")
    if not m:
        return
    ps = []
    for p in con.execute("SELECT id,gancho,programado FROM posts WHERE estado='aprobado' AND programado>?", (time.time() + 600,)).fetchall():
        x = re.fullmatch(r"(.+), parte (\d+)", p["gancho"] or "")
        if x and x[1] == m[1]:
            ps.append((int(x[2]), p["id"], p["programado"]))
    turnos = sorted(t for _, _, t in ps)
    con.executemany("UPDATE posts SET programado=NULL WHERE id=?", [(i,) for _, i, _ in ps])
    con.executemany("UPDATE posts SET programado=? WHERE id=?", [(t, i) for (_, i, _), t in zip(sorted(ps), turnos)])


def movibles(con, ahora=None):
    """Lo que ya tiene fecha pero falta: al llegar una tanda nueva, se vuelve a mezclar con ella."""
    return con.execute("SELECT * FROM posts WHERE estado='aprobado' AND formato<>'historia' AND pedido=0 AND programado>? ORDER BY programado", ((ahora or time.time()) + plan_.FIJO,)).fetchall()


def elegidas(con):
    """A lo que ya le dijiste Va y todavía no tiene fecha."""
    xs = []
    for p in con.execute("SELECT * FROM posts WHERE estado='propuesto' AND formato<>'historia' ORDER BY id").fetchall():
        r = json.loads(p["receta"] or "{}")
        ex = r.get("externa")
        if (ex.get("elegida") and not ex.get("agendar") and not ex.get("demo") if ex else r.get("va")) and p["caption"].strip() and p["render"] != "error":
            xs.append(p)
    return xs


PARTE = re.compile(r"(.+), parte (\d+)")


def _siguiente(estos, quedan, t, puestos, mapa, total):
    """Qué conviene publicar ese día entre estos. quedan: todo lo que falta. puestos: [(cuándo, post o nada, tema)] de lo que ya tiene fecha, en orden.

    Las partes de una historia van en orden y separadas por dos días o más, pero sin perderse. El mismo tema no va dos veces seguidas, y cada viaje se reparte.
    """
    de = lambda p: (lambda m: (m[1], int(m[2])) if m else None)(PARTE.fullmatch(p["gancho"] or "")) if p else None
    resumen = lambda p: "resumen" in str(plan_._ficha(p).get("nombre", "")).lower()
    dia = lambda u: datetime.fromtimestamp(u).date()
    dias = lambda u: (dia(t) - dia(u)).days
    partes, abren = [x for p in quedan if (x := de(p))], {p["carpeta"] for p in quedan if resumen(p)}
    hechas, atras = Counter(tm[1] for _, p, tm in puestos if p), [x for x in puestos if x[0] < t][::-1]

    def nota(p):
        x, tm = de(p), plan_.tema(mapa, p)
        ultima = next((dias(u) for u, q, _ in atras if (y := de(q)) and x and y[0] == x[0] and y[1] < x[1]), None)
        toca = ultima is not None and ultima >= 2
        return ((ultima is not None and ultima < 2) * 20      # la parte que sigue, nunca al otro día
                - (2 + min(3, ultima - 2) if toca else 0)      # y tampoco se hace esperar
                + sum(w * plan_.roce(tm, y) for w, (_, _, y) in zip((6 if not toca else 1.5, 2, 1), atras))
                + 1.2 * max(0, sum(plan_.roce(tm, y) == 1 for u, _, y in atras if dias(u) < 7) - (2 if x else 1))
                + 2 * (hechas[tm[1]] + .5) / total[tm[1]], p["id"])

    puede = [p for p in estos if (p["carpeta"] not in abren or resumen(p))      # el resumen abre el viaje: promete lo que viene
             and not ((x := de(p)) and any(y[0] == x[0] and y[1] < x[1] for y in partes))]
    return min(puede or estos, key=nota)


def _cabe(dias, dia, tope):
    """Si publicar ese día mantiene el ritmo de tope por semana, repartido parejo: ningún tramo de días se carga de más."""
    ds = [(x - dia).days for x in dias]
    return all(1 + sum(-k <= d < largo - k for d in ds) <= -(-largo * tope // 7) for largo in range(1, 8) for k in range(largo))


def dias_libres(cuenta, con, n, ahora=None, sin=()):
    """Los próximos n turnos, uno por día como mucho, a la mejor hora de la cuenta y sin pasar de lo que eligió publicar por semana."""
    s = semanal(cuenta)
    tope = min(7, s["carrusel"] + s["reel"]) or 7
    ahora = datetime.fromtimestamp(ahora or time.time())
    llenos = {datetime.fromtimestamp(r[0]).date() for r in con.execute(f"SELECT coalesce(programado,publicado) FROM posts WHERE id NOT IN ({','.join(str(int(i)) for i in sin) or 0}) AND estado IN ('aprobado','listo','publicando','publicado') AND formato<>'historia' AND coalesce(programado,publicado) IS NOT NULL")}
    for (r,) in con.execute("SELECT receta FROM posts WHERE estado='propuesto' AND receta LIKE '%\"turno\"%'").fetchall():      # ya tienen fecha, y su video se está creando
        x = json.loads(r).get("externa") or {}
        if x.get("agendar") and x.get("turno"):
            llenos.add(datetime.fromtimestamp(x["turno"]).date())
    h, res = mejor_hora(cuenta), []
    for d in range(730):
        t = (ahora + timedelta(days=d)).replace(hour=h, minute=10, second=0, microsecond=0)
        cerca = [x for x in llenos if abs((x - t.date()).days) < 7]
        if t > ahora + timedelta(minutes=30) and t.date() not in llenos and (tope == 7 or _cabe(cerca, t.date(), tope)):
            llenos.add(t.date())
            res.append(t.timestamp())
            if len(res) >= n:
                break
    return res


def _es_reel(f):
    return f == "reel"


def _pipeline(con):
    """Reels que ya van en camino: les dijiste Va y todavía les falta la voz, los textos o la música."""
    n = 0
    for (r,) in con.execute("SELECT receta FROM posts WHERE estado='propuesto' AND formato='reel' AND render<>'error'").fetchall():
        ex = json.loads(r or "{}").get("externa") or {}
        n += bool(ex.get("gusta") and not ex.get("elegida") and not ex.get("demo"))
    return n


def repartir(cuenta, con, ps, ahora=None):
    """(orden, turnos, reservados): cada día lleva lo que le toca según tu semana. Si toca reel y vienen en camino, ese día se les guarda."""
    sin, mapa = {p["id"] for p in ps if p["estado"] == "aprobado"}, plan_.temas(cuenta)
    s, quedan, total = semanal(cuenta), [*ps], Counter(plan_.tema(mapa, p)[1] for p in ps)
    puestos = [(t, None, y) for t, y in plan_.del_feed(con, mapa, sin)]
    r, todo = s["reel"], s["reel"] + s["carrusel"]
    vienen = _pipeline(con) if r and s["carrusel"] else 0
    desde = (ahora or time.time()) - 6 * 86400
    hay = [(t, _es_reel(f)) for t, f in con.execute("SELECT coalesce(programado,publicado),formato FROM posts WHERE estado IN ('aprobado','listo','publicando','publicado')"
                                                   " AND formato<>'historia' AND coalesce(programado,publicado)>? AND id NOT IN (" + (",".join(str(int(i)) for i in sin) or "0") + ")", (desde,))]
    orden, turnos, reservados = [], [], []
    for t in dias_libres(cuenta, con, len(ps) + vienen, ahora, sin):
        if not quedan:
            break
        antes = [x for u, x in hay if u < t]
        toca = bool(r) and sum(antes) * todo < r * (len(antes) + 1)
        de_el = [p for p in quedan if _es_reel(p["formato"]) == toca]
        if toca and not de_el and vienen and t > (ahora or time.time()) + 2 * 86400 and not (reservados and (not turnos or reservados[-1] > turnos[-1])):      # un reel no alcanza a estar hoy ni mañana, y nunca dos días guardados seguidos
            vienen -= 1
            reservados.append(t)
            hay.append((t, True))
            continue
        p = _siguiente(de_el or quedan, quedan, t, sorted(puestos, key=lambda x: x[0]), mapa, total)
        quedan.remove(p)
        puestos.append((t, p, plan_.tema(mapa, p)))
        orden.append(p)
        turnos.append(t)
        hay.append((t, _es_reel(p["formato"])))
    return orden, turnos, reservados


def rellenar(cuenta, ahora=None):
    """Un día guardado para un reel que no llegó: la última foto de la agenda se adelanta, 3 horas antes."""
    ahora, x = ahora or time.time(), instagram.ajustes(cuenta)
    rs = x.get("reservados") or []
    if not rs or min(rs) > ahora + 3 * 3600:
        return
    toca = [t for t in rs if t <= ahora + 3 * 3600]
    with cuenta.db() as con:
        for t in toca:
            dia = datetime.fromtimestamp(t).date()
            ocupado = any(datetime.fromtimestamp(u).date() == dia for (u,) in con.execute("SELECT coalesce(programado,publicado) FROM posts WHERE estado IN ('aprobado','listo','publicando','publicado')"
                                                                                       " AND formato<>'historia' AND coalesce(programado,publicado) IS NOT NULL"))
            p = con.execute("SELECT id FROM posts WHERE estado='aprobado' AND formato='carrusel' AND pedido=0 AND programado>? ORDER BY programado DESC LIMIT 1", (t + 86400,)).fetchone()
            if t > ahora and not ocupado and p:      # si el PC estaba apagado a esa hora, no se publica a deshora
                con.execute("UPDATE posts SET programado=? WHERE id=?", (t, p["id"]))
    instagram.guardar_ajustes(cuenta, reservados=[t for t in rs if t not in toca])


def siguiente_turno(cuenta, con, formato, ahora=None):
    ahora = datetime.fromtimestamp(ahora or time.time())
    if formato != "historia" and estilo_capcut.sigue(cuenta):      # quien solo sube y decide: una publicación al día, a su mejor hora
        return dias_libres(cuenta, con, 1, ahora.timestamp())[0]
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


def reels_posibles(videos):
    """Cuántos reels salen de los videos libres: los clips de un mismo momento van juntos."""
    quedan, n = [dict(v) for v in videos], 0
    while quedan:
        usa = juntar(quedan)
        n += sum(v["segundos"] or 3 for v in usa) >= 3
        ids = {v["id"] for v in usa}
        quedan = [v for v in quedan if v["id"] not in ids]
    return n


def material(cuenta):
    """En qué está lo que subiste y para cuántos días alcanza cada formato al ritmo actual."""
    s = semanal(cuenta)
    with cuenta.db() as con:
        libres, videos = len(_libres(con, "foto", None)), _libres(con, "video", None)
        total = con.execute("SELECT count(*) FROM medios WHERE estado NOT IN ('error','mapa')").fetchone()[0]
        uso = dict(con.execute("SELECT CASE WHEN p.estado='publicado' THEN 'publicados' ELSE 'en_uso' END, count(*) FROM post_medios x"
                               " JOIN posts p ON p.id=x.post_id GROUP BY 1").fetchall())
    n_reels = reels_posibles(videos)
    con_fotos = s["reel"] and not n_reels      # sin videos, los reels se arman con fotos
    gasto = s["carrusel"] * tamano(cuenta, "carrusel") + (s["reel"] * tamano(cuenta, "reel") if con_fotos else 0)
    fotos_dias = round(7 * libres / gasto, 1) if gasto else None
    por = dict(carrusel=fotos_dias if s["carrusel"] else None, historia=None,      # no gastan material: una toma puede estar además en un reel
              
               reel=None if not s["reel"] else fotos_dias if con_fotos else round(7 * n_reels / s["reel"], 1))
    dias = [d for d in por.values() if d is not None]
    return dict(fotos=libres, videos=len(videos), reels=n_reels, total=total, en_uso=uso.get("en_uso", 0), publicados=uso.get("publicados", 0),
                apartados=max(0, total - libres - len(videos) - sum(uso.values())), por=por, fotos_post=tamano(cuenta, "carrusel"),
                gasto_semanal=gasto or s["reel"], dias=min(dias) if dias else 0)
