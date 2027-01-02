"""La línea del tiempo: qué toma se ve, desde dónde y cuánto dura. Lo que la persona ajusta aquí manda: ni la música ni el arreglo de repetidas lo mueven."""
import copy
import hashlib
import json
import re

from . import montaje, propuestas, video

MIN = 10      # cuadros: un tercio de segundo


def _abierta(cuenta, pid):
    with cuenta.db() as con:
        p = con.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
    ex = p and propuestas.externa(p)
    if not ex or p["estado"] != "propuesto":
        raise ValueError("Esa propuesta ya no está")
    if ex.get("final"):
        raise ValueError("Este video ya viene de CapCut: los cortes se cambian allá")
    return p, ex


def manda_voz(p, habla):
    """La parte dura lo que dura la voz, aunque todavía no esté grabada."""
    return bool(habla) or montaje.graba(p)


def _firma(cuenta, pid, plan):
    """Cambia si cambia algo que mueva los cortes: el plan, la canción o una voz."""
    ps = [[q["cortes"], q.get("guion"), q.get("min"), q.get("voz"), q.get("habla"), propuestas._sello(cuenta, pid, i, q)] for i, q in enumerate(plan["partes"])]
    return hashlib.sha1(json.dumps([ps, plan.get("musica")], sort_keys=True).encode()).hexdigest()


def anotar(cuenta, pid, plan, x):
    """Los cortes ya calculados. Volver a calcularlos es mirar cada clip, y eso demora."""
    d = dict(firma=_firma(cuenta, pid, plan), largos={s: q["segundos"] for s, q in x["datos"].items()}, voces=[i for i, s in x["voces"].items() if s], partes=[q["n"] for q in x["partes"]], **({"callados": x["callados"]} if "callados" in x else {}),
             cortes=[dict(p=q["parte"], s=q["c"]["s"], a=q["ini"], n=q["n"], v=q["v"], z=q["c"].get("z"), mudo=bool(q["c"].get("mudo")), sinc=bool(q["c"].get("sinc"))) for q in x["cortes"]])
    r = cuenta.listos / str(pid) / "linea.json"
    r.parent.mkdir(parents=True, exist_ok=True)
    tmp = r.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), "utf-8")
    tmp.replace(r)
    return d


def _cortes(cuenta, pid, plan):
    try:
        d = json.loads((cuenta.listos / str(pid) / "linea.json").read_text("utf-8"))
        if d["firma"] == _firma(cuenta, pid, plan):
            montaje.preparar(cuenta, plan)      # que los clips sigan en el PC
            return d
    except (OSError, KeyError, json.JSONDecodeError):
        pass
    return anotar(cuenta, pid, plan, montaje.calcular(cuenta, pid, plan))


def armados(cuenta, pid):
    """Los cortes del video que se está viendo, con el cuadro en que parte cada uno."""
    try:
        cs = json.loads((cuenta.listos / str(pid) / "linea.json").read_text("utf-8"))["cortes"]
    except (OSError, KeyError, json.JSONDecodeError):
        raise ValueError("El video todavía se está armando. Prueba en un momento.")
    t, sal = 0, []
    for c in cs:
        sal.append(dict(s=c["s"], ini=c["a"], v=c["v"], desde=t, n=c["n"]))
        t += c["n"]
    return sal


