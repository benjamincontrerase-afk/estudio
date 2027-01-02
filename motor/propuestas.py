"""Propuestas pensadas por Claude: llegan como un plan (cortes + guion), Estudio las arma liviano y, con el visto bueno, en alta.

Llegan en cuentas/<cuenta>/propuestas/<nombre>/propuesta.json. Los videos nunca salen del PC ni viajan: el plan solo nombra clips que ya están aquí.
"""
import json
import re
import shutil
import subprocess
import threading
import time

from PIL import Image

from . import albumes, buzon, capcut, carpetas, corrige, dichos, estilo_capcut, gustos, historias, instagram, mapas, montaje, musica_libre, oir, previsto, ritmo, video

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
            if c.get("sinc"):
                k["sinc"] = True
            cortes.append(k)
        if not cortes:
            raise ValueError("una parte no tiene cortes")
        partes.append(dict(titulo=_t(q, "titulo", 60), guion=_t(q, "guion", 600), cortes=cortes, min=float(q.get("min") or 0),
                           rotulo=[str(r)[:40] for r in (q.get("rotulo") or [])[:3]], alto=int(q.get("alto") or 430), rotulo_dura=float(q.get("rotulo_dura") or 2.6)))
        v = q.get("voz_idea")
        if isinstance(v, dict) and _t(v, "dice", 400):      # dónde quedaría bien su voz: la persona decide
            partes[-1]["voz_idea"] = dict(dice=_t(v, "dice", 400), porque=_t(v, "porque", 200))
        if q.get("voz") in ("off", "nada"):
            partes[-1]["voz"] = q["voz"]
        elif q.get("voz") == "clip":
            h = q["habla"]
            if not re.fullmatch(r"[0-9a-f]{64}", h["s"]) or not 0 <= float(h["a"]) < float(h["b"]) - .4 or float(h["b"]) - float(h["a"]) > 40:
                raise ValueError("la voz del clip no se entiende")
            partes[-1].update(voz="clip", habla=dict(s=h["s"], a=round(float(h["a"]), 2), b=round(float(h["b"]), 2)))
    if not partes:
        raise ValueError("el plan no tiene partes")
    return dict(partes=partes, musica={}, **({"marcas": montaje.limpia_marcas(x["marcas"])} if "marcas" in x else {}))


def recibir(cuenta):
    base = cuenta.dir / "propuestas"
    for r in [*base.glob("*/propuesta_35.json"), *base.glob("*/propuesta_54.json"), *base.glob("*/propuesta_66.json"), *base.glob("*/propuesta_67.json"), *base.glob("*/propuesta_72.json"), *base.glob("*/propuesta_81.json"), *base.glob("*/propuesta_88.json"), *base.glob("*/propuesta_90.json"), *base.glob("*/propuesta_91.json")]:      # las que una versión anterior no sabría leer
        r.replace(r.with_name("propuesta.json"))
    buzon.desde_claude(cuenta)
    if not base.is_dir():
        return
    for d in sorted(base.iterdir()):
        ficha = d / "propuesta.json"
        if not ficha.is_file() or not re.fullmatch(r"[\w -]{1,60}", d.name):
            continue
        try:
            x = json.loads(ficha.read_text("utf-8"))
            if x.get("formato") == "descripciones":      # cambios: {propuesta: [como estaba, como queda]}. Lo que la persona ya cambió no se toca. datos: {propuesta: pregunta}, para pedir contexto sin rehacer el video
                with cuenta.db() as con:
                    for p in con.execute("SELECT id,caption,receta FROM posts WHERE estado IN ('propuesto','aprobado')").fetchall():
                        q = json.loads(p["receta"] or "{}")
                        w = q.get("externa") or q.get("pensado") or {}
                        cual, dato = x.get("cambios", {}).get(w.get("nombre")), _t(x.get("datos") or {}, w.get("nombre"), 300)
                        if cual and p["caption"].strip() == cual[0].strip():
                            w["caption_base"] = _t(dict(c=cual[1]), "c", 2200)
                            con.execute("UPDATE posts SET caption=? WHERE id=?", (w["caption_base"], p["id"]))
                        if dato:
                            w["falta"] = dato
                        if cual or dato:
                            con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(q), p["id"]))
                ficha.replace(d / "recibida.json")
                continue
            if x.get("formato") == "quitar":      # lo que la persona pidió borrar, y los avisos que ya respondió. Los originales no se tocan
                with cuenta.db() as con:
                    for p in con.execute("SELECT id,receta FROM posts WHERE estado='propuesto'").fetchall():
                        q = json.loads(p["receta"] or "{}")
                        w = q.get("externa") or q.get("pensado") or {}
                        if w.get("nombre") in x.get("propuestas", []):
                            carpetas.deshacer(cuenta, con, [p["id"]])
                            continue
                        if w and w.get("nombre") in x.get("revisar", []) and not w.get("elegida") and not w.get("final"):      # pidió volver a decidirlas. La voz queda guardada
                            q["va"] = w["gusta"] = False
                            con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(q), p["id"]))
                        if w.get("nombre") in x.get("resuelto", []):
                            w["falta"] = ""
                            con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(q), p["id"]))
                        elif w and w.get("nombre") in x.get("sin_contexto", []):
                            w["saltado"] = True
                            con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(q), p["id"]))
                ficha.replace(d / "recibida.json")
                continue
            if x.get("formato") == "historias" and isinstance(x.get("series"), dict):      # muchas de una vez. Una mala no frena a las demás
                for n, q in list(x["series"].items())[:120]:
                    try:
                        if not re.fullmatch(r"[\w -]{1,60}", n):
                            raise ValueError("nombre")
                        historias.guardar(cuenta, n, q)
                    except (ValueError, KeyError, TypeError) as e:
                        print(f"[{cuenta.id}] historia {n}: {type(e).__name__} {e}")
                ficha.replace(d / "recibida.json")
                continue
            if x.get("formato") == "historia" and x.get("cuadros"):
                historias.guardar(cuenta, d.name, x)
                ficha.replace(d / "recibida.json")
                continue
            if x.get("formato") in ("carrusel", "historia"):
                _fotos(cuenta, d.name, x)
                ficha.replace(d / "recibida.json")
                continue
            if "partes" not in x:
                raise ValueError("no trae un plan")
            (_reservar if x.get("reserva") else _guardar)(cuenta, d.name, x)
        except (OSError, ValueError, KeyError, TypeError) as e:
            print(f"[{cuenta.id}] propuesta {d.name}: {type(e).__name__} {e}")
            if time.time() - ficha.stat().st_mtime < 120:      # quizás todavía se está copiando
                continue
        ficha.replace(d / "recibida.json")


def traer_demo(cuenta, original):
    """El video de juguete también aparece en el modo de prueba, aunque ya estuviera abierto."""
    for r in (original.dir / "propuestas").glob("*/recibida.json"):
        suyo = cuenta.dir / "propuestas" / r.parent.name
        try:
            if suyo.exists() or json.loads(r.read_text("utf-8")).get("demo") is not True:
                continue
            suyo.mkdir(parents=True)
            shutil.copy2(r, suyo / "propuesta.json")
        except (OSError, ValueError):
            continue
        recibir(cuenta)


def _tendencia(t):
    fuente, vence = _t(t, "fuente", 300), _t(t, "vence", 10)
    return dict(nombre=_t(t, "nombre", 80), como=_t(t, "como", 400), fuente=fuente if fuente.startswith("https://") else "",
                vence=vence if re.fullmatch(r"\d{4}-\d\d-\d\d", vence) else "")


