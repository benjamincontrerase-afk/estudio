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


def _intentar(a, ruta, **datos):
    try:
        return _pedir(a, "GET", ruta, **datos)
    except ErrorIG as e:
        if e.dudoso:
            raise
        return {}


def _escondidas(a, d):
    """Páginas que Meta no lista en me/accounts: las que se marcaron al dar permiso y las de un negocio."""
    campos = "name,access_token,instagram_business_account{id,username}"
    ids = {g.get("scope"): g.get("target_ids") or [] for g in d.get("granular_scopes") or []}
    paginas = [_intentar(a, str(i), fields=campos) for i in dict.fromkeys(ids.get("pages_show_list", []) + ids.get("pages_read_engagement", []))]
    if not any(x.get("instagram_business_account") for x in paginas):
        for n in _intentar(a, "me/businesses", fields="id", limit=20).get("data", []):
            for lado in ("owned_pages", "client_pages"):
                paginas += _intentar(a, f"{n['id']}/{lado}", fields=campos, limit=50).get("data", [])
    if not any(x.get("instagram_business_account") for x in paginas):      # el Instagram marcado, aunque no se vea su página
        for i in ids.get("instagram_basic", []):
            x = _intentar(a, str(i), fields="id,username")
            if x.get("username"):
                paginas.append(dict(name="", instagram_business_account=dict(id=x["id"], username=x["username"])))
    return [x for x in paginas if x]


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
    d = _intentar(a, "debug_token", input_token=token).get("data", {})      # qué permisos trae, para qué páginas y cuánto dura
    if not any(x.get("instagram_business_account") for x in paginas):
        paginas = paginas + _escondidas(a, d)
    cuentas = {x["instagram_business_account"]["username"].lower(): x for x in paginas if x.get("instagram_business_account")}
    if not cuentas:
        quien = _intentar(a, "me", fields="name").get("name")
        quien = "Entraste con el Facebook de " + quien if quien else "Entraste a Facebook"
        raise ErrorIG(f"{quien} y no entregó ninguna página. O esa persona no maneja la página, o faltó marcarla al generar el token." if not paginas else
                      "La página " + ", ".join(dict.fromkeys(x.get("name", "") for x in paginas)) + " no tiene un Instagram unido. Únelo en la configuración de la página.")
    quiere = instagram.acceso(cuenta).get("usuario", "").lower()
    x = cuentas.get(quiere) or (next(iter(cuentas.values())) if len(cuentas) == 1 and not quiere else None)
    if not x:
        raise ErrorIG(f"Ese token abre {', '.join('@' + u for u in cuentas)}, y aquí está conectada @{quiere}.")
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


def por_vencer(cuenta, antes=7):
    """Días que le quedan a la clave, solo si ya hay que avisar. Meta la da por 60 días y no se renueva sola."""
    vence = acceso(cuenta).get("vence") or 0
    dias = int((vence - time.time()) // 86400)
    return dict(dias=max(dias, 0), vencida=vence <= time.time(), fecha=vence) if vence and dias < antes else None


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
