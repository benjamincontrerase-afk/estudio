"""Publicar en Instagram a través de Buffer: no necesita Facebook, portfolio comercial ni enlace público.

Misma regla que con Meta: nunca publicar dos veces. Si no se sabe si salió, se pregunta a la persona.
"""
import base64
import json
import time
import urllib.error
import urllib.request

from . import edicion
from .instagram import ErrorIG, _escribir, _leer, _marcar

API, SUBIDAS = "https://api.buffer.com", "https://uploads.buffer.com/uploads"
ESPERAS = (5, 10, 15, 30, 60)
TIPO = {"carrusel": "post", "reel": "reel", "historia": "story"}
MIDE = dict(reach="alcance", shares="envios", saves="guardados", likes="me_gusta", reactions="me_gusta", comments="comentarios",
            views="vistas")


def acceso(cuenta):
    return _leer(cuenta.dir / "buffer.json")


def _abrir(pedido, espera):
    try:
        with urllib.request.urlopen(pedido, timeout=espera) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        cuerpo = e.read().decode(errors="replace")
        try:
            d = json.loads(cuerpo)
            detalle = (d.get("errors") or [{}])[0].get("message") or d.get("message") or d.get("error") or ""
        except (ValueError, AttributeError, TypeError, IndexError):
            detalle = ""
        texto = {401: "Buffer no reconoce la clave. Crea una nueva y conéctala en Ajustes.",
                 403: "A la clave de Buffer le faltan permisos. Crea una con todos los permisos marcados.",
                 429: "Buffer pide esperar un poco. Lo intento más tarde."}.get(e.code) or f"Buffer: {str(detalle)[:200] or e.code}"
        raise ErrorIG(texto, e.code, dudoso=e.code >= 500) from None
    except (OSError, ValueError) as e:
        raise ErrorIG(f"No pude hablar con Buffer ({type(e).__name__})", dudoso=True) from None


def _pedir(clave, consulta, **variables):
    r = _abrir(urllib.request.Request(API, json.dumps(dict(query=consulta, variables=variables)).encode(), {
        "Authorization": f"Bearer {clave}", "Content-Type": "application/json", "User-Agent": "estudio"}), 60)
    if r.get("errors"):
        raise ErrorIG(f"Buffer: {str(r['errors'][0].get('message', 'error'))[:200]}")
    return r["data"]


def conectar(cuenta, clave, usuario=""):
    clave = "".join(clave.split())
    if len(clave) < 15:
        raise ErrorIG("Eso no parece una clave de Buffer. Cópiala completa.")
    canales = []
    for o in _pedir(clave, "query { account { organizations { id name } } }")["account"]["organizations"]:
        for c in _pedir(clave, "query Canales($o: OrganizationId!) { channels(input: {organizationId: $o})"
                               " { id name displayName service isDisconnected } }", o=o["id"])["channels"]:
            if c["service"] == "instagram":
                canales.append(dict(org=o["id"], canal=c["id"], usuario=(c["name"] or c["displayName"] or "").lstrip("@"),
                                    caido=c["isDisconnected"]))
    if not canales:
        raise ErrorIG("La clave funciona, pero en Buffer no hay un Instagram conectado. Conéctalo en Channels y vuelve a intentar.")
    usuario = usuario.strip().lstrip("@").lower()
    elegido = [c for c in canales if c["usuario"].lower() == usuario] if usuario else canales
    if len(elegido) != 1:
        raise ErrorIG("En Buffer hay: " + ", ".join("@" + c["usuario"] for c in canales) + ". Escribe cuál usar en Usuario.")
    c = elegido[0]
    if c.pop("caido"):
        raise ErrorIG("Buffer perdió la conexión con tu Instagram. Entra a Buffer, toca Reconnect y vuelve a intentar.")
    _escribir(cuenta.dir / "buffer.json", c | dict(clave=clave))
    return c["usuario"]


def desconectar(cuenta):
    (cuenta.dir / "buffer.json").unlink(missing_ok=True)


def _subir(a, ruta):
    """Entrega el archivo a Buffer y devuelve su número cuando está listo."""
    meta = ",".join(f"{k} {base64.b64encode(v.encode()).decode()}" for k, v in
                    (("filename", f"estudio-{ruta.name}"), ("organizationId", a["org"])))
    d = _abrir(urllib.request.Request(SUBIDAS, ruta.read_bytes(), {
        "Authorization": f"Bearer {a['clave']}", "Tus-Resumable": "1.0.0", "Content-Type": "application/offset+octet-stream",
        "Upload-Length": str(ruta.stat().st_size), "Upload-Metadata": meta, "User-Agent": "estudio"}), 600)
    for s in (*ESPERAS, 60, 60, None):
        if d.get("status", "ready") == "ready":
            return d["id"]
        if d["status"] == "failed" or s is None:
            break
        time.sleep(s)
        n = _pedir(a["clave"], "query { assets(input: {organizationId: %s, ids: [%s]}) { edges { node { id status } } } }"
                   % (json.dumps(a["org"]), json.dumps(d["id"])))["assets"]["edges"]
        d = n[0]["node"] if n else d
    raise ErrorIG("Buffer no pudo procesar el archivo")