def _ficha(cuenta, nombre, x):
    mapas.poner(cuenta, x)
    plan = _plan(x)
    montaje.preparar(cuenta, plan)
    usos = [c["s"] for q in plan["partes"] for c in q["cortes"]]
    with cuenta.db() as con:      # una foto repetida se nota siempre, aunque sea otro momento
        fotos = {r[0] for r in con.execute(f"SELECT sha FROM medios WHERE tipo='foto' AND sha IN ({','.join('?' * len(usos))})", usos)}
    if any(usos.count(s) > 1 for s in fotos):
        raise ValueError("una foto se repite")
    ex = dict(nombre=nombre, titulo=_t(x, "titulo", 80) or nombre, idea=_t(x, "idea", 400), porque=_t(x, "porque", 600), falta=_t(x, "falta", 600), animo=x.get("animo") if x.get("animo") in musica_libre.ANIMOS else "alegre",
              capcut=re.sub(r"[^\w ]+", "", _t(x, "capcut", 40)) or nombre, entrega=int(x.get("entrega") or 1), pedidos=[], elegida=x.get("demo") is True, alta=x.get("demo") is True, plan=plan)
    if x.get("demo") is True:      # un video de juguete para probar CapCut: llega creado y no se puede publicar
        ex["demo"] = True
    if isinstance(x.get("tendencia"), dict):
        ex["tendencia"] = _tendencia(x["tendencia"])
    return ex


def _armar_otra_vez(cuenta, porque):
    """Una sola vez por mejora: lo que está por decidir se arma de nuevo con ella."""
    marca = cuenta.dir / f"rearmado_{porque}.txt"
    if marca.exists():
        return
    with cuenta.db() as con:
        for p in con.execute("SELECT * FROM posts WHERE estado='propuesto' AND render='listo' AND receta LIKE '%\"externa\"%'").fetchall():
            if not externa(p).get("elegida") and not externa(p).get("final"):
                con.execute("UPDATE posts SET version=version+1, render='pendiente' WHERE id=?", (p["id"],))
    marca.write_text("listo", "utf-8")


def _con_captions(cuenta):
    """Lo que ya estaba creado se rehace una vez con los captions de la persona."""
    marca = cuenta.dir / "rearmado_captions.txt"
    if marca.exists() or not estilo_capcut.leer(cuenta):
        return
    with cuenta.db() as con:
        for p in con.execute("SELECT * FROM posts WHERE estado='propuesto' AND render='listo' AND receta LIKE '%\"externa\"%'").fetchall():
            if externa(p).get("alta") and not externa(p).get("final"):
                con.execute("UPDATE posts SET version=version+1, render='pendiente' WHERE id=?", (p["id"],))
    marca.write_text("listo", "utf-8")


def quitar_musica_puesta(cuenta):
    """Una sola vez: las propuestas ya no parten con una canción. Se saca la que puso la app, nunca una que eligió la persona."""
    marca = cuenta.dir / "sin_musica_inicial.txt"
    if marca.exists():
        return
    with cuenta.db() as con:
        for p in con.execute("SELECT * FROM posts WHERE estado='propuesto' AND receta LIKE '%\"externa\"%'").fetchall():
            r = json.loads(p["receta"])
            ex, m = r["externa"], r["externa"].get("plan", {}).get("musica") or {}
            if ex.get("elegida") or ex.get("final") or m.get("ig") or m.get("guia") or m.get("vol") != "medio" or m.get("desde") != "inicio" or not (ritmo.leer(cuenta, m.get("id", "")) or {}).get("credito"):
                continue
            ex["plan"]["musica"] = {}
            con.execute("UPDATE posts SET receta=?, version=version+1, render='pendiente' WHERE id=?", (json.dumps(r), p["id"]))
    marca.write_text("listo", "utf-8")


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


def dar_sonido(cuenta):
    """Lo ya armado sin sonido lo recupera sin volver a hacerse, varios seguidos por vuelta. Tus decisiones no cambian. Devuelve True si quedan."""
    with cuenta.db() as con:
        ps = [p for p in con.execute("SELECT id,version,receta FROM posts WHERE estado='propuesto' AND render='listo' AND receta LIKE '%\"externa\"%'").fetchall()
              if not externa(p).get("final") and not (externa(p)["plan"].get("musica") or {}).get("id")]
    fin = time.time() + 150
    for p in ps:
        if time.time() > fin:
            return True
        try:
            montaje.con_su_sonido(cuenta, p["id"], p["version"])
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
            print(f"[{cuenta.id}] sonido {p['id']}: {type(e).__name__} {e}")
    return False


def _titulos(cuenta):
    """Una sola vez: las corregidas antes de la 10.4 seguían con el título de su primera versión."""
    marca = cuenta.dir / "titulos_al_dia.txt"
    if marca.exists():
        return
    with cuenta.db() as con:
        for p in con.execute("SELECT id,gancho,receta FROM posts WHERE estado='propuesto' AND receta LIKE '%\"externa\"%'").fetchall():
            if (t := externa(p).get("titulo")) and t != p["gancho"]:
                con.execute("UPDATE posts SET gancho=? WHERE id=?", (t, p["id"]))
    marca.write_text("listo", "utf-8")


def completar(cuenta):
    """Todas las ideas quedan armadas y a la vista. Nada se guarda aparte."""
    from . import historias      # aquí para no cruzar las importaciones
    historias.escribir_stickers(cuenta)
    historias.una_letra(cuenta)
    _titulos(cuenta)
    quitar_musica_puesta(cuenta)
    _armar_otra_vez(cuenta, "sin_repetir")
    _con_captions(cuenta)
    ideas = _ideas(cuenta)
    with cuenta.db() as con:
        for p in con.execute("SELECT * FROM posts WHERE estado='propuesto' AND render='listo' AND receta LIKE '%\"externa\"%'").fetchall():
            e = externa(p)      # las que se armaron con el texto pegado al video
            if not e.get("alta") and not e.get("final") and ("lineas" not in e.get("info", {}) or oir.listo() and any(_sello(cuenta, p["id"], i, q) and "oido" not in q for i, q in enumerate(e["plan"]["partes"]))):
                con.execute("UPDATE posts SET version=version+1, render='pendiente' WHERE id=?", (p["id"],))
        for x, r in ideas:
            ex, voces = dict(x["ex"], elegida=False, alta=False), r.parent / f"voz_{x['ex']['nombre']}"
            try:
                montaje.preparar(cuenta, ex["plan"])
                pid = _poner(con, ex, x["caption"], x["tapa"])
            except (ValueError, KeyError) as e:
                print(f"[{cuenta.id}] idea {r.stem}: {e}")
                continue
            for v in voces.glob("*.m4a") if voces.is_dir() else ():
                a = montaje.ruta_voz(cuenta, pid, int(v.stem))
                a.parent.mkdir(parents=True, exist_ok=True)
                v.replace(a)
            r.unlink(missing_ok=True)


def _poner(con, ex, caption, tapa):
    """Crea la propuesta. Un clip basta para la portada: así los demás quedan libres para otras."""
    shas = list(dict.fromkeys([tapa, *(c["s"] for q in ex["plan"]["partes"] for c in q["cortes"])]))
    m = next((r for s in shas if s for r in con.execute("SELECT id,carpeta FROM medios m WHERE sha=? AND estado<>'mapa' AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=m.id)", (s,))), None)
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


