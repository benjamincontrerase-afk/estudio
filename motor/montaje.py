"""Convierte un plan de edición en video. Primero liviano, para decidir; con el visto bueno, en alta y con proyecto de CapCut.

plan: dict(partes=[dict(titulo, guion, cortes=[dict(s=sha, a=segundo, d=peso, v=velocidad, z=[zoom,x,y], mudo)], rotulo=[líneas], alto)], musica=dict(id,desde,vol))
Todo se calcula desde el plan: si cambia la voz, el guion o la canción, los cortes se vuelven a repartir solos.
"""
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np

from . import edicion, gustos, ritmo, video

FPS = 30
LETRAS = Path(__file__).parent / "letras"
PASO = {}      # (cuenta, post) -> lo que está haciendo ahora


def avanza(clave, texto, va=0, de=0):
    """Anota el avance. Con va y de se calcula cuánto falta según lo que ha tardado."""
    x, ya = PASO.get(clave) or {}, time.time()
    ini = x["ini"] if x.get("de") == de and x.get("va", 0) <= va else ya
    PASO[clave] = dict(t=texto, va=va, de=de, ini=ini, total=(ya - ini) / va * de if va >= 2 else None)


def paso(clave):
    x = PASO.get(clave)
    if not x:
        return None
    if not x["total"] or x["total"] < 3:
        return dict(t=x["t"], va=x["va"], de=x["de"], falta=None)
    lleva = time.time() - x["ini"]      # avanza también dentro de un tramo largo
    return dict(t=x["t"], va=round(min(.97, max(lleva / x["total"], x["va"] / x["de"])) * x["de"], 1), de=x["de"], falta=max(5, round((x["total"] - lleva) / 5) * 5))


VOZ_POR_SEGUNDO = 2.55      # palabras: para calcular cuánto dura una parte antes de grabarla


def _corre(args, cwd=None, espera=1800):
    r = subprocess.run([video.exe(), "-hide_banner", "-v", "error", "-y", *map(str, args)], cwd=cwd, capture_output=True, timeout=espera, creationflags=video.VENTANA)
    if r.returncode:
        raise ValueError("ffmpeg: " + r.stderr.decode(errors="replace")[-300:])


def medidas(ruta):
    """(ancho, alto) como se ve, con el giro aplicado."""
    t = subprocess.run([video.exe(), "-hide_banner", "-i", str(ruta)], capture_output=True, timeout=60, creationflags=video.VENTANA).stderr.decode(errors="replace")
    m = re.search(r"Video:.*?, (\d{2,5})x(\d{2,5})", t)
    if not m:
        return 0, 0
    w, h = int(m[1]), int(m[2])
    return (h, w) if re.search(r"rotation of -?(90|270)", t) else (w, h)


def limpio(guion):
    return re.sub(r"\s+", " ", guion.replace("*", "")).strip()


# ---------- voz ----------
def ruta_voz(cuenta, pid, n):
    return cuenta.listos / str(pid) / f"voz{n}.m4a"


def guardar_voz(cuenta, pid, n, origen):
    """Quita el silencio de los bordes, limpia y empareja el volumen. Devuelve los segundos."""
    destino = ruta_voz(cuenta, pid, n)
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(".tmp.m4a")
    borde = "silenceremove=start_periods=1:start_threshold=-42dB:start_silence=0.08"
    try:
        _corre(["-t", "180", "-i", origen, "-vn", "-ac", "1", "-af", f"highpass=f=80,{borde},areverse,{borde},areverse,afftdn=nr=8,acompressor=threshold=-20dB:ratio=2.5:attack=8:release=120,"
                "loudnorm=I=-16:TP=-1.5:LRA=9,aresample=48000", "-c:a", "aac", "-b:a", "160k", tmp], espera=180)
        s = _segundos(tmp)
        if s < .4:
            raise ValueError("No se escucha voz en esa grabación. Prueba más cerca del micrófono.")
        tmp.replace(destino)
        return s
    finally:
        tmp.unlink(missing_ok=True)


def _segundos(ruta):
    t = subprocess.run([video.exe(), "-hide_banner", "-i", str(ruta)], capture_output=True, timeout=60, creationflags=video.VENTANA).stderr.decode(errors="replace")
    d = re.search(r"Duration: (\d+):(\d+):([\d.]+)", t)
    return int(d[1]) * 3600 + int(d[2]) * 60 + float(d[3]) if d else 0


