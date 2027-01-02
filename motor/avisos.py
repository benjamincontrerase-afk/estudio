"""Qué pasó: lo que salió, lo que falló y lo que hizo Claude. Se lee en Hoy y, en los celulares que lo activan, llega como notificación.

Cada cuenta guarda los suyos en avisos.json. Las llaves y los celulares suscritos quedan en _avisos.json, solo en este PC.
"""
import base64
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import acceso, base

_cerrojo = threading.RLock()
GUARDA = 60
# solo los servicios de Apple, Google, Mozilla y Microsoft: una suscripción no puede hacer que la app le escriba a otro sitio
SERVICIOS = ("push.apple.com", "fcm.googleapis.com", "push.services.mozilla.com", "notify.windows.com")
FORMATO = dict(reel="El reel", carrusel="El post", foto="El post", historia="La historia")


def _leer(ruta, vacio):
    try:
        x = json.loads(ruta.read_text("utf-8"))
        return x if isinstance(x, type(vacio)) else vacio
    except (OSError, ValueError):
        return vacio


def _guardar(ruta, x):
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(x, ensure_ascii=False), "utf-8")
    os.replace(tmp, ruta)


def _ruta(cuenta):
    return cuenta.dir / "avisos.json"


def _pc():
    return base.CUENTAS / "_avisos.json"


def agregar(cuenta, tipo, titulo, texto="", ir="", clave=""):
    """tipo: claude | salio | fallo | pregunta. Con la misma clave no se repite."""
    with _cerrojo:
        d = _leer(_ruta(cuenta), {})
        xs = d.setdefault("xs", [])
        if clave and any(x.get("clave") == clave for x in xs):
            return
        xs.append(dict(id=f"{time.time():.3f}", fecha=time.time(), tipo=tipo, titulo=str(titulo)[:120], texto=str(texto)[:400], ir=ir, clave=clave))
        d["xs"] = xs[-GUARDA:]
        _guardar(_ruta(cuenta), d)
    threading.Thread(target=_mandar, args=(cuenta.id, titulo, texto, ir), daemon=True).start()


def ver(cuenta, persona):
    d = _leer(_ruta(cuenta), {})
    visto = (d.get("vistos") or {}).get(persona["id"], 0)
    return [dict({k: x[k] for k in ("id", "fecha", "tipo", "titulo", "texto", "ir")}, nuevo=x["fecha"] > visto) for x in reversed(d.get("xs", []))][:40]


def visto(cuenta, persona):
    with _cerrojo:
        d = _leer(_ruta(cuenta), {})
        d.setdefault("vistos", {})[persona["id"]] = time.time()
        _guardar(_ruta(cuenta), d)


def _nombre(p):
    r = json.loads(p["receta"] or "{}")
    return (r.get("externa") or r.get("pensado") or {}).get("titulo") or p["gancho"] or (p["caption"] or "").split("\n")[0][:60] or "sin título"


def _serie(p):
    return ((json.loads(p["receta"] or "{}").get("pensado") or {}).get("historia") or {})


def revisar(cuenta):
    """Compara con la vuelta anterior. La primera vez solo toma nota: no avisa de lo viejo."""
    with _cerrojo:
        d = _leer(_ruta(cuenta), {})
        antes = d.get("visto_hasta")
    with cuenta.db() as con:
        ultimo = con.execute("SELECT coalesce(max(id),0) FROM posts").fetchone()[0]
        salio = con.execute("SELECT * FROM posts WHERE estado='publicado' AND publicado>? ORDER BY publicado", (antes["salio"] if antes else time.time(),)).fetchall()
        fallo = con.execute("SELECT * FROM posts WHERE estado IN ('aprobado','listo') AND aviso<>'' AND intentos>=3").fetchall() if antes else []
        nuevos = con.execute("SELECT * FROM posts WHERE id>? AND estado='propuesto' AND ia=1 ORDER BY id", (antes["post"] if antes else ultimo,)).fetchall()
    if antes:
        for p in salio:
            f = _serie(p)
            if p["formato"] == "historia" and f.get("n", 1) < f.get("de", 1):      # una serie avisa una vez, con el último cuadro
                continue
            agregar(cuenta, "salio", f"{FORMATO.get(p['formato'], 'El post')} ya está en Instagram", _nombre(p), "kpis", f"salio{p['id']}")
        for p in fallo:
            agregar(cuenta, "fallo", f"{FORMATO.get(p['formato'], 'El post')} no pudo salir", f"{_nombre(p)}. {p['aviso']}", "agenda", f"fallo{p['id']}-{int(p['programado'] or 0)}")
        if nuevos:
            if time.time() - antes.get("espera", 0) < 90:      # llegan de a muchas: se juntan en un solo aviso
                return
            if not antes.get("espera") or antes.get("cuantos") != len(nuevos):
                with _cerrojo:
                    d = _leer(_ruta(cuenta), {})
                    d["visto_hasta"] = dict(antes, salio=max([antes["salio"], *(p["publicado"] for p in salio)]), espera=time.time(), cuantos=len(nuevos))
                    return _guardar(_ruta(cuenta), d)
            n = {}
            for p in nuevos:
                if p["formato"] != "historia" or _serie(p).get("n", 1) == 1:
                    n.setdefault("historias" if p["formato"] == "historia" else "reels" if p["formato"] == "reel" else "posts", []).append(_nombre(p))
            uno = dict(historias="historia", reels="reel", posts="post")
            cuenta_ = [f"{len(v)} {k if len(v) > 1 else uno[k]}" for k, v in n.items()]
            if cuenta_:
                nombres = [x for v in n.values() for x in v]
                agregar(cuenta, "claude", f"Hay {' y '.join([', '.join(cuenta_[:-1]), cuenta_[-1]] if len(cuenta_) > 1 else cuenta_)} por elegir",
                        ", ".join(nombres[:4]) + (f" y {len(nombres) - 4} más" if len(nombres) > 4 else ""), "mazo", f"llego{ultimo}")
    with _cerrojo:
        d = _leer(_ruta(cuenta), {})
        d["visto_hasta"] = dict(post=ultimo, salio=max([antes["salio"] if antes else time.time(), *(p["publicado"] for p in salio)]))
        _guardar(_ruta(cuenta), d)