def _catalogo(cuenta):
    """{sha: (qué se ve, [[desde, hasta, qué]])}, para buscar una toma por lo que muestra."""
    try:
        xs, sal = json.loads((cuenta.dir / "claude" / "catalogo.json").read_text("utf-8")), {}
        for x in xs if isinstance(xs, list) else xs.get("clips", []):
            ts = [[float(t[0]), float(t[1]), str(t[2])[:160]] for t in x.get("tramos") or [] if isinstance(t, list) and len(t) == 3]
            sal[x["sha"]] = str(x.get("que") or "")[:300], ts[:60]
        return sal
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def ver(cuenta, pid):
    p, ex = _abierta(cuenta, pid)
    plan = ex["plan"]
    x = _cortes(cuenta, pid, plan)
    with cuenta.db() as con:
        shas = list(x["largos"])
        carps = [r[0] for r in con.execute(f"SELECT DISTINCT carpeta FROM medios WHERE sha IN ({','.join('?' * len(shas))})", shas)]
        ms = con.execute(f"SELECT sha,tipo,archivo,nombre,segundos FROM medios WHERE estado<>'error' AND (carpeta IN ({','.join('?' * len(carps))}) OR sha IN ({','.join('?' * len(shas))})) ORDER BY tomada,id", carps + shas).fetchall()
    clips, vistos, cat = [], set(), _catalogo(cuenta)
    for m in sorted(ms, key=lambda m: m["sha"] not in x["largos"]):
        clave = f"{str(m['nombre'] or m['sha']).rsplit('.', 1)[0].lower()} {round(m['segundos'] or 0)}"
        largo = x["largos"][m["sha"]] if m["sha"] in x["largos"] else montaje.FOTO if m["tipo"] == "foto" else m["segundos"] or 0
        if m["sha"] not in x["largos"] and (clave in vistos or largo < .6 or not (cuenta.originales / m["archivo"]).is_file()):      # el mismo en otra calidad, o el archivo no está
            continue
        vistos.add(clave)
        que, tramos = cat.get(m["sha"], ("", []))
        clips.append(dict(s=m["sha"], largo=round(largo, 2), clave=clave, que=que, tramos=tramos))
    return dict(version=p["version"], alta=bool(ex.get("alta")), tocada=bool(ex.get("cortes_antes")), clips=clips,
                partes=[dict(titulo=q.get("titulo") or f"Parte {i + 1}", fija=manda_voz(q, i in x["voces"]), n=n) for i, (q, n) in enumerate(zip(plan["partes"], x["partes"]))],
                cortes=x["cortes"])


def guardar(cuenta, con, p, ex, d):
    """Deja los cortes tal como quedaron en la pantalla. No arma el video: eso lo hace quien llama."""
    if ex.get("final"):
        raise ValueError("Este video ya viene de CapCut: los cortes se cambian allá")
    partes = ex["plan"]["partes"]
    if d.get("volver"):
        antes = ex.pop("cortes_antes", None)
        if not antes:
            raise ValueError("No hay cambios que deshacer")
        for q, (voz, cortes) in zip(partes, antes):
            if q.get("voz", "off") == voz:      # si cambió de dónde sale la voz, esos cortes ya no calzan
                q["cortes"] = cortes
        return
    if d.get("version") != p["version"]:
        raise ValueError("El video cambió mientras editabas. Abre la línea del tiempo de nuevo.")
    nuevos = [[] for _ in partes]
    shas = {str(c["s"]) for c in d["cortes"]}
    if not all(re.fullmatch(r"[0-9a-f]{64}", s) for s in shas) or not 0 < len(d["cortes"]) <= 300:
        raise ValueError("No entendí esos cortes")
    ms = {r["sha"]: r for r in con.execute(f"SELECT sha,archivo,segundos FROM medios WHERE sha IN ({','.join('?' * len(shas))})", list(shas))}
    if len(ms) < len(shas) or any(not (cuenta.originales / m["archivo"]).is_file() for m in ms.values()):
        raise ValueError("Una de esas tomas ya no está en el PC")
    for c in d["cortes"]:
        i, n, v, a = int(c["p"]), int(c["n"]), float(c.get("v") or 1), float(c["a"])
        if not 0 <= i < len(partes) or not MIN <= n <= 60 * montaje.FPS or not .35 <= v <= 4 or not 0 <= a < 36000:
            raise ValueError("Un corte quedó fuera de rango")
        k = dict(s=c["s"], a=round(a, 3), d=round(n / montaje.FPS, 4), v=v, mudo=bool(c.get("mudo")), fijo=True)
        if c.get("z"):
            z = [float(y) for y in c["z"][:3]]
            k["z"] = [min(3., max(1., z[0])), *(min(1., max(0., y)) for y in z[1:])]
        if c.get("sinc") and partes[i].get("voz") == "clip":
            k["sinc"] = True
        nuevos[i].append(k)
    if not all(nuevos):
        raise ValueError("Cada parte necesita al menos una toma")
    ex.setdefault("cortes_antes", [[q.get("voz", "off"), copy.deepcopy(q["cortes"])] for q in partes])
    for q, cs in zip(partes, nuevos):
        q["cortes"] = cs


