"""TikTok por la API oficial, como borrador: el video llega a la bandeja de la app de TikTok y la persona lo termina y lo publica ahí.

Nunca publica. Usa una app propia en modo Sandbox, que no pasa por revisión, y solo con cuentas agregadas ahí.
Las claves quedan en cuentas/<cuenta>/tiktok.json y no salen de este PC.
"""
import hmac
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import edicion, tailscale
from .instagram import _escribir, _leer

API = "https://open.tiktokapis.com/v2/"
ENTRAR = "https://www.tiktok.com/v2/auth/authorize/"
PERMISOS = "user.info.basic,video.upload"
VUELTA = "/tiktok/listo"
TROZO = 32 * 1024 ** 2      # TikTok acepta de 5 a 64 MB por trozo, y el último puede ser más grande
MAX = 5                     # borradores sin publicar que acepta en 24 horas
_espera = {}                # {estado: (cuenta, dirección, vence)}, mientras la persona entra en TikTok
_cerrojo = threading.Lock()
DICE = dict(spam_risk_too_many_pending_share="Tienes 5 borradores sin publicar en TikTok. Publica o borra alguno y sigo.", access_token_invalid="Hay que entrar de nuevo con TikTok.",
            scope_not_authorized="Falta el permiso para subir videos. Entra de nuevo con TikTok y acéptalo.", rate_limit_exceeded="TikTok pidió esperar un poco. Lo intento de nuevo.",
            invalid_client="La Client key o el Client secret no calzan. Cópialos de nuevo desde el Sandbox.", unauthorized_client="Esa app todavía no tiene activados Login Kit y Content Posting API.")


class ErrorTT(ValueError):
    def __init__(self, texto, codigo=""):
        super().__init__(texto)
        self.codigo = codigo


def _archivo(cuenta):
    return cuenta.dir / "tiktok.json"


def _envios(cuenta):
    return _leer(cuenta.dir / "tiktok_envios.json")


def _anota(cuenta, pid, **x):
    with _cerrojo:
        d = _envios(cuenta)
        d[str(pid)] = d.get(str(pid), {}) | x
        _escribir(cuenta.dir / "tiktok_envios.json", d)


def direccion():
    t = tailscale.estado()["privado"]
    return t + VUELTA if t.startswith("https://") else ""


def estado(cuenta):
    d = _leer(_archivo(cuenta))
    return dict(claves=bool(d.get("clave")), conectado=bool(d.get("renueva")), nombre=d.get("nombre", ""), solo=d.get("solo", True), aviso=d.get("aviso", ""), vuelta=direccion())


def _pedir(ruta, datos=None, token="", formulario=False):
    cab = {"Content-Type": "application/x-www-form-urlencoded" if formulario else "application/json; charset=UTF-8"} | ({"Authorization": f"Bearer {token}"} if token else {})
    cuerpo = None if datos is None else (urllib.parse.urlencode(datos) if formulario else json.dumps(datos)).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(API + ruta, cuerpo, cab, method="GET" if datos is None else "POST"), timeout=60) as r:
            j = json.load(r)
    except urllib.error.HTTPError as e:
        try:
            j = json.load(e)
        except ValueError:
            j = dict(error=dict(code=f"http_{e.code}"))
    except (OSError, ValueError):
        raise ErrorTT("No pude hablar con TikTok. Revisa el internet del PC.", "red") from None
    e = j.get("error")      # al entrar viene como texto, y en lo demás como {code, message}
    codigo = e if isinstance(e, str) else (e or {}).get("code", "ok")
    if codigo and codigo != "ok":
        raise ErrorTT(DICE.get(codigo, f"TikTok respondió: {codigo}"), codigo)
    return j


def guardar_claves(cuenta, clave, secreto):
    clave, secreto = clave.strip(), secreto.strip()
    if not (8 <= len(clave) <= 80 and 16 <= len(secreto) <= 120) or not (clave + secreto).isalnum():
        raise ErrorTT("Eso no parece una Client key con su Client secret. Cópialas completas desde el Sandbox.")
    _escribir(_archivo(cuenta), dict(clave=clave, secreto=secreto, solo=True))