def letreros(d):
    """{foto: [texto, altura]}. La altura va de 0 (arriba) a 1 (abajo)."""
    sal = {}
    for s, t in d.items():
        t, y = t if isinstance(t, (list, tuple)) else (t, .8)
        t = re.sub(r"\s+", " ", str(t or "")).strip()[:90]
        if re.search(r"\w", t):
            sal[s] = [t, min(max(float(y), .08), .92)]
    return sal


def reveladas(d):
    """{foto: ajustes} para edicion.a_mano. Solo pasa lo que se entiende."""
    sal = {}
    for s, t in d.items():
        r = {k: min(max(float(t[k]), -1.5), 1.5) for k in ("luz", "sombras", "altas", "contraste", "color", "calido", "nitidez", "suave", "orilla") if k in t}
        for k, n in (("recorte", 3), ("foco", 4)):
            if k in t:
                r[k] = [min(max(float(v), -1.5), 1.5) for v in t[k]]
                if len(r[k]) != n or k == "foco" and r[k][2] <= .02:
                    raise ValueError("la edición de una foto no se entiende")
        sal[s] = r
    return sal


def _fotos(cuenta, nombre, x):
    """Un post, un carrusel o una historia pensados por Claude: qué fotos, en qué orden y por qué."""
    shas = list(dict.fromkeys(x["medios"]))
    if not 1 <= len(shas) <= (10 if x["formato"] == "carrusel" else 1):
        raise ValueError("un post lleva entre 1 y 10 fotos")
    textos = letreros(dict(zip(x["medios"], x.get("textos") or [])))
    fotos = reveladas({s: t for s, t in (x.get("fotos") or {}).items() if s in shas})
    with cuenta.db() as con:
        for p in con.execute("SELECT id,receta FROM posts WHERE estado='propuesto' AND receta LIKE '%\"pensado\"%'").fetchall():      # la misma idea, corregida
            r = json.loads(p["receta"])
            if r["pensado"]["nombre"] == nombre:
                suyas = [q[0] for q in con.execute("SELECT m.sha FROM post_medios x JOIN medios m ON m.id=x.medio_id WHERE x.post_id=? ORDER BY x.orden", (p["id"],))]
                if suyas == shas and not x.get("caption_nuevo"):      # las mismas fotos: solo cambian los textos, y lo que ya decidiste queda igual
                    r["pensado"].update(textos=textos, fotos=fotos or r["pensado"].get("fotos", {}), titulo=_t(x, "titulo", 80) or nombre, pedidos=[dict(q, listo=True) for q in r["pensado"].get("pedidos", [])])
                    con.execute("UPDATE posts SET receta=?, version=version+1, render='pendiente' WHERE id=?", (json.dumps(r), p["id"]))
                    return
                con.execute("DELETE FROM post_medios WHERE post_id=?", (p["id"],))
                con.execute("UPDATE posts SET estado='rechazado' WHERE id=?", (p["id"],))
        ms = []
        for s in shas:
            m = con.execute("SELECT id,carpeta,tipo FROM medios m WHERE sha=? AND estado IN ('disponible','parecida') AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=m.id)", (s,)).fetchone()
            if not m or m["tipo"] != "foto":
                raise ValueError("una foto ya se usa o no está")
            ms.append(m)
        r = dict(pensado=dict(nombre=nombre, titulo=_t(x, "titulo", 80) or nombre, porque=_t(x, "porque", 600), falta=_t(x, "falta", 400), textos=textos, fotos=fotos))
        pid = con.execute("INSERT INTO posts(formato,estado,carpeta,gancho,caption,hashtags,render,receta,tocado,ia) VALUES(?,'propuesto',?,?,?,?,'pendiente',?,1,1)",
                          (x["formato"], ms[0]["carpeta"], _t(x, "titulo", 80), _t(x, "caption", 2200), _t(x, "hashtags", 200), json.dumps(r))).lastrowid
        con.executemany("INSERT INTO post_medios VALUES(?,?,?)", [(pid, m["id"], i) for i, m in enumerate(ms)])


def _reservar(cuenta, nombre, x):
    ex = _ficha(cuenta, nombre, x)
    _anota(cuenta, ex, _t(x, "caption", 2200), x.get("tapa"), False, float(x.get("orden") or 0))


def _parejas(antes, partes):
    """{parte nueva: parte de antes} con el mismo texto, aunque haya cambiado de lugar."""
    viejas, libres, van = [q.get("borrador") or q["guion"] for q in antes], set(range(len(antes))), {}
    for mismo in (True, False):      # primero las que siguen en su sitio
        for i, q in enumerate(partes):
            xs = [] if i in van else [j for j in sorted(libres) if viejas[j] == q["guion"] and (j == i or not mismo)]
            if xs:      # con textos iguales, manda el título
                van[i] = next((j for j in xs if antes[j].get("titulo") == q.get("titulo")), xs[0])
                libres.discard(van[i])
    return van


def _mover_voces(cuenta, pid, van):
    """Cada voz se va con su parte. Las de partes que ya no están, o que cambiaron de texto, se borran."""
    suyas = {}
    for j in range(30):
        r = montaje.ruta_voz(cuenta, pid, j)
        if r.is_file():
            suyas[j] = r.with_name(f"mueve{j}.m4a")
            r.replace(suyas[j])
    for i, j in van.items():
        if j in suyas:
            suyas.pop(j).replace(montaje.ruta_voz(cuenta, pid, i))
    for r in suyas.values():
        r.unlink(missing_ok=True)


def _caption_suyo(cuenta, nombre, x, p, e):
    """El caption nuevo, salvo que la persona ya haya escrito el suyo."""
    nuevo, hay, venia = _t(x, "caption", 2200), p["caption"].strip(), e.get("caption_base")
    if venia is None:      # de antes de anotarlo: lo que decía el plan anterior
        try:
            venia = _t(json.loads((cuenta.dir / "propuestas" / nombre / "recibida.json").read_text("utf-8")), "caption", 2200)
        except (OSError, ValueError, AttributeError):
            venia = None
    return nuevo if nuevo and (not hay or x.get("caption_nuevo") is True or hay == (venia or "").strip()) else p["caption"]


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
            antes = e.get("plan", {}).get("partes", [])
            van = _parejas(antes, plan["partes"])
            _mover_voces(cuenta, pid, van)
            for i, j in van.items():
                q, w = plan["partes"][i], antes[j]
                if "voz" not in q and "voz" in w:      # de dónde sale la voz lo eligió la persona
                    if w["voz"] == "clip":
                        q.update(cortes_off=q["cortes"], cortes=w["cortes"], habla=w["habla"])
                    q["voz"] = w["voz"]
                q.update({k: w[k] for k in ("guion", "borrador", "dicho", "oido", "oyo") if k in w})      # lo que ya se dijo no se pierde
            plan["musica"] = e.get("plan", {}).get("musica", {})
            if e.get("plan", {}).get("cambios"):      # los textos que corrigió a mano
                plan["cambios"] = e["plan"]["cambios"]
            if "marcas" not in plan and e.get("plan", {}).get("marcas"):      # los círculos y flechas que puso
                plan["marcas"] = e["plan"]["marcas"]
            if e.get("plan", {}).get("acabado"):      # cómo quiere que suene su voz
                plan["acabado"] = e["plan"]["acabado"]
            if e.get("leido"):
                ex["leido"] = {str(i): e["leido"][str(j)] for i, j in van.items() if str(j) in e["leido"]}
            if isinstance(e.get("portada"), dict) and e["portada"].get("s") in {c["s"] for q in plan["partes"] for c in q["cortes"]}:      # la portada que eligió, si su toma sigue en el video
                ex["portada"] = {k: v for k, v in e["portada"].items() if k != "k"}
            if e.get("voz_ok") and all(montaje.ruta_voz(cuenta, pid, i).is_file() for i, q in enumerate(plan["partes"]) if montaje.graba(q)):
                ex["voz_ok"] = True
            con.execute("UPDATE posts SET gancho=?, caption=? WHERE id=?", (ex["titulo"], _caption_suyo(cuenta, nombre, x, p, e), pid))
            ex |= {k: e[k] for k in ("gusta", "etiquetas", "colab", "contexto", "saltado") if e.get(k) and not (k == "gusta" and x.get("revisar") is True)}      # si cambió mucho, se vuelve a decidir
        else:
            pid, n = _poner(con, ex, _t(x, "caption", 2200), x.get("tapa")), 0
        ex["caption_base"] = _t(x, "caption", 2200)
    with cuenta.db() as con:
        con.execute("UPDATE posts SET receta=?, version=?, render='pendiente', previsto='' WHERE id=?", (json.dumps(dict(externa=ex)), n, pid))


