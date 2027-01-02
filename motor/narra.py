"""Cómo narra cada cuenta en lo que ya publicó: se escuchan sus mejores reels hablados y queda escrito para que Claude aprenda de ahí, no de la idea que tenga."""
import json
import time

from . import analisis, instagram, kpis, oir, revisa

CUANTOS, PAUSA = 14, .35


def _archivo(cuenta):
    return cuenta.dir / "claude" / "narracion.json"


def leer(cuenta):
    try:
        return json.loads(_archivo(cuenta).read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def ficha(ps):
    """ps: [(palabra, desde, hasta)]. El texto lleva « / » donde se calla un momento: ahí se nota el ritmo."""
    texto, callado, tramo, tramos = ps[0][0], [], 1, []
    for (_, _, b), (w, a, _) in zip(ps, ps[1:]):
        if a - b >= PAUSA:
            callado.append(round(a - b, 2))
            tramos.append(tramo)
            texto, tramo = texto + " /", 0
        texto, tramo = f"{texto} {w}", tramo + 1
    tramos.append(tramo)
    dura = ps[-1][2] - ps[0][1]
    return dict(palabras=len(ps), por_segundo=round(len(ps) / max(1, dura), 2), pausas=len(callado), pausa_larga=max(callado, default=0), seguidas=sorted(tramos)[len(tramos) // 2], texto=texto[:4000])


def escuchar(cuenta):
    """Un reel por vuelta, primero los que más lejos llegaron."""
    a = instagram.acceso(cuenta)
    if not a or not oir.listo() or not (cuenta.dir / "claude" / "catalogo.json").is_file():
        return
    d = leer(cuenta)
    ms = sorted((m for m in kpis.leer(cuenta).get("medios", {}).values() if m["formato"] in ("reel", "video") and (m.get("video") or {}).get("habla")), key=lambda m: -(m.get("alcance") or 0))[:CUANTOS]
    m = next((m for m in ms if m["id"] not in d), None)
    if not m:
        return
    ruta, x = None, dict(fecha=time.strftime("%Y-%m-%d", time.localtime(m["publicado"])), alcance=m.get("alcance"), caption=str(m.get("caption") or "")[:120])
    try:
        ruta = analisis._bajar(cuenta, a, m)
        ps = revisa._escucha(cuenta, ruta) if ruta else []
        x |= ficha(ps) if len(ps) >= 8 else dict(texto="")
    except instagram.ErrorIG as e:
        if e.dudoso:      # sin conexión: se intenta en otra vuelta
            return
        x["texto"] = ""
    except Exception as e:
        print(f"[{cuenta.id}] narración de {m['id']}: {type(e).__name__} {e}")
        x["texto"] = ""
    finally:
        if ruta:
            ruta.unlink(missing_ok=True)
    tmp = _archivo(cuenta).with_suffix(".tmp")
    tmp.write_text(json.dumps(d | {m["id"]: x}, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(_archivo(cuenta))
