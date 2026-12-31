"""Propuestas ya editadas fuera de la app (por Claude): se ven aquí, se eligen o se pide un cambio, y siguen en CapCut.

Llegan en cuentas/<cuenta>/propuestas/<nombre>/ con 1.mp4, capcut.zip y propuesta.json, que se copia al final.
"""
import json
import re
import shutil
import time

from . import buzon, previsto, video

SOLO_LECTURA = ("aprobar", "normal", "edicion", "clips", "receta", "version", "musica", "quitar", "redactar", "publicar", "nota", "especie")


def _t(d, k, n):
    return str(d.get(k, "") or "").strip()[:n]


def recibir(cuenta):
    base = cuenta.dir / "propuestas"
    if not base.is_dir():
        return
    for d in sorted(base.iterdir()):
        ficha, v = d / "propuesta.json", d / "1.mp4"
        if not ficha.is_file() or not v.is_file():
            continue
        try:
            x = json.loads(ficha.read_text("utf-8"))
            if not re.fullmatch(r"[\w -]{1,60}", d.name) or v.stat().st_size != x.get("tam_video"):
                continue      # todavía se está copiando
            z = d / "capcut.zip"
            if x.get("tam_capcut") and (not z.is_file() or z.stat().st_size != x["tam_capcut"]):
                continue
            _guardar(cuenta, d, x)
            ficha.replace(d / "recibida.json")
        except (OSError, ValueError, KeyError) as e:
            print(f"[{cuenta.id}] propuesta {d.name}: {type(e).__name__} {e}")


def _guardar(cuenta, d, x):
    titulo = _t(x, "titulo", 80) or d.name
    ex = dict(nombre=d.name, titulo=titulo, idea=_t(x, "idea", 400), porque=_t(x, "porque", 500), falta=_t(x, "falta", 500), cortes=int(x.get("cortes") or 0),
              dura=float(x.get("dura") or 0), capcut=_t(x, "capcut", 60) if x.get("tam_capcut") else "", entrega=int(x.get("entrega") or 1), pedidos=[], elegida=False)
    with cuenta.db() as con:
        ya = next((p for p in con.execute("SELECT id,version,receta FROM posts WHERE estado='propuesto' AND receta LIKE '%\"externa\"%'")
                   if json.loads(p["receta"])["externa"]["nombre"] == d.name), None)
        if ya:      # la misma idea, con lo que pediste cambiar
            pid, n = ya["id"], ya["version"] + 1
            ex["pedidos"] = [dict(q, listo=True) for q in json.loads(ya["receta"])["externa"].get("pedidos", [])]
        else:
            shas = [s for s in x.get("medios", []) if isinstance(s, str)]
            m = next((r for s in shas for r in con.execute("SELECT id,carpeta FROM medios m WHERE sha=? AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=m.id)", (s,))), None)
            if not m:
                raise ValueError("ninguno de sus clips está libre")
            # un clip basta para la portada: así los demás quedan libres para otras propuestas
            pid, n = con.execute("INSERT INTO posts(formato,estado,carpeta,gancho,caption,render,tocado,ia) VALUES('reel','propuesto',?,?,?,'editando',1,1)",
                                 (m["carpeta"], titulo, _t(x, "caption", 2200))).lastrowid, 0
            con.execute("INSERT INTO post_medios VALUES(?,?,0)", (pid, m["id"]))
    casa = cuenta.listos / str(pid)
    (casa / str(n)).mkdir(parents=True, exist_ok=True)
    shutil.copy2(d / "1.mp4", casa / str(n) / "1.mp4")
    try:
        (casa / f"tapa{n}.jpg").write_bytes(video.fotos(casa / str(n) / "1.mp4", 1, 480)[0])
        ex["tapa"] = f"tapa{n}.jpg"
    except Exception as e:
        print(f"[{cuenta.id}] portada de {d.name}: {type(e).__name__}")
    if ex["capcut"]:
        shutil.copy2(d / "capcut.zip", casa / "capcut.zip")
    with cuenta.db() as con:
        con.execute("UPDATE posts SET receta=?, version=?, render='listo', previsto='' WHERE id=?", (json.dumps(dict(externa=ex)), n, pid))
        p = dict(con.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone())
    try:
        r = previsto.prever(cuenta, p)
        with cuenta.db() as con:
            con.execute("UPDATE posts SET previsto=? WHERE id=?", (json.dumps(r) if r else "", pid))
    except Exception as e:
        print(f"[{cuenta.id}] score de {d.name}: {type(e).__name__} {e}")
    for f in ("1.mp4", "capcut.zip"):      # ya están guardados en su lugar
        (d / f).unlink(missing_ok=True)


def accion(cuenta, con, p, que, d, persona):
    """Lo que se puede hacer con una propuesta de fuera. Devuelve False si es una acción normal."""
    r = json.loads(p["receta"] or "{}")
    ex = r.get("externa")
    if not ex:
        if que in ("elegir", "pedir"):
            raise ValueError("Eso es solo para propuestas que siguen en CapCut")
        return False
    if que in SOLO_LECTURA:
        raise ValueError("Esta propuesta se termina en CapCut. Elígela o pide un cambio.")
    if que not in ("elegir", "pedir"):
        return False
    if p["estado"] != "propuesto":
        raise ValueError("Esa propuesta ya no está")
    if que == "elegir":
        ex["elegida"] = d.get("si") is not False
    else:
        texto = str(d.get("texto", "")).strip()[:1000]
        if len(texto) < 3:
            raise ValueError("Cuenta qué cambiarías")
        ex["pedidos"] = [*ex.get("pedidos", []), dict(texto=texto, de=persona["nombre"], fecha=time.time())][-20:]
    con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), p["id"]))
    if que == "pedir":
        buzon.dejar(persona, cuenta.id, "cambio", f"Propuesta \"{ex['titulo']}\" ({ex['nombre']}, entrega {ex['entrega']}): {texto}", "Revisar")
    return True