def _sello(cuenta, pid, i, q):
    r = montaje.voz_de(cuenta, pid, i, q)
    if q.get("voz") == "clip":
        return r.stem
    return str(r.stat().st_mtime_ns) if r and r.is_file() else ""


def _del_clip(q, ps):
    """Los textos de una parte, con lo que se dice en su clip."""
    h, suyas = q["habla"], dichos.tramo(ps, q["habla"]["a"], q["habla"]["b"])
    q["borrador"] = q.get("borrador") or q["guion"]
    q["oido"] = f"clipvoz_{h['s'][:12]}_{round(h['a'] * 100)}_{round(h['b'] * 100)}"
    if suyas:
        q["dicho"], q["guion"] = oir.en_trozos(suyas, q["borrador"]), " ".join(w for w, _, _ in suyas)[:900]
        q["oyo"] = q["guion"]


def _a_borrador(q):
    """Vuelve la parte a como venía, antes de cualquier voz."""
    if q.get("borrador"):
        q["guion"] = q["borrador"]
    if q.get("cortes_off"):
        q["cortes"] = q["cortes_off"]
    for k in ("borrador", "dicho", "oido", "oyo", "habla", "cortes_off", "voz"):
        q.pop(k, None)


def _usa_clip(q, s, a, b):
    """Lo que se dice en el clip s entre a y b pasa a ser la voz de la parte, y se ve a quien lo dice."""
    otros = [dict(c, mudo=True) for c in q["cortes"] if c["s"] != s]
    q["cortes_off"] = q["cortes"]
    q.update(voz="clip", habla=dict(s=s, a=round(max(0, a - .12), 2), b=round(b + .15, 2)))
    base_ = next((c for c in q["cortes"] if c["s"] == s), {})
    yo = dict(s=s, a=q["habla"]["a"], d=1., v=1., mudo=True, sinc=True, **({"z": base_["z"]} if base_.get("z") else {}))
    # una frase larga respira con otra toma en el medio
    q["cortes"] = [dict(yo, d=.45), dict(otros[0], d=.2), dict(yo, d=.35)] if b - a > 6 and otros else [yo]


def voces_posibles(cuenta, plan):
    """{sha: [[desde, hasta, texto]] o None} de los clips del plan donde alguien habla. Pide escuchar los que faltan."""
    shas = list(dict.fromkeys(c["s"] for q in plan["partes"] for c in q.get("cortes_off") or q["cortes"]))
    with cuenta.db() as con:
        ms = {m["sha"]: m for m in con.execute(f"SELECT sha,archivo FROM medios WHERE habla=1 AND sha IN ({','.join('?' * len(shas))})", shas)}
    dichos.pedir(cuenta, [(s, cuenta.originales / ms[s]["archivo"]) for s in shas if s in ms])
    return {s: None if (ps := dichos.leer(cuenta, s)) is None else dichos.frases(ps) for s in shas if s in ms}


def _elige(q, frases, usadas):
    """La frase que mejor calza con el pedazo de clip que ya estaba en esa parte."""
    mejor = None
    for c in q["cortes"]:
        xs = [f for f in frases.get(c["s"]) or [] if len(f[2].split()) > 1 and (c["s"], f[0]) not in usadas]
        for k, f in enumerate(xs):
            nota = max(0, min(f[1], c["a"] + 3) - max(f[0], c["a"])) * 2 - min(abs(f[0] - c["a"]), 20) / 10 + min(len(f[2].split()), 12) / 12
            if mejor is None or nota > mejor[0]:
                b, usa = f[1], [f]
                for g in xs[k + 1:]:      # sigue si la idea sigue y cabe
                    if g[0] - b > .8 or g[1] - f[0] > 8:
                        break
                    b, usa = g[1], [*usa, g]
                mejor = nota, c["s"], f[0], b, usa
    return mejor and mejor[1:]


def fuente(cuenta, ex, d):
    """De dónde sale la voz: off, clip o nada. Para todo el video, o para una parte."""
    ps, modo = ex["plan"]["partes"], d.get("modo")
    if modo not in ("off", "clip", "nada", "idea"):
        raise ValueError("Elige de dónde sale la voz")
    cuales = range(len(ps)) if d.get("parte") is None else [int(d["parte"])]
    if any(not 0 <= i < len(ps) for i in cuales):
        raise ValueError("Esa parte no existe")
    if modo == "clip":
        frases = {}
        for s in dict.fromkeys(c["s"] for q in ps for c in q.get("cortes_off") or q["cortes"]):
            w = dichos.leer(cuenta, s)
            frases[s] = dichos.frases(w) if w else []
        usadas, alguna = set(), False
        for i in cuales:
            q, h = ps[i], d.get("habla")
            _a_borrador(q)
            if h and len(cuales) == 1:
                if h["s"] not in frases or not 0 <= float(h["a"]) < float(h["b"]) or float(h["b"]) - float(h["a"]) > 38:
                    raise ValueError("Elige una frase más corta")
                x = h["s"], float(h["a"]), float(h["b"]), []
            else:
                x = _elige(q, frases, usadas)
            if x:
                usadas |= {(x[0], f[0]) for f in x[3]}
                _usa_clip(q, *x[:3])
                _del_clip(q, dichos.leer(cuenta, x[0]) or [])
                alguna = True
            else:
                q["voz"] = "nada"
        if not alguna:
            raise ValueError("No encontré a nadie hablando en esos clips" if len(ps) == len(cuales) else "En esta parte no se entiende a nadie hablando")
    else:
        for i in cuales:
            _a_borrador(ps[i])
            v = ps[i].get("voz_idea")
            if modo == "idea" and v:      # lo que se lee es más largo que el texto que iba en pantalla
                v.setdefault("antes", ps[i]["guion"])
                ps[i]["guion"] = v["dice"]
            elif modo == "nada" or modo == "idea":
                ps[i]["voz"] = "nada"
                if v and v.get("antes") and ps[i]["guion"] == v["dice"]:
                    ps[i]["guion"] = v.pop("antes")
    ex["voz_cambio"], ex["textos_ok"] = True, False


