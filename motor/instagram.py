"""Instagram por la API oficial: conectar, publicar y medir. Nunca usa ni pide la contraseña.

Regla principal: jamás publicar dos veces. El contenedor se guarda antes de publicar y, ante la duda,
se le pregunta a Instagram qué pasó en lugar de reintentar a ciegas.
"""
import io
import json
import re
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

import cv2
import numpy as np
from PIL import Image

from . import color, edicion, estilo, ingesta, stickers, tailscale

VERSION = "v26.0"
HOSTS = {"instagram": "https://graph.instagram.com", "facebook": "https://graph.facebook.com"}
ESPERAS = (5, 10, 15, 30, 60, 60, 60, 60)
CDN = ("cdninstagram.com", "fbcdn.net")     # de donde Instagram sirve tus fotos
PUBLICOS = {}          # llave -> archivo. Vacío salvo mientras se publica.
SEPARACION = 3600      # segundos mínimos entre publicaciones automáticas
MUY_TARDE = 12 * 3600  # si el PC estuvo apagado, lo atrasado espera tu decisión


class ErrorIG(Exception):
    def __init__(self, texto, codigo=None, dudoso=False):
        super().__init__(texto)
        self.codigo, self.dudoso = codigo, dudoso


# ---------- datos guardados en este PC ----------

GENERICOS = ("#viajes", "#travelguide", "#viaje", "#travel", "#humor")


def cinco(texto):
    """Instagram acepta 5 hashtags por publicación. Si hay más, salen primero los que sirven para cualquier cosa."""
    hay = list(dict.fromkeys(re.findall(r"#\w+", texto)))
    sobran = len(hay) - 5
    if sobran <= 0:
        return texto
    fuera = ([h for h in hay if h.lower() in GENERICOS] + [h for h in reversed(hay) if h.lower() not in GENERICOS])[:sobran]
    for h in fuera:
        texto = re.sub(rf"{re.escape(h)}(?!\w)[ \t]*", "", texto)
    return texto.rstrip()