def empezar(cuenta):
    """La página de TikTok donde la persona entra. Estudio nunca ve su contraseña."""
    d, vuelta = _leer(_archivo(cuenta)), direccion()
    if not d.get("clave"):
        raise ErrorTT("Primero guarda la Client key y el Client secret")
    if not vuelta:
        raise ErrorTT("Falta el enlace privado de Tailscale. Actívalo en Ajustes, Acceso.")
    ahora = time.time()
    for k in [k for k, v in _espera.items() if v[2] < ahora]:
        _espera.pop(k, None)
    s = secrets.token_urlsafe(32)
    _espera[s] = (cuenta, vuelta, ahora + 900)
    return ENTRAR + "?" + urllib.parse.urlencode(dict(client_key=d["clave"], scope=PERMISOS, response_type="code", redirect_uri=vuelta, state=s, disable_auto_auth=1))


def _guarda_token(cuenta, d, j):
    d |= dict(token=j["access_token"], vence=time.time() + int(j.get("expires_in") or 3600), renueva=j["refresh_token"], abierto=j.get("open_id", ""), aviso="")
    _escribir(_archivo(cuenta), d)


def terminar(estado_, codigo, error=""):
    """TikTok vuelve aquí. Sirve una sola vez, y solo para quien empezó desde Estudio."""
    s = next((k for k in _espera if hmac.compare_digest(k.encode(), estado_.encode())), None)
    x = _espera.pop(s, None) if s else None
    if not x or x[2] < time.time():
        raise ErrorTT("Esa entrada ya venció. Vuelve a Estudio y toca Entrar con TikTok otra vez.")
    if error or not codigo:
        raise ErrorTT("No se dio el permiso. Puedes intentarlo de nuevo desde Estudio.")
    cuenta, vuelta, _ = x
    d = _leer(_archivo(cuenta))
    j = _pedir("oauth/token/", dict(client_key=d["clave"], client_secret=d["secreto"], code=codigo, grant_type="authorization_code", redirect_uri=vuelta), formulario=True)
    if "video.upload" not in j.get("scope", ""):
        raise ErrorTT("Falta el permiso para subir videos. Entra de nuevo y déjalo marcado.")
    d["desde"] = time.time()
    _guarda_token(cuenta, d, j)
    try:
        d["nombre"] = _pedir("user/info/?fields=open_id,display_name", token=d["token"])["data"]["user"]["display_name"][:60]
        _escribir(_archivo(cuenta), d)
    except (ErrorTT, KeyError, TypeError):      # el nombre es un adorno
        pass
    return d.get("nombre", "")


def _token(cuenta):
    with _cerrojo:      # la llave de renovar sirve una sola vez: dos a la vez dejarían la cuenta afuera
        d = _leer(_archivo(cuenta))
        if not d.get("renueva"):
            raise ErrorTT("Falta entrar con TikTok, en Ajustes")
        if d.get("vence", 0) < time.time() + 300:
            try:
                _guarda_token(cuenta, d, _pedir("oauth/token/", dict(client_key=d["clave"], client_secret=d["secreto"], grant_type="refresh_token", refresh_token=d["renueva"]), formulario=True))
            except ErrorTT as e:
                if e.codigo in ("invalid_grant", "access_token_invalid"):
                    _escribir(_archivo(cuenta), {k: v for k, v in d.items() if k not in ("token", "renueva")} | dict(aviso="TikTok cerró la sesión. Entra de nuevo."))
                raise
        return d["token"]


def desconectar(cuenta):
    d = _leer(_archivo(cuenta))
    if d.get("token"):
        try:
            _pedir("oauth/revoke/", dict(client_key=d["clave"], client_secret=d["secreto"], token=d["token"]), formulario=True)
        except ErrorTT:
            pass
    _archivo(cuenta).unlink(missing_ok=True)


def poner_solo(cuenta, si):
    d = _leer(_archivo(cuenta))
    if d:
        _escribir(_archivo(cuenta), d | dict(solo=bool(si), desde=time.time() if si else d.get("desde", 0)))


def _video(cuenta, p):
    if p["formato"] != "reel":
        raise ErrorTT("Por ahora solo se mandan videos. TikTok pide que las fotos estén en un sitio web público.")
    x = json.loads(p["receta"] or "{}").get("externa") or {}
    if x and not (x.get("alta") or x.get("final")) or p["render"] != "listo":
        raise ErrorTT("Primero crea el video en alta")
    xs = edicion.archivos(cuenta, p)
    if not xs or not (cuenta.listos / xs[0]).is_file():
        raise ErrorTT("El video ya no está en el PC")
    return cuenta.listos / xs[0]


