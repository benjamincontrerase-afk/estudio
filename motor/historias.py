"""Historias: series cortas, en orden y con una frase en cada cuadro. Un momento de una foto o un clip, o una invitación a ver algo del perfil.

No ocupan el material: la misma toma puede estar además en un reel. Todo queda en la receta del post.
"""
import io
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
    """Una serie de Claude: {formato: historia, titulo, porque, cuadros: [{s, a, d, texto, y, sticker, molde, mas} o {ig o propuesta, texto, molde}]}"""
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
                if c.get("molde") in CUANTAS:
                    f.update(molde=c["molde"], mas=[_otra(cuenta, con, q) for q in (c.get("mas") or [])[:CUANTAS[c["molde"]]]])
                    if len(f["mas"]) < CUANTAS[c["molde"]]:
                        raise ValueError("a ese molde le faltan fotos")
                carpeta = m["carpeta"] or 0
            else:
                f |= _invita(cuenta, con, c)
                f["molde"] = c["molde"] if c.get("molde") in INVITAN else _molde_libre(con, [x["molde"] for x, _ in nuevas if x.get("molde")])
                carpeta = 0
            nuevas.append((f, carpeta))
        _quitar(cuenta, con, nombre)
        for f, carpeta in nuevas:
            r = dict(pensado=dict(nombre=nombre, titulo=_frase(x.get("titulo"), 80) or nombre, porque=_frase(x.get("porque"), 600), falta=_frase(x.get("falta"), 400), historia=f))
            con.execute("INSERT INTO posts(formato,estado,carpeta,gancho,caption,render,receta,tocado,ia) VALUES('historia','propuesto',?,?,'','pendiente',?,1,1)", (carpeta, r["pensado"]["titulo"], json.dumps(r)))


def _otra(cuenta, con, q):
    """Otra foto, o un momento de un video, dentro del mismo cuadro."""
    m = con.execute("SELECT tipo,segundos,archivo FROM medios WHERE sha=? AND estado NOT IN ('error','mapa')", (q["s"],)).fetchone()
    if not m or not (cuenta.originales / m["archivo"]).is_file():
        raise ValueError("un clip o una foto ya no está")
    z = q.get("z") and [min(3., max(1., float(q["z"][0]))), *(min(1., max(0., float(v))) for v in q["z"][1:3])]
    return dict(s=q["s"], a=min(max(0., float(q.get("a") or 0)), max(0., (m["segundos"] or 1) - .2)) if m["tipo"] == "video" else 0, **({"z": z} if z else {}))


def _molde_libre(con, ya=()):
    """El que menos llevan las invitaciones de ahora: así no se ven todas iguales."""
    usados = [*ya, *((ficha(r[0]) or {}).get("molde") for r in con.execute("SELECT receta FROM posts WHERE formato='historia' AND estado<>'rechazado' ORDER BY id DESC LIMIT 120"))]
    return min(INVITAN, key=lambda k: (usados.count(k), INVITAN.index(k)))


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
    """Una sola vez por cada cambio de diseño: las que ya estaban hechas se arman de nuevo. No pierden el me gusta ni la fecha."""
    marca = cuenta.dir / "historias_124.txt"
    if marca.exists():
        return
    with cuenta.db() as con:
        for p in con.execute("SELECT id,receta FROM posts WHERE formato='historia' AND estado IN ('propuesto','aprobado','listo') AND render='listo'").fetchall():
            r = json.loads(p["receta"])
            f = ficha(r)
            if not f:
                continue
            m = f.get("s") and con.execute("SELECT tipo,ancho,alto FROM medios WHERE sha=?", (f["s"],)).fetchone()
            if not f.get("s") and not f.get("molde"):
                f["molde"] = _molde_libre(con)
            elif len(versiones(f)) < 2 and not (m and m["tipo"] == "foto" and m["ancho"] and m["alto"] / m["ancho"] < 1.25):
                continue
            con.execute("UPDATE posts SET receta=?, version=version+1, render='pendiente' WHERE id=?", (json.dumps(r), p["id"]))
    marca.write_text("listo", "utf-8")


def una_letra(cuenta):
    """Una sola vez: las historias que no han salido y tenían una palabra con otra letra se arman de nuevo."""
    marca = cuenta.dir / "historias_una_letra.txt"
    if marca.exists():
        return
    with cuenta.db() as con:
        for p in con.execute("SELECT id,receta FROM posts WHERE formato='historia' AND estado IN ('propuesto','aprobado','listo') AND pedido=0").fetchall():
            f = ficha(p["receta"]) or {}
            x = stickers.leer(f) or {}
            if "*" in f"{f.get('texto')}{x.get('escrito')}" or f and not f.get("s"):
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


# Una invitación a un post no se ve siempre igual: cada una toma el diseño que menos se ha usado.
INVITAN = ("entera", "papel", "color")
LLAMA = dict(entera="Está en *mi perfil*", papel="Completo en *mi perfil*", color="Pasa a *verlo*")
CUANTAS = dict(papel=0, quieta=0, dos=1, tira=2)      # cuántas fotos más lleva cada molde