# ---------- notificaciones del celular (Web Push, RFC 8291 y 8292) ----------
def _b(x):
    return base64.urlsafe_b64encode(x).rstrip(b"=").decode()


def _de(x):
    return base64.urlsafe_b64decode(x + "=" * (-len(x) % 4))


def _llave():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    with _cerrojo:
        d = _leer(_pc(), {})
        if not d.get("llave"):
            k = ec.generate_private_key(ec.SECP256R1())
            d["llave"] = _b(k.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            _guardar(_pc(), d)
    return serialization.load_der_private_key(_de(d["llave"]), None)


def _punto(publica):
    from cryptography.hazmat.primitives import serialization
    return publica.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def publica():
    """La llave que pide el celular para suscribirse, o vacío si en este PC no se puede."""
    try:
        return _b(_punto(_llave().public_key()))
    except ImportError:
        return ""


def cifrar(texto, p256dh, auth, sal=None, efimera=None):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    suya, sal, efimera = _de(p256dh), sal or os.urandom(16), efimera or ec.generate_private_key(ec.SECP256R1())
    mia = _punto(efimera.public_key())
    hk = lambda largo, salt, info, dato: HKDF(hashes.SHA256(), largo, salt, info).derive(dato)
    ikm = hk(32, _de(auth), b"WebPush: info\0" + suya + mia, efimera.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), suya)))
    clave, nonce = hk(16, sal, b"Content-Encoding: aes128gcm\0", ikm), hk(12, sal, b"Content-Encoding: nonce\0", ikm)
    return sal + (4096).to_bytes(4, "big") + bytes([len(mia)]) + mia + AESGCM(clave).encrypt(nonce, texto + b"\x02", None)


def _firma(destino):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    k, u = _llave(), urllib.parse.urlsplit(destino)
    cuerpo = ".".join(_b(json.dumps(x, separators=(",", ":")).encode()) for x in (
        dict(typ="JWT", alg="ES256"), dict(aud=f"{u.scheme}://{u.netloc}", exp=int(time.time()) + 12 * 3600, sub="https://github.com/benjamincontrerase-afk/estudio")))
    r, s = decode_dss_signature(k.sign(cuerpo.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={cuerpo}.{_b(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={_b(_punto(k.public_key()))}"


def suscribir(persona, x):
    u = urllib.parse.urlsplit(str(x.get("endpoint", "")))
    if u.scheme != "https" or u.port or not any((u.hostname or "").endswith("." + s) or u.hostname == s for s in SERVICIOS) or len(x["endpoint"]) > 1000:
        raise ValueError("Este celular no acepta notificaciones de la app")
    llaves = x["keys"]
    if len(_de(llaves["p256dh"])) != 65 or len(_de(llaves["auth"])) != 16:
        raise ValueError("Este celular no acepta notificaciones de la app")
    with _cerrojo:
        d = _leer(_pc(), {})
        d["celulares"] = [q for q in d.get("celulares", []) if q["endpoint"] != x["endpoint"]][-19:] + [
            dict(endpoint=x["endpoint"], p256dh=llaves["p256dh"], auth=llaves["auth"], persona=persona["id"], id=secrets.token_hex(4))]
        _guardar(_pc(), d)
    _a_uno(d["celulares"][-1], dict(titulo="Listo, así te voy a avisar", texto="Lo que salga, lo que falle y lo que haga Claude.", ir=""))


def soltar(persona, endpoint):
    with _cerrojo:
        d = _leer(_pc(), {})
        d["celulares"] = [q for q in d.get("celulares", []) if not (q["endpoint"] == endpoint and q["persona"] == persona["id"])]
        _guardar(_pc(), d)


def _a_uno(q, x):
    pide = urllib.request.Request(q["endpoint"], data=cifrar(json.dumps(x, ensure_ascii=False).encode(), q["p256dh"], q["auth"]), method="POST",
                                  headers={"Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "TTL": "86400", "Urgency": "normal", "Authorization": _firma(q["endpoint"])})
    with urllib.request.urlopen(pide, timeout=20):
        pass


def _mandar(cuenta_id, titulo, texto, ir):
    personas = {p["id"]: p for p in acceso.personas()}
    for q in _leer(_pc(), {}).get("celulares", []):
        p = personas.get(q["persona"])
        if not p or not acceso.puede(p, cuenta_id):
            continue
        try:
            _a_uno(q, dict(titulo=titulo, texto=texto, ir=ir, cuenta=cuenta_id))
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):      # ese celular ya no está
                soltar(p, q["endpoint"])
            else:
                print(f"[{cuenta_id}] notificación: {e.code}")
        except (OSError, ValueError, ImportError) as e:
            print(f"[{cuenta_id}] notificación: {type(e).__name__} {e}")
