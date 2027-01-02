"""El plan: posts, reels e historias en un solo calendario, para que ningún tema canse y lo anterior se siga viendo.

Reglas, en orden de peso: lo de la misma serie va en orden y separado; el mismo tema no sale dos días seguidos; ningún tema llena una semana;
una historia por semana invita a algo que ya está en el perfil; una o dos acompañan lo que se publicó el día anterior.
"""
import json
import time
from collections import Counter
from datetime import datetime, timedelta

FIJO = 36 * 3600       # lo que sale antes de esto ya no se mueve
SEMANA = (1, 2, 1, 3, 1, 2, 1)      # largo de la historia, de lunes a domingo: la mayoría de una sola, y una vez por semana una larga
ACOMPANA = 2           # historias por semana que siguen con el tema del día anterior


def _ficha(p):
    r = json.loads(p["receta"] or "{}")
    return r.get("externa") or r.get("pensado") or {}


def hora(cuenta):
    """La historia va en otro momento del día que la publicación: son dos ocasiones de verte, no una."""
    from .agenda import mejor_hora      # aquí para no cruzar las importaciones
    return (12, 30) if mejor_hora(cuenta) >= 16 else (19, 30)


def temas(cuenta):
    """claude/temas.json: {nombre de la propuesta o de la historia: tema}. Lo escribe Claude. Sin él, el tema es la carpeta.

    "_mixtas": "1,4" son carpetas que no son un viaje: compartirlas no quiere decir nada."""
    try:
        x = json.loads((cuenta.dir / "claude" / "temas.json").read_text("utf-8"))
        return {str(k): str(v).strip().lower() for k, v in x.items()} if isinstance(x, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def tema(mapa, p):
    """(tema, viaje). Dos cosas chocan si comparten cualquiera de los dos."""
    f = _ficha(p)
    viaje = p["carpeta"] or 0
    suyo = mapa.get(f.get("nombre", ""))
    if suyo and str(viaje) in mapa.get("_mixtas", "").replace(" ", "").split(","):
        viaje = 0
    return suyo or (f"carpeta {viaje}" if viaje else f"suelto {p['id']}"), viaje


def roce(a, b):
    """Cuánto se parecen: 1 el mismo tema, .5 solo el mismo viaje."""
    return 0 if not a or not b else 1 if a[0] == b[0] else .5 if a[1] and a[1] == b[1] else 0


def _dia(t):
    return datetime.fromtimestamp(t).date()


def del_feed(con, mapa, sin=()):
    """Lo que ya salió o ya tiene fecha en el perfil: [(cuándo, tema)]."""
    sal = []
    for p in con.execute("SELECT id,formato,carpeta,receta,estado,coalesce(programado,publicado) cuando FROM posts WHERE formato<>'historia' AND estado IN ('propuesto','aprobado','listo','publicando','publicado')").fetchall():
        f = _ficha(p)
        t = f.get("turno") if p["estado"] == "propuesto" and f.get("agendar") else p["cuando"] if p["estado"] != "propuesto" else None
        if t and p["id"] not in sin:
            sal.append((t, tema(mapa, p)))
    return sorted(sal)


def series(con):
    """{serie: [cuadros en orden]} de lo que está por decidir o con fecha."""
    sal = {}
    for p in con.execute("SELECT id,receta,render,carpeta,estado,programado,pedido,formato FROM posts WHERE formato='historia' AND estado IN ('propuesto','aprobado') ORDER BY id").fetchall():
        f = _ficha(p).get("historia")
        if f:
            sal.setdefault(f["serie"], []).append((f.get("n", 1), p))
    return {k: [p for _, p in sorted(v, key=lambda x: x[0])] for k, v in sal.items()}


def por_repartir(con, ahora):
    """(las que gustaron y no tienen fecha, las que tienen fecha y todavía se pueden mover). Si no votó ninguna, entran todas."""
    todas = {k: ps for k, ps in series(con).items() if all(p["render"] == "listo" for p in ps)}
    nuevas = {k: ps for k, ps in todas.items() if all(p["estado"] == "propuesto" for p in ps)}
    gustan = {k: ps for k, ps in nuevas.items() if json.loads(ps[0]["receta"]).get("va")}
    mueve = {k: ps for k, ps in todas.items() if all(p["estado"] == "aprobado" and not p["pedido"] and (p["programado"] or 0) > ahora + FIJO for p in ps)}
    return gustan or ({} if mueve else nuevas), mueve


def historias(cuenta, con, feed=(), sin_feed=(), dias=30, ahora=None):
    """[(serie, cuándo, por qué)] para los próximos días, mirando lo que sale en el perfil. No escribe nada.

    feed: lo que se propone agendar, además de lo que ya tiene fecha. sin_feed: posts que ese plan cambia de día.
    """
    from .agenda import _cabe, semanal      # aquí para no cruzar las importaciones
    ahora = ahora or time.time()
    mapa, hoy = temas(cuenta), datetime.fromtimestamp(ahora)
    nuevas, mueve = por_repartir(con, ahora)
    quedan = {k: dict(ps=ps, tema=tema(mapa, ps[0]), largo=min(3, len(ps)), invita=any(f.get("ig") or f.get("post") for f in (_ficha(p).get("historia") or {} for p in ps))) for k, ps in (nuevas | mueve).items()}
    perfil = sorted([*del_feed(con, mapa, sin_feed), *feed])
    fijas, moviles = {}, {p["id"] for ps in mueve.values() for p in ps}
    for p in con.execute("SELECT id,receta,carpeta,coalesce(programado,publicado) cuando FROM posts WHERE formato='historia' AND estado IN ('aprobado','listo','publicando','publicado') AND coalesce(programado,publicado) IS NOT NULL").fetchall():
        if p["id"] not in moviles:
            f = _ficha(p).get("historia") or {}
            a = fijas.setdefault(_dia(p["cuando"]), dict(tema=tema(mapa, p), invita=False, acompana=False))
            a["invita"] |= bool(f.get("ig") or f.get("post"))
    cada = 4 if sum(x["invita"] for x in quedan.values()) * 3 > len(quedan) else 7      # con mucho bueno en el perfil, se invita más seguido
    a_las = hora(cuenta)
    tope, llenos, total, sal = min(7, semanal(cuenta)["historia"]) or 7, set(fijas), Counter(x["tema"][0] for x in quedan.values()), []
    en = lambda d, n: [x for k, x in fijas.items() if 0 < (d - k).days <= n]
    for n in range(dias + 1):
        t = (hoy + timedelta(days=n)).replace(hour=a_las[0], minute=a_las[1], second=0, microsecond=0)
        d = t.date()
        if not quedan:
            break
        if t <= hoy + timedelta(minutes=20) or d in llenos or not (tope == 7 or _cabe([x for x in llenos if abs((x - d).days) < 7], d, tope)):
            continue
        ayer, cerca = [x["tema"] for x in en(d, 1)], [x["tema"] for x in en(d, 6)] + [y for u, y in perfil if -1 <= (d - _dia(u)).days <= 6]
        del_dia, recien = [y for u, y in perfil if _dia(u) == d], [y for u, y in perfil if (d - _dia(u)).days == 1]
        toca_invitar, acompanan = not any(x["invita"] for x in en(d, cada - 1)), sum(x["acompana"] for x in en(d, 6))
        quiero, resta = SEMANA[d.weekday()], Counter(x["tema"][0] for x in quedan.values())

        def nota(par):
            x = par[1]
            sigue = acompanan < ACOMPANA and any(roce(x["tema"], y) == 1 for y in recien)
            return (4 * max([roce(x["tema"], y) for y in ayer], default=0)
                    + 2.5 * max([roce(x["tema"], y) for y in del_dia], default=0)
                    + 1.3 * max(0, sum(roce(x["tema"], y) for y in cerca) - 1)
                    - (1.8 if sigue else 0)
                    + (-3 if x["invita"] else 0) * toca_invitar + (8 if x["invita"] and not toca_invitar else 0)
                    + .7 * abs(x["largo"] - quiero)
                    - 1.5 * resta[x["tema"][0]] / max(1, total[x["tema"][0]]) - resta[x["tema"][0]] / len(quedan), x["ps"][0]["id"])

        k, x = min(quedan.items(), key=nota)
        sigue = acompanan < ACOMPANA and any(roce(x["tema"], y) == 1 for y in recien)
        sal.append((k, t.timestamp(), "Invita a algo de tu perfil" if x["invita"] else "Sigue con lo que publicaste ayer" if sigue else ""))
        fijas[d] = dict(tema=x["tema"], invita=x["invita"], acompana=sigue)
        llenos.add(d)
        del quedan[k]
    return sal


def agendar_historias(cuenta, dias=30, ahora=None):
    """Escribe el plan de historias. Lo que se movió y ya no cupo vuelve a esperar fecha."""
    with cuenta.db() as con:
        sal = historias(cuenta, con, dias=dias, ahora=ahora)
        if not sal:
            return dict(dias=0)
        todas = series(con)
        _, mueve = por_repartir(con, ahora or time.time())
        con.executemany("UPDATE posts SET estado='propuesto', programado=NULL, receta=json_set(receta,'$.va',json('true')) WHERE id=?", [(p["id"],) for ps in mueve.values() for p in ps])
        usados = {r[0] for r in con.execute("SELECT programado FROM posts WHERE programado IS NOT NULL")}
        for k, t, _ in sal:
            for p in todas[k]:
                while t in usados:
                    t += 1
                con.execute("UPDATE posts SET estado='aprobado', programado=? WHERE id=?", (t, p["id"]))
                usados.add(t)
                t += 90
    return dict(dias=len(sal), desde=sal[0][1], hasta=sal[-1][1])


def resumen(feed, hist, nombres):
    """Qué lleva cada semana, para mirarlo de un vistazo."""
    sem = {}
    for t, f, tm in feed:
        x = sem.setdefault(_dia(t) - timedelta(days=_dia(t).weekday()), dict(reel=0, carrusel=0, historia=0, temas=Counter()))
        x[f] += 1
        x["temas"][tm[0]] += 1
    for t, tm in hist:
        x = sem.setdefault(_dia(t) - timedelta(days=_dia(t).weekday()), dict(reel=0, carrusel=0, historia=0, temas=Counter()))
        x["historia"] += 1
        x["temas"][tm[0]] += 1
    dice = lambda k: nombres.get(k, "otros") if k.startswith("carpeta ") else "" if k.startswith("suelto ") else k
    return [dict(desde=str(k), reel=v["reel"], carrusel=v["carrusel"], historia=v["historia"], temas=[n for n in dict.fromkeys(dice(a) for a, _ in v["temas"].most_common()) if n][:5]) for k, v in sorted(sem.items())]