def _tono(img, s, v):
    """El color que manda en la foto, llevado a claro o a oscuro, para que el fondo combine con ella."""
    chica = cv2.cvtColor(cv2.resize(img, (48, 48), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2HSV).reshape(-1, 3).astype(np.float32)
    peso = chica[:, 1] * chica[:, 2] + 1
    a = chica[:, 0] * np.pi / 90
    h = (np.degrees(np.arctan2((np.sin(a) * peso).sum(), (np.cos(a) * peso).sum())) / 2) % 180
    return tuple(int(x) for x in cv2.cvtColor(np.uint8([[[h, s * 255, v * 255]]]), cv2.COLOR_HSV2RGB)[0, 0])


def _pegar(hoja, pieza, cx, cy, giro=0., sombra=90):
    """Una pieza con sus puntas limpias aunque vaya girada, y una sombra suave debajo."""
    pieza = pieza.convert("RGBA").rotate(giro, Image.BICUBIC, expand=True)
    x, y = round(cx - pieza.width / 2), round(cy - pieza.height / 2)
    s = Image.new("L", hoja.size, 0)
    s.paste(pieza.getchannel("A").point(lambda v: v * sombra // 255), (x, y + 14))
    s = Image.fromarray(cv2.GaussianBlur(np.asarray(s), (0, 0), 22))
    hoja.paste(Image.new("RGB", hoja.size, "#000"), (0, 0), s)
    hoja.paste(pieza, (x, y), pieza)


def _marco(fotos, ancho, alto, borde, abajo):
    """Fotos impresas, una debajo de otra, sobre papel blanco."""
    p = Image.new("RGB", (ancho + borde * 2, (alto + borde) * len(fotos) + abajo), "#fffdf8")
    for k, i in enumerate(fotos):
        p.paste(Image.fromarray(edicion.recortar(i, .5, .42, ancho, alto)), (borde, borde + k * (alto + borde)))
    return p


def _lamina(molde, fotos):
    """(imagen, tinta de las letras, altura de la frase, altura de la segunda o None si no cabe)"""
    img = fotos[0]
    prop = img.shape[1] / img.shape[0]
    if molde == "dos":      # mitad y mitad, para elegir o comparar
        h = Image.new("RGB", (W, H), "#fffdf8")
        for k, i in enumerate(fotos[:2]):
            h.paste(Image.fromarray(edicion.recortar(i, .5, .45, W, H // 2)), (0, k * H // 2))
        return np.asarray(h), None, .5, .8
    if molde == "entera":
        sal = edicion.recortar(img, .5, .5, W, H).astype(np.float32)
        y = np.linspace(0, 1, H, dtype=np.float32)[:, None, None]
        return (sal * (1 - .5 * np.clip(1 - y / .42, 0, 1) - .55 * np.clip((y - .6) / .4, 0, 1))).astype(np.uint8), None, ARRIBA, ABAJO
    if molde == "color":
        hoja = Image.new("RGB", (W, H), _tono(img, .5, .26))
        ancho = 900 if prop > .7 else 690
        alto = min(1080, round(ancho / max(.5625, min(1.5, prop))))
        t, forma = Image.fromarray(edicion.recortar(img, .5, .5, ancho, alto)).convert("RGBA"), Image.new("L", (ancho * 2, alto * 2), 0)
        ImageDraw.Draw(forma).rounded_rectangle((0, 0, ancho * 2 - 1, alto * 2 - 1), 80, fill=255)
        t.putalpha(forma.resize((ancho, alto), Image.LANCZOS))
        _pegar(hoja, t, W / 2, 970)
        return np.asarray(hoja), None, .5 - alto / 2 / H - .07, min(.85, .505 + alto / 2 / H + .065)
    hoja, tinta = Image.new("RGB", (W, H), _tono(img, .16, .95)), ("#22302a", "#%02x%02x%02x" % _tono(img, .7, .45))
    if molde == "tira":      # como las de una cabina de fotos
        _pegar(hoja, _marco(fotos[:3], 620, 392, 26, 0), W / 2, 1060, -2.5)
        return np.asarray(hoja), tinta, .15, None
    ancho = 820 if prop > .7 else 620
    alto = min(1020, round(ancho / max(.5625, min(1.6, prop))))
    _pegar(hoja, _marco([img], ancho, alto, 34, 90), W / 2, 970, 2.4 if prop > 1 else -2.4)
    return np.asarray(hoja), tinta, .5 - alto / 2 / H - .1, min(.86, .505 + alto / 2 / H + .095)


def _imagen(cuenta, con, q, z=None):
    """Una foto, o un momento quieto de un video."""
    m = con.execute("SELECT * FROM medios WHERE sha=?", (q["s"],)).fetchone()
    ruta = cuenta.originales / m["archivo"]
    if m["tipo"] == "foto":
        return edicion.revelar(edicion.abrir(ruta), cuenta.perfil.get("edicion", {}))
    d = video.info(ruta)
    r = subprocess.run([video.exe(), "-v", "error", "-ss", f"{q.get('a') or 0:.3f}", "-i", str(ruta), "-frames:v", "1", "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2" + video.a_normal(d),
                        "-f", "image2pipe", "-c:v", "png", "-"], capture_output=True, timeout=120, creationflags=video.VENTANA)
    if not r.stdout:
        raise RuntimeError("no pude sacar la foto del video")
    with Image.open(io.BytesIO(r.stdout)) as i:
        img = np.asarray(i.convert("RGB"))
    if z and z[0] > 1:
        h, w = img.shape[:2]
        ch, cw = round(h / z[0]), round(w / z[0])
        y, x = round((h - ch) * z[2]), round((w - cw) * z[1])
        img = img[y:y + ch, x:x + cw]
    return img


def _dibujar(cuenta, f, molde, fotos, carpeta):
    base, tinta, arriba, abajo = _lamina(molde, fotos)
    x = stickers.leer(f)
    for nombre, _ in versiones(f):
        img, otra = base, (x or {}).get("escrito", "") if nombre == "1" else ""
        if f.get("texto"):
            img = _texto(cuenta, img, f["texto"], arriba, True, tinta)
        otra = otra or ("" if f.get("s") else LLAMA[molde])
        if otra and abajo:
            img = _texto(cuenta, img, otra, abajo, False, tinta)
        Image.fromarray(img).save(carpeta / f"{nombre}.jpg", quality=94, subsampling=0)


def _texto(cuenta, img, t, *resto):
    """Una sola letra en toda la historia, la blanca de siempre: dos juntas se veían raras."""
    return edicion.texto_en_foto(cuenta, img, t.replace("*", ""), *resto)


def _escribe(cuenta, img, frases):
    for t, y in frases:
        img = _texto(cuenta, img, t, y)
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
        img = _tapa(cuenta, f)
        molde = f.get("molde") if f.get("molde") in INVITAN else "papel"
        return _dibujar(cuenta, f, "papel" if molde == "entera" and img.shape[1] > img.shape[0] else molde, [img], carpeta)
    if f.get("molde") in CUANTAS and f["molde"] != "quieta":
        with cuenta.db() as con:
            fotos = [_imagen(cuenta, con, q, q.get("z")) for q in (f, *f.get("mas", []))]
        return _dibujar(cuenta, f, f["molde"], fotos, carpeta)
    with cuenta.db() as con:
        m = con.execute("SELECT * FROM medios WHERE sha=?", (f["s"],)).fetchone()
    ruta, z = cuenta.originales / m["archivo"], f.get("z") or [1, m["foco_x"] or .5, m["foco_y"] or .5]
    if m["tipo"] == "foto" or f.get("molde") == "quieta":
        with cuenta.db() as con:
            img = _imagen(cuenta, con, f, f.get("z"))
        if img.shape[0] / img.shape[1] < 1.25:      # acostada: impresa sobre papel, en vez de franjas borrosas arriba y abajo
            return _dibujar(cuenta, f, "papel", [img], carpeta)
        img = edicion.vertical(img, z[1], z[2])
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
    from .plan import hora
    a_las = hora(cuenta)
    tope = min(7, semanal(cuenta)["historia"]) or 7
    llenos = {datetime.fromtimestamp(t).date() for (t,) in con.execute("SELECT coalesce(programado,publicado) FROM posts WHERE formato='historia' AND estado IN ('aprobado','listo','publicando','publicado') AND coalesce(programado,publicado) IS NOT NULL")}
    for n in range(366):
        t = (ahora + timedelta(days=n)).replace(hour=a_las[0], minute=a_las[1], second=0, microsecond=0)
        if t > ahora + timedelta(minutes=20) and t.date() not in llenos and (tope == 7 or _cabe(llenos, t.date(), tope)):
            return t.timestamp()


def agendar(cuenta, serie):
    with cuenta.db() as con:
        ps = _de_serie(con, serie, ("propuesto",))
        if not ps:
            raise ValueError("Esa serie ya no está")
        if any(p["render"] != "listo" for p in ps):
            raise ValueError("Todavía se está preparando. Prueba en un minuto")
        from . import plan      # aquí para no cruzar las importaciones
        mapa = plan.temas(cuenta)
        desde = plan.abre(con, mapa, plan.del_feed(con, mapa))(plan.tema(mapa, ps[0]), plan.invita(ps))
        if desde is None:
            raise ValueError("Primero va su reel o su post. Cuando ese tenga fecha, esta entra después")
        t, usados = dia_libre(cuenta, con, max(time.time(), desde)), {r[0] for r in con.execute("SELECT programado FROM posts WHERE estado IN ('aprobado','listo')")}
        primero = t
        for p in ps:
            while t in usados:
                t += 1
            con.execute("UPDATE posts SET estado='aprobado', programado=? WHERE id=?", (t, p["id"]))
            t += SALTO
    return primero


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
    if que == "soltar":
        from . import plan      # aquí para no cruzar las importaciones
        return dict(n=plan.soltar_historias(cuenta))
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
            if "sticker" in d:
                r["pensado"]["historia"]["sticker"] = _frase(d["sticker"], 140)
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