# ---------- tiempos ----------
def tiempos(plan, largos, voces, golpes=None):
    """[(parte, corte, inicio en el clip, velocidad, desde, cuadros)] y [(desde, cuadros, voz)] por parte. Cuadros exactos."""
    salen, partes, t = [], [], 0
    cerca = lambda s, menos, mas: next((g for _, g in sorted((abs(g - s), g) for g in golpes if s - menos <= g <= s + mas)), None) if golpes is not None and len(golpes) else None
    for i, p in enumerate(plan["partes"]):
        habla = voces.get(i) or 0
        dura = habla + .22 if habla else max(float(p.get("min", 0)), len(limpio(p.get("guion", "")).split()) / VOZ_POR_SEGUNDO + .3 if p.get("guion") else sum(c["d"] for c in p["cortes"]))
        g = cerca(t / FPS + dura, 0 if habla else .25, .35)      # la parte termina en un golpe, sin pisar la voz
        n = max(12, round((g - t / FPS if g else dura) * FPS))
        pesos = np.array([max(.1, float(c.get("d", 1))) for c in p["cortes"]])
        bordes = [t + round(x * n) for x in np.r_[0, np.cumsum(pesos) / pesos.sum()]]
        for k in range(1, len(bordes) - 1):
            g = cerca(bordes[k] / FPS, .22, .22)
            if g and bordes[k - 1] + 10 <= round(g * FPS) <= bordes[k + 1] - 10:
                bordes[k] = round(g * FPS)
        for c, a, b in zip(p["cortes"], bordes, bordes[1:]):
            q, v, largo = (b - a) / FPS, float(c.get("v") or 1), largos[c["s"]] - .05
            if q * v > largo:      # el clip no alcanza: se ve más lento antes que congelarse
                v = max(.35, largo / q)
            salen.append(dict(parte=i, c=c, ini=round(max(0, min(float(c["a"]), largo - q * v)), 3), v=round(v, 4), desde=a, n=b - a))
        partes.append(dict(desde=t, n=n, voz=habla))
        t += n
    return salen, partes, t


# ---------- texto ----------
def trozos(guion):
    """El guion en pedazos de 2 a 4 palabras, sin partir en las comas."""
    salen = []
    for frase in re.findall(r"[^,.;:!?…]+[,.;:!?…]*", re.sub(r"\s+", " ", guion).strip()):
        ps, hay = frase.split(), []
        for w in ps:
            if hay and (len(hay) >= 4 or len(" ".join(hay + [w])) > 24):
                salen.append(" ".join(hay))
                hay = []
            hay.append(w)
        if hay:
            if len(hay) == 1 and len(hay[0]) < 5 and salen and len(ps) > 1:
                salen[-1] += " " + hay[0]
            else:
                salen.append(" ".join(hay))
    return [x.strip().rstrip(".,;:") for x in salen if x.strip(" .,;:")]


def subtitulos(plan, partes):
    """[(texto, desde, hasta)] en segundos, repartidos según lo que demora decirlos."""
    salen = []
    for p, q in zip(plan["partes"], partes):
        ts = trozos(p.get("guion", ""))
        if not ts or p.get("sin_texto"):
            continue
        pesos = np.array([len(limpio(x)) + 3 for x in ts], float)
        dura = q["voz"] or q["n"] / FPS - .15
        b = q["desde"] / FPS + np.r_[0, np.cumsum(pesos) / pesos.sum()] * dura
        salen += [(x, float(a), float(c)) for x, a, c in zip(ts, b, b[1:])]
    return salen


def _hms(s):
    return f"{int(s // 3600)}:{int(s % 3600 // 60):02}:{s % 60:05.2f}"


def _ass(texto, grande, letra):
    """*así* sale en cursiva crema, como en sus videos."""
    limpia = lambda x: x.replace("\\", "").replace("{", "(").replace("}", ")")
    tam = (118, 142) if grande else (80, 97)
    sal = []
    for i, x in enumerate(re.split(r"\*", texto)):
        if x:
            sal.append((f"{{{letra[1]}\\fs{tam[1]}\\c&HBEEEFF&}}" if i % 2 else f"{{{letra[0]}\\fs{tam[0]}\\c&HFFFFFF&}}") + limpia(x))
    return "".join(sal)