def revisar(cuenta, p):
    """Lo que se puede saber antes de subir. Devuelve el archivo."""
    ruta = _video(cuenta, p)
    ya = _envios(cuenta).get(str(p["id"]), {})
    if ya.get("paso") in ("subiendo", "revisando", "bandeja", "publicado") and time.time() - ya.get("t", 0) < (900 if ya["paso"] == "subiendo" else 1e12):
        raise ErrorTT("Ese ya se mandó a TikTok")
    if sum(x.get("paso") in ("revisando", "bandeja") and time.time() - x.get("t", 0) < 86400 for x in _envios(cuenta).values()) >= MAX:
        raise ErrorTT(DICE["spam_risk_too_many_pending_share"], "spam_risk_too_many_pending_share")
    return ruta


def enviar_aparte(cuenta, p):
    try:
        enviar(cuenta, p)
    except ErrorTT as e:
        _anota(cuenta, p["id"], paso="error", error=str(e), codigo=e.codigo, t=time.time())


def enviar(cuenta, p):
    """Manda el video a la bandeja de TikTok."""
    ruta = revisar(cuenta, p)
    tam = ruta.stat().st_size
    trozo = tam if tam <= 64 * 1024 ** 2 else TROZO
    n = tam // trozo
    token = _token(cuenta)
    _anota(cuenta, p["id"], paso="subiendo", t=time.time(), error="")
    try:
        d = _pedir("post/publish/inbox/video/init/", dict(source_info=dict(source="FILE_UPLOAD", video_size=tam, chunk_size=trozo, total_chunk_count=n)), token)["data"]
        u = urllib.parse.urlparse(d["upload_url"])
        if u.scheme != "https" or not (u.hostname or "").endswith((".tiktokapis.com", ".tiktok.com")):
            raise ErrorTT("TikTok mandó a una dirección desconocida")
        with open(ruta, "rb") as f:
            for i in range(n):
                desde = i * trozo
                datos = f.read(trozo if i < n - 1 else tam - desde)
                q = urllib.request.Request(d["upload_url"], datos, {"Content-Type": "video/mp4", "Content-Length": str(len(datos)), "Content-Range": f"bytes {desde}-{desde + len(datos) - 1}/{tam}"}, method="PUT")
                with urllib.request.urlopen(q, timeout=600):
                    pass
    except ErrorTT as e:
        _anota(cuenta, p["id"], paso="error", error=str(e), codigo=e.codigo)
        raise
    except (OSError, KeyError, TypeError):
        _anota(cuenta, p["id"], paso="error", error="Se cortó la subida a TikTok", codigo="red")
        raise ErrorTT("Se cortó la subida a TikTok. Inténtalo de nuevo.", "red") from None
    _anota(cuenta, p["id"], paso="revisando", id=d["publish_id"], t=time.time())


def turno(cuenta):
    """En cada vuelta: pregunta cómo van los enviados y, si está activado, manda lo que acaba de salir en Instagram."""
    d = _leer(_archivo(cuenta))
    if not d.get("renueva"):
        return
    for pid, x in _envios(cuenta).items():
        edad = time.time() - x.get("t", 0)
        if x.get("paso") in ("revisando", "bandeja") and x.get("id") and edad < 3 * 86400 and time.time() - x.get("miro", 0) > (60 if x["paso"] == "revisando" else 3600):
            try:
                r = _pedir("post/publish/status/fetch/", dict(publish_id=x["id"]), _token(cuenta))["data"]
            except ErrorTT as e:
                _anota(cuenta, pid, miro=time.time())
                print(f"[{cuenta.id}] TikTok {pid}: {e}")
                continue
            paso = dict(SEND_TO_USER_INBOX="bandeja", PUBLISH_COMPLETE="publicado", FAILED="error").get(r.get("status"), x["paso"])
            _anota(cuenta, pid, paso=paso, miro=time.time(), error=f"TikTok no lo aceptó: {r.get('fail_reason', '')}" if paso == "error" else "")
    if not d.get("solo", True):
        return
    hechos = _envios(cuenta)
    with cuenta.db() as con:
        ps = con.execute("SELECT * FROM posts WHERE formato='reel' AND estado='publicado' AND prueba='' AND publicado>? ORDER BY publicado", (max(d.get("desde", 0), time.time() - 2 * 86400),)).fetchall()
    for p in ps:
        x = hechos.get(str(p["id"]))
        if x and not (x.get("codigo") in ("red", "rate_limit_exceeded", "spam_risk_too_many_pending_share") and time.time() - x.get("t", 0) > 3600):
            continue
        try:
            enviar(cuenta, p)
        except ErrorTT as e:
            _anota(cuenta, p["id"], paso="error", error=str(e), codigo=e.codigo, t=time.time())
        return      # de a uno por vuelta