def _como_va(ex):
    """Para que Claude no cambie sin querer de dónde sale la voz."""
    ps = ex["plan"]["partes"]
    if all(q.get("voz", "off") == "off" for q in ps):
        return ""
    return " [La persona eligió la voz así, respétalo: " + "; ".join(f"parte {i + 1} " + dict(off="voz en off", nada="sin voz", clip="lo que se dice en el clip: «" + montaje.limpio(q["guion"])[:120] + "»")[q.get("voz", "off")] for i, q in enumerate(ps)) + "]"


def _cortes_suyos(ex):
    """Lo que ajustó en la línea del tiempo, para que otra versión no lo pierda."""
    if not ex.get("cortes_antes"):
        return ""
    return " [La persona ajustó los cortes en la línea del tiempo. Consérvalos salvo que pida lo contrario: " + "; ".join(
        f"parte {i + 1} " + ", ".join(f"{c['s'][:10]} desde {c['a']:.1f} dura {c['d']:.1f}" for c in q["cortes"]) for i, q in enumerate(ex["plan"]["partes"]))[:2500] + "]"


def _oir(cuenta, post, plan):
    """Los textos del borrador se cambian por lo que se dijo. Si no se puede escuchar, queda el borrador."""
    pid = post["id"]
    faltan = [i for i, q in enumerate(plan["partes"]) if _sello(cuenta, pid, i, q) and q.get("oido") != _sello(cuenta, pid, i, q)]
    if not faltan or not oir.listo():
        return
    clips = [i for i in faltan if plan["partes"][i].get("voz") == "clip"]
    if clips:
        rutas = montaje.preparar(cuenta, plan)
        for i in clips:
            _del_clip(plan["partes"][i], dichos.escuchar(cuenta, plan["partes"][i]["habla"]["s"], rutas[plan["partes"][i]["habla"]["s"]]))
    faltan = [i for i in faltan if i not in clips]
    if not faltan:
        return _guarda_dicho(cuenta, post, plan, clips)
    wav = cuenta.dir / f"oir-{pid}.wav"
    montaje.avanza((cuenta.id, pid), "Escribiendo lo que dijiste")
    try:
        borr = lambda q: q.get("borrador") or q["guion"]
        c, donde = montaje.corrida(cuenta, pid), None
        entera = bool(c and not c["lista"] and c["cuales"] == faltan and set(faltan) == c["bien"])
        if entera:      # una sola toma: se escucha entera, y las palabras dicen dónde termina cada parte
            montaje._corre(["-i", cuenta.listos / str(pid) / "corrida.wav", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav])
        else:
            donde = montaje.juntar_voces(cuenta, pid, faltan, wav)
        ps = oir.palabras(wav, montaje.limpio(" ".join(borr(plan["partes"][i]) for i in faltan)))
        if entera:
            toma, cortes = montaje._lee_corrida(cuenta, pid), oir.alinear(ps, [borr(plan["partes"][i]) for i in faltan])
            if cortes is None:      # lo contó de otra manera: se queda el reparto por las pausas
                cortes = [(a + b) / 2 for a, b in zip([c["en"][str(i)][1] for i in faltan[:-1]], [c["en"][str(i)][0] for i in faltan[1:]])]
            else:
                cortes = [montaje.al_silencio(toma, t) for t in cortes]
            donde = montaje.partir_corrida(cuenta, pid, faltan, cortes, True)
        reparto = oir.repartir(ps, donde, {i: borr(plan["partes"][i]) for i in faltan})
        for i in donde:
            suyas, q = reparto[i], plan["partes"][i]
            suena = oir.voz.sonido(montaje.ruta_voz(cuenta, pid, i))
            hueco = oir.sin_texto(suyas, suena)
            if hueco > 1.2:      # al escuchar todo junto a veces se salta una frase: esa parte se escucha de nuevo, sola
                try:
                    solo = montaje.juntar_voces(cuenta, pid, [i], wav)[i]
                    otra = oir.dentro(oir.palabras(wav), *solo)
                    if otra and oir.sin_texto(otra, suena) < hueco:
                        suyas = otra
                except (ValueError, OSError, KeyError, subprocess.SubprocessError) as e:      # queda lo que ya se escuchó
                    print(f"[{cuenta.id}] voz de {pid}, parte {i + 1}: {e}")
            q["borrador"], q["oido"] = borr(q), _sello(cuenta, pid, i, q)
            if suyas:
                suyas = corrige.aplicar(cuenta, suyas)
                q["oyo"] = " ".join(w for w, _, _ in suyas)
                q["dicho"], q["guion"] = oir.en_trozos(suyas, q["borrador"]), " ".join(w for w, _, _ in suyas)[:900]
            else:      # no se entendió nada: vuelve el borrador, no los textos de la grabación anterior
                q.pop("dicho", None)
                q.pop("oyo", None)
                q["guion"] = q["borrador"]
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as e:
        print(f"[{cuenta.id}] voz de {pid}: {e}")
        return
    finally:
        wav.unlink(missing_ok=True)
    _guarda_dicho(cuenta, post, plan, clips + faltan)


def _guarda_dicho(cuenta, post, plan, cuales):
    pid = post["id"]
    with cuenta.db() as con:
        q = con.execute("SELECT receta,version FROM posts WHERE id=?", (pid,)).fetchone()
        if q["version"] == post["version"]:
            r = json.loads(q["receta"])
            for i in cuales:      # solo las escuchadas: lo demás pudo cambiar mientras tanto
                if r["externa"]["plan"]["partes"][i].get("habla") == plan["partes"][i].get("habla") and r["externa"]["plan"]["partes"][i].get("voz") == plan["partes"][i].get("voz"):
                    r["externa"]["plan"]["partes"][i] = plan["partes"][i]
            r["externa"]["textos_ok"] = False
            con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), pid))


def renderizar(cuenta, post, destino):
    """Arma el video de esta propuesta. En alta trae antes los originales y deja el proyecto de CapCut."""
    ex, pid = externa(post), post["id"]
    plan, info = ex["plan"], {}
    casa = cuenta.listos / str(pid)
    if ex.get("alta"):
        shas = {c["s"] for q in plan["partes"] for c in q["cortes"]}
        baja = albumes.originales(cuenta, shas, lambda *a: montaje.avanza((cuenta.id, pid), *a))
        info["baja"], info["de"] = baja, len(shas)
    _oir(cuenta, post, plan)
    x = montaje.armar(cuenta, pid, plan, destino, ex.get("alta"))
    x["version"] = post["version"]
    from . import linea      # aquí para no cruzar las importaciones
    linea.anotar(cuenta, pid, plan, x)
    info |= dict(dura=round(x["total"] / montaje.FPS, 1), cortes=len(x["cortes"]), empieza=round(x["empieza"], 1), voces=[round(x["voces"].get(i, 0), 1) for i in range(len(plan["partes"]))],
                 lineas=montaje.lineas(plan, x["partes"]), marcas=x["marcas"], desde=[round(q["desde"] / montaje.FPS, 2) for q in x["partes"]], largo=[round(q["n"] / montaje.FPS, 2) for q in x["partes"]], paquete=False)
    tapa = casa / f"tapa{post['version']}.jpg"
    with cuenta.db() as con:
        m = con.execute("SELECT m.sha FROM post_medios x JOIN medios m ON m.id=x.medio_id WHERE x.post_id=?", (pid,)).fetchone()
    viejo = ex.get("info", {})
    if ex.get("alta") and viejo.get("tomas"):      # en alta el texto ya está pegado: las tomas se eligieron antes
        info["tomas"] = viejo["tomas"]
    else:
        info["tomas"] = [montaje.ubica(x, t) for t in montaje.tomas(destino, x, m["sha"] if m else "") or [1.]]
        for k, u in enumerate(info["tomas"]):
            montaje.cuadro(x["rutas"], x["datos"], u, casa / f"toma{k}.jpg", 270)
    _portada(cuenta, plan, ex["portada"] if isinstance(ex.get("portada"), dict) else info["tomas"][0], casa, tapa)
    if ex.get("alta"):
        (casa / "capcut.zip").unlink(missing_ok=True)
        info["cc"] = "pendiente" if capcut.hay_muestra(cuenta) else ""      # se arma después, por detrás: el video en alta no lo espera
        if any(info["voces"]) and all(info["voces"][i] for i, q in enumerate(plan["partes"]) if q["guion"] and q.get("voz") != "nada"):
            info["parecidos"] = previsto.parecidos(cuenta, info["dura"], True, info["dura"] / max(1, info["cortes"]))
    with cuenta.db() as con:      # lo demás pudo cambiar mientras se armaba
        q = con.execute("SELECT receta,version FROM posts WHERE id=?", (pid,)).fetchone()
        if q["version"] == post["version"]:
            r = json.loads(q["receta"])
            r["externa"]["info"], r["externa"]["tapa"] = info, tapa.name
            con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), pid))
    if info.get("cc") and q["version"] == post["version"]:
        _CC[cuenta.id, pid] = post["version"], plan, x
    for r in casa.glob("tapa*.jpg"):      # recién ahora nadie apunta a las anteriores
        if r != tapa and q["version"] == post["version"]:
            r.unlink(missing_ok=True)
    return ""


