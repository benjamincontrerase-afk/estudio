"""Historias: series cortas, en orden y con una frase en cada cuadro. Un momento de una foto o un clip, o una invitación a ver algo del perfil.

No ocupan el material: la misma toma puede estar además en un reel. Todo queda en la receta del post.
"""
import json
import re
import subprocess
import time
from datetime import datetime, timedelta

import cv2
import numpy as np
from PIL import Image, ImageDraw

from . import edicion, instagram, kpis, montaje, stickers, video

W, H = 1080, 1920
ARRIBA, ABAJO = .2, .74      # fuera de ahí Instagram pone su barra, tu nombre y el cuadro para responder
SALTO = 90                   # segundos entre un cuadro y el siguiente
HORA = (19, 30)


def ficha(receta):
    return (json.loads(receta or "{}").get("pensado") or {}).get("historia") if isinstance(receta, str) else (receta.get("pensado") or {}).get("historia")


def _frase(t, largo=90):
    return re.sub(r"\s+", " ", str(t or "")).strip()[:largo]


def _altura(y):
    return min(max(float(y if y is not None else .7), ARRIBA), ABAJO)


def medio(cuenta, con, p):
    """El medio que se ve, para la pantalla. Una invitación no tiene uno propio."""
    f = ficha(p["receta"]) or {}
    m = f.get("s") and con.execute("SELECT id,sha,tipo,especie,animal,lugar,tomada,segundos,habla FROM medios WHERE sha=?", (f["s"],)).fetchone()
    return dict(m) if m else dict(id=0, sha="", tipo="foto", especie="", animal=None, lugar="", tomada=None, segundos=None, habla=None)


def guardar(cuenta, nombre, x):
    """Una serie de Claude: {formato: historia, titulo, porque, cuadros: [{s, a, d, texto, y, sticker} o {ig o propuesta, texto}]}"""
    cuadros = x["cuadros"]
    if not 1 <= len(cuadros) <= 7:
        raise ValueError("una serie lleva entre 1 y 7 cuadros")
    with cuenta.db() as con:
        nuevas = []
        for n, c in enumerate(cuadros):
            f = dict(serie=nombre, n=n + 1, de=len(cuadros), texto=_frase(c.get("texto")), y=_altura(c.get("y")), sticker=_frase(c.get("sticker"), 140))
            if c.get("s"):
                m = con.execute("SELECT tipo,segundos,archivo,carpeta FROM medios WHERE sha=? AND estado NOT IN ('error','mapa')", (c["s"],)).fetchone()
                if not m or not (cuenta.originales / m["archivo"]).is_file():
                    raise ValueError("un clip o una foto ya no está")
                f["s"] = c["s"]
                if m["tipo"] == "video":
                    a = min(max(0., float(c.get("a") or 0)), max(0., (m["segundos"] or 1) - 1))
                    f.update(a=a, d=round(min(15., max(2., float(c.get("d") or 6)), max(1., (m["segundos"] or 6) - a)), 2))
                if c.get("z"):
                    f["z"] = [min(3., max(1., float(c["z"][0]))), *(min(1., max(0., float(v))) for v in c["z"][1:3])]
                carpeta = m["carpeta"] or 0
            else:
                f |= _invita(cuenta, con, c)
                carpeta = 0
            nuevas.append((f, carpeta))
        _quitar(cuenta, con, nombre)
        for f, carpeta in nuevas:
            r = dict(pensado=dict(nombre=nombre, titulo=_frase(x.get("titulo"), 80) or nombre, porque=_frase(x.get("porque"), 600), falta=_frase(x.get("falta"), 400), historia=f))
            con.execute("INSERT INTO posts(formato,estado,carpeta,gancho,caption,render,receta,tocado,ia) VALUES('historia','propuesto',?,?,'','pendiente',?,1,1)", (carpeta, r["pensado"]["titulo"], json.dumps(r)))


