"""Propuestas pensadas por Claude: llegan como un plan (cortes + guion), Estudio las arma liviano y, con el visto bueno, en alta.

Llegan en cuentas/<cuenta>/propuestas/<nombre>/propuesta.json. Los videos nunca salen del PC ni viajan: el plan solo nombra clips que ya están aquí.
"""
import json
import re
import shutil
import time

from . import albumes, buzon, capcut, carpetas, gustos, instagram, montaje, musica_libre, previsto, ritmo, video

SOLO_LECTURA = ("normal", "edicion", "clips", "receta", "version", "quitar", "redactar", "nota", "especie")


def _t(d, k, n):
    return str(d.get(k, "") or "").strip()[:n]


def externa(p):
    return json.loads(p["receta"] or "{}").get("externa")


def _plan(x):
    """Solo lo que se entiende: un plan con basura no llega a ffmpeg."""
    partes = []
    for q in x["partes"][:30]:
        cortes = []
        for c in q["cortes"][:40]:
            if not re.fullmatch(r"[0-9a-f]{64}", c["s"]):
                raise ValueError("clip desconocido")
            k = dict(s=c["s"], a=max(0., float(c["a"])), d=min(60., max(.1, float(c.get("d", 1)))), v=min(4., max(.35, float(c.get("v") or 1))), mudo=bool(c.get("mudo")))
            if c.get("z"):
                k["z"] = [min(3., max(1., float(c["z"][0]))), *(min(1., max(0., float(n))) for n in c["z"][1:3])]
            cortes.append(k)
        if not cortes:
            raise ValueError("una parte no tiene cortes")
        partes.append(dict(titulo=_t(q, "titulo", 60), guion=_t(q, "guion", 600), cortes=cortes, min=float(q.get("min") or 0),
                           rotulo=[str(r)[:40] for r in (q.get("rotulo") or [])[:3]], alto=int(q.get("alto") or 430), rotulo_dura=float(q.get("rotulo_dura") or 2.6)))
    if not partes:
        raise ValueError("el plan no tiene partes")
    return dict(partes=partes, musica={})


def recibir(cuenta):
    base = cuenta.dir / "propuestas"
    for r in base.glob("*/propuesta_35.json"):      # las que una versión anterior no sabría leer
        r.replace(r.with_name("propuesta.json"))
    if not base.is_dir():
        return
    for d in sorted(base.iterdir()):
        ficha = d / "propuesta.json"
        if not ficha.is_file() or not re.fullmatch(r"[\w -]{1,60}", d.name):
            continue
        try:
            x = json.loads(ficha.read_text("utf-8"))
            if "partes" not in x:
                raise ValueError("no trae un plan")
            (_reservar if x.get("reserva") else _guardar)(cuenta, d.name, x)
        except (OSError, ValueError, KeyError, TypeError) as e:
            print(f"[{cuenta.id}] propuesta {d.name}: {type(e).__name__} {e}")
            if time.time() - ficha.stat().st_mtime < 120:      # quizás todavía se está copiando
                continue
        ficha.replace(d / "recibida.json")


def _tendencia(t):
    fuente, vence = _t(t, "fuente", 300), _t(t, "vence", 10)
    return dict(nombre=_t(t, "nombre", 80), como=_t(t, "como", 400), fuente=fuente if fuente.startswith("https://") else "",
                vence=vence if re.fullmatch(r"\d{4}-\d\d-\d\d", vence) else "")


def _ficha(cuenta, nombre, x):
    plan = _plan(x)
    montaje.preparar(cuenta, plan)
    ex = dict(nombre=nombre, titulo=_t(x, "titulo", 80) or nombre, idea=_t(x, "idea", 400), porque=_t(x, "porque", 600), falta=_t(x, "falta", 600), animo=x.get("animo") if x.get("animo") in musica_libre.ANIMOS else "alegre",
              capcut=re.sub(r"[^\w ]+", "", _t(x, "capcut", 40)) or nombre, entrega=int(x.get("entrega") or 1), pedidos=[], elegida=False, alta=False, plan=plan)
    if isinstance(x.get("tendencia"), dict):
        ex["tendencia"] = _tendencia(x["tendencia"])
    return ex