# ---------- el proyecto de CapCut, por detrás ----------
_CC, _CC_HILO = {}, [None]      # {(cuenta, post): (versión, plan, cortes)}: los cortes ya calculados


def armando_proyecto():
    return bool(_CC_HILO[0] and _CC_HILO[0].is_alive())


def proyectos(cuenta):
    """Arma de a uno los que faltan, en un hilo propio. Si la app se cerró a medias, sigue aquí."""
    if armando_proyecto():
        return
    with cuenta.db() as con:
        for p in con.execute("SELECT * FROM posts WHERE render='listo' AND estado IN ('propuesto','aprobado','listo') AND receta LIKE '%\"cc\": \"pendiente\"%' ORDER BY id").fetchall():
            ex = externa(p)
            if ex and ex.get("info", {}).get("cc") == "pendiente" and ex.get("alta") and not ex.get("final"):
                _CC_HILO[0] = threading.Thread(target=_proyecto, args=(cuenta, dict(p), ex), daemon=True)
                return _CC_HILO[0].start()


def _proyecto(cuenta, p, ex):
    pid, plan, casa, hecho = p["id"], ex["plan"], cuenta.listos / str(p["id"]), False
    tmp = casa / f"proyecto{p['version']}.zip"
    try:
        guardado = _CC.pop((cuenta.id, pid), None)
        if guardado and guardado[0] == p["version"]:
            plan, x = guardado[1:]
        else:
            x = montaje.calcular(cuenta, pid, plan)
            x["version"] = p["version"]
        capcut.armar(cuenta, pid, plan, x, ex["capcut"], tmp, (cuenta.id, pid, "cc"))
        hecho = True
    except Exception as e:      # el video en alta vale igual sin el proyecto
        print(f"[{cuenta.id}] CapCut {pid}: {type(e).__name__} {e}")
    try:
        with cuenta.db() as con:
            q = con.execute("SELECT receta,version,render FROM posts WHERE id=?", (pid,)).fetchone()
            if q and q["version"] == p["version"] and q["render"] == "listo":      # si cambió mientras tanto, este ya no sirve
                if hecho:
                    tmp.replace(casa / "capcut.zip")
                r = json.loads(q["receta"])
                r["externa"]["info"].update(cc="", paquete=hecho)
                con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), pid))
    except (OSError, KeyError, ValueError) as e:
        print(f"[{cuenta.id}] CapCut {pid}: {type(e).__name__} {e}")
    finally:
        tmp.unlink(missing_ok=True)


_PORTADA = threading.Lock()


def _portada(cuenta, plan, u, casa, tapa):
    r = montaje.preparar(cuenta, plan)[u["s"]]
    montaje.portada(cuenta, plan, {u["s"]: r}, {u["s"]: video.info(r)}, u, casa / "portada.jpg")
    im = Image.open(casa / "portada.jpg")
    im.thumbnail((540, 960))
    im.save(tapa, quality=84)


def rehacer_portada(cuenta, pid, k=None):
    """Otra toma, o el mismo cuadro con el título corregido. No toca el video."""
    with _PORTADA:      # corregir dos textos seguidos pide dos portadas: de a una
        with cuenta.db() as con:
            p = _abierta(cuenta, con, pid)
        ex, casa = externa(p), cuenta.listos / str(pid)
        ts = ex.get("info", {}).get("tomas") or []
        if not ts:
            raise ValueError("Todavía se está armando")
        u = dict(ts[k], k=k) if k is not None and 0 <= k < len(ts) else ex.get("portada") or ts[0]
        n = f"tapa{p['version']}_{int(time.time())}.jpg"
        _portada(cuenta, ex["plan"], u, casa, casa / n)
        with cuenta.db() as con:
            r = json.loads(con.execute("SELECT receta FROM posts WHERE id=?", (pid,)).fetchone()["receta"])
            vieja = r["externa"].get("tapa")
            r["externa"].update(tapa=n, portada=u)
            con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), pid))
        if vieja and vieja != n:
            (casa / vieja).unlink(missing_ok=True)


def _usuarios(xs, tope):
    salen = []
    for x in xs if isinstance(xs, list) else re.split(r"[\s,]+", str(xs or "")):
        x = str(x).strip().lstrip("@").lower()
        if not x:
            continue
        if not re.fullmatch(r"[a-z0-9._]{1,30}", x):
            raise ValueError(f"@{x[:30]} no es un usuario de Instagram válido")
        if x not in salen:
            salen.append(x)
    if len(salen) > tope:
        raise ValueError(f"Se pueden poner {tope} como máximo")
    return salen


SUYAS = ("fuente", "va", "elegir", "pedir", "guion", "cancion", "rearmar", "iterar", "textos", "cortes", "escrito", "marcas", "acabado")


def _en_guion(parte, antes, t, salta):
    """Lo que se corrige en pantalla también cambia en el guion que se lee. salta: cuántas veces aparece antes, igual."""
    g, i = parte["guion"], -1
    for _ in range(salta + 1):
        i = g.find(antes, i + 1)
        if i < 0:
            return False
    parte["guion"] = g[:i] + t + g[i + len(antes):]
    return True


def _escrito(ex, d):
    """d: {partes: {n: {guion, rotulo: [líneas]}}}. Devuelve True si algo cambió. Una parte que ya tiene lo que se dijo no se toca: esa se corrige en Textos en pantalla."""
    plan, llano, cambio = ex["plan"], lambda t, n: re.sub(r"\s+", " ", str(t or "")).strip()[:n], False
    if ex.get("final"):
        raise ValueError("Este video ya viene de CapCut: los textos se cambian allá")
    cambios = plan.setdefault("cambios", {})
    for i, t in (d.get("partes") or {}).items():
        if not str(i).isdigit() or int(i) >= len(plan["partes"]):
            raise ValueError("Esa parte no existe")
        q = plan["partes"][int(i)]
        if "guion" in t and not q.get("dicho"):
            g = llano(t["guion"], 600)
            if not g and q.get("voz", "off") == "off" and q.get("guion"):
                raise ValueError("Una parte con voz no puede quedar sin texto")
            if g != q.get("guion", ""):
                q["guion"], cambio = g, True
        if "rotulo" in t:
            r = [y for y in (llano(y, 40) for y in t["rotulo"][:3]) if y]
            if r != [y for y in (cambios.get(y, y) for y in q.get("rotulo") or []) if y]:
                for y in q.get("rotulo") or []:
                    cambios.pop(y, None)
                for y in r:
                    cambios.pop(y, None)
                q["rotulo"], cambio = r, True
    return cambio


