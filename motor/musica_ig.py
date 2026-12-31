"""La música de Instagram, por la API oficial de Meta. Solo funciona con una página de Facebook unida a la cuenta.

Va en un acceso aparte: lo que ya está conectado (publicar y medir) no se toca.
"""
import json
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import instagram, prueba, ritmo, video
from .instagram import ErrorIG, _escribir, _leer, _pedir

PERMISOS = ("instagram_basic", "instagram_content_publish", "pages_show_list")
VOLUMEN = dict(bajo=10, medio=20, alto=35)


def _ruta(cuenta):
    return prueba.original(cuenta).dir / "instagram_musica.json"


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


def _enlace(x):
    e = str(x.get("on_platform_audio_preview_link") or "")
    return e if e.startswith("https://www.instagram.com/") else f"https://www.instagram.com/reels/audio/{x['audio_id']}/"


def _buscar(a, texto, tipo):
    d = _probando(a, "ig_audio", audio_type=tipo, **({"search_query": texto} if texto else {}))
    return [dict(id=str(x["audio_id"]), nombre=str(x.get("title") or "Audio original")[:80], artista=str(x.get("display_artist") or ("@" + x["ig_username"] if x.get("ig_username") else ""))[:80],
                 segundos=round((x.get("duration_in_ms") or 0) / 1000), oir=bool(x.get("download_url")), enlace=_enlace(x)) for x in (d.get("audio") or d.get("data") or []) if x.get("audio_id")][:40]


def buscar(cuenta, texto="", tipo="music"):
    a = acceso(cuenta)
    if not a:
        raise ErrorIG("Primero conecta la música de Instagram")
    return _buscar(a, str(texto).strip()[:80], tipo if tipo in ("music", "original_sound") else "music")


UNA = threading.Lock()      # el iPhone pide el mismo audio varias veces a la vez


def _bajar(cuenta, id_, destino):
    """Trae el audio desde Instagram al PC. Devuelve los datos de la canción y si venía con sonido: Meta no lo da para todas."""
    x = _probando(acceso(cuenta), str(id_))
    url = x.get("download_url") or ""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or not any(u.hostname == c or (u.hostname or "").endswith("." + c) for c in instagram.CDN):
        print(f"[{cuenta.id}] música de Instagram: {id_} viene sin audio{' (' + u.hostname + ')' if u.hostname else ''}")
        return x, False
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=60) as r:
            destino.write_bytes(r.read(40 * 2 ** 20))
        return x, True
    except OSError as e:
        print(f"[{cuenta.id}] música de Instagram: no pude bajar {id_}, {getattr(e, 'code', '') or type(e).__name__}")
        raise ValueError("No pude traer esa canción. Prueba de nuevo.") from None


def muestra(cuenta, id_):
    """El comienzo de la canción, para oírla en Estudio. Pasa por el PC porque Instagram no deja que otra página la reproduzca directo."""
    if not str(id_).isdigit():
        raise ValueError("Esa canción no existe")
    with UNA:
        d = cuenta.dir / "musica" / "muestras_ig"
        d.mkdir(parents=True, exist_ok=True)
        for f in d.iterdir():
            try:
                if time.time() - f.stat().st_mtime > 86400:
                    f.unlink(missing_ok=True)
            except OSError:      # todavía está sonando
                pass
        sale = d / f"{id_}.m4a"
        if sale.is_file():
            return sale
        marca = time.time_ns()
        crudo, listo = d / f"{marca}.crudo", d / f"{marca}.m4a"
        try:
            if not _bajar(cuenta, id_, crudo)[1]:
                raise ValueError("Esta canción solo se puede oír en Instagram")
            r = subprocess.run([video.exe(), "-v", "error", "-y", "-t", "75", "-i", str(crudo), "-vn", "-ac", "2", "-ar", "44100", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(listo)],
                               capture_output=True, timeout=120, creationflags=video.VENTANA)
            if r.returncode or not listo.is_file():
                print(f"[{cuenta.id}] música de Instagram: {id_} no se pudo convertir")
                raise ValueError("No pude leer esa canción. Prueba con otra.")
            listo.replace(sale)
            return sale
        finally:
            crudo.unlink(missing_ok=True)
            listo.unlink(missing_ok=True)


def traer(cuenta, id_):
    """Guarda la canción para medir su ritmo. En el video final va la de Instagram, no esta copia."""
    if not str(id_).isdigit():
        raise ValueError("Esa canción no existe")
    ya = next((c for c in ritmo.lista(cuenta) if c.get("ig") == str(id_)), None)
    if ya:
        return ya
    tmp = cuenta.dir / f"musica-ig-{time.time_ns()}.m4a"
    try:
        x, suena = _bajar(cuenta, id_, tmp)
        nombre = " de ".join(y for y in (x.get("title"), x.get("display_artist")) if y) or "Audio de Instagram"
        try:
            d = ritmo.agregar(cuenta, tmp, nombre) if suena else None
        except ValueError:      # sin un ritmo claro
            d = None
        # sin audio o sin ritmo igual se puede usar: Instagram la pone al publicar, y los cortes quedan como estaban
        d = d or dict(id=f"ig{id_}", nombre=nombre[:80], credito="", segundos=round((x.get("duration_in_ms") or 0) / 1000, 1), pulso=0, fecha=time.time(), golpes=[0.0], fuerte=0, muda=True)
    finally:
        tmp.unlink(missing_ok=True)
    d["ig"] = str(id_)
    ritmo.anotar(cuenta, d)
    return d


def configuracion(musica, voz):
    """Lo que se le manda a Instagram al publicar."""
    return json.dumps(dict(audio_id=musica["ig"], audio_volume=VOLUMEN.get(musica.get("vol"), 20) if voz else 100, video_volume=100 if voz else 25))
