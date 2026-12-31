"""Lo que se aprende de cada texto corregido: qué escribió Estudio al escuchar, y qué quedó de verdad."""
import difflib
import json
import re
import threading
import time

from . import oir, prueba

_uno = threading.RLock()


def _ruta(cuenta):
    return prueba.original(cuenta).dir / "correcciones.json"


def leer(cuenta):
    try:
        return dict(reglas=[], bien={}, hechos={}, quitadas=[]) | json.loads(_ruta(cuenta).read_text("utf-8"))
    except (OSError, ValueError):
        return dict(reglas=[], bien={}, hechos={}, quitadas=[])


def _guardar(cuenta, d):
    d["reglas"], d["hechos"] = d["reglas"][-400:], dict(list(d["hechos"].items())[-400:])
    if len(d["bien"]) > 6000:
        d["bien"] = dict(sorted(d["bien"].items(), key=lambda x: -x[1])[:4000])
    tmp = _ruta(cuenta).with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False), "utf-8")
    tmp.replace(_ruta(cuenta))


def _pelada(w):
    return re.sub(r"^\W+|\W+$", "", w.replace("*", "")).lower()


def _palabras(t):
    return [w for w in re.sub(r"\s+", " ", str(t).replace("*", "")).split() if _pelada(w)]


def anotar(cuenta, de, a, fuente="a mano", d=None):
    de, a = " ".join(_pelada(w) for w in _palabras(de)), " ".join(re.sub(r"[.,;:!?…]+$", "", w) for w in _palabras(a))
    if not de or not a or de == a.lower() or len(de.split()) > 4 or len(a.split()) > 5 or len(de) > 60 or len(a) > 60:
        raise ValueError("Escribe una palabra o una frase corta en cada lado")
    with _uno:
        propio = d is None
        d = d or leer(cuenta)
        if [de, a.lower()] in d["quitadas"] and fuente != "a mano":
            return
        x = next((r for r in d["reglas"] if r["de"] == de and r["a"].lower() == a.lower()), None)
        if x:
            x.update(veces=x["veces"] + 1, a=a, fecha=time.time())
        else:
            d["reglas"].append(dict(de=de, a=a, veces=2 if fuente == "a mano" else 1, fuente=fuente, fecha=time.time()))
        if propio:
            d["quitadas"] = [q for q in d["quitadas"] if q != [de, a.lower()]]
            _guardar(cuenta, d)


def quitar(cuenta, de, a):
    with _uno:
        d = leer(cuenta)
        d["reglas"] = [r for r in d["reglas"] if (r["de"], r["a"]) != (de, a)]
        d["quitadas"] = [*d["quitadas"], [de, a.lower()]][-200:]
        _guardar(cuenta, d)


def comparar(cuenta, clave, propuesto, final, fuente):
    """Aprende de un video ya revisado. Devuelve cuántas palabras cambiaron. Lo que suena parecido es un error de oído; el resto es que se quiso decir de otra forma."""
    p, f = _palabras(propuesto), _palabras(final)
    if len(p) < 3 or len(f) < 3:
        return 0
    sello = str(hash_(" ".join(f)))
    with _uno:
        d = leer(cuenta)
        if d["hechos"].get(clave) == sello:
            return 0
        ya, n = clave in d["hechos"], 0
        a, b = [oir._llana(w) for w in p], [oir._llana(w) for w in f]
        s = difflib.SequenceMatcher(None, a, b, autojunk=False)
        if s.ratio() < .45:      # no es el mismo texto
            return 0
        for op, i, j, k, m in s.get_opcodes():
            if op == "equal":
                for x, y in zip(p[i:j], f[k:m]):
                    if _pelada(x) != _pelada(y):      # solo cambió un acento
                        anotar(cuenta, x, y, fuente, d)
                        n += 1
                    elif not ya:
                        d["bien"][_pelada(y)] = d["bien"].get(_pelada(y), 0) + 1
            elif op == "replace" and j - i <= 4 and m - k <= 5:
                x, y = "".join(a[i:j]), "".join(b[k:m])
                if x and y and difflib.SequenceMatcher(None, x, y).ratio() >= .5:
                    anotar(cuenta, " ".join(p[i:j]), " ".join(f[k:m]), fuente, d)
                    n += 1
        d["hechos"].pop(clave, None)
        d["hechos"][clave] = sello
        _guardar(cuenta, d)
        return n