def ver_sticker(cuenta, con, p):
    """Lo que la pantalla necesita saber del sticker de un cuadro: cómo sale solo y qué hay que pegar si se pone a mano."""
    f = ficha(p["receta"]) or {}
    x = stickers.leer(f)
    if not x:
        return None
    if x["tipo"] == "enlace":
        x["pide"] = kpis.leer(cuenta).get("medios", {}).get(f["ig"], {}).get("enlace", "") if f.get("ig") else \
            (con.execute("SELECT enlace FROM posts WHERE id=?", (f["post"],)).fetchone() or [""])[0] or "" if f.get("post") else ""
    casa = cuenta.listos / str(p["id"]) / str(p["version"])
    x["limpia"] = next((f"{p['id']}/{p['version']}/limpia{e}" for e in (".jpg", ".mp4") if (casa / f"limpia{e}").is_file()), "")
    return x


def escribir_stickers(cuenta):
    """Una sola vez: las que ya estaban hechas se arman de nuevo con su pregunta o su lugar escritos."""
    marca = cuenta.dir / "stickers_escritos.txt"
    if marca.exists():
        return
    with cuenta.db() as con:
        for p in con.execute("SELECT id,receta FROM posts WHERE formato='historia' AND estado IN ('propuesto','aprobado','listo') AND render='listo'").fetchall():
            if len(versiones(ficha(p["receta"]) or {"y": ABAJO})) > 1:
                con.execute("UPDATE posts SET version=version+1, render='pendiente' WHERE id=?", (p["id"],))
    marca.write_text("listo", "utf-8")


def _quitar(cuenta, con, nombre):
    for p in con.execute("SELECT id,receta FROM posts WHERE formato='historia' AND estado='propuesto'").fetchall():
        if (ficha(p["receta"]) or {}).get("serie") == nombre:
            con.execute("UPDATE posts SET estado='rechazado' WHERE id=?", (p["id"],))


def _invita(cuenta, con, c):
    if c.get("ig"):
        if str(c["ig"]) not in kpis.leer(cuenta).get("medios", {}):
            raise ValueError("esa publicación no está en el perfil")
        return dict(ig=str(c["ig"]))
    for p in con.execute("SELECT id,receta FROM posts WHERE formato<>'historia' AND estado IN ('aprobado','listo','publicado')").fetchall():
        r = json.loads(p["receta"] or "{}")
        if (r.get("externa") or r.get("pensado") or {}).get("nombre") == c.get("propuesta"):
            return dict(post=p["id"])
    raise ValueError("no sé a qué publicación invita")


def avisar(cuenta):
    """Algo recién publicado desde Estudio: queda propuesta una historia que invita a verlo."""
    with cuenta.db() as con:
        ya = {(ficha(r[0]) or {}).get("post") for r in con.execute("SELECT receta FROM posts WHERE formato='historia'")}
        for p in con.execute("SELECT * FROM posts WHERE estado='publicado' AND formato<>'historia' AND publicado>?", (time.time() - 86400,)).fetchall():
            if p["id"] in ya:
                continue
            x = json.loads(p["receta"] or "{}")
            titulo = (x.get("externa") or x.get("pensado") or {}).get("titulo") or p["gancho"] or "Hay algo nuevo"
            f = dict(serie=f"Nuevo {p['id']}", n=1, de=1, texto=_frase(titulo, 70), y=ARRIBA, post=p["id"], sticker="El enlace a la publicación, para que lleguen con un toque")
            r = dict(pensado=dict(nombre=f["serie"], titulo=f"Invita a ver: {titulo}"[:80], porque="Lo acabas de publicar. Muchos ven tus historias antes que tu perfil.", falta="", historia=f))
            con.execute("INSERT INTO posts(formato,estado,carpeta,gancho,caption,render,receta,tocado,ia) VALUES('historia','propuesto',?,?,'','pendiente',?,1,1)", (p["carpeta"], r["pensado"]["titulo"], json.dumps(r)))


