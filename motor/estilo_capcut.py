"""Los captions como los deja Paula en CapCut: letras, tamaños, sombra y lugar. Sale de un proyecto suyo, que nunca deja el PC."""
import copy
import json
import re

from . import base, prueba

PX = 6.      # un punto de tamaño en CapCut, en pixeles de un lienzo de 1080
_memoria = {}


def _de_quien(cuenta, que):
    """La carpeta capcut de donde sale: la propia o, mientras no haya, la de la otra cuenta de esta app que ya la tenga."""
    propia = prueba.original(cuenta)
    for c in [propia, *(base.Cuenta(i) for i in base.ids() if i != propia.id)]:
        if any((c.dir / "capcut").glob(que)):
            return c
    return None


def molde(cuenta):
    """Donde está la muestra con que se arman los proyectos, o None."""
    c = _de_quien(cuenta, "draft_info.json")
    return c and c.dir / "capcut"


def sigue(cuenta):
    """La cuenta cuyo estilo se está usando, si no es el propio."""
    c = _de_quien(cuenta, "estilo/*.json")
    return c if c and c.id != prueba.original(cuenta).id else None


def leer(cuenta):
    """dict o None. Se toma el último proyecto que sirva."""
    c = _de_quien(cuenta, "estilo/*.json")
    if not c:
        return None
    casa = c.dir / "capcut" / "estilo"
    rs = sorted(casa.glob("*.json"), reverse=True) if casa.is_dir() else []
    if not rs:
        return None
    clave = tuple((r.name, r.stat().st_mtime_ns) for r in rs)
    if _memoria.get(cuenta.id, (None,))[0] != clave:
        x = None
        for r in rs:
            try:
                x = _de(json.loads(r.read_text("utf-8")))
            except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
                print(f"[{cuenta.id}] estilo {r.name}: {type(e).__name__} {e}")
            if x:
                break
        _memoria[cuenta.id] = clave, x
    return _memoria[cuenta.id][1]


def _de(d):
    textos, grupos = {t["id"]: t for t in d["materials"]["texts"]}, {}
    anims = {a["id"]: a for a in d["materials"].get("material_animations", [])}
    todos = []
    for p in d["tracks"]:
        for s in p["segments"] if p["type"] == "text" else ():
            m = textos.get(s["material_id"])
            if m and m["type"] == "subtitle" and s.get("visible", True):
                c = json.loads(m["content"])
                grupos.setdefault(c["styles"][0]["font"]["id"] or c["styles"][0]["font"]["path"], []).append((m, s, p, c))
                todos.append(c["text"])
    if not grupos:
        return None
    xs = sorted(grupos.values(), key=len, reverse=True)

    def uno(g):
        m, s, p, c = next((q for q in g if q[0].get("font_title") not in ("", "none")), g[0])
        ys = sorted(q[1]["clip"]["transform"]["y"] for q in g)
        s, m = copy.deepcopy(s), copy.deepcopy(m)
        return dict(m=m, s=s, pista={k: v for k, v in p.items() if k != "segments"}, st=c["styles"][0], y=round(ys[len(ys) // 2], 4), tam=float(m["font_size"]), junto=float(m.get("letter_spacing") or 0),
                    color=[float(v) for v in c["styles"][0]["fill"]["content"]["solid"]["color"]], anim=next((copy.deepcopy(anims[r]) for r in s["extra_material_refs"] if r in anims), None))
    letras = "".join(todos)
    return dict(base=uno(xs[0]), acento=uno(xs[1]) if len(xs) > 1 else None, minusculas=not re.search(r"[A-ZÁÉÍÓÚÑ]", letras), signos=bool(re.search(r"[.,;:]", letras)))


def vista(cuenta):
    """Lo que necesita la app para dibujarlos igual encima del video."""
    e = leer(cuenta)
    if not e:
        return None
    b, a = e["base"], e["acento"] or e["base"]
    q = lambda x: dict(y=round(960 - x["y"] * 960), px=round(x["tam"] * PX, 1), junto=x["junto"], color="#" + "".join(f"{round(v * 255):02x}" for v in x["color"]))
    return dict(base=q(b), acento=q(a), minusculas=e["minusculas"], signos=e["signos"], dos=bool(e["acento"]))


def partir(t, a, b, v):
    """[(texto, desde, hasta, destacado)]. Lo destacado entra solo, abajo, cuando se dice; lo de antes se queda hasta que termina. La app hace lo mismo en partir() de index.html."""
    def limpia(x):
        if not v["signos"]:
            x = re.sub(r"[.,;:…]+(?=\s|$)", "", x)
        return re.sub(r"\s+", " ", x.lower() if v["minusculas"] else x).strip()
    ps = [(limpia(x), bool(i % 2)) for i, x in enumerate(t.split("*"))]
    ps = [p for p in ps if re.search(r"\w", p[0])]
    if not ps:
        return []
    if not v["dos"]:
        ps = [(" ".join(p[0] for p in ps), False)]
    cs, total = [], sum(len(p[0]) + 1 for p in ps)
    for x, d in ps:      # de a 3 palabras, si alcanza el tiempo para leerlas
        ws, n = x.split(), 3
        if d or len(ws) <= 3 or (b - a) * (len(x) + 1) / total / -(-len(ws) // 3) < .35 and len(x) <= 20:
            cs.append((x, d))
        else:
            k = -(-len(ws) // 3)
            n = -(-len(ws) // k)
            cs += [(" ".join(ws[i:i + n]), False) for i in range(0, len(ws), n)]
    salen, en = [], a
    for i, (x, d) in enumerate(cs):
        fin = en + (b - a) * (len(x) + 1) / total
        hasta = fin
        if not d and i + 1 < len(cs) and cs[i + 1][1]:
            hasta = fin + (b - a) * (len(cs[i + 1][0]) + 1) / total
        salen.append([x, round(en, 3), round(hasta, 3), d])
        en = fin
    salen[-1][2] = b
    if len(salen) > 1 and salen[-1][3] and not salen[-2][3]:
        salen[-2][2] = b
    return [tuple(x) for x in salen]