def _leer(ruta):
    try:
        return json.loads(ruta.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _escribir(ruta, datos):
    tmp = ruta.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(datos, f)
    os.replace(tmp, ruta)


def acceso(cuenta):
    return _leer(cuenta.dir / "instagram.json")


def ajustes(cuenta):
    return {"auto": False} | _leer(cuenta.dir / "ajustes.json")


def guardar_ajustes(cuenta, **cambios):
    _escribir(cuenta.dir / "ajustes.json", ajustes(cuenta) | cambios)


# ---------- llamadas ----------
def _pedir(a, metodo, ruta, **datos):
    cuerpo = urllib.parse.urlencode(datos)
    url = f"{HOSTS[a['host']]}/{VERSION}/{ruta}"
    if metodo == "GET" and cuerpo:
        url += "?" + cuerpo
    pedido = urllib.request.Request(url, cuerpo.encode() if metodo == "POST" else None,
                                    {"Authorization": f"Bearer {a['token']}"}, method=metodo)
    try:
        with urllib.request.urlopen(pedido, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            err = json.load(e)["error"]
        except (ValueError, KeyError, TypeError):
            err = {}
        texto = err.get("error_user_msg") or err.get("message") or f"Instagram respondió {e.code}"
        if err.get("code") == 190:
            texto = "El acceso a Instagram venció o fue revocado. Vuelve a conectarlo en Ajustes."
        raise ErrorIG(texto, err.get("code"), dudoso=e.code >= 500) from None
    except (OSError, ValueError) as e:
        raise ErrorIG(f"No pude hablar con Instagram ({type(e).__name__})", dudoso=True) from None


def conectar(cuenta, token, usuario=""):
    token = "".join(token.split())
    if len(token) < 30:
        raise ErrorIG("Eso no parece un token. Cópialo completo desde Meta.")
    candidatos, errores = [], []
    # Token de "Instagram Login"
    a = dict(token=token, host="instagram")
    try:
        yo = _pedir(a, "GET", "me", fields="user_id,username")
        candidatos = [(str(yo.get("user_id") or yo["id"]), yo["username"])]
    except ErrorIG as e:
        errores.append(e)
        # Token de "Unified Login" o "Facebook Login"
        a = dict(token=token, host="facebook")
        for ruta, campos in (("me/assigned_instagram_accounts", "id,username"),
                             ("me/accounts", "access_token,instagram_business_account{id,username}")):
            try:
                for x in _pedir(a, "GET", ruta, fields=campos, limit=50).get("data", []):
                    pagina = x.get("access_token")      # el de la página no vence si el tuyo es de larga duración
                    x = x if "username" in x else x.get("instagram_business_account")
                    if x:
                        candidatos.append((str(x["id"]), x["username"], pagina))
            except ErrorIG as e:
                errores.append(e)
            if candidatos:
                break
    if not candidatos:
        if any(e.dudoso for e in errores):
            raise ErrorIG("No pude hablar con Instagram. Revisa el internet del PC.")
        raise ErrorIG("Instagram no aceptó ese token. Genera uno nuevo y revisa que tu cuenta sea de creador o empresa.")
    usuario = usuario.strip().lstrip("@").lower()
    elegido = [c for c in candidatos if c[1].lower() == usuario] if usuario else candidatos
    if len(elegido) != 1:
        raise ErrorIG("Ese token da acceso a: " + ", ".join("@" + c[1] for c in candidatos) + ". Escribe cuál usar en Usuario.")
    a |= dict(ig_id=elegido[0][0], usuario=elegido[0][1], token=(elegido[0][2:] or (None,))[0] or token, renovado=time.time(), aviso="")
    _escribir(cuenta.dir / "instagram.json", a)
    try:
        medir_seguidores(cuenta, forzar=True)
    except ErrorIG:
        pass
    return a["usuario"]


def desconectar(cuenta):
    (cuenta.dir / "instagram.json").unlink(missing_ok=True)
    guardar_ajustes(cuenta, auto=False)


def renovar(cuenta):
    """Los tokens de Instagram Login duran 60 días: se renuevan cada semana. Los otros se dejan como están."""
    a = acceso(cuenta)
    if a.get("host") != "instagram" or time.time() - a["renovado"] < 7 * 86400 or time.time() - a.get("intento", 0) < 6 * 3600:
        return
    a["intento"] = time.time()
    url = HOSTS["instagram"] + "/refresh_access_token?" + urllib.parse.urlencode(
        dict(grant_type="ig_refresh_token", access_token=a["token"]))
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            a |= dict(token=json.load(r)["access_token"], renovado=time.time(), aviso="")
    except (OSError, ValueError, KeyError):   # nunca mostrar la URL: lleva el token
        if time.time() - a["renovado"] > 40 * 86400:
            a["aviso"] = "No pude renovar el acceso a Instagram. Genera un token nuevo antes de que venza."
    _escribir(cuenta.dir / "instagram.json", a)


# ---------- publicar ----------
def _marcar(cuenta, pid, **campos):
    with cuenta.db() as con:
        con.execute(f"UPDATE posts SET {','.join(k + '=?' for k in campos)} WHERE id=?", (*campos.values(), pid))


def _estado(a, contenedor):
    return _pedir(a, "GET", contenedor, fields="status_code").get("status_code", "")


def _esperar(a, contenedor):
    for s in ESPERAS:
        e = _estado(a, contenedor)
        if e in ("FINISHED", "PUBLISHED"):
            return e
        if e in ("ERROR", "EXPIRED"):
            raise ErrorIG("Instagram no pudo procesar los archivos. Revisa en Ajustes que el enlace de publicación esté activo.")
        time.sleep(s)
    raise ErrorIG("Instagram sigue procesando. Lo reviso de nuevo en un momento.", dudoso=True)


def _menciona(cuenta, post):
    """A quién se menciona en esta historia. Solo en el primer cuadro: así llega un aviso por historia y no uno por cada toque."""
    f = (json.loads(post["receta"] or "{}").get("pensado") or {}).get("historia") or {}
    suyas = (stickers.leer(f) or {}).get("cuentas", [])      # un sticker de mención sí se puede poner solo
    return list(dict.fromkeys([*suyas, *(ajustes(cuenta).get("menciones") or [] if f.get("n", 1) == 1 else [])]))


def _historia(cuenta, a, post, url):
    datos, quienes = {"video_url" if url.endswith(".mp4") else "image_url": url}, _menciona(cuenta, post)
    ruta = f"{a['ig_id']}/media"
    if quienes:
        try:
            r = _pedir(a, "POST", ruta, media_type="STORIES", user_tags=json.dumps([dict(username=u) for u in quienes]), **datos)["id"]
            if ajustes(cuenta).get("mencion_aviso"):
                guardar_ajustes(cuenta, mencion_aviso="")
            return r
        except ErrorIG as e:      # una mención no puede dejar la historia sin salir
            if e.dudoso or e.codigo == 190:
                raise
            fallo = str(e)
        r = _pedir(a, "POST", ruta, media_type="STORIES", **datos)["id"]
        guardar_ajustes(cuenta, mencion_aviso=fallo[:300])      # sin la mención sí salió: el problema era ella
        return r
    return _pedir(a, "POST", ruta, media_type="STORIES", **datos)["id"]


def _crear(cuenta, a, post, urls, portada=""):
    texto = cinco("\n\n".join(t for t in (post["caption"], post["hashtags"]) if t))
    ruta = f"{a['ig_id']}/media"
    if post["formato"] == "historia":
        return _historia(cuenta, a, post, urls[0])
    if post["formato"] == "reel":
        prueba = post["prueba"] in ("MANUAL", "SS_PERFORMANCE")      # primero solo a quienes no te siguen
        extra = dict(trial_params=json.dumps(dict(graduation_strategy=post["prueba"]))) if prueba else dict(share_to_feed="true")
        ex = json.loads(post["receta"] or "{}").get("externa") or {}
        if ex.get("etiquetas"):
            extra["user_tags"] = json.dumps([dict(username=u) for u in ex["etiquetas"]])
        if ex.get("colab") and not prueba:
            extra["collaborators"] = json.dumps(ex["colab"])
        m = (ex.get("plan") or {}).get("musica") or {}
        if m.get("ig") and (not ex.get("final") or ex.get("final_ig")):
            from . import musica_ig      # aquí para no cruzar las importaciones
            extra["audio_configuration"] = musica_ig.configuracion(m, any(ex.get("info", {}).get("voces", [])))
        extra |= dict(cover_url=portada) if portada else dict(thumb_offset="1000")
        try:
            return _pedir(a, "POST", ruta, media_type="REELS", video_url=urls[0], caption=texto, **extra)["id"]
        except ErrorIG as e:
            if "audio_configuration" in extra and not e.dudoso:
                raise ErrorIG(f"Instagram no aceptó el video con esa canción o sus etiquetas. Prueba con otra canción. Dijo: {e}") from None
            if (ex.get("etiquetas") or ex.get("colab")) and not e.dudoso:
                raise ErrorIG(f"Instagram no aceptó el video con sus etiquetas. Revisa que esas cuentas existan, sean públicas y dejen etiquetarse. Dijo: {e}") from None
            raise      # la portada lleva el texto en pantalla
    if len(urls) == 1:
        return _pedir(a, "POST", ruta, image_url=urls[0], caption=texto)["id"]
    hijos = [_pedir(a, "POST", ruta, image_url=u, is_carousel_item="true")["id"] for u in urls]
    for h in hijos:
        _esperar(a, h)
    return _pedir(a, "POST", ruta, media_type="CAROUSEL", children=",".join(hijos), caption=texto)["id"]


def _terminar(cuenta, a, pid, media_id):
    enlace = ""
    if media_id:
        try:
            enlace = _pedir(a, "GET", media_id, fields="permalink").get("permalink", "")
        except ErrorIG:
            pass
    _marcar(cuenta, pid, estado="publicado", publicado=time.time(), ig_id=media_id, enlace=enlace, aviso="", pedido=0)


def publicar(cuenta, pid):
    """Publica un post, o retoma uno que quedó a medias."""
    a = acceso(cuenta)
    if not a:
        raise ErrorIG("Primero conecta Instagram en Ajustes")
    with cuenta.db() as con:
        post = con.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
    ex = json.loads(post["receta"] or "{}").get("externa") or {}
    if ((ex.get("plan") or {}).get("musica") or {}).get("ig") and (not ex.get("final") or ex.get("final_ig")):      # la música va por el acceso de Facebook
        from . import musica_ig
        f = musica_ig.acceso(cuenta)
        if not f:
            raise ErrorIG("Este video lleva una canción de Instagram. Conéctala de nuevo en Música.")
        a = f | dict(token=f["pagina"])
    if post["estado"] not in ("aprobado", "listo", "publicando"):
        raise ErrorIG("Ese contenido no está aprobado")
    llaves = []
    try:
        contenedor = post["contenedor"]
        _marcar(cuenta, pid, estado="publicando", aviso="")
        if contenedor:
            estado = _esperar(a, contenedor)
        else:
            base = tailscale.enlace_publico()
            if not base:
                raise ErrorIG("Falta activar el enlace de publicación en Ajustes")
            urls = []
            for nombre in edicion.archivos(cuenta, post):
                llave = secrets.token_urlsafe(24)
                PUBLICOS[llave] = cuenta.listos / nombre
                llaves.append(llave)
                urls.append(f"{base}/p/{llave}.{nombre.rsplit('.', 1)[1]}")
            if not urls:
                raise ErrorIG("Los archivos aún no están listos")
            portada, r = "", cuenta.listos / str(pid) / "portada.jpg"
            if post["formato"] == "reel" and r.is_file():
                llaves.append(secrets.token_urlsafe(24))
                PUBLICOS[llaves[-1]] = r
                portada = f"{base}/p/{llaves[-1]}.jpg"
            contenedor = _crear(cuenta, a, post, urls, portada)
            _marcar(cuenta, pid, contenedor=contenedor)     # antes de publicar: así nunca se duplica
            estado = _esperar(a, contenedor)
        media_id = ""
        if estado == "FINISHED":
            try:
                media_id = _pedir(a, "POST", f"{a['ig_id']}/media_publish", creation_id=contenedor)["id"]
            except ErrorIG:
                time.sleep(ESPERAS[0])
                if _estado(a, contenedor) != "PUBLISHED":
                    raise
        if not media_id:   # sí salió, pero no alcanzamos a recibir su número
            media_id = _buscar(a, post)
        _terminar(cuenta, a, pid, media_id)
    except ErrorIG as e:
        with cuenta.db() as con:
            p = con.execute("SELECT contenedor,intentos FROM posts WHERE id=?", (pid,)).fetchone()
        n = p["intentos"] + 1
        if p["contenedor"] and e.dudoso:
            _marcar(cuenta, pid, aviso=str(e), intentos=n, reintentar=time.time() + 120)   # sigue 'publicando': se retoma
        else:
            _marcar(cuenta, pid, estado="listo", contenedor="", aviso=str(e), intentos=n, pedido=0,
                    reintentar=time.time() + 900 * n)
        raise
    finally:
        for ll in llaves:
            PUBLICOS.pop(ll, None)


def _buscar(a, post):
    if post["formato"] == "historia":
        return ""
    try:
        for m in _pedir(a, "GET", f"{a['ig_id']}/media", fields="id,caption", limit=5).get("data", []):
            if post["caption"] and m.get("caption", "").startswith(post["caption"][:80]):
                return m["id"]
    except ErrorIG:
        pass
    return ""


def turno(cuenta, publicar):
    """Una publicación por vuelta: primero lo que quedó a medias, luego lo que pediste y al final lo automático."""
    ahora = time.time()
    with cuenta.db() as con:
        p = con.execute("SELECT id FROM posts WHERE reintentar<=? AND (estado='publicando' OR (pedido=1 AND estado IN ('aprobado','listo')))"
                        " ORDER BY estado='publicando' DESC, id LIMIT 1", (ahora,)).fetchone()
        if not p and ajustes(cuenta)["auto"]:
            ultima = con.execute("SELECT max(publicado) FROM posts WHERE estado='publicado' AND formato<>'historia'").fetchone()[0] or 0
            ps = con.execute("SELECT id,formato,receta FROM posts WHERE estado='listo' AND receta NOT LIKE '%\"guia\": true%' AND receta NOT LIKE '%\"espera_musica\": true%' AND programado>? AND intentos<3 AND reintentar<=? AND (formato='historia' OR ?)"
                            " ORDER BY programado", (ahora - MUY_TARDE, ahora, ahora - ultima >= SEPARACION)).fetchall()
            mano = ajustes(cuenta).get("stickers_mano")
            p = next((q for q in ps if not (mano and q["formato"] == "historia" and stickers.espera_mano(con, q))), None)
    if p:
        try:
            publicar(cuenta, p["id"])
        except ErrorIG as e:
            print(f"[{cuenta.id}] publicación {p['id']}: {e}")


# ---------- medir ----------
TRADUCE = dict(reach="alcance", shares="envios", saved="guardados", likes="me_gusta", comments="comentarios", views="vistas",
               ig_reels_avg_watch_time="tiempo_ms", reels_skip_rate="salto")
METRICAS = {"carrusel": "reach,shares,saved,likes,comments,views",
            "reel": "reach,shares,saved,likes,comments,views,ig_reels_avg_watch_time,reels_skip_rate",
            "historia": "reach,shares,views"}


def medir(cuenta):
    """Una sola lectura por post y siempre a la misma edad, para comparar parejo. Las historias, antes de que expiren."""
    a = acceso(cuenta)
    if not a:
        return
    ahora = time.time()
    with cuenta.db() as con:
        ps = con.execute("SELECT id,formato,ig_id FROM posts p WHERE estado='publicado' AND ig_id<>'' AND ig_id NOT LIKE 'buffer:%' AND reintentar<=?"
                         " AND ((formato='historia' AND publicado BETWEEN ? AND ?) OR (formato<>'historia' AND publicado BETWEEN ? AND CASE WHEN prueba<>'' THEN ? ELSE ? END))"
                         " AND NOT EXISTS(SELECT 1 FROM metricas t WHERE t.post_id=p.id) LIMIT 10",
                         (ahora, ahora - 24 * 3600, ahora - 20 * 3600, ahora - 14 * 86400, ahora - 26 * 3600, ahora - 48 * 3600)).fetchall()
    for p in ps:
        try:
            d = {TRADUCE[m["name"]]: m["values"][0]["value"] for m in
                 _pedir(a, "GET", f"{p['ig_id']}/insights", metric=METRICAS[p["formato"]])["data"] if m["name"] in TRADUCE}
        except (ErrorIG, KeyError, IndexError) as e:
            print(f"[{cuenta.id}] métricas {p['id']}: {e}")
            d = {}
        if d.get("alcance"):
            with cuenta.db() as con:
                con.execute("INSERT INTO metricas VALUES(?,?,?)", (p["id"], ahora, json.dumps(d)))
        else:
            _marcar(cuenta, p["id"], reintentar=ahora + 1800)
    try:
        medir_seguidores(cuenta)
    except ErrorIG as e:
        print(f"[{cuenta.id}] seguidores: {e}")


def medir_seguidores(cuenta, forzar=False):
    a = acceso(cuenta)
    if not a or (not forzar and time.time() - a.get("medido", 0) < 86400):
        return
    a["medido"] = time.time()
    _escribir(cuenta.dir / "instagram.json", a)
    n = _pedir(a, "GET", a["ig_id"], fields="followers_count").get("followers_count")
    if n is not None:
        with cuenta.db() as con:
            con.execute("INSERT INTO metricas VALUES(NULL,?,?)", (time.time(), json.dumps(dict(seguidores=n))))


# ---------- aprender de tu perfil ----------
def perfil_aprendido(cuenta):
    return _leer(cuenta.dir / "perfil_ig.json")


def aprender(cuenta, forzar=False):
    """Mira lo que ya publicaste: cómo escribes, cómo editas y qué fotos no hay que repetir."""
    a, antes = acceso(cuenta), perfil_aprendido(cuenta)
    if not a or (not forzar and time.time() - antes.get("fecha", 0) < 7 * 86400):
        return
    _escribir(cuenta.dir / "perfil_ig.json", antes | dict(fecha=time.time()))
    with cuenta.db() as con:      # lo que publicó la app no cuenta: se estaría imitando a sí misma
        mias = {r[0] for r in con.execute("SELECT ig_id FROM posts WHERE ig_id<>''")}
    posts = [m for m in _pedir(a, "GET", f"{a['ig_id']}/media", fields="id,caption,media_type,media_url,like_count,comments_count",
                               limit=50).get("data", []) if m["id"] not in mias]
    textos = [m for m in posts if len(m.get("caption") or "") > 15]
    mejores = sorted(textos, key=lambda m: -(m.get("like_count", 0) + 3 * m.get("comments_count", 0)))[:8]
    _escribir(cuenta.dir / "perfil_ig.json", dict(fecha=time.time(), n=len(posts), ejemplos=[m["caption"][:500] for m in mejores],
                                                  recientes=[m["caption"][:200] for m in textos[:12]]))
    medidas, huellas = [], []
    for m in posts:
        url = m.get("media_url") or ""
        sitio = urllib.parse.urlparse(url)
        if m.get("media_type") == "VIDEO" or sitio.scheme != "https" and "127.0.0.1" not in CDN \
                or not any(sitio.hostname == c or (sitio.hostname or "").endswith("." + c) for c in CDN):
            continue
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                img = np.asarray(color.normal(Image.open(io.BytesIO(r.read(15 * 2 ** 20)))))
        except (OSError, ValueError):
            continue
        medidas.append(estilo.medir(img))
        gris = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
        e = 1024 / max(gris.shape)
        huellas.append((ingesta.huella(cv2.resize(gris, None, fx=e, fy=e, interpolation=cv2.INTER_AREA) if e < 1 else gris),))
    with cuenta.db() as con:
        con.executemany("INSERT OR IGNORE INTO ya_publicadas VALUES(?)", huellas)
    if len(medidas) >= 5 and (estilo.leer(cuenta) or {}).get("origen") != "fotos":   # si elegiste tus fotos, mandan esas
        estilo.guardar(cuenta, medidas[:30], "instagram")