def hash_(t):
    import hashlib
    return hashlib.sha256(t.encode()).hexdigest()[:16]


def activas(d):
    """Las que ya se aplican solas: vistas dos veces, o de una palabra que nunca estuvo bien escrita así."""
    por = {}
    for r in d["reglas"]:
        por.setdefault(r["de"], []).append(r)
    salen = {}
    for de, rs in por.items():
        rs.sort(key=lambda r: (-r["veces"], -r["fecha"]))
        bien = min((d["bien"].get(w, 0) for w in de.split()), default=0)
        if len(rs) > 1 and rs[0]["veces"] == rs[1]["veces"] or bien > rs[0]["veces"]:
            continue
        if rs[0]["veces"] >= 2 or not bien and len(de) >= 4:
            salen[de] = rs[0]["a"]
    return salen


def aplicar(cuenta, ps):
    """[(palabra, desde, hasta)] con lo aprendido puesto. Los tiempos se reparten."""
    reglas = {tuple(k.split()): v for k, v in activas(leer(cuenta)).items()}
    if not reglas:
        return ps
    largos, salen, i = sorted({len(k) for k in reglas}, reverse=True), [], 0
    while i < len(ps):
        for n in largos:
            v = reglas.get(tuple(_pelada(w[0]) for w in ps[i:i + n])) if i + n <= len(ps) else None
            if v:
                ws, a, b = v.split(), ps[i][1], ps[i + n - 1][2]
                if re.match(r"\W*[A-ZÁÉÍÓÚÑ]", ps[i][0]):
                    ws[0] = ws[0][0].upper() + ws[0][1:]
                ws[0] = re.match(r"^\W*", ps[i][0])[0] + ws[0]
                ws[-1] += re.search(r"\W*$", ps[i + n - 1][0])[0]
                salen += [(w, round(a + (b - a) * k / len(ws), 2), round(a + (b - a) * (k + 1) / len(ws), 2)) for k, w in enumerate(ws)]
                i += n
                break
        else:
            salen.append(tuple(ps[i]))
            i += 1
    return salen


def oyo(plan):
    """Lo que Estudio escribió al escuchar, antes de cualquier corrección."""
    return " ".join(q["oyo"] for q in plan["partes"] if q.get("oyo"))


def de_estudio(cuenta, pid, ex):
    """Al dar el visto bueno: lo que se corrigió en Textos en pantalla."""
    if oyo(ex["plan"]):
        comparar(cuenta, f"p{pid}", oyo(ex["plan"]), " ".join(" ".join(x[0] for x in q["dicho"]) for q in ex["plan"]["partes"] if q.get("oyo") and q.get("dicho")), "Estudio")


def de_capcut(d):
    """El texto de un proyecto de CapCut, en orden. Si hay captions de verdad, solo esos."""
    m, salen = {t["id"]: t for t in d["materials"]["texts"]}, []
    for t in d["tracks"]:
        if t.get("type") == "text":
            for s in t["segments"]:
                x = m.get(s.get("material_id"))
                if x and s.get("visible", True):
                    try:
                        texto = json.loads(x["content"])["text"]
                    except (ValueError, KeyError, TypeError):
                        continue
                    salen.append((s["target_timerange"]["start"], x.get("type") == "subtitle" or bool(x.get("recognize_type")), texto))
    return " ".join(x[2] for x in sorted(salen) if x[1] or not any(y[1] for y in salen))