# ---------- armar ----------
def _tapa(cuenta, f):
    """La imagen de lo que se invita a ver, en la mejor calidad que haya."""
    if f.get("post"):
        with cuenta.db() as con:
            p = con.execute("SELECT * FROM posts WHERE id=?", (f["post"],)).fetchone()
        casa = cuenta.listos / str(f["post"])
        r = casa / "portada.jpg"
        if p["formato"] != "reel" or not r.is_file():
            fotos = [cuenta.listos / a for a in edicion.archivos(cuenta, p) if a.endswith(".jpg")]
            r = fotos[0] if fotos else r
        return edicion.abrir(r)
    chica, grande = (cuenta.dir / "ig" / f"{f['ig']}{s}.jpg" for s in ("", "_grande"))
    if not grande.is_file():
        try:
            a = instagram.acceso(cuenta)
            d = instagram._pedir(a, "GET", f["ig"], fields="media_type,media_url,thumbnail_url") if a else {}
            kpis._tapa(cuenta, f["ig"], d.get("thumbnail_url") or d.get("media_url"), grande, 1440)
        except (instagram.ErrorIG, OSError, ValueError) as e:      # queda la chica
            print(f"[{cuenta.id}] portada para historia: {e}")
    return edicion.abrir(grande if grande.is_file() else chica)


