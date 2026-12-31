"""Hojas de cuadros de lo que va llegando a las carpetas, para que Claude pueda ver los clips y las fotos sin que salgan del PC.

Quedan en claude/mirar. Cuando Claude los anota en claude/catalogo.json, la hoja se borra sola.
"""
import io
import json
import time

from PIL import Image, ImageDraw, ImageFont

from . import color, estilo_capcut, final, montaje, video

POR_HOJA, ALTO, ANCHO = 8, 266, 150
_error = {}


def _catalogo(d):
    try:
        return {x["sha"] for x in json.loads((d / "catalogo.json").read_text("utf-8"))}
    except (OSError, ValueError, KeyError, TypeError):
        return set()


def _fila(m, ruta, letra, n):
    fila = Image.new("RGB", (6 * (ANCHO + 6) + 70, ALTO + 26), "#111")
    p = ImageDraw.Draw(fila)
    p.text((8, 8), str(n), font=letra, fill="#ffd966")
    if m["tipo"] == "foto":
        with Image.open(ruta) as i:
            i = color.normal(i)
            i.thumbnail((6 * ANCHO, ALTO))
            fila.paste(i, (70, 0))
        p.text((70, ALTO + 2), "foto", font=letra, fill="#fff")
        return fila
    for k, x in enumerate(video.fotos(ruta, 6, ALTO)):
        with Image.open(io.BytesIO(x)) as i:
            i = i.convert("RGB")
            i.thumbnail((ANCHO, ALTO))
            fila.paste(i, (70 + k * (ANCHO + 6), 0))
        p.text((70 + k * (ANCHO + 6), ALTO + 2), f"{(k + .5) * m['segundos'] / 6:.1f} s", font=letra, fill="#fff")
    return fila


def preparar(cuenta):
    """Una hoja por vuelta. Devuelve True si quedan más."""
    d = cuenta.dir / "claude"
    casa = d / "mirar"
    vistos, puestos = _catalogo(d), set()
    for r in casa.glob("hoja*.json") if casa.is_dir() else ():
        try:
            suyos = {x["sha"] for x in json.loads(r.read_text("utf-8"))}
        except (OSError, ValueError, KeyError):
            suyos = set()
        if suyos <= vistos:
            r.with_suffix(".jpg").unlink(missing_ok=True)
            r.unlink(missing_ok=True)
        puestos |= suyos
    with cuenta.db() as con:
        ms = [dict(m) for m in con.execute("SELECT m.sha,m.tipo,m.archivo,m.nombre,m.segundos,m.habla,m.tomada,m.creada,m.animal,m.carpeta,c.nombre AS donde,c.nota,c.tipo AS clase FROM medios m LEFT JOIN carpetas c ON c.id=m.carpeta"
                                           " WHERE m.estado='disponible' ORDER BY m.carpeta,m.tomada,m.id")]
    faltan = [m for m in ms if m["sha"] not in vistos | puestos and m["sha"] not in _error and (m["tipo"] == "foto" or m["segundos"]) and (cuenta.originales / m["archivo"]).is_file()]
    if not faltan or time.time() - max(m["creada"] or 0 for m in faltan) < 180:      # todavía están llegando
        return False
    grupo = [m for m in faltan if m["carpeta"] == faltan[0]["carpeta"]][:POR_HOJA]
    casa.mkdir(parents=True, exist_ok=True)
    if not (d / "catalogo.json").is_file():
        (d / "catalogo.json").write_text("[]", "utf-8")
    letra, filas, ficha = ImageFont.truetype(str(montaje.LETRAS / "Inter-Bold.otf"), 20), [], []
    for m in grupo:
        try:
            filas.append(_fila(m, cuenta.originales / m["archivo"], letra, len(filas) + 1))
        except Exception as e:      # uno malo no detiene a los demás
            _error[m["sha"]] = 1
            print(f"[{cuenta.id}] vista {m['sha'][:8]}: {type(e).__name__} {e}")
            continue
        ficha.append(dict(n=len(filas), sha=m["sha"], tipo=m["tipo"], clip=str(m["nombre"] or "").rsplit(".", 1)[0], segundos=round(m["segundos"], 1) if m["tipo"] == "video" else montaje.FOTO, habla=bool(m["habla"]),
                          carpeta=m["donde"] or "General", busca=m["nota"] or "", animal=m["animal"] or "", tomada=time.strftime("%Y-%m-%d %H:%M", time.localtime(m["tomada"])) if m["tomada"] else ""))
    if filas:
        hoja = Image.new("RGB", (filas[0].width, sum(f.height + 8 for f in filas)), "#000")
        y = 0
        for f in filas:
            hoja.paste(f, (0, y))
            y += f.height + 8
        nombre = f"hoja{int(time.time())}"
        hoja.save(casa / f"{nombre}.jpg", quality=80)
        (casa / f"{nombre}.json").write_text(json.dumps(ficha, ensure_ascii=False, indent=1), "utf-8")
    sigue = estilo_capcut.sigue(cuenta)
    if sigue:
        (d / "estilo.json").write_text(json.dumps(dict(sigue=sigue.perfil["nombre"], costumbres=final.costumbres(sigue)), ensure_ascii=False, indent=1), "utf-8")
    return len(faltan) > len(grupo)
