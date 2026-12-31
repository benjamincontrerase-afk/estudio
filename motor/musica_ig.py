"""La música de Instagram, por la API oficial de Meta. Solo funciona con una página de Facebook unida a la cuenta.

Va en un acceso aparte: lo que ya está conectado (publicar y medir) no se toca.
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from . import instagram, ritmo
from .instagram import ErrorIG, _escribir, _leer, _pedir

PERMISOS = ("instagram_basic", "instagram_content_publish", "pages_show_list")
VOLUMEN = dict(bajo=10, medio=20, alto=35)


def _ruta(cuenta):
    return cuenta.dir / "instagram_musica.json"


def acceso(cuenta):
    return _leer(_ruta(cuenta))


def conectar(cuenta, token):
    token = "".join(str(token).split())
    if len(token) < 30:
        raise ErrorIG("Eso no parece un token. Cópialo completo desde Meta.")
    a = dict(token=token, host="facebook")
    try:
        paginas = _pedir(a, "GET", "me/accounts", fields="name,access_token,instagram_business_account{id,username}", limit=50).get("data", [])
    except ErrorIG as e:
        if e.dudoso:
            raise
        raise ErrorIG("Facebook no aceptó ese token. Tiene que salir del Explorador de la API Graph, entrando con el Facebook que maneja la página.") from None
    cuentas = {x["instagram_business_account"]["username"].lower(): x for x in paginas if x.get("instagram_business_account")}
    if not cuentas:
        raise ErrorIG("Ese Facebook no muestra una página con Instagram. Al generar el token hay que marcar la página y el Instagram." if not paginas else
                      "La página " + ", ".join(x.get("name", "") for x in paginas) + " no tiene un Instagram unido. Únelo en la configuración de la página.")
    quiere = instagram.acceso(cuenta).get("usuario", "").lower()
    x = cuentas.get(quiere) or (next(iter(cuentas.values())) if len(cuentas) == 1 and not quiere else None)
    if not x:
        raise ErrorIG(f"Ese token abre {', '.join('@' + u for u in cuentas)}, y aquí está conectada @{quiere}.")
    try:      # dice qué permisos trae y cuánto dura
        d = _pedir(a, "GET", "debug_token", input_token=token).get("data", {})
    except ErrorIG:
        d = {}
    faltan = [p for p in PERMISOS if d.get("scopes") and p not in d["scopes"]]
    if faltan:
        raise ErrorIG("Al token le faltan permisos: " + ", ".join(faltan))
    vence = d.get("expires_at") or 0
    if vence and vence - time.time() < 3 * 86400:
        raise ErrorIG("Ese token dura muy poco. Falta el paso Extend Access Token, en el depurador.")
    a |= dict(pagina=x.get("access_token") or token, ig_id=str(x["instagram_business_account"]["id"]), usuario=x["instagram_business_account"]["username"], vence=vence, desde=time.time())
    _buscar(a, "", "music")      # si esto falla, no sirve de nada guardarlo
    _escribir(_ruta(cuenta), a)
    return a["usuario"]


def desconectar(cuenta):
    _ruta(cuenta).unlink(missing_ok=True)


def _probando(a, ruta, **datos):
    """Primero el token de la persona, que es el que pide Meta; si no, el de la página."""
    error = None
    for t in dict.fromkeys((a["token"], a["pagina"])):
        try:
            return _pedir(a | dict(token=t), "GET", ruta, user_id=a["ig_id"], **datos)
        except ErrorIG as e:
            if e.dudoso:
                raise
            error = e
    raise ErrorIG(f"Instagram no entregó su música: {error}")


def _buscar(a, texto, tipo):
    d = _probando(a, "ig_audio", audio_type=tipo, **({"search_query": texto} if texto else {}))
    return [dict(id=str(x["audio_id"]), nombre=str(x.get("title") or "Audio original")[:80], artista=str(x.get("display_artist") or ("@" + x["ig_username"] if x.get("ig_username") else ""))[:80],
                 segundos=round((x.get("duration_in_ms") or 0) / 1000), oir=x.get("download_url") or "") for x in (d.get("audio") or d.get("data") or []) if x.get("audio_id")][:40]


def buscar(cuenta, texto="", tipo="music"):
    a = acceso(cuenta)
    if not a:
        raise ErrorIG("Primero conecta la música de Instagram")
    return _buscar(a, str(texto).strip()[:80], tipo if tipo in ("music", "original_sound") else "music")


def traer(cuenta, id_):
    """Guarda la canción solo para oírla aquí y medir su ritmo. En el video final va la de Instagram, no esta copia."""
    if not str(id_).isdigit():
        raise ValueError("Esa canción no existe")
    ya = next((c for c in ritmo.lista(cuenta) if c.get("ig") == str(id_)), None)
    if ya:
        return ya
    a = acceso(cuenta)
    x = _probando(a, str(id_))
    url = x.get("download_url") or ""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or not (u.hostname or "").endswith(instagram.CDN):
        raise ValueError("Instagram no deja oír esa canción desde aquí. Prueba con otra.")
    tmp = cuenta.dir / f"musica-ig-{int(time.time() * 1000)}.m4a"
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            tmp.write_bytes(r.read(40 * 2 ** 20))
        d = ritmo.agregar(cuenta, tmp, " de ".join(y for y in (x.get("title"), x.get("display_artist")) if y) or "Audio de Instagram")
    except OSError:
        raise ValueError("No pude traer esa canción. Prueba de nuevo.") from None
    finally:
        tmp.unlink(missing_ok=True)
    d["ig"] = str(id_)
    ritmo.anotar(cuenta, d)
    return d


def configuracion(musica, voz):
    """Lo que se le manda a Instagram al publicar."""
    return json.dumps(dict(audio_id=musica["ig"], audio_volume=VOLUMEN.get(musica.get("vol"), 20) if voz else 100, video_volume=100 if voz else 25))