def _leida(cuenta, pid, cuales):
    """Recuerda qué texto se leyó, para avisar si después cambia."""
    with cuenta.db() as con:
        r = json.loads(_abierta(cuenta, con, pid)["receta"])
        ex = r["externa"]
        ex["leido"] = ex.get("leido", {}) | {str(i): montaje.limpio(ex["plan"]["partes"][i]["guion"]) for i in cuales}
        con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), pid))


def _contar(cuenta, con, p, r, d, persona):
    """Un dato que faltaba, o contexto de lo que se ve. Le llega a Claude sin mover la propuesta de donde está ni tocar la voz."""
    w, que, texto = r.get("externa") or r.get("pensado"), d.get("que"), re.sub(r"[ \t]+", " ", str(d.get("texto") or "")).strip()[:1000]
    if not w or p["estado"] not in ("propuesto", "aprobado") or p["formato"] == "historia":
        raise ValueError("Esa propuesta ya no está")
    if que == "saltar":      # no quiere contar nada de esta: deja de contar entre las pendientes
        w["saltado"] = True
        con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), p["id"]))
        return True
    if que not in ("falta", "contexto"):
        raise KeyError(que)
    if que == "falta":
        pregunta, w["falta"] = w.get("falta", ""), ""
    if texto:
        if que == "contexto":
            w["contexto"] = texto
        que_es = f"Dato que faltaba. Preguntaste: «{pregunta}». Respuesta: " if que == "falta" else "Contexto: "
        clase = "Propuesta" if r.get("externa") else "Fotos"
        nota = f" ({w['nombre']}, entrega {w['entrega']})" if r.get("externa") else f" ({w['nombre']})"
        id_ = buzon.dejar(persona, cuenta.id, "cambio", f"{clase} \"{w['titulo']}\"{nota}: {que_es}{texto}", "Revisar")
        w["pedidos"] = [*w.get("pedidos", []), dict(texto=texto, de=persona["nombre"], fecha=time.time(), id=id_, suave=True)][-20:]
    elif que == "contexto":
        raise ValueError("Escribe algo, o salta esta")
    con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), p["id"]))
    return True


def accion(cuenta, con, p, que, d, persona):
    """Lo que se puede hacer con una propuesta. Devuelve False si es una acción normal."""
    r = json.loads(p["receta"] or "{}")
    ex = r.get("externa")
    if que == "contar":
        return _contar(cuenta, con, p, r, d, persona)
    if not ex and que in ("pedir", "letreros") and r.get("pensado"):      # un carrusel o una foto que armó Claude
        if p["estado"] != "propuesto":
            raise ValueError("Esa propuesta ya no está")
        w = r["pensado"]
        if que == "pedir":
            texto = str(d.get("texto", "")).strip()[:1000]
            if len(texto) < 3:
                raise ValueError("Cuenta qué cambiarías")
            w["pedidos"] = [*w.get("pedidos", []), dict(texto=texto, de=persona["nombre"], fecha=time.time(), id=buzon.dejar(persona, cuenta.id, "cambio", f"{'Historia' if p['formato'] == 'historia' else 'Fotos'} \"{w['titulo']}\" ({w['nombre']}): {texto}", "Revisar"))][-20:]
            r["va"] = False      # queda esperando el cambio, y cuando llega se vuelve a decidir
            con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), p["id"]))
            return True
        antes, suyas = w.get("textos", {}), {q[0] for q in con.execute("SELECT m.sha FROM post_medios x JOIN medios m ON m.id=x.medio_id WHERE x.post_id=?", (p["id"],))}
        w["textos"] = letreros({s: [t, antes.get(s, ["", .8])[1]] for s, t in (d.get("textos") or {}).items() if s in suyas})
        if w["textos"] != antes:
            con.execute("UPDATE posts SET receta=?, version=version+1, render='pendiente' WHERE id=?", (json.dumps(r), p["id"]))
        return True
    if not ex:
        if que in SUYAS or que == "etiquetas":
            raise ValueError("Eso es solo para propuestas con guion")
        return False
    if que in SOLO_LECTURA:
        raise ValueError("Pide un cambio y se rehace")
    if que == "aprobar" and not (ex.get("alta") and p["render"] == "listo"):
        raise ValueError("Primero crea el video en alta")
    if que == "etiquetas":      # también sirve con el video ya en la agenda
        if p["estado"] not in ("propuesto", "aprobado", "listo"):
            raise ValueError("Ese video ya se publicó")
        ex["etiquetas"], ex["colab"] = _usuarios(d.get("etiquetas"), 20), _usuarios(d.get("colab"), 3)
        con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), p["id"]))
        return True
    if que == "voz_ok":      # ya grabó lo que quería, o este va sin su voz
        ex["voz_ok"] = d.get("si") is not False
        con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), p["id"]))
        return True
    if que == "musica_ok":      # sale sin música, o ya la tiene
        ex["espera_musica"] = d.get("si") is False
        con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), p["id"]))
        return True
    if que not in SUYAS:
        return False
    if p["estado"] != "propuesto":
        raise ValueError("Esa propuesta ya no está")
    if que == "iterar":
        que, d = "pedir", dict(texto="Itera: quiero ver otra versión de esta idea. Sorpréndeme.")
    rehacer = False
    if que == "va":
        ex["gusta"] = d.get("si") is not False
    elif que == "textos":
        hay = {x["o"] for x in ex.get("info", {}).get("lineas", [])}
        cambios, nuevos = ex["plan"].setdefault("cambios", {}), {int(i): re.sub(r"\s+", " ", str(t)).strip()[:60] for i, t in (d.get("cambios") or {}).items()}
        visto = {}
        for i, x in enumerate(ex["info"]["lineas"] if hay else []):
            antes, t = x["t"], nuevos.get(i, x["t"])
            k = (x["p"], antes)
            if t != antes and x.get("j") is not None:
                ex["plan"]["partes"][x["p"]]["dicho"][x["j"]][0] = x["t"] = t
            elif t != antes:
                if x["g"] or not t or not antes or not _en_guion(ex["plan"]["partes"][x["p"]], antes, t, visto.get(k, 0)):
                    cambios.pop(x["o"], None) if t == x["o"] else cambios.update({x["o"]: t})
                x["t"] = t
            else:
                visto[k] = visto.get(k, 0) + 1
        if "ok" in d:
            ex["textos_ok"] = d["ok"] is True
            if ex["textos_ok"]:
                corrige.de_estudio(cuenta, p["id"], ex)
        rehacer = bool(ex.get("alta") and d.get("cambios"))      # en alta el texto va pegado al video
    elif que == "elegir":
        if ex.get("textos_ok"):
            corrige.de_estudio(cuenta, p["id"], ex)
        ex["elegida"] = ex["alta"] = d.get("si") is not False
        ex["gusta"], ex["agendar"] = True, d.get("agendar") is True
        ex["espera_musica"] = ex["elegida"] and not ex.get("demo") and not ex["plan"].get("musica")      # la música la pone la persona en CapCut: mientras no llegue, no se publica solo
        rehacer = True
    elif que == "guion":
        n = int(d.get("n", -1))
        if not 0 <= n < len(ex["plan"]["partes"]):
            raise ValueError("Esa parte no existe")
        q = ex["plan"]["partes"][n]
        q["borrador" if q.get("dicho") else "guion"] = str(d.get("texto", "")).strip()[:600]
    elif que == "cancion":
        vol = d.get("vol") if d.get("vol") in montaje.VOLUMEN else "medio"
        if not d.get("id"):
            ex["plan"]["musica"] = {}
        elif not (c := ritmo.leer(cuenta, d["id"])):
            raise ValueError("Esa canción ya no está")
        else:
            ex["plan"]["musica"] = dict(id=d["id"], desde="fuerte" if d.get("desde") == "fuerte" else "inicio", vol=vol, guia=d.get("guia") is True and not c.get("ig"), **({"ig": c["ig"]} if c.get("ig") else {}))
        rehacer = True
    elif que == "fuente":
        fuente(cuenta, ex, d)
    elif que == "cortes":
        from . import linea      # aquí para no cruzar las importaciones
        linea.guardar(cuenta, con, p, ex, d)
        rehacer = True
    elif que == "escrito":      # los textos completos, parte por parte, antes de grabar
        rehacer = _escrito(ex, d)
    elif que == "acabado":
        from . import acabado      # aquí para no cruzar las importaciones
        a = acabado.limpio(d)
        if not a:
            raise ValueError("No entendí cómo quieres la voz")
        if ex.get("final"):
            raise ValueError("Este video ya viene de CapCut: la voz se cambia allá")
        if d.get("todos") is True:
            antes = acabado.de_siempre(cuenta)
            acabado.guardar(cuenta, a)
            for o in con.execute("SELECT * FROM posts WHERE estado IN ('propuesto','aprobado','listo') AND id<>? AND receta LIKE '%\"externa\"%'", (p["id"],)).fetchall():
                y = json.loads(o["receta"])
                e = y["externa"]
                tiene = any(montaje.graba(q) and montaje.ruta_voz(cuenta, o["id"], i).is_file() for i, q in enumerate(e["plan"]["partes"]))
                if e.get("alta") or e.get("final") or o["estado"] != "propuesto":      # lo ya creado no se toca: queda con el que tenía
                    e["plan"].setdefault("acabado", antes)
                    con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(y), o["id"]))
                    continue
                cambia = tiene and (acabado.limpio(e["plan"].get("acabado")) or antes) != a
                e["plan"].pop("acabado", None)
                con.execute("UPDATE posts SET receta=?, version=version+?, render=CASE WHEN ? THEN 'pendiente' ELSE render END WHERE id=?", (json.dumps(y), int(cambia), cambia, o["id"]))
            ex["plan"].pop("acabado", None) if not ex.get("alta") else ex["plan"].update(acabado=a)
        else:
            ex["plan"]["acabado"] = a
        rehacer = True
    elif que == "marcas":
        from . import linea      # aquí para no cruzar las importaciones
        if ex.get("final"):
            raise ValueError("Este video ya viene de CapCut: las marcas se ponen allá")
        ex["plan"]["marcas"] = montaje.limpia_marcas(d.get("marcas"))
        ex["info"] = dict(ex.get("info") or {}, marcas=montaje.marcas_en(ex["plan"], linea.armados(cuenta, p["id"])))
        rehacer = bool(ex.get("alta"))      # en alta van pegadas al video
    elif que == "rearmar":
        rehacer = True
    else:
        texto = str(d.get("texto", "")).strip()[:1000]
        if len(texto) < 3:
            raise ValueError("Cuenta qué cambiarías")
        ex["pedidos"] = [*ex.get("pedidos", []), dict(texto=texto, de=persona["nombre"], fecha=time.time(), id=buzon.dejar(persona, cuenta.id, "cambio", f"Propuesta \"{ex['titulo']}\" ({ex['nombre']}, entrega {ex['entrega']}): {texto}{_como_va(ex)}{_cortes_suyos(ex)}", "Revisar"))][-20:]
        ex["gusta"] = ex["agendar"] = False      # queda esperando el cambio, y cuando llega se vuelve a decidir
    if rehacer:
        ex.pop("final", None)
        ex.pop("voz_cambio", None)
    con.execute("UPDATE posts SET receta=?, version=version+?, render=CASE WHEN ? THEN 'pendiente' ELSE render END WHERE id=?", (json.dumps(r), int(rehacer), rehacer, p["id"]))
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
    s = montaje.guardar_voz(cuenta, pid, n, archivo)
    _leida(cuenta, pid, [n])
    return s


