"""Hojas de cuadros de lo que va llegando a las carpetas, para que Claude pueda ver los clips y las fotos sin que salgan del PC.

Quedan en claude/mirar. Cuando Claude los anota en claude/catalogo.json, la hoja se borra sola.
"""
import io
import json
import time

from PIL import Image, ImageDraw, ImageFont

from . import color, estilo_capcut, final, montaje, video

POR_HOJA, FILAS, CADA, ALTO, ANCHO = 8, 10, 24, 266, 150      # videos por hoja; de fotos caben 5 por fila
POR_FILA = 5
_error = {}


def _catalogo(d):
    try:
        return {x["sha"] for x in json.loads((d / "catalogo.json").read_text("utf-8")) if x.get("tramos") or x.get("tipo") == "foto" or not x.get("segundos")}      # un video sin tramos se mira de nuevo
    except (OSError, ValueError, KeyError, TypeError):
        return set()


def _rafagas(ms):
    """De muchas fotos iguales, solo las 3 mejores. Las demás quedan anotadas junto a la primera, por si hacen falta."""
    grupos = []
    for m in ms:
        a = grupos and grupos[-1][-1]
        t = a and (m["tomada"] or 0) - (a["tomada"] or 0)
        if a and a["carpeta"] == m["carpeta"] and a["tomada"] and (t <= 15 or t <= 600 and (int(a["huella"] or "0", 16) ^ int(m["huella"] or "0", 16)).bit_count() <= 85):
            grupos[-1].append(m)
        else:
            grupos.append([m])
    van = []
    for g in grupos:
        mejores = sorted(g, key=lambda m: -(m["calidad"] or 0))[:3]
        mejores.sort(key=lambda m: m["tomada"] or 0)
        mejores[0]["otras"] = [m["sha"] for m in g if m not in mejores]
        van += mejores
    return van


