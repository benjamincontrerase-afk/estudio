"""Los pilares de cada cuenta: qué entendió Claude de su estilo, a la vista y corregible.

claude/pilares.json lo escribe Claude. claude/pilares_suyos.json lo escribe solo la app: lo que la persona agregó o sacó, que manda sobre lo otro.
"""
import json
import re
import time

SECCIONES = ("pilares", "voz", "palabras", "evita", "mirada", "funciona")
FUENTES = ("dicho", "numeros", "visto")


def _json(r):
    try:
        d = json.loads(r.read_text("utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _frase(t, largo):
    return re.sub(r"\s+", " ", str(t or "")).strip()[:largo]


def _igual(t):
    return re.sub(r"\W+", " ", t.lower()).strip()


def leer(cuenta):
    d, s = _json(cuenta.dir / "claude" / "pilares.json"), _json(cuenta.dir / "claude" / "pilares_suyos.json")
    fuera, sal = {_igual(t) for t in s.get("no", [])}, {}
    for k in SECCIONES:
        suyas = [dict(t=_frase(t, 200), d="", f="suyo") for t in (s.get("si") or {}).get(k, [])]
        ya = {_igual(x["t"]) for x in suyas}
        otras = [dict(t=_frase(x.get("t"), 200), d=_frase(x.get("d"), 300), f=x.get("f") if x.get("f") in FUENTES else "visto") for x in (d.get(k) if isinstance(d.get(k), list) else [])[:12] if isinstance(x, dict) and _frase(x.get("t"), 200)]
        sal[k] = [x for x in otras if _igual(x["t"]) not in fuera | ya] + suyas
    return dict(quien=_frase(d.get("quien"), 200), fecha=_frase(d.get("fecha"), 10), hay=any(sal.values()), **sal)


def cambiar(cuenta, seccion, texto, quitar):
    """Agregar algo suyo, o decir «esto no soy yo»."""
    texto = _frase(texto, 200)
    if seccion not in SECCIONES or len(texto) < 2:
        raise ValueError("Escribe algo primero")
    r = cuenta.dir / "claude" / "pilares_suyos.json"
    s = _json(r)
    si, no = {k: list((s.get("si") or {}).get(k, [])) for k in SECCIONES}, list(s.get("no", []))
    if quitar:
        propio = any(_igual(t) == _igual(texto) for t in si[seccion])
        si[seccion] = [t for t in si[seccion] if _igual(t) != _igual(texto)]
        if not propio:
            no = [*no, texto][-200:]
    else:
        no = [t for t in no if _igual(t) != _igual(texto)]
        si[seccion] = [*(t for t in si[seccion] if _igual(t) != _igual(texto)), texto][-20:]
    r.parent.mkdir(exist_ok=True)
    tmp = r.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(si=si, no=no, fecha=time.strftime("%Y-%m-%d")), ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(r)
    return leer(cuenta)