def _cancion(cuenta, ex, n):
    suyas = [c for c in ritmo.lista(cuenta) if not c.get("credito")] if gustos.leer(cuenta)["mia"] else []
    if suyas:      # primero lo que a ustedes les gusta, por el pulso que pide el video
        _, _, lento, rapido = musica_libre.ANIMOS[ex["animo"]]
        suyas.sort(key=lambda c: (min(abs(p - (lento + rapido) / 2) for p in (c["pulso"], c["pulso"] * 2, c["pulso"] / 2)), c["id"]))
        ex["plan"]["musica"] = dict(id=suyas[n % min(3, len(suyas))]["id"], desde="fuerte", vol="medio")
        return
    try:      # llega con una canción puesta: se cambia con un toque
        ex["plan"]["musica"] = dict(id=musica_libre.traer(cuenta, musica_libre.buscar(ex["animo"], n=3)[n % 3]["archivo"])["id"], desde="inicio", vol="medio")
    except (ValueError, IndexError, OSError) as e:
        print(f"[{cuenta.id}] sin canción de partida: {e}")


# ---------- ideas guardadas: Itera las va mostrando ----------
def _ideas(cuenta):
    """Primero las que nadie ha visto; después, la que se vio hace más tiempo."""
    xs = []
    for r in (cuenta.dir / "propuestas" / "_reserva").glob("*.json"):
        try:
            xs.append((json.loads(r.read_text("utf-8")), r))
        except (OSError, ValueError):
            continue
    return sorted(xs, key=lambda x: (x[0]["vista"], x[0]["orden"]))


def _carpeta(con, x):
    """La carpeta de una idea es donde están hoy sus clips."""
    for s in [x["tapa"], *(c["s"] for q in x["ex"]["plan"]["partes"] for c in q["cortes"])]:
        r = s and con.execute("SELECT carpeta FROM medios WHERE sha=?", (s,)).fetchone()
        if r:
            return r["carpeta"] or 0
    return 0


def cuantas(cuenta, k):
    a = instagram.ajustes(cuenta)
    return max(0, min(20, int((a.get("propuestas_en") or {}).get(str(k), a.get("propuestas", 3)))))


def poner_cuantas(cuenta, k, n):
    instagram.guardar_ajustes(cuenta, propuestas_en=(instagram.ajustes(cuenta).get("propuestas_en") or {}) | {str(int(k)): max(0, min(20, int(n)))})


def reserva(cuenta):
    """Por carpeta: cuántas quieres, cuántas hay a la vista y cuántas ideas esperan."""
    d = {}
    de = lambda k: d.setdefault(k, dict(nuevas=0, total=0, quiere=cuantas(cuenta, k), hay=0))
    with cuenta.db() as con:
        for r in con.execute("SELECT coalesce(carpeta,0) k, count(*) n FROM posts WHERE estado='propuesto' AND receta LIKE '%\"externa\"%' AND receta NOT LIKE '%\"tendencia\": {%' GROUP BY 1").fetchall():
            de(r["k"])["hay"] = r["n"]
        for x, _ in _ideas(cuenta):
            q = de(_carpeta(con, x))
            q["total"] += 1
            q["nuevas"] += not x["vista"]
    return d


def completar(cuenta):
    """En cada carpeta mantiene a la vista las que pediste: saca ideas de la reserva, o guarda las que sobran si nadie las tocó."""
    with cuenta.db() as con:
        ps, ideas = {}, {}
        for p in con.execute("SELECT * FROM posts WHERE estado='propuesto' AND receta LIKE '%\"externa\"%' ORDER BY id DESC").fetchall():
            if not externa(p).get("tendencia"):      # las de tendencia van aparte: vencen, y no le quitan lugar a las tuyas
                ps.setdefault(p["carpeta"] or 0, []).append((p, externa(p)))
        for x, r in _ideas(cuenta):
            if not x["vista"]:
                ideas.setdefault(_carpeta(con, x), []).append((x, r))
        for k in {*ps, *ideas}:
            _completar(cuenta, con, cuantas(cuenta, k), ps.get(k, []), ideas.get(k, []))


def _completar(cuenta, con, n, ps, ideas):
    sobra = len(ps) - n
    for p, e in ps:
        if sobra <= 0:
            break
        if e.get("elegida") or e.get("final") or e.get("pedidos") or any(montaje.ruta_voz(cuenta, p["id"], i).is_file() for i in range(30)) or montaje.paso((cuenta.id, p["id"])):
            continue
        m = con.execute("SELECT m.sha FROM post_medios x JOIN medios m ON m.id=x.medio_id WHERE x.post_id=?", (p["id"],)).fetchone()
        _anota(cuenta, {k: v for k, v in e.items() if k not in ("info", "tapa")}, p["caption"], m and m["sha"], False, 0)
        carpetas.deshacer(cuenta, con, [p["id"]])
        sobra -= 1
    for x, r in ideas[:max(0, n - len(ps))]:
        try:
            montaje.preparar(cuenta, x["ex"]["plan"])
            _cancion(cuenta, x["ex"], len(r.stem))      # tus canciones pudieron cambiar desde que se guardó
            _poner(con, x["ex"], x["caption"], x["tapa"])
        except (ValueError, KeyError) as e:
            print(f"[{cuenta.id}] idea {r.stem}: {e}")
            continue
        r.unlink(missing_ok=True)