def voz_entera(cuenta, pid, archivo, marcas=None, corrido=None):
    with cuenta.db() as con:
        plan = externa(_abierta(cuenta, con, pid))["plan"]
    cuales = [i for i, p in enumerate(plan["partes"]) if montaje.graba(p)]
    if marcas:
        marcas = [(int(i), float(a), float(b)) for i, a, b in marcas]
        if [m[0] for m in marcas] != cuales or any(b - a < .4 for _, a, b in marcas):
            raise ValueError("Faltó una parte. Grábala de nuevo.")
        n = montaje.partir_marcas(cuenta, pid, archivo, marcas)
    else:
        if corrido:      # solo estas partes; las demás van sin voz
            if not set(map(int, corrido)) <= set(cuales):
                raise ValueError("Cambió el guion mientras grababas. Ábrelo de nuevo.")
            cuales = sorted(set(map(int, corrido)))
        n = montaje.guardar_corrida(cuenta, pid, plan, archivo, cuales)
    _leida(cuenta, pid, cuales)
    return n


def quitar_voz(cuenta, pid, n):
    with cuenta.db() as con:
        _abierta(cuenta, con, pid)
    montaje.ruta_voz(cuenta, pid, n).unlink(missing_ok=True)


def final(cuenta, pid, archivo, con_ig=False):
    """El video terminado en CapCut reemplaza al de la propuesta."""
    d = video.info(archivo)
    if not 3 <= d["segundos"] <= 900:
        raise ValueError("Un reel dura entre 3 segundos y 15 minutos")
    with cuenta.db() as con:
        p = con.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
        if not p or not externa(p) or p["estado"] not in ("propuesto", "aprobado", "listo") or p["pedido"]:      # también sirve si ya tiene fecha
            raise ValueError("Ese video ya no se puede cambiar")
        n = p["version"] + 1
    casa = cuenta.listos / str(pid)
    (casa / str(n)).mkdir(parents=True, exist_ok=True)
    shutil.move(str(archivo), casa / str(n) / "1.mp4")
    (casa / f"tapa{n}.jpg").write_bytes(video.fotos(casa / str(n) / "1.mp4", 1, 480)[0])
    with cuenta.db() as con:
        r = json.loads(p["receta"])
        ex = r["externa"]
        ex.pop("espera_musica", None)
        ex.update(final=True, final_ig=con_ig and bool(ex["plan"].get("musica", {}).get("ig")), alta=True, elegida=True, tapa=f"tapa{n}.jpg")
        ex["info"] = dict(ex.get("info", {}), dura=round(d["segundos"], 1), parecidos=previsto.parecidos(cuenta, d["segundos"], True, 2))
        con.execute("UPDATE posts SET receta=?, version=?, render='listo' WHERE id=?", (json.dumps(r), n, pid))