def _clip(cuenta, sha):
    with cuenta.db() as con:
        m = con.execute("SELECT sha,tipo,archivo,foco_x,foco_y FROM medios WHERE sha=?", (sha,)).fetchone()
    if not m or not (cuenta.originales / m["archivo"]).is_file():
        raise KeyError(sha)
    return montaje.foto_viva(cuenta, m) if m["tipo"] == "foto" else cuenta.originales / m["archivo"]


def _z(z):
    try:
        z = [float(y) for y in z.split(",")] if z else [1, .5, .5]
        return [min(3., max(1., z[0])), min(1., max(0., z[1])), min(1., max(0., z[2]))]
    except (ValueError, IndexError):
        return [1, .5, .5]


def cuadro(cuenta, pid, sha, t, z=""):
    """Una foto chica de ese momento del clip. Se guarda para no sacarla dos veces."""
    ruta, z = _clip(cuenta, sha), _z(z)
    casa = cuenta.listos / str(pid) / "linea"
    r = casa / f"{sha[:16]}_{round(t * 10)}_{'_'.join(str(round(y * 100)) for y in z)}.jpg"
    if not r.is_file():
        casa.mkdir(parents=True, exist_ok=True)
        tmp = r.with_suffix(f".{id(r)}.tmp.jpg")
        try:
            montaje.cuadro({sha: ruta}, {sha: video.info(ruta)}, dict(s=sha, e=max(0, t), z=z), tmp, 180)
            tmp.replace(r)
        finally:
            tmp.unlink(missing_ok=True)
    return r


def tramo(cuenta, pid, sha, a, dura, v=1., z=""):
    """Esa toma sola, liviana, para verla antes de guardar."""
    ruta, (zz, fx, fy) = _clip(cuenta, sha), _z(z)
    casa = cuenta.listos / str(pid) / "linea"
    casa.mkdir(parents=True, exist_ok=True)
    v, dura = min(4., max(.35, v)), min(20., max(.3, dura))
    r = casa / f"t{sha[:16]}_{round(a * 100)}_{round(dura * 100)}_{round(v * 100)}_{round(zz * 100)}_{round(fx * 100)}_{round(fy * 100)}.mp4"
    if not r.is_file():
        for viejo in sorted(casa.glob("t*.mp4"), key=lambda q: q.stat().st_mtime)[:-12]:
            viejo.unlink(missing_ok=True)
        tmp = r.with_suffix(f".{id(r)}.tmp.mp4")
        try:
            montaje._corre(["-ss", f"{max(0, a):.3f}", "-t", f"{dura * v:.3f}", "-i", ruta.resolve(), "-map", "0:v:0", "-an", "-vf",
                            f"setpts=(PTS-STARTPTS)/{v},fps=30,scale={int(360 * zz / 2) * 2}:{int(640 * zz / 2) * 2}:force_original_aspect_ratio=increase,crop=360:640:(iw-360)*{fx}:(ih-640)*{fy},setsar=1{video.a_normal(video.info(ruta))},format=yuv420p",
                            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", "-movflags", "+faststart", tmp], espera=90)
            tmp.replace(r)
        finally:
            tmp.unlink(missing_ok=True)
    return r