def _poner(con, ex, caption, tapa):
    """Crea la propuesta. Un clip basta para la portada: así los demás quedan libres para otras."""
    shas = list(dict.fromkeys([tapa, *(c["s"] for q in ex["plan"]["partes"] for c in q["cortes"])]))
    m = next((r for s in shas if s for r in con.execute("SELECT id,carpeta FROM medios m WHERE sha=? AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=m.id)", (s,))), None)
    if not m:
        raise ValueError("ninguno de sus clips está libre")
    pid = con.execute("INSERT INTO posts(formato,estado,carpeta,gancho,caption,render,receta,tocado,ia) VALUES('reel','propuesto',?,?,?,'pendiente',?,1,1)",
                      (m["carpeta"], ex["titulo"], caption, json.dumps(dict(externa=ex)))).lastrowid
    con.execute("INSERT INTO post_medios VALUES(?,?,0)", (pid, m["id"]))
    return pid


def _anota(cuenta, ex, caption, tapa, vista, orden):
    d = cuenta.dir / "propuestas" / "_reserva"
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{ex['nombre']}.tmp"
    tmp.write_text(json.dumps(dict(ex=ex, caption=caption, tapa=tapa, vista=vista, orden=orden), ensure_ascii=False), "utf-8")
    tmp.replace(d / f"{ex['nombre']}.json")


def _reservar(cuenta, nombre, x):
    ex = _ficha(cuenta, nombre, x)
    _cancion(cuenta, ex, len(nombre))
    _anota(cuenta, ex, _t(x, "caption", 2200), x.get("tapa"), False, float(x.get("orden") or 0))


def _iterar(cuenta, con, p, ex, persona):
    """Cambia este video por otra idea. El que se va queda guardado, con su voz."""
    xs = [q for q in _ideas(cuenta) if _carpeta(con, q[0]) == (p["carpeta"] or 0)]      # siempre del mismo tema
    pide = "Se están acabando las ideas de Itera: hacen falta videos nuevos."
    if sum(not x["vista"] for x, _ in xs) <= 1 and not any(m["texto"] == pide and m["estado"] == "nuevo" and m["cuenta"] == cuenta.id for m in buzon.leer()):
        buzon.dejar(persona, cuenta.id, "idea", pide, "Revisar")
    if not xs:
        raise ValueError("No quedan ideas guardadas en esta carpeta. Dejé el pedido en el buzón")
    x, r = xs[0]
    montaje.preparar(cuenta, x["ex"]["plan"])
    base, pid = r.parent, p["id"]
    if not x["vista"]:
        _cancion(cuenta, x["ex"], pid + len(r.stem))
    voces = lambda e: base / f"voz_{e['nombre']}"
    m = con.execute("SELECT m.sha FROM post_medios x JOIN medios m ON m.id=x.medio_id WHERE x.post_id=?", (pid,)).fetchone()
    for i in range(30):
        v = montaje.ruta_voz(cuenta, pid, i)
        if v.is_file():
            voces(ex).mkdir(exist_ok=True)
            v.replace(voces(ex) / f"{i}.m4a")
    for k in ("info", "tapa", "final"):
        ex.pop(k, None)
    _anota(cuenta, dict(ex, elegida=False, alta=False), p["caption"], m and m["sha"], True, time.time())
    nuevo = x["ex"]
    if voces(nuevo).is_dir():
        for v in voces(nuevo).glob("*.m4a"):
            a = montaje.ruta_voz(cuenta, pid, int(v.stem))
            a.parent.mkdir(parents=True, exist_ok=True)
            v.replace(a)
    libre = con.execute("SELECT id FROM medios m WHERE sha=? AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=m.id)", (x["tapa"],)).fetchone()
    if libre:
        con.execute("UPDATE post_medios SET medio_id=? WHERE post_id=?", (libre["id"], pid))
    con.execute("UPDATE posts SET receta=?, gancho=?, caption=?, version=version+1, render='pendiente', previsto='', aviso='' WHERE id=?",
                (json.dumps(dict(externa=nuevo)), nuevo["titulo"], x["caption"], pid))
    r.unlink(missing_ok=True)


