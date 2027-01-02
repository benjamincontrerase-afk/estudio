"""Stickers de las historias. Instagram solo deja que una app mencione cuentas: no acepta encuestas, preguntas, enlaces ni lugares.

Por eso cada idea de sticker tiene dos salidas, y nunca se pierde en silencio: escrita sobre la historia, que sale sola, o puesta a mano por la persona.
"""
import json
import re
import unicodedata

TIPOS = (("encuesta", r"encuesta"), ("cuestionario", r"cuestionario|quiz"), ("pregunta", r"pregunta|caja de preguntas"), ("deslizador", r"deslizador|barra"),
         ("enlace", r"(?:el )?(?:enlace|link)"), ("lugar", r"ubicaci[oó]n|lugar"), ("mencion", r"menci[oó]n"), ("emoji", r"emoji"))
REALES = ("encuesta", "cuestionario", "pregunta", "deslizador", "enlace")      # los que pierden algo si no los pone la persona
USUARIO = re.compile(r"@([A-Za-z0-9._]{1,30})")


def _llano(t):
    return re.sub(r"[^a-z0-9 ]", "", unicodedata.normalize("NFD", str(t).lower()).encode("ascii", "ignore").decode())


def _mayus(t):
    return re.sub(r"[^\W\d_]", lambda m: m[0].upper(), t, count=1)


def leer(f):
    """{tipo, real, pide: lo que se escribe en el sticker, opciones, escrito: lo que va sobre la historia, cuentas}, o None."""
    s = re.sub(r"\s+", " ", str(f.get("sticker") or "")).strip()
    if not s:
        return None
    tipo, resto = "otro", s
    for k, r in TIPOS:
        if m := re.match(rf"(?:{r})s?\b\s*:?\s*", s, re.I):
            tipo, resto = k, s[m.end():].strip()
            break
    m = re.search(r"¿[^?]+\?", resto)
    pregunta, cola = (m[0], resto[m.end():].strip(" .,:")) if m else ("", "")
    if tipo == "cuestionario" and not m:
        cola = resto
    opciones = [x.strip(" .") for x in re.split(r"\s*/\s*|,\s*|\s+[ou]\s+", cola) if x.strip(" .")]
    opciones = opciones if 2 <= len(opciones) <= 4 and all(len(x) <= 26 for x in opciones) else []
    escrito, cuentas = "", []
    if tipo in ("encuesta", "cuestionario", "pregunta", "deslizador"):
        if pregunta and opciones:
            escrito = f"{_mayus(pregunta)} *{_lista(opciones)}*"
        elif pregunta:
            escrito = _pregunta(_mayus(pregunta))
        elif tipo == "cuestionario" and opciones:
            escrito = _pregunta(f"¿{_mayus(_lista(opciones))}?")
        elif tipo == "pregunta" and resto:
            escrito = _mayus(resto)
    elif tipo == "lugar":
        escrito = "" if _llano(resto) in _llano(f.get("texto")) else f"*{_mayus(resto)}*"
    elif tipo == "enlace" and f.get("s"):      # las invitaciones ya dicen que está en el perfil
        escrito = "Está en *mi perfil*"
    elif tipo == "mencion":
        cuentas = [u.strip(".").lower() for u in USUARIO.findall(resto)][:3]
    if "escrito" in f:
        escrito = f["escrito"]
    return dict(tipo=tipo, real=tipo in REALES, idea=s, pide=pregunta or ("" if tipo in ("enlace", "cuestionario") else resto), opciones=opciones, escrito=escrito, cuentas=cuentas)


INVITA = ("Cuéntame", "Te leo", "Dime")


def _pregunta(t):
    """«¿Oficina *o isla*?» se responde sola. Las demás llevan una invitación, que va cambiando para no cansar."""
    m = re.search(r"\s(?=[ou]\s[^?]{1,32}\?$)", t)
    return f"{t[:m.start()]} *{t[m.end():-1]}*?" if m else f"{t} *{INVITA[sum(map(ord, t)) % len(INVITA)]}*"


def _lista(xs):
    xs = [xs[0], *(x[:1].lower() + x[1:] for x in xs[1:])]
    o = "u" if re.match(r"h?o", xs[-1], re.I) else "o"
    return f"{', '.join(xs[:-1])} {o} {xs[-1]}"


def _ficha(p):
    return (json.loads(p["receta"] or "{}").get("pensado") or {}).get("historia") or {}


def espera_mano(con, p):
    """Con «los pongo yo»: ese cuadro no sale solo, y los que le siguen tampoco hasta que lo suba. Así no se desordena la historia."""
    yo = _ficha(p)
    for q in con.execute("SELECT id,receta,estado FROM posts WHERE formato='historia' AND estado IN ('aprobado','listo')").fetchall():
        f = _ficha(q)
        if f.get("serie") == yo.get("serie") and f.get("n", 1) <= yo.get("n", 1) and (x := leer(f)) and x["real"]:
            return True
    return False