def _ver(a, post_id, campos):
    return _pedir(a["clave"], "query { post(input: {id: %s}) { %s } }" % (json.dumps(post_id), campos))["post"]


def publicar(cuenta, pid):
    a = acceso(cuenta)
    with cuenta.db() as con:
        post = con.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
    if post["estado"] not in ("aprobado", "listo", "publicando"):
        raise ErrorIG("Ese contenido no está aprobado")
    enviado = post["contenedor"].removeprefix("buffer:") if post["contenedor"].startswith("buffer:") else ""
    _marcar(cuenta, pid, estado="publicando", aviso="")
    creando = False
    try:
        if not enviado:
            nombres = edicion.archivos(cuenta, post)
            if not nombres:
                raise ErrorIG("Los archivos aún no están listos")
            piezas = [{"video" if n.endswith(".mp4") else "image": {"id": _subir(a, cuenta.listos / n)}} for n in nombres]
            entrada = dict(channelId=a["canal"], schedulingType="automatic", mode="shareNow", assets=piezas, needsApproval=False,
                           metadata=dict(instagram=dict(type=TIPO[post["formato"]], shouldShareToFeed=post["formato"] != "historia")))
            if post["formato"] != "historia":
                entrada["text"] = "\n\n".join(t for t in (post["caption"], post["hashtags"]) if t)
            creando = True
            r = _pedir(a["clave"], "mutation Publicar($input: CreatePostInput!) { createPost(input: $input) {"
                                   " ... on PostActionSuccess { post { id } } ... on MutationError { message } } }", input=entrada)["createPost"]
            creando = False
            if not r.get("post"):
                raise ErrorIG(f"Buffer: {str(r.get('message') or 'no aceptó la publicación')[:250]}")
            enviado = r["post"]["id"]
            _marcar(cuenta, pid, contenedor=f"buffer:{enviado}")
        for s in ESPERAS:
            time.sleep(s)
            v = _ver(a, enviado, "status externalLink error { message }")
            if v["status"] == "sent":
                _marcar(cuenta, pid, estado="publicado", publicado=time.time(), ig_id=f"buffer:{enviado}",
                        enlace=v.get("externalLink") or "", aviso="", pedido=0)
                return
            if v["status"] == "error":
                _marcar(cuenta, pid, contenedor="")
                raise ErrorIG(f"Instagram no la aceptó: {str((v.get('error') or {}).get('message') or 'sin detalle')[:250]}")
        raise ErrorIG("Buffer la está publicando. Lo reviso de nuevo en un momento.", dudoso=True)
    except ErrorIG as e:
        with cuenta.db() as con:
            p = con.execute("SELECT contenedor,intentos FROM posts WHERE id=?", (pid,)).fetchone()
        if creando and e.dudoso:      # pudo haber salido: no se reintenta solo
            _marcar(cuenta, pid, estado="listo", pedido=0, intentos=99,
                    aviso="Se cortó la conexión justo al publicar. Mira tu Instagram: si salió, toca Ya lo subí; si no, Publicar ahora.")
        elif p["contenedor"]:
            _marcar(cuenta, pid, aviso=str(e), reintentar=time.time() + 60)      # ya está en Buffer: solo falta confirmar
        else:
            _marcar(cuenta, pid, estado="listo", pedido=0, aviso=str(e), intentos=p["intentos"] + 1,
                    reintentar=time.time() + 900 * (p["intentos"] + 1))
        raise


def medir(cuenta):
    """Una lectura por post a las 48 h. Si Buffer no entrega el alcance, se pide anotarlo a mano."""
    a, ahora = acceso(cuenta), time.time()
    with cuenta.db() as con:
        ps = con.execute("SELECT id,ig_id,publicado FROM posts p WHERE estado='publicado' AND ig_id LIKE 'buffer:%' AND formato<>'historia'"
                         " AND publicado<? AND reintentar<=? AND NOT EXISTS(SELECT 1 FROM metricas t WHERE t.post_id=p.id) LIMIT 5",
                         (ahora - 48 * 3600, ahora)).fetchall()
    for p in ps:
        d = {}
        try:
            for m in _ver(a, p["ig_id"].removeprefix("buffer:"), "metrics { type value }").get("metrics") or []:
                if m["type"] in MIDE and m["value"] is not None:
                    d.setdefault(MIDE[m["type"]], m["value"])
        except ErrorIG as e:
            print(f"[{cuenta.id}] métricas {p['id']}: {e}")
        if d.get("alcance"):
            with cuenta.db() as con:
                con.execute("INSERT INTO metricas VALUES(?,?,?)", (p["id"], ahora, json.dumps(d)))
        elif ahora - p["publicado"] > 72 * 3600:
            _marcar(cuenta, p["id"], ig_id="")
        else:
            _marcar(cuenta, p["id"], reintentar=ahora + 6 * 3600)
