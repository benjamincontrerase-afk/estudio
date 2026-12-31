"""Cuando un video sale a Instagram, se escucha de nuevo y se guardan cuadros con sus textos: Claude lee lo que quedó escrito y Estudio aprende."""
import io
import json
import re
import shutil
import subprocess
import time

from PIL import Image

from . import analisis, corrige, final, instagram, kpis, muestras, oir, video

POR_HOJA, DIAS = 8, 14


def _estado(cuenta, **cambia):
    r = cuenta.dir / "revisado.json"
    try:
        d = json.loads(r.read_text("utf-8"))
    except (OSError, ValueError):
        d = dict(desde=time.time() - 2 * 86400, vistos=[])
    if cambia or not r.is_file():
        d |= cambia
        r.write_text(json.dumps(d), "utf-8")
    return d


def _hojas(ruta, trozos, casa):
    """Los cuadros en hojas de 8, para leerlos de una mirada."""
    casa.mkdir(parents=True, exist_ok=True)
    cuadros = []
    for t, a, b in trozos[:48]:
        r = subprocess.run([video.exe(), "-v", "error", "-ss", f"{(a + b) / 2:.2f}", "-i", str(ruta), "-frames:v", "1", "-vf", "scale=360:640:force_original_aspect_ratio=decrease,pad=360:640:(ow-iw)/2:(oh-ih)/2",
                            "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "4", "-"], capture_output=True, timeout=120, creationflags=video.VENTANA)
        if r.stdout:
            cuadros.append((round((a + b) / 2, 1), t.replace("*", ""), Image.open(io.BytesIO(r.stdout)).convert("RGB")))
    hojas = []
    for n in range(0, len(cuadros), POR_HOJA):
        o = Image.new("RGB", (360 * 4, 640 * 2))
        for k, (_, _, im) in enumerate(cuadros[n:n + POR_HOJA]):
            o.paste(im, (k % 4 * 360, k // 4 * 640))
        o.save(casa / f"hoja{n // POR_HOJA + 1}.jpg", quality=82)
        hojas.append(dict(archivo=f"hoja{n // POR_HOJA + 1}.jpg", cuadros=[dict(n=n + k + 1, segundo=t, escuche=x) for k, (t, x, _) in enumerate(cuadros[n:n + POR_HOJA])]))
    return hojas


def _escucha(cuenta, ruta):
    wav = cuenta.dir / f"revisa-{time.time_ns()}.wav"
    try:
        r = subprocess.run([video.exe(), "-v", "error", "-y", "-t", "240", "-i", str(ruta), "-vn", "-ac", "1", "-ar", "16000", str(wav)], capture_output=True, timeout=240, creationflags=video.VENTANA)
        return oir.palabras(wav) if not r.returncode and wav.is_file() else []
    finally:
        wav.unlink(missing_ok=True)


def _de_quien(cuenta, palabras):
    """El video de Estudio que dice lo mismo, si hay uno."""
    suyas, mejor = {oir._llana(w) for w, _, _ in palabras if len(oir._llana(w)) > 3}, (0, None)
    with cuenta.db() as con:
        for p in con.execute("SELECT id,receta FROM posts WHERE receta LIKE '%\"oyo\"%'"):
            ex = json.loads(p["receta"]).get("externa") or {}
            otras = {oir._llana(w) for w in corrige.oyo(ex.get("plan") or dict(partes=[])).split() if len(oir._llana(w)) > 3}
            if len(otras) >= 6:
                mejor = max(mejor, (len(suyas & otras) / len(otras), p["id"]), key=lambda x: x[0])
    return mejor[1] if mejor[0] >= .55 else None


def publicados(cuenta):
    """Uno por vuelta: el último video que salió a Instagram y todavía no se compara."""
    d, a = kpis.leer(cuenta), instagram.acceso(cuenta)
    if not a or not oir.listo() or not (cuenta.dir / "claude" / "catalogo.json").is_file():
        return
    e = _estado(cuenta)
    m = next((m for m in sorted(d.get("medios", {}).values(), key=lambda m: m["publicado"]) if m["formato"] in ("reel", "video") and m["publicado"] > max(e["desde"], time.time() - DIAS * 86400) and m["id"] not in e["vistos"]), None)
    if not m:
        return
    _estado(cuenta, vistos=[*e["vistos"], m["id"]][-300:])
    ruta = None
    try:
        ruta = analisis._bajar(cuenta, a, m)
        ps = _escucha(cuenta, ruta) if ruta else []
        ts = oir.en_trozos(ps)
        if not ruta:
            return
        hablado = len(ps) >= 8 and dichos_sirve(ts)
        pid = _de_quien(cuenta, ps) if hablado else None
        with cuenta.db() as con:      # si salió desde Estudio, ya se sabe cuál es
            q = con.execute("SELECT id FROM posts WHERE ig_id=?", (m["id"],)).fetchone()
            pid = q["id"] if q else pid
            p = con.execute("SELECT receta FROM posts WHERE id=?", (pid,)).fetchone() if pid else None
        ex = json.loads(p["receta"]).get("externa") if p else None
        cambio = final.de_publicado(cuenta, pid, ex, ruta, muestras.medir(ruta)) if ex else None
        if not hablado and not cambio:
            return
        if not hablado:      # sin voz: cuadros parejos, para mirar la edición
            s = video.info(ruta)["segundos"]
            ts = [("", s * k / 16, s * (k + 1) / 16) for k in range(16)]
        casa = cuenta.dir / "claude" / "revisar" / f"ig{re.sub(r'[^0-9]', '', m['id'])}"
        hojas = _hojas(ruta, ts, casa)
        if cambio:      # la propuesta, para mirarlas lado a lado
            mio = max((d for d in (cuenta.listos / str(pid)).iterdir() if d.name.isdigit() and (d / "1.mp4").is_file()), key=lambda d: int(d.name), default=None)
            if mio:
                s = video.info(mio / "1.mp4")["segundos"]
                _hojas(mio / "1.mp4", [("", s * k / 8, s * (k + 1) / 8) for k in range(8)], casa / "propuesta")
        (casa / "ficha.json").write_text(json.dumps(dict(id=casa.name, publicado=time.strftime("%Y-%m-%d", time.localtime(m["publicado"])), propuesta=pid, cambios={k: v for k, v in (cambio or {}).items() if k not in ("clave", "fecha")}, hojas=hojas), ensure_ascii=False, indent=1), "utf-8")
    except Exception as x:
        print(f"[{cuenta.id}] revisar {m['id']}: {type(x).__name__} {x}")
    finally:
        if ruta:
            ruta.unlink(missing_ok=True)


def dichos_sirve(ts):
    from . import dichos
    return bool(dichos.frases([(t.replace("*", ""), a, b) for t, a, b in ts]))


def recibir(cuenta):
    """claude/leido.json: {"<id>": {"captions": {"<n>": "lo que se lee en ese cuadro"}, "edicion": ["lo que cambió"]}}"""
    r = cuenta.dir / "claude" / "leido.json"
    if not r.is_file():
        return
    try:
        d = json.loads(r.read_text("utf-8"))
    except (OSError, ValueError):
        if time.time() - r.stat().st_mtime < 120:      # quizás todavía se está copiando
            return
        d = {}
    for id_, leido in d.items() if isinstance(d, dict) else ():
        casa = cuenta.dir / "claude" / "revisar" / id_
        if not re.fullmatch(r"ig\d+", id_) or not isinstance(leido, dict) or not (casa / "ficha.json").is_file():
            continue
        ficha = json.loads((casa / "ficha.json").read_text("utf-8"))
        cs, notas = [c for h in ficha["hojas"] for c in h["cuadros"] if c["escuche"]], leido.get("edicion")
        if ficha.get("propuesta") and isinstance(notas, list):
            final.con_notas(cuenta, ficha["propuesta"], notas)
        leido = leido.get("captions") if isinstance(leido.get("captions"), dict) else {}
        pares = [(c["escuche"], str(leido[str(c["n"])])[:200]) for c in cs if str(leido.get(str(c["n"]), "")).strip()]
        n = corrige.comparar(cuenta, id_, " ".join(x for x, _ in pares), " ".join(y for k, (_, y) in enumerate(pares) if not k or y != pares[k - 1][1]), "Instagram") if pares else 0
        print(f"[{cuenta.id}] {id_}: comparé {len(pares)} textos, {n} correcciones")
        shutil.rmtree(casa, ignore_errors=True)
    r.unlink(missing_ok=True)