def _guardar(cuenta, nombre, x):
    ex = _ficha(cuenta, nombre, x)
    plan = ex["plan"]
    fuera = set(x.get("reemplaza") or [])
    with cuenta.db() as con:
        ps = [(p, externa(p)) for p in con.execute("SELECT * FROM posts WHERE estado='propuesto' AND receta LIKE '%\"externa\"%'").fetchall()]
        carpetas.deshacer(cuenta, con, [p["id"] for p, e in ps if e["nombre"] in fuera and e["nombre"] != nombre])
        ya = next((q for q in ps if q[1]["nombre"] == nombre), None)
        if ya:      # la misma idea, con lo que pediste cambiar. Tu voz se conserva en las partes que no cambiaron
            p, e = ya
            pid, n = p["id"], p["version"] + 1
            ex["pedidos"] = [dict(q, listo=True) for q in e.get("pedidos", [])]
            viejas = [q["guion"] for q in e.get("plan", {}).get("partes", [])]
            for i in range(30):
                if montaje.ruta_voz(cuenta, pid, i).is_file() and (i >= len(viejas) or i >= len(plan["partes"]) or viejas[i] != plan["partes"][i]["guion"]):
                    montaje.ruta_voz(cuenta, pid, i).unlink(missing_ok=True)
            plan["musica"] = e.get("plan", {}).get("musica", {})
        else:
            pid, n = _poner(con, ex, _t(x, "caption", 2200), x.get("tapa")), 0
    if not plan["musica"]:
        _cancion(cuenta, ex, pid)
    with cuenta.db() as con:
        con.execute("UPDATE posts SET receta=?, version=?, render='pendiente', previsto='' WHERE id=?", (json.dumps(dict(externa=ex)), n, pid))


def renderizar(cuenta, post, destino):
    """Arma el video de esta propuesta. En alta trae antes los originales y deja el proyecto de CapCut."""
    ex, pid = externa(post), post["id"]
    plan, info = ex["plan"], {}
    casa = cuenta.listos / str(pid)
    if ex.get("alta"):
        shas = {c["s"] for q in plan["partes"] for c in q["cortes"]}
        baja = albumes.originales(cuenta, shas, lambda *a: montaje.avanza((cuenta.id, pid), *a))
        info["baja"], info["de"] = baja, len(shas)
    x = montaje.armar(cuenta, pid, plan, destino, ex.get("alta"))
    x["version"] = post["version"]
    info |= dict(dura=round(x["total"] / montaje.FPS, 1), cortes=len(x["cortes"]), voces=[round(x["voces"].get(i, 0), 1) for i in range(len(plan["partes"]))],
                 desde=[round(q["desde"] / montaje.FPS, 2) for q in x["partes"]], largo=[round(q["n"] / montaje.FPS, 2) for q in x["partes"]], paquete=False)
    tapa = casa / f"tapa{post['version']}.jpg"
    tapa.write_bytes(video.fotos(destino, 1, 480)[0])
    for r in casa.glob("tapa*.jpg"):
        if r != tapa:
            r.unlink(missing_ok=True)
    if ex.get("alta"):
        (casa / "capcut.zip").unlink(missing_ok=True)
        if capcut.hay_muestra(cuenta):
            try:
                capcut.armar(cuenta, pid, plan, x, ex["capcut"], casa / "capcut.zip")
                info["paquete"] = True
            except Exception as e:      # el video en alta vale igual sin el proyecto
                print(f"[{cuenta.id}] CapCut {pid}: {type(e).__name__} {e}")
        if all(info["voces"][i] for i, q in enumerate(plan["partes"]) if q["guion"]):
            info["parecidos"] = previsto.parecidos(cuenta, info["dura"], True, info["dura"] / max(1, info["cortes"]))
    with cuenta.db() as con:      # lo demás pudo cambiar mientras se armaba
        q = con.execute("SELECT receta,version FROM posts WHERE id=?", (pid,)).fetchone()
        if q["version"] == post["version"]:
            r = json.loads(q["receta"])
            r["externa"]["info"], r["externa"]["tapa"] = info, tapa.name
            con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), pid))
    return ""