def _tarjeta(cuenta, f, escrito=""):
    """La portada sobre su propio fondo desenfocado, con la frase arriba y la invitación abajo."""
    img = _tapa(cuenta, f)
    fondo = cv2.GaussianBlur(edicion.recortar(img, .5, .5, 270, 480), (0, 0), 16)
    fondo = cv2.convertScaleAbs(cv2.resize(fondo, (W, H), interpolation=cv2.INTER_CUBIC), alpha=.55)
    alto = 860
    ancho = round(alto * min(.8, max(.5625, img.shape[1] / img.shape[0])))
    tapa = Image.fromarray(edicion.recortar(img, .5, .5, ancho, alto))
    forma = Image.new("L", (ancho * 2, alto * 2), 0)
    ImageDraw.Draw(forma).rounded_rectangle((0, 0, ancho * 2 - 1, alto * 2 - 1), 72, fill=255)
    hoja = Image.fromarray(fondo)
    hoja.paste(tapa, ((W - ancho) // 2, 520), forma.resize((ancho, alto), Image.LANCZOS))
    img = np.asarray(hoja)
    if f.get("texto"):
        img = edicion.texto_en_foto(cuenta, img, f["texto"], .2, True)
    return edicion.texto_en_foto(cuenta, img, escrito or "Está en *mi perfil*", .785 if escrito else .765)


def _escribe(cuenta, img, frases):
    for t, y in frases:
        img = edicion.texto_en_foto(cuenta, img, t, y)
    return img


def _letras(cuenta, frases, destino):
    """Las frases solas, transparentes, para ponerlas sobre un video."""
    negro, blanco = (_escribe(cuenta, np.full((H, W, 3), v, np.uint8), frases).astype(np.float32) for v in (0, 255))
    alfa = 1 - np.clip((blanco - negro).mean(2, keepdims=True) / 255, 0, 1)
    color = np.where(alfa > .004, negro / np.maximum(alfa, .004), 0)
    Image.fromarray(np.dstack([np.clip(color, 0, 255), alfa * 255]).astype(np.uint8), "RGBA").save(destino)


def versiones(f):
    """[(nombre, frases)]: «1» es la que sale sola, con la pregunta o el lugar escritos. «limpia» es la misma sin eso, para ponerle el sticker a mano."""
    suya = [(f["texto"], f["y"])] if f.get("texto") else []
    x = stickers.leer(f)
    if not x or not x["escrito"]:
        return [("1", suya)]
    return [("1", [*suya, (x["escrito"], ABAJO - .02 if not suya or f["y"] < .6 else ARRIBA)]), ("limpia", suya)]


def armar(cuenta, post, f, carpeta):
    vs = versiones(f)
    if not f.get("s"):
        for nombre, _ in vs:
            Image.fromarray(_tarjeta(cuenta, f, stickers.leer(f)["escrito"] if len(vs) > 1 and nombre == "1" else "")).save(carpeta / f"{nombre}.jpg", quality=94, subsampling=0)
        return
    with cuenta.db() as con:
        m = con.execute("SELECT * FROM medios WHERE sha=?", (f["s"],)).fetchone()
    ruta, z = cuenta.originales / m["archivo"], f.get("z") or [1, m["foco_x"] or .5, m["foco_y"] or .5]
    if m["tipo"] == "foto":
        img = edicion.vertical(edicion.revelar(edicion.abrir(ruta), cuenta.perfil.get("edicion", {})), z[1], z[2])
        for nombre, frases in vs:
            Image.fromarray(_escribe(cuenta, img, frases)).save(carpeta / f"{nombre}.jpg", quality=94, subsampling=0)
        return
    for nombre, frases in vs:
        _video(cuenta, m, ruta, z, f, frases, carpeta, nombre)


def _video(cuenta, m, ruta, z, f, frases, carpeta, nombre):
    d, capa, giro = video.info(ruta), carpeta / "letras.png", carpeta / "giro.mp4"
    zw, zh = int(W * z[0] / 2) * 2, int(H * z[0] / 2) * 2
    llena = f"scale={zw}:{zh}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H}:(iw-{W})*{z[1]}:(ih-{H})*{z[2]},setsar=1{video.a_normal(d)}"
    args = ["-ss", f"{f['a']:.3f}", "-t", f"{f['d']:.3f}", "-i", ruta.resolve()]
    if not d["audio"]:
        args += ["-f", "lavfi", "-t", f"{f['d']:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
    if frases:
        _letras(cuenta, frases, capa)
        args += ["-i", capa.resolve()]
    n = 1 + (not d["audio"])
    filtro = f"[0:v]{llena},fps=30,sidedata=mode=delete:type=DISPLAYMATRIX[v]" + (f";[v][{n}:v]overlay=0:0,format=yuv420p[s]" if frases else ";[v]format=yuv420p[s]")
    try:
        montaje._corre([*args, "-filter_complex", filtro, "-map", "[s]", "-map", "0:a:0" if d["audio"] else "1:a:0", *edicion.COLOR, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-maxrate", "12M", "-bufsize", "24M",
                        "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-t", f"{f['d']:.3f}", "-map_metadata", "-1", giro], espera=240)
        # un video del iPhone puede dejar su giro anotado aunque ya venga derecho: se vería acostado
        montaje._corre(["-display_rotation:v:0", "0", "-i", giro.resolve(), "-map", "0", "-c", "copy", "-map_metadata", "-1", "-movflags", "+faststart", carpeta / f"{nombre}.mp4"], espera=60)
    finally:
        capa.unlink(missing_ok=True)
        giro.unlink(missing_ok=True)


# ---------- series ----------
def _de_serie(con, serie, estados):
    ps = [(ficha(p["receta"]) or {}, p) for p in con.execute(f"SELECT * FROM posts WHERE formato='historia' AND estado IN ({','.join('?' * len(estados))})", estados)]
    return [p for f, p in sorted(((f, p) for f, p in ps if f.get("serie") == serie), key=lambda x: x[0]["n"])]


def dia_libre(cuenta, con, ahora=None):
    """El próximo día sin historias, de noche y al ritmo que eligió para su semana."""
    ahora = datetime.fromtimestamp(ahora or time.time())
    from .agenda import _cabe, semanal      # aquí para no cruzar las importaciones
    tope = min(7, semanal(cuenta)["historia"]) or 7
    llenos = {datetime.fromtimestamp(t).date() for (t,) in con.execute("SELECT coalesce(programado,publicado) FROM posts WHERE formato='historia' AND estado IN ('aprobado','listo','publicando','publicado') AND coalesce(programado,publicado) IS NOT NULL")}
    for n in range(366):
        t = (ahora + timedelta(days=n)).replace(hour=HORA[0], minute=HORA[1], second=0, microsecond=0)
        if t > ahora + timedelta(minutes=20) and t.date() not in llenos and (tope == 7 or _cabe(llenos, t.date(), tope)):
            return t.timestamp()


def agendar(cuenta, serie):
    with cuenta.db() as con:
        ps = _de_serie(con, serie, ("propuesto",))
        if not ps:
            raise ValueError("Esa serie ya no está")
        if any(p["render"] != "listo" for p in ps):
            raise ValueError("Todavía se está preparando. Prueba en un minuto")
        t, usados = dia_libre(cuenta, con), {r[0] for r in con.execute("SELECT programado FROM posts WHERE estado IN ('aprobado','listo')")}
        primero = t
        for p in ps:
            while t in usados:
                t += 1
            con.execute("UPDATE posts SET estado='aprobado', programado=? WHERE id=?", (t, p["id"]))
            t += SALTO
    return primero


SEMANA = (1, 2, 1, 3, 1, 2, 1)      # de lunes a domingo: la mayoría de los días una sola, y una vez por semana una larga


def agendar_mes(cuenta, dias=30):
    """Reparte lo que está por decidir en los próximos días, mezclando largos y temas."""
    with cuenta.db() as con:
        series = {}
        for p in con.execute("SELECT id,receta,render,carpeta FROM posts WHERE formato='historia' AND estado='propuesto' ORDER BY id").fetchall():
            if f := ficha(p["receta"]):
                series.setdefault(f["serie"], []).append(p)
        elegidas = {n for n, ps in series.items() if (json.loads(ps[0]["receta"]).get("va"))}
        quedan = [(n, min(3, len(ps)), ps[0]["carpeta"]) for n, ps in series.items() if all(p["render"] == "listo" for p in ps) and (not elegidas or n in elegidas)]
        tope = time.time() + dias * 86400
    hechas, ayer, primero, ultimo = 0, None, None, None
    while quedan:
        with cuenta.db() as con:
            t = dia_libre(cuenta, con)
        if t is None or t > tope:
            break
        quiero = SEMANA[datetime.fromtimestamp(t).weekday()]
        cuantas = {k: sum(q[2] == k for q in quedan) for k in {q[2] for q in quedan}}
        x = min(quedan, key=lambda q: (abs(q[1] - quiero), q[2] == ayer, -cuantas[q[2]]))      # el tema del que queda más va primero: así no se juntan al final
        quedan.remove(x)
        ultimo = agendar(cuenta, x[0])
        primero, ayer, hechas = primero or ultimo, x[2], hechas + 1
    if not hechas:
        raise ValueError("No hay historias listas para agendar")
    return dict(dias=hechas, desde=primero, hasta=ultimo)


def votar(cuenta, serie, ids, voto):
    """Va, no va, o deshacer lo último. Se vota la historia entera."""
    if voto not in ("si", "no", "nada"):
        raise KeyError(voto)
    with cuenta.db() as con:
        ps = [p for i in ids[:10] if (p := con.execute("SELECT id,receta,estado FROM posts WHERE id=? AND formato='historia' AND estado IN ('propuesto','rechazado')", (int(i),)).fetchone())]
        ps = [p for p in ps if (ficha(p["receta"]) or {}).get("serie") == serie]
        if not ps:
            raise ValueError("Esa historia ya no está")
        for p in ps:
            r = json.loads(p["receta"])
            r["va"] = voto == "si"
            con.execute("UPDATE posts SET estado=?, receta=?, motivo='' WHERE id=?", ("rechazado" if voto == "no" else "propuesto", json.dumps(r), p["id"]))
    return dict(ok=True)


def cambiar(cuenta, serie, que, d):
    """agendar, quitar (toda la serie o un cuadro), texto, publicar."""
    if que == "mes":
        return agendar_mes(cuenta)
    if que == "voto":
        return votar(cuenta, serie, d.get("ids") or [], d.get("voto"))
    if que == "agendar":
        return dict(cuando=agendar(cuenta, serie))
    with cuenta.db() as con:
        ps = _de_serie(con, serie, ("propuesto", "aprobado", "listo"))
        if not ps:
            raise ValueError("Esa serie ya no está")
        uno = next((p for p in ps if p["id"] == d.get("id")), None)
        if que == "quitar":
            for p in [uno] if uno else ps:
                con.execute("UPDATE posts SET estado='rechazado', programado=NULL, motivo=? WHERE id=?", (_frase(d.get("motivo"), 300), p["id"]))
        elif que == "texto" and uno and uno["estado"] == "propuesto":
            r = json.loads(uno["receta"])
            r["pensado"]["historia"]["texto"] = _frase(d.get("texto"))
            if "escrito" in d:
                r["pensado"]["historia"]["escrito"] = _frase(d["escrito"], 110)
            if "y" in d:
                r["pensado"]["historia"]["y"] = _altura(d["y"])
            con.execute("UPDATE posts SET receta=?, version=version+1, render='pendiente' WHERE id=?", (json.dumps(r), uno["id"]))
        elif que == "publicar":
            con.execute(f"UPDATE posts SET pedido=1, intentos=0, reintentar=0, aviso='' WHERE estado IN ('aprobado','listo') AND id IN ({','.join('?' * len(ps))})", [p["id"] for p in ps])
        elif que == "subidas":      # toda la serie, o el cuadro que subió con su sticker
            ids = [p["id"] for p in ([uno] if uno else ps)]
            con.execute(f"UPDATE posts SET estado='publicado', publicado=? WHERE estado IN ('aprobado','listo') AND id IN ({','.join('?' * len(ids))})", [time.time(), *ids])
        else:
            raise KeyError(que)
    return dict(ok=True)


def para_claude(cuenta):
    """claude/historias.json: lo que ya hay y a qué se puede invitar."""
    d = cuenta.dir / "claude"
    if not (d / "catalogo.json").is_file():
        return
    with cuenta.db() as con:
        series = {}
        for p in con.execute("SELECT receta,estado,motivo FROM posts WHERE formato='historia' ORDER BY id"):
            if f := ficha(p["receta"]):
                if p["estado"] != "rechazado" and series.get(f["serie"], {}).get("estado") == "rechazado":      # se corrigió: vale la última
                    del series[f["serie"]]
                s = series.setdefault(f["serie"], dict(serie=f["serie"], estado=p["estado"], motivo=p["motivo"], cuadros=[]))
                s["cuadros"].append({k: f[k] for k in ("s", "a", "ig", "texto") if k in f})
    ms = sorted(kpis.leer(cuenta).get("medios", {}).values(), key=lambda m: -m["publicado"])[:40]
    x = dict(por_decidir=sum(s["estado"] == "propuesto" for s in series.values()), series=list(series.values())[-60:],
             publicado=[dict(ig=m["id"], formato=m["formato"], fecha=time.strftime("%Y-%m-%d", time.localtime(m["publicado"])), caption=str(m.get("caption") or "")[:200], alcance=m.get("alcance")) for m in ms])
    nuevo = json.dumps(x, ensure_ascii=False, indent=1)
    try:
        if not (d / "historias.json").is_file() or (d / "historias.json").read_text("utf-8") != nuevo:
            (d / "historias.tmp").write_text(nuevo, "utf-8")
            (d / "historias.tmp").replace(d / "historias.json")
    except OSError:
        pass