def _cuantas(m):
    """Un clip largo lleva más filas: con 6 cuadros para 2 minutos se pierde lo que dura 3 segundos."""
    return min(6, max(1, -int(-(m["segundos"] or 0) // CADA)))


def _filas(m, ruta, letra, n):
    total, filas = 6 * _cuantas(m), []
    for k, x in enumerate(video.fotos(ruta, total, ALTO)):
        if k % 6 == 0:
            filas.append(Image.new("RGB", (6 * (ANCHO + 6) + 70, ALTO + 26), "#111"))
            p = ImageDraw.Draw(filas[-1])
            p.text((8, 8), str(n), font=letra, fill="#ffd966")
        with Image.open(io.BytesIO(x)) as i:
            i = i.convert("RGB")
            i.thumbnail((ANCHO, ALTO))
            filas[-1].paste(i, (70 + k % 6 * (ANCHO + 6), 0))
        p.text((70 + k % 6 * (ANCHO + 6), ALTO + 2), f"{(k + .5) * m['segundos'] / total:.1f} s", font=letra, fill="#fff")
    return filas


def _fila_fotos(xs, letra):
    """xs: [(número, imagen)]"""
    fila = Image.new("RGB", (6 * (ANCHO + 6) + 70, ALTO + 26), "#111")
    p, celda = ImageDraw.Draw(fila), fila.width // POR_FILA
    for k, (n, i) in enumerate(xs):
        i.thumbnail((celda - 6, ALTO))
        fila.paste(i, (k * celda, 0))
        p.text((k * celda, ALTO + 2), f"{n}  foto", font=letra, fill="#ffd966")
    return fila


def preparar(cuenta):
    """Una hoja por vuelta. Devuelve True si quedan más."""
    d = cuenta.dir / "claude"
    casa = d / "mirar"
    vistos, puestos = _catalogo(d), set()
    try:      # {sha: la que se mostró en su lugar}
        iguales = json.loads((d / "iguales.json").read_text("utf-8"))
    except (OSError, ValueError):
        iguales = {}
    vistos |= set(iguales)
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
        ms = [dict(m) for m in con.execute("SELECT m.sha,m.tipo,m.archivo,m.nombre,m.segundos,m.habla,m.tomada,m.creada,m.huella,m.calidad,m.animal,m.lugar,m.carpeta,c.nombre AS donde,c.nota,c.tipo AS clase FROM medios m LEFT JOIN carpetas c ON c.id=m.carpeta"
                                           " WHERE m.estado='disponible' ORDER BY m.carpeta,m.tipo,m.tomada,m.id")]
    faltan = [m for m in ms if m["sha"] not in vistos | puestos and m["sha"] not in _error and (m["tipo"] == "foto" or m["segundos"]) and (cuenta.originales / m["archivo"]).is_file()]
    # un álbum grande tarda horas en bajar: los videos se miran de a una hoja llena, y las fotos cuando ya hay bastantes para comparar
    grupos = {}
    for m in faltan:
        grupos.setdefault((m["carpeta"], m["tipo"]), []).append(m)
    grupo = next((g for (_, tipo), g in grupos.items() if time.time() - max(m["creada"] or 0 for m in g) >= 180 or len(g) >= (POR_HOJA if tipo == "video" else 120)), None)
    if not grupo:
        return False
    if grupo[0]["tipo"] == "foto":
        grupo = _rafagas(grupo)
    fotos_, grupo = grupo[0]["tipo"] == "foto", grupo[:POR_HOJA * POR_FILA if grupo[0]["tipo"] == "foto" else POR_HOJA]
    if not fotos_:      # que la hoja se pueda leer de una mirada
        caben = 0
        while caben < len(grupo) and sum(map(_cuantas, grupo[:caben + 1])) <= FILAS:
            caben += 1
        grupo = grupo[:max(1, caben)]
    casa.mkdir(parents=True, exist_ok=True)
    if not (d / "catalogo.json").is_file():
        (d / "catalogo.json").write_text("[]", "utf-8")
    letra, filas, ficha, sueltas = ImageFont.truetype(str(montaje.LETRAS / "Inter-Bold.otf"), 20), [], [], []
    for m in grupo:
        try:
            if fotos_:
                with Image.open(cuenta.originales / m["archivo"]) as i:
                    i.draft("RGB", (1200, 1200))      # se abre chica: son fotos de 24 megas
                    i = color.normal(i)
                    i.thumbnail((400, 400))
                    sueltas.append((len(ficha) + 1, i))
            else:
                filas += _filas(m, cuenta.originales / m["archivo"], letra, len(ficha) + 1)
        except Exception as e:      # uno malo no detiene a los demás
            _error[m["sha"]] = 1
            print(f"[{cuenta.id}] vista {m['sha'][:8]}: {type(e).__name__} {e}")
            continue
        if m.get("otras"):
            iguales |= {s: m["sha"] for s in m["otras"]}
        ficha.append(dict(iguales=len(m.get("otras") or ()), n=len(ficha) + 1, sha=m["sha"], tipo=m["tipo"], clip=str(m["nombre"] or "").rsplit(".", 1)[0], segundos=round(m["segundos"], 1) if m["tipo"] == "video" else montaje.FOTO, habla=bool(m["habla"]),
                          carpeta=m["donde"] or "General", busca=m["nota"] or "", animal=m["animal"] or "", lugar=m["lugar"] or "", tomada=time.strftime("%Y-%m-%d %H:%M", time.localtime(m["tomada"])) if m["tomada"] else ""))
    filas += [_fila_fotos(sueltas[k:k + POR_FILA], letra) for k in range(0, len(sueltas), POR_FILA)]
    if filas:
        hoja = Image.new("RGB", (filas[0].width, sum(f.height + 8 for f in filas)), "#000")
        y = 0
        for f in filas:
            hoja.paste(f, (0, y))
            y += f.height + 8
        nombre = f"hoja{int(time.time())}"
        hoja.save(casa / f"{nombre}.jpg", quality=80)
        if fotos_:
            (d / "iguales.json").write_text(json.dumps(iguales), "utf-8")
        (casa / f"{nombre}.json").write_text(json.dumps(ficha, ensure_ascii=False, indent=1), "utf-8")
    sigue = estilo_capcut.sigue(cuenta)
    if sigue:
        (d / "estilo.json").write_text(json.dumps(dict(sigue=sigue.perfil["nombre"], costumbres=final.costumbres(sigue)), ensure_ascii=False, indent=1), "utf-8")
    return len(faltan) > len(grupo)