def accion(cuenta, con, p, que, d, persona):
    """Lo que se puede hacer con una propuesta. Devuelve False si es una acción normal."""
    r = json.loads(p["receta"] or "{}")
    ex = r.get("externa")
    if not ex:
        if que in ("elegir", "pedir", "guion", "cancion", "rearmar", "iterar"):
            raise ValueError("Eso es solo para propuestas con guion")
        return False
    if que in SOLO_LECTURA:
        raise ValueError("Pide un cambio y se rehace")
    if que == "aprobar" and not (ex.get("alta") and p["render"] == "listo"):
        raise ValueError("Primero toca Va, para hacerla en alta")
    if que not in ("elegir", "pedir", "guion", "cancion", "rearmar", "iterar"):
        return False
    if p["estado"] != "propuesto":
        raise ValueError("Esa propuesta ya no está")
    if que == "iterar":
        if ex.get("elegida"):
            raise ValueError("Ese video ya tiene tu Va")
        _iterar(cuenta, con, p, ex, persona)
        return True
    rehacer = False
    if que == "elegir":
        ex["elegida"] = ex["alta"] = d.get("si") is not False
        rehacer = True
    elif que == "guion":
        n = int(d.get("n", -1))
        if not 0 <= n < len(ex["plan"]["partes"]):
            raise ValueError("Esa parte no existe")
        ex["plan"]["partes"][n]["guion"] = str(d.get("texto", "")).strip()[:600]
    elif que == "cancion":
        vol = d.get("vol") if d.get("vol") in montaje.VOLUMEN else "medio"
        if not d.get("id"):
            ex["plan"]["musica"] = {}
        elif not ritmo.leer(cuenta, d["id"]):
            raise ValueError("Esa canción ya no está")
        else:
            ex["plan"]["musica"] = dict(id=d["id"], desde="fuerte" if d.get("desde") == "fuerte" else "inicio", vol=vol)
        rehacer = True
    elif que == "rearmar":
        rehacer = True
    else:
        texto = str(d.get("texto", "")).strip()[:1000]
        if len(texto) < 3:
            raise ValueError("Cuenta qué cambiarías")
        ex["pedidos"] = [*ex.get("pedidos", []), dict(texto=texto, de=persona["nombre"], fecha=time.time())][-20:]
    if rehacer:
        ex.pop("final", None)
    con.execute("UPDATE posts SET receta=?, version=version+?, render=CASE WHEN ? THEN 'pendiente' ELSE render END WHERE id=?", (json.dumps(r), int(rehacer), rehacer, p["id"]))
    if que == "pedir":
        buzon.dejar(persona, cuenta.id, "cambio", f"Propuesta \"{ex['titulo']}\" ({ex['nombre']}, entrega {ex['entrega']}): {texto}", "Revisar")
    return True


def _abierta(cuenta, con, pid):
    p = con.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
    if not p or not externa(p) or p["estado"] != "propuesto":
        raise ValueError("Esa propuesta ya no está")
    return p


def voz(cuenta, pid, n, archivo):
    with cuenta.db() as con:
        if not 0 <= n < len(externa(_abierta(cuenta, con, pid))["plan"]["partes"]):
            raise ValueError("Esa parte no existe")
    return montaje.guardar_voz(cuenta, pid, n, archivo)


def quitar_voz(cuenta, pid, n):
    with cuenta.db() as con:
        _abierta(cuenta, con, pid)
    montaje.ruta_voz(cuenta, pid, n).unlink(missing_ok=True)


def final(cuenta, pid, archivo):
    """El video terminado en CapCut reemplaza al de la propuesta."""
    d = video.info(archivo)
    if not 3 <= d["segundos"] <= 900:
        raise ValueError("Un reel dura entre 3 segundos y 15 minutos")
    with cuenta.db() as con:
        p = _abierta(cuenta, con, pid)
        n = p["version"] + 1
    casa = cuenta.listos / str(pid)
    (casa / str(n)).mkdir(parents=True, exist_ok=True)
    shutil.move(str(archivo), casa / str(n) / "1.mp4")
    (casa / f"tapa{n}.jpg").write_bytes(video.fotos(casa / str(n) / "1.mp4", 1, 480)[0])
    with cuenta.db() as con:
        r = json.loads(p["receta"])
        ex = r["externa"]
        ex.update(final=True, alta=True, elegida=True, tapa=f"tapa{n}.jpg")
        ex["info"] = dict(ex.get("info", {}), dura=round(d["segundos"], 1), parecidos=previsto.parecidos(cuenta, d["segundos"], True, 2))
        con.execute("UPDATE posts SET receta=?, version=?, render='listo' WHERE id=?", (json.dumps(r), n, pid))