def escribir_ass(plan, partes, ruta, letra):
    L = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 0", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
         "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
         "Style: S,Inter Display,76,&H00FFFFFF,&H00FFFFFF,&H78000000,&H00000000,1,0,0,0,100,100,-1,0,1,3,0,5,90,90,0,1", "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    linea = lambda a, b, y, x, g=False: L.append(f"Dialogue: 0,{_hms(a)},{_hms(b)},S,,0,0,0,,{{\\pos(540,{y})\\blur5}}{_ass(x, g, letra)}")
    for x, a, b in subtitulos(plan, partes):
        linea(a, b, 1330, x)
    for p, q in zip(plan["partes"], partes):
        if p.get("rotulo"):
            y = int(p.get("alto", 430))
            for i, x in enumerate(p["rotulo"]):
                linea(q["desde"] / FPS, min(q["desde"] / FPS + float(p.get("rotulo_dura", 2.6)), (q["desde"] + q["n"]) / FPS), y + i * 135, x, True)
    ruta.write_text("\n".join(L) + "\n", "utf-8")


# ---------- armar ----------
def preparar(cuenta, plan):
    """{sha: archivo} de los clips del plan, o un error claro."""
    shas = list(dict.fromkeys(c["s"] for p in plan["partes"] for c in p["cortes"]))
    with cuenta.db() as con:
        q = {r["sha"]: r["archivo"] for r in con.execute(f"SELECT sha,archivo FROM medios WHERE sha IN ({','.join('?' * len(shas))})", shas)}
    faltan = [s for s in shas if s not in q or not (cuenta.originales / q[s]).is_file()]
    if faltan:
        raise ValueError(f"Faltan {len(faltan)} de los {len(shas)} clips en el PC. Tráelos de nuevo desde Contenido.")
    return {s: cuenta.originales / a for s, a in q.items()}


def calcular(cuenta, pid, plan):
    rutas = preparar(cuenta, plan)
    datos = {s: video.info(r) for s, r in rutas.items()}
    voces = {i: _segundos(ruta_voz(cuenta, pid, i)) for i in range(len(plan["partes"])) if ruta_voz(cuenta, pid, i).is_file()}
    m, golpes, empieza = plan.get("musica") or {}, None, 0
    cancion = ritmo.leer(cuenta, m["id"]) if m.get("id") else None
    if cancion:
        empieza, golpes = ritmo.desde(cancion, m.get("desde", "inicio"))
    cortes, partes, total = tiempos(plan, {s: d["segundos"] for s, d in datos.items()}, voces, golpes)
    return dict(rutas=rutas, datos=datos, cancion=cancion, empieza=empieza, cortes=cortes, partes=partes, total=total, voces=voces)


VOLUMEN = dict(bajo=.12, medio=.22, alto=.42)


def armar(cuenta, pid, plan, destino, alta=False):
    """Deja el video en destino. Devuelve los tiempos usados."""
    x, W, H = calcular(cuenta, pid, plan), *((1080, 1920) if alta else (720, 1280))
    d = destino.parent / ("armando" + destino.stem)
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    anda = lambda t, va: avanza((cuenta.id, pid), t, va, round(len(x['cortes']) * (2.7 if alta else 1.6), 1))
    try:
        for i, q in enumerate(x["cortes"]):
            anda(f"{'En alta' if alta else 'Armando'}: corte {i + 1} de {len(x['cortes'])}", i)
            c, dato = q["c"], x["datos"][q["c"]["s"]]
            z, fx, fy = c.get("z") or (1, .5, .5)
            zw, zh = int(W * z / 2) * 2, int(H * z / 2) * 2
            chico = min(medidas(x["rutas"][c["s"]])) < 700
            f = (f"setpts=(PTS-STARTPTS)/{q['v']},fps={FPS},scale={zw}:{zh}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H}:(iw-{W})*{fx}:(ih-{H})*{fy},setsar=1"
                 + video.a_normal(dato) + (",unsharp=5:5:0.5" if chico else "") + ",eq=saturation=1.05,tpad=stop_mode=clone:stop_duration=1,format=yuv420p")
            _corre(["-ss", q["ini"], "-t", f"{q['n'] / FPS * q['v'] + .3:.3f}", "-i", x["rutas"][c["s"]].resolve(), "-map", "0:v:0", "-vf", f, "-frames:v", q["n"], "-an", *edicion.COLOR, "-c:v", "libx264",
                    "-preset", "veryfast", "-crf", "15" if alta else "20", "-r", FPS, d / f"v{i}.mp4"])
            s = q["n"] / FPS
            silencio = c.get("mudo") or not dato["audio"]
            ent = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono"] if silencio else ["-ss", q["ini"], "-t", f"{s * q['v'] + .2:.3f}", "-i", x["rutas"][c["s"]].resolve()]
            _corre([*ent, "-map", "0:a:0", "-af", (f"atempo={max(.5, min(2, q['v']))}," if q["v"] != 1 and not silencio else "") + f"aresample=48000,aformat=channel_layouts=mono,afade=t=in:d=0.03,apad,atrim=0:{s:.4f},"
                    f"afade=t=out:st={max(0, s - .05):.3f}:d=0.05", "-c:a", "pcm_s16le", d / f"a{i}.wav"])
        anda("Sumando voz, música y texto", len(x["cortes"]))
        for k in "va":
            (d / f"{k}.txt").write_text("".join(f"file '{k}{i}.{'mp4' if k == 'v' else 'wav'}'\n" for i in range(len(x["cortes"]))), "ascii")
        *letra, propias = gustos.elegidas(cuenta)
        escribir_ass(plan, x["partes"], d / "texto.ass", letra)
        shutil.copytree(LETRAS, d / "letras")
        for r in propias:
            shutil.copy(r, d / "letras")
        seg = x["total"] / FPS
        ent, fil, mez, n = ["-f", "concat", "-i", "v.txt", "-f", "concat", "-i", "a.txt"], ["[0:v]ass=texto.ass:fontsdir=letras,format=yuv420p[v]", "[1:a]highpass=f=90,volume=0.22,aformat=channel_layouts=stereo[amb]"], ["[amb]"], 2
        if x["voces"]:
            vs = []
            for i in x["voces"]:
                ent += ["-i", str(ruta_voz(cuenta, pid, i).resolve())]
                fil.append(f"[{n}:a]aresample=48000,adelay={round(x['partes'][i]['desde'] / FPS * 1000)}:all=1[z{i}]")
                vs.append(f"[z{i}]")
                n += 1
            fil.append("".join(vs) + f"amix=inputs={len(vs)}:duration=longest:normalize=0,apad,atrim=0:{seg:.3f},aformat=channel_layouts=stereo,asplit[voz][llave]")
            mez.append("[voz]")
        if x["cancion"]:
            ent += ["-stream_loop", "-1", "-ss", f"{x['empieza']:.3f}", "-i", str(ritmo.archivo(cuenta, x["cancion"]["id"]).resolve())]
            vol = VOLUMEN.get((plan.get("musica") or {}).get("vol"), .22) * (1.5 if x["voces"] else 2.4)
            fil.append(f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{seg:.3f},volume={vol:.2f},afade=t=out:st={max(0, seg - .8):.2f}:d=0.8[mus]")
            if x["voces"]:
                fil.append("[mus][llave]sidechaincompress=threshold=0.03:ratio=6:attack=50:release=380[mus2]")
            mez.append("[mus2]" if x["voces"] else "[mus]")
        elif x["voces"]:
            fil.append("[llave]anullsink")
        fil.append("".join(mez) + f"amix=inputs={len(mez)}:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]")
        _corre([*ent, "-filter_complex", ";".join(fil), "-map", "[v]", "-map", "[a]", "-t", f"{seg:.3f}", *edicion.COLOR, "-c:v", "libx264", "-preset", "medium" if alta else "veryfast", "-crf", "18" if alta else "25",
                *(["-maxrate", "14M", "-bufsize", "28M"] if alta else ["-maxrate", "3M", "-bufsize", "6M"]), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "sale.mp4"], cwd=d)
        destino.unlink(missing_ok=True)
        (d / "sale.mp4").replace(destino)
        return x
    finally:
        shutil.rmtree(d, ignore_errors=True)
        PASO.pop((cuenta.id, pid), None)
