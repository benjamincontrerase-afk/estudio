"""Edición: revelado suave y honesto (luz, color, nitidez, recorte). No inventa ni borra nada de la foto."""
import json
import re
import subprocess
import uuid

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import carpetas, color, estilo, muestras, ritmo, variar, video, voz

FPS = 30
FUENTES = ["C:/Windows/Fonts/seguisb.ttf", "C:/Windows/Fonts/arialbd.ttf", "/System/Library/Fonts/Helvetica.ttc",
           "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]


def abrir(ruta):
    with Image.open(ruta) as i:
        return np.asarray(color.normal(i))


def revelar(img, ajustes, luz=True):
    """Niveles por percentiles, medios tonos hacia el centro, algo de color y enfoque."""
    out = img
    if luz:
        lab = cv2.cvtColor(img, cv2.COLOR_RGB2LAB)
        l_ = lab[..., 0]
        bajo, alto = np.percentile(l_[::4, ::4], (.5, 99.5))
        fuerza = float(ajustes.get("contraste", .6))
        bajo, alto = bajo * fuerza, 255 - (255 - alto) * fuerza
        x = np.clip((np.arange(256) - bajo) / max(alto - bajo, 60), 0, 1)
        medio = float(np.clip(x[int(np.median(l_[::4, ::4]))], .05, .95))
        gamma = float(np.clip(np.log(.46) / np.log(medio), .75, 1.2))
        lab[..., 0] = cv2.LUT(l_, (255 * x ** gamma).astype(np.uint8))
        s = float(ajustes.get("color", 1.08))
        lab[..., 1:] = cv2.LUT(lab[..., 1:], np.clip((np.arange(256) - 128) * s + 128, 0, 255).astype(np.uint8))
        out = cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)
    e = float(ajustes.get("nitidez", .45))
    return cv2.addWeighted(out, 1 + e, cv2.GaussianBlur(out, (0, 0), 1.6), -e, 0)


def recortar(img, fx, fy, ancho, alto):
    """Recorta a la proporción pedida dejando el punto de foco dentro del cuadro."""
    h, w = img.shape[:2]
    prop = ancho / alto
    cw, ch = (int(h * prop), h) if w / h > prop else (w, int(w / prop))
    x = int(np.clip(fx * w - cw / 2, 0, w - cw))
    y = int(np.clip(fy * h - ch / 2, 0, h - ch))
    trozo = img[y:y + ch, x:x + cw]
    return cv2.resize(trozo, (ancho, alto), interpolation=cv2.INTER_AREA if cw > ancho else cv2.INTER_CUBIC)


def vertical(img, fx, fy):
    """9:16. Las verticales llenan el cuadro; las horizontales van enteras sobre su propio fondo desenfocado."""
    h, w = img.shape[:2]
    if h / w >= 1.25:
        return recortar(img, fx, fy, 1080, 1920)
    fondo = cv2.GaussianBlur(recortar(img, fx, fy, 270, 480), (0, 0), 14)
    fondo = cv2.convertScaleAbs(cv2.resize(fondo, (1080, 1920)), alpha=.62)
    alto = min(1350, max(int(1080 * h / w), 1080))
    y = (1920 - alto) // 2
    fondo[y:y + alto] = recortar(img, fx, fy, 1080, alto)
    return fondo


def _texto(texto):
    """Capa RGBA con el gancho, dentro de la zona que Instagram no tapa."""
    capa = Image.new("RGBA", (1080, 1920))
    d = ImageDraw.Draw(capa)
    ruta = next((f for f in FUENTES if _existe(f)), None)
    fuente = ImageFont.truetype(ruta, 68) if ruta else ImageFont.load_default(68)
    lineas, actual = [], ""
    for p in texto.split():
        if actual and d.textlength(f"{actual} {p}", font=fuente) > 860:
            lineas.append(actual)
            actual = p
        else:
            actual = f"{actual} {p}".strip()
    lineas.append(actual)
    y = 300
    for linea in lineas[:4]:
        d.text((90, y), linea, font=fuente, fill="white", stroke_width=5, stroke_fill=(0, 0, 0, 190))
        y += 86
    return capa


def _existe(r):
    from pathlib import Path
    return Path(r).is_file()


def _ffmpeg(args, **kw):
    r = subprocess.run([video.exe(), "-v", "error", "-y", *args], capture_output=True, timeout=900, creationflags=video.VENTANA, **kw)
    if r.returncode:
        raise RuntimeError(r.stderr.decode(errors="replace")[-300:])


SALIDA_VIDEO = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
                "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-movflags", "+faststart"]


def reel_de_fotos(fotos, destino, gancho, segundos=2.2, union="fundido", movimiento="acercar"):
    """fotos: lista de (imagen, foco_x, foco_y). Movimiento lento sobre el foco."""
    n, cruce = int(segundos * FPS), 9 if union == "fundido" else 0
    lee = max(n, int(2.2 * FPS))       # el texto queda lo suficiente para leerlo aunque el ritmo sea rápido
    total = n * len(fotos)
    capa = None
    if gancho:
        a = np.asarray(_texto(gancho))
        capa = (a[..., :3].copy(), cv2.merge([a[..., 3]] * 3))
    programa = video.exe()
    log = open(destino.with_suffix(".log"), "w+b")
    p = subprocess.Popen(
        [programa, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "1080x1920", "-r", str(FPS), "-i", "-",
         "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{total / FPS:.3f}", *SALIDA_VIDEO, str(destino)],
        stdin=subprocess.PIPE, stderr=log, creationflags=video.VENTANA)

    def cuadro(i, k):
        img, fx, fy = fotos[i]
        avance = k / (n + cruce)
        z = {"quieto": 1.0, "alejar": 1.07 - .07 * avance}.get(movimiento, 1.0 + .07 * avance)
        m = np.float32([[z, 0, (1 - z) * fx * 1080], [0, z, (1 - z) * fy * 1920]])
        return cv2.warpAffine(img, m, (1080, 1920), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    try:
        for t in range(total):
            i, k = divmod(t, n)
            f = cuadro(i, k)
            if i and k < cruce:
                f = cv2.addWeighted(f, k / cruce, cuadro(i - 1, n + k), 1 - k / cruce, 0)
            if capa and t < lee:
                color, alfa = capa
                f = cv2.add(cv2.multiply(f, cv2.bitwise_not(alfa), scale=1 / 255), cv2.multiply(color, alfa, scale=1 / 255))
            p.stdin.write(f.tobytes())
        p.stdin.close()
        codigo = p.wait(timeout=900)
    except BrokenPipeError:
        codigo = p.wait()
    finally:
        if p.poll() is None:
            p.kill()
        log.seek(0)
        error = log.read().decode(errors="replace")[-300:]
        log.close()
        destino.with_suffix(".log").unlink()
    if codigo:
        raise RuntimeError(error or "ffmpeg falló")


def intenso(img):
    """Un paso más de contraste y color."""
    x = np.arange(256) / 255
    lab = cv2.cvtColor(img, cv2.COLOR_RGB2LAB)
    lab[..., 0] = cv2.LUT(lab[..., 0], (255 * (.75 * x + .25 * x * x * (3 - 2 * x))).round().astype(np.uint8))
    lab[..., 1:] = cv2.LUT(lab[..., 1:], np.clip((np.arange(256) - 128) * 1.18 + 128, 0, 255).astype(np.uint8))
    return cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)


def tabla_de_color(origen, datos, meta, fuerte, destino):
    """El mismo revelado de las fotos, convertido en una tabla que ffmpeg aplica a todo el video por igual."""
    e = np.linspace(0, 255, 33).round().astype(np.uint8)
    b, g, r = np.meshgrid(e, e, e, indexing="ij")
    malla = np.stack([r, g, b], -1).reshape(33 * 33, 33, 3)
    if meta:
        fps = max(.1, min(1, 12 / datos["segundos"]))
        malla = estilo.aplicar(malla, meta, m=estilo.medir(np.concatenate(list(muestras.cuadros(origen, fps, 200, previo=video.a_normal(datos))))))
    if fuerte:
        malla = intenso(malla)
    destino.write_text("LUT_3D_SIZE 33\n" + "\n".join("%.4f %.4f %.4f" % tuple(x) for x in malla.reshape(-1, 3) / 255) + "\n", "ascii")


def tramos(origen, largo, toma, total):
    """[(inicio, segundos)]: los trozos más nítidos y estables. El mejor va primero y el resto en orden."""
    total = min(total, largo)
    n = 1 if not toma else max(1, min(10, int(total / toma)))
    dura = total if n == 1 else toma
    if largo <= dura + .5:
        return [(0., dura)]
    fps = 4
    g = [cv2.cvtColor(x, cv2.COLOR_RGB2GRAY) for x in muestras.cuadros(origen, fps, 192, segundos=180)]
    nitidez = np.log1p([cv2.Laplacian(x, cv2.CV_64F).var() for x in g])
    chicas = [np.float32(cv2.resize(x, (64, 64), interpolation=cv2.INTER_AREA)) for x in g]
    salto = np.array([0, *(min(12, float(np.hypot(*cv2.phaseCorrelate(a, b)[0]))) for a, b in zip(chicas, chicas[1:]))])
    nota = nitidez - .25 * salto
    w = max(1, int(dura * fps))
    if len(nota) <= w:
        return [(0., dura)]
    media = np.convolve(nota, np.ones(w) / w, "valid")
    elegidos = []
    for k in np.argsort(-media, kind="stable"):
        if k / fps + dura <= largo - .05 and all(abs(k - e) >= w for e in elegidos):
            elegidos.append(int(k))
            if len(elegidos) == n:
                break
    elegidos = elegidos[:1] + sorted(elegidos[1:]) if elegidos else [0]
    return [(k / fps, dura) for k in elegidos]


def _look(origen, datos, meta, fuerte, lut):
    """Encuadre 9:16, color normal y tu estilo, listo para cualquier clip."""
    f = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1" + video.a_normal(datos)
    if meta or fuerte:
        tabla_de_color(origen, datos, meta, fuerte, lut)
        f += f",lut3d=file={lut.name}"       # nombre relativo: las rutas de Windows rompen los filtros
    return f


COLOR = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]


def sin_pausas(origen, destino, corte=.45, maximo=90, meta=None, fuerte=False, acercar=True, golpes=None, parte=0., cortes=None):
    """Video hablado: quita las pausas sin cortar frases y empareja el volumen. Devuelve los segundos que quedaron fuera."""
    datos = video.info(origen)
    todas = voz.frases(voz.sonido(origen), corte) if datos["audio"] else [(0., datos["segundos"])]
    # Bordes en cuadros exactos (1/30 s): imagen y sonido se cortan en el mismo punto y nunca se desfasan.
    trozos = [(round(a * FPS), round(min(b, datos["segundos"]) * FPS)) for a, b in voz.recortar(todas, maximo)]
    if golpes is not None:      # el final de cada frase se mueve dentro de la pausa hasta el golpe más cercano
        trozos = ritmo.calzar_voz(trozos, golpes, int(datos["segundos"] * FPS), parte, FPS)
    if cortes is not None:
        suma = np.cumsum([b - a for a, b in trozos]) / FPS + parte
        cortes += [float(s) for s in suma]
    fuera = sum(b - a for a, b in todas) - sum(b - a for a, b in trozos) / FPS
    dentro = "+".join(f"between(n,{a},{b - 1})" for a, b in trozos)
    lut = destino.parent / f"{destino.stem}.cube"
    filtro = f"[0:v:0]fps={FPS},select='{dentro}',setpts=N/{FPS}/TB,{_look(origen, datos, meta, fuerte, lut)}"
    if acercar and len(trozos) > 1:      # alterna el encuadre en cada corte: el salto se ve intencional
        n, cerca = 0, []
        for k, (a, b) in enumerate(trozos):
            if k % 2:
                cerca.append(f"between(n,{n},{n + b - a - 1})")
            n += b - a
        z = "if(" + "+".join(cerca) + ",1.1,1)"
        filtro += f",scale=w='trunc(1080*{z}/2)*2':h='trunc(1920*{z}/2)*2':eval=frame,crop=1080:1920:(iw-1080)/2:(ih-1920)*0.35"
    filtro += ",format=yuv420p[v]"
    if datos["audio"]:
        filtro += (f";[0:a:0]aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo,apad=pad_dur=1,asetnsamples={48000 // FPS},"
                   f"aselect='{dentro}',asetpts=N/SR/TB,loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[a]")
    else:
        filtro += ";anullsrc=r=48000:cl=stereo[a]"
    guion = destino.parent / f"{destino.stem}.txt"      # con muchas pausas el filtro no cabe en una línea de comandos de Windows
    guion.write_text(filtro, "ascii")
    try:
        _ffmpeg(["-i", str(origen.resolve()), "-filter_complex_script", guion.name, "-map", "[v]", "-map", "[a]", "-t",
                 f"{sum(b - a for a, b in trozos) / FPS:.3f}", *COLOR, *SALIDA_VIDEO[:4], "-crf", "17", *SALIDA_VIDEO[6:], destino.name], cwd=destino.parent)
    finally:
        guion.unlink(missing_ok=True)
        lut.unlink(missing_ok=True)
    return max(0, fuera)


def unir(partes, destino, gancho, union="corte", meta=None, fuerte=False):
    """partes: [(archivo, inicio, segundos, ya_editado)] en el orden en que se ven."""
    partes = [(o, a, max(1, round(d * FPS)) / FPS, x) for o, a, d, x in partes]      # cuadros exactos: los cortes no se corren
    carpeta, cruce = destino.parent, .25 if union == "fundido" and len(partes) > 1 and min(p[2] for p in partes) > .8 else 0
    datos, looks, luts, entradas, filtro = {}, {}, [], [], []
    try:
        for i, (origen, ini, dura, lista) in enumerate(partes):
            if origen not in datos:
                datos[origen] = video.info(origen)
                luts.append(carpeta / f"color{len(luts)}.cube")
                looks[origen] = "null" if lista else _look(origen, datos[origen], meta, fuerte, luts[-1])
            entradas += ["-ss", f"{ini:.3f}", "-t", f"{dura + .2:.3f}", "-i", str(origen.resolve())]
            filtro.append(f"[{i}:v:0]{looks[origen]},fps={FPS},tpad=stop_mode=clone:stop_duration=1,trim=end_frame={round(dura * FPS)},setpts=N/{FPS}/TB,settb=AVTB,format=yuv420p[v{i}]")
            sonido = f"[{i}:a:0]" if datos[origen]["audio"] else "anullsrc=r=48000:cl=stereo,"
            filtro.append(f"{sonido}aresample=48000:async=1,aformat=channel_layouts=stereo,apad,atrim=0:{dura:.3f},asetpts=PTS-STARTPTS"
                          + (f",afade=t=in:d=0.04,afade=t=out:st={dura - .04:.3f}:d=0.04" if len(partes) > 1 else "") + f"[a{i}]")
        if len(partes) == 1:
            v, a = "v0", "a0"
        elif cruce:
            v, a, t = "v0", "a0", 0
            for i in range(1, len(partes)):
                t += partes[i - 1][2] - cruce
                filtro.append(f"[{v}][v{i}]xfade=duration={cruce}:offset={t:.3f}[x{i}]")
                filtro.append(f"[{a}][a{i}]acrossfade=d={cruce}[y{i}]")
                v, a = f"x{i}", f"y{i}"
        else:
            filtro.append("".join(f"[v{i}][a{i}]" for i in range(len(partes))) + f"concat=n={len(partes)}:v=1:a=1[vv][aa]")
            v, a = "vv", "aa"
        capa = carpeta / "gancho.png"
        luts.append(capa)
        if gancho:
            _texto(gancho).save(capa)
            entradas += ["-i", capa.name]
            filtro.append(f"[{v}][{len(partes)}:v]overlay=enable='lt(t,2.5)'[vg]")
            v = "vg"
        _ffmpeg([*entradas, "-filter_complex", ";".join(filtro), "-map", f"[{v}]", "-map", f"[{a}]", "-shortest", *COLOR, *SALIDA_VIDEO,
                 destino.name], cwd=carpeta)
    finally:
        for x in luts:
            x.unlink(missing_ok=True)


def reel_de_video(clips, destino, gancho, toma=None, total=15, union="corte", meta=None, fuerte=False, hablado=None, golpes=None):
    """clips: archivos en orden. hablado: ajustes para quitar pausas, o None si el video es visual. Devuelve un aviso o ''."""
    temporales, aviso, cortes = [], "", []
    try:
        if hablado:
            partes, resto = [], hablado["maximo"]
            for i, origen in enumerate(clips):
                if resto < 2:
                    aviso = f"No cupieron {len(clips) - i} clips en {hablado['maximo']} segundos."
                    break
                tmp = destino.parent / f"voz{i}.mp4"
                temporales.append(tmp)
                fuera = sin_pausas(origen, tmp, hablado["corte"], resto, meta, fuerte, hablado["acercar"], golpes, sum(x[2] for x in partes), cortes)
                dura = video.info(tmp)["segundos"]
                resto -= dura
                partes.append((tmp, 0, dura, True))
                if fuera > 1:
                    aviso = f"El video es más largo: quedaron fuera los últimos {round(fuera)} segundos. Puedes elegir Duración completa."
                    break
        elif len(clips) == 1:
            partes = [(clips[0], a, d, False) for a, d in tramos(clips[0], video.info(clips[0])["segundos"], toma, total)]
        else:
            cada = toma or float(np.clip(total / len(clips), 2, 5))
            veces = max(1, round(total / cada / len(clips)))      # con cortes rápidos, varios momentos de cada clip
            partes = []
            for origen in clips:
                largo = video.info(origen)["segundos"]
                trozos = tramos(origen, largo, cada, cada * veces) if veces > 1 else tramos(origen, largo, None, min(cada, largo))
                partes += [(origen, a, d, False) for a, d in sorted(trozos)]
        if golpes is not None:
            if not hablado:
                if len(partes) == 1 and toma is None:      # una sola toma: la música igual marca cambios
                    partes = [(o, a, d, x) for o, a0, d0, x in partes for a, d in tramos(o, video.info(o)["segundos"], 2.2, d0)]
                partes = ritmo.calzar_visual(partes, golpes, video.info)
                cortes = [float(s) for s in np.cumsum([x[2] for x in partes])]
            union = "corte"      # un fundido borraría el golpe
            if len(cortes) > 1:
                aviso = f"{aviso} {ritmo.en_golpe(cortes[:-1], golpes)} de {len(cortes) - 1} cortes caen sobre la música.".strip()
        unir(partes, destino, gancho, "corte" if hablado else union, meta, fuerte)
    finally:
        for x in temporales:
            x.unlink(missing_ok=True)
    return aviso


VOLUMEN = dict(bajo=.16, medio=.32, alto=.7)


def reel_de_linea(cuenta, medios, linea, destino, gancho, meta, fuerte, golpes):
    por = {m["id"]: cuenta.originales / m["archivo"] for m in medios}
    linea = [t for t in linea if t["m"] in por]
    if not linea:
        raise ValueError("Esa edición ya no tiene clips")
    bordes = ritmo.calzar_linea([(t["a"], t["b"], t.get("libre", 0)) for t in linea], golpes) if golpes is not None else [(t["a"], t["b"]) for t in linea]
    unir([(por[t["m"]], a, b - a, False) for t, (a, b) in zip(linea, bordes)], destino, gancho, "corte", meta, fuerte)
    if golpes is None or len(bordes) < 2:
        return ""
    cortes = np.cumsum([b - a for a, b in bordes])[:-1]
    return f"{ritmo.en_golpe(cortes, golpes)} de {len(cortes)} cortes caen sobre la música."


def poner_musica(ruta, cancion, desde, volumen, habla):
    """Suma la canción desde ese segundo. Cuando ella habla, la música baja sola."""
    tmp, dura = ruta.with_name("conmusica.mp4"), video.info(ruta)["segundos"]
    m = f"[1:a]aformat=channel_layouts=stereo,volume={VOLUMEN[volumen]},afade=t=out:st={max(0, dura - .6):.2f}:d=0.6[m]"
    if habla:
        f = f"{m};[0:a]asplit[v][k];[m][k]sidechaincompress=threshold=0.03:ratio=5:attack=60:release=350[b];[v][b]amix=inputs=2:duration=first:normalize=0[s]"
    else:      # en un video visual el sonido propio queda de ambiente
        f = f"{m};[0:a]volume=0.45[v];[v][m]amix=inputs=2:duration=first:normalize=0[s]"
    try:
        _ffmpeg(["-i", str(ruta.resolve()), "-ss", f"{desde:.3f}", "-i", str(cancion.resolve()), "-filter_complex", f + ";[s]alimiter=limit=0.95[a]",
                 "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-t", f"{dura:.3f}", "-movflags", "+faststart", tmp.name], cwd=ruta.parent)
        tmp.replace(ruta)
    finally:
        tmp.unlink(missing_ok=True)


def a_mano(img, r):
    """Edición pensada para una foto: encuadre 4:5 y un revelado corto. No agrega ni borra nada.

    recorte [cx, cy, ancho] en partes de 0 a 1 · luz, en pasos de cámara · sombras y altas de -1 a 1 · contraste, color y nitidez, 0 es nada
    calido de -1 a 1 · suave quita ruido · orilla oscurece los bordes · foco [x, y, radio, luz] aclara una zona del recorte."""
    H, W = img.shape[:2]
    cx, cy, a = r.get("recorte") or (.5, .5, 1)
    w = min(W * min(1, max(.15, a)), W, H * .8)
    h = w * 1.25
    x, y = min(max(cx * W - w / 2, 0), W - w), min(max(cy * H - h / 2, 0), H - h)
    img = img[int(y):int(y + h), int(x):int(x + w)]
    ancho = 1440 if w >= 1300 else 1080
    img = cv2.resize(img, (ancho, ancho * 5 // 4), interpolation=cv2.INTER_AREA if w > ancho else cv2.INTER_LANCZOS4)
    if r.get("suave"):
        q = cv2.fastNlMeansDenoisingColored(img, None, 3, 7, 5, 15)
        img = cv2.addWeighted(q, min(1, r["suave"]), img, 1 - min(1, r["suave"]), 0)
    f = img.astype(np.float32) / 255
    lin = np.power(f, 2.2) * 2 ** r.get("luz", 0)
    if r.get("foco"):
        fx, fy, radio, luz = r["foco"]
        yy, xx = np.mgrid[0:img.shape[0], 0:img.shape[1]]
        d = np.hypot((xx / img.shape[1] - fx), (yy / img.shape[0] - fy) * 1.25) / radio
        lin *= (2 ** (luz * np.exp(-d * d)))[..., None].astype(np.float32)
    t = r.get("calido", 0)
    lin *= np.array([1 + .13 * t, 1 + .02 * t, 1 - .13 * t], np.float32)
    lin = np.where(lin > .8, .8 + .2 * np.tanh((lin - .8) / .2), lin)      # las luces no se queman de golpe
    f = np.power(np.clip(lin, 0, 1), 1 / 2.2)
    lab = cv2.cvtColor(f, cv2.COLOR_RGB2LAB)
    l_ = lab[..., 0] / 100
    base = cv2.GaussianBlur(l_, (0, 0), ancho / 45)
    l_ = l_ + r.get("sombras", 0) * .45 * np.clip(1 - base * 2, 0, 1) ** 1.3 * (.25 + l_) + r.get("altas", 0) * .35 * np.clip(base * 2 - 1, 0, 1) * l_
    c = r.get("contraste", 0)
    l_ = np.clip(l_, 0, 1)
    l_ = l_ * (1 - c) + c * (l_ * l_ * (3 - 2 * l_))
    n = r.get("nitidez", 0)
    if n:
        l_ = l_ + n * (l_ - cv2.GaussianBlur(l_, (0, 0), 1.1)) + n * .35 * (l_ - cv2.GaussianBlur(l_, (0, 0), ancho / 60))
    if r.get("orilla"):
        yy, xx = np.mgrid[0:img.shape[0], 0:img.shape[1]]
        d = np.hypot(xx / img.shape[1] - .5, yy / img.shape[0] - .5) / .707
        l_ = l_ * (1 - r["orilla"] * np.clip(d - .35, 0, 1) ** 1.6)
    lab[..., 0] = np.clip(l_, 0, 1) * 100
    croma = np.hypot(lab[..., 1], lab[..., 2])
    lab[..., 1:] *= (1 + r.get("color", 0) * np.clip(1.25 - croma / 90, .1, 1))[..., None]      # lo que ya tiene mucho color sube menos
    return (np.clip(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB), 0, 1) * 255 + .5).astype(np.uint8)


def texto_en_foto(cuenta, img, t, y=.8, grande=False, tinta=None):
    """Una frase corta sobre la foto, con las letras de la cuenta. *Así* sale destacado, igual que en los videos. tinta: (color, color destacado) sobre un papel claro, sin sombra."""
    from . import gustos      # aquí para no cruzar las importaciones
    H, W = img.shape[:2]
    (fb, _), (fa, _) = gustos.archivos(cuenta)
    de = lambda a, px: ImageFont.truetype(str(gustos.ruta_letra(cuenta, a) / a), px)
    trozos = []      # (palabra, destacada, pegada a la anterior)
    for i, x in enumerate(t.split("*")):
        for j, w in enumerate(x.split()):
            trozos.append((w, bool(i % 2), bool(trozos) and j == 0 and bool(re.match(r"[^\w\s¿¡(]", x))))
    px = tope = round(W * (.082 if grande else .068))
    while True:
        base, ac = de(fb, px), de(fa, round(px * 1.12))
        esp, filas, largo = base.getlength(" "), [[]], 0
        for w, d, junto in trozos:
            n = (ac if d else base).getlength(w)
            if filas[-1] and not junto and largo + esp + n > W * .84:
                filas.append([])
                largo = 0
            hueco = esp if filas[-1] and not junto else 0
            filas[-1].append((w, d, n, hueco))
            largo += n + hueco
        if len(filas) > 1 and len(filas[-1]) == 1 and px > tope * .8:      # una palabra sola abajo se ve mal: un poco más chico y cabe
            px = round(px * .95)
            continue
        if len(filas) <= 3 and max(n for f in filas for _, _, n, _ in f) <= W * .9 or px < 30:
            break
        px = round(px * .92)
    alto = round(px * 1.18)
    arriba = min(max(round(H * y - alto * len(filas) / 2), round(H * .05)), round(H * .95) - alto * len(filas))
    capa, sombra = Image.new("RGBA", (W, H)), Image.new("L", (W, H))
    p, q = ImageDraw.Draw(capa), ImageDraw.Draw(sombra)
    for k, f in enumerate(filas):
        x, linea = (W - sum(n + h for _, _, n, h in f)) / 2, arriba + alto * k + round(px * .92)
        for w, d, n, h in f:
            letra = ac if d else base
            x += h
            q.text((x, linea), w, font=letra, fill=255, anchor="ls", stroke_width=max(2, px // 14))
            p.text((x, linea), w, font=letra, fill=(tinta or ("#ffffff", "#ffeebe"))[d], anchor="ls")
            x += n
    if tinta:
        return np.asarray(Image.alpha_composite(Image.fromarray(img).convert("RGBA"), capa).convert("RGB"))
    s = np.asarray(sombra, np.float32) / 255
    oscuro = np.clip(cv2.GaussianBlur(s, (0, 0), px * .35) * .75 + cv2.GaussianBlur(s, (0, 0), px * .08) * .45, 0, .82)[..., None]
    f = Image.fromarray((img * (1 - oscuro)).astype(np.uint8)).convert("RGBA")
    return np.asarray(Image.alpha_composite(f, capa).convert("RGB"))


def renderizar(cuenta, post_id):
    """Crea los archivos finales de un post en listos/<post>/<version>/ y devuelve sus nombres."""
    with cuenta.db() as con:
        post = con.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()
        medios = con.execute("SELECT m.* FROM post_medios x JOIN medios m ON m.id=x.medio_id WHERE x.post_id=?"
                             " ORDER BY x.orden", (post_id,)).fetchall()
    carpeta = cuenta.listos / str(post_id) / str(post["version"])
    carpeta.mkdir(parents=True, exist_ok=True)
    aviso = ""
    ajustes, (suyo, meta) = cuenta.perfil.get("edicion", {}), carpetas.estilos(cuenta, post["carpeta"])
    receta = json.loads(post["receta"] or "{}")
    if receta.get("externa"):
        from . import propuestas      # aquí para no cruzar las importaciones
        return propuestas.renderizar(cuenta, post, carpeta / "1.mp4")
    if post["formato"] == "historia" and (receta.get("pensado") or {}).get("historia"):
        from . import historias      # aquí para no cruzar las importaciones
        historias.armar(cuenta, post, receta["pensado"]["historia"], carpeta)
        return ""
    fuerte = receta.get("color") == "intenso"
    modo = post["edicion"] or ("perfil" if meta else "suave")

    def editar(m):
        img = _editar(m)
        return intenso(img) if fuerte and modo != "original" else img

    def _editar(m):
        img = abrir(cuenta.originales / m["archivo"])
        if modo == "original":
            return img
        if modo == "perfil" and meta:
            img = estilo.aplicar(img, meta)
            return revelar(img, dict(contraste=0, color=1, nitidez=ajustes.get("nitidez", .45)), luz=False)
        return revelar(img, ajustes)

    if post["formato"] == "reel" and medios[0]["tipo"] == "video":
        paso, toma = receta.get("ritmo", "base"), suyo and suyo["toma"]
        if toma:
            toma = max(.7, toma * {"rapido": .65, "lento": 1.5}.get(paso, 1))
        elif paso in ("cortes", "rapido"):
            toma = 2.2
        total = (suyo["segundos"] if suyo else 15 if len(medios) == 1 else min(30, 3 * len(medios))) * (.55 if receta.get("duracion") == "corta" else 1)
        look = None if modo == "original" else suyo["color"] if suyo else meta
        hablado = None
        if variar.grupo("reel", "video", medios[0]["habla"], receta) == "habla":
            hablado = dict(corte=.3 if paso == "rapido" else .45, maximo={"corta": 45, "completa": 600}.get(receta.get("duracion"), 90),
                           acercar=receta.get("movimiento") != "plano")
        cancion = ritmo.leer(cuenta, receta["musica"]) if receta.get("musica") else None
        golpes, empieza = None, 0
        if cancion:
            empieza, golpes = ritmo.desde(cancion, receta.get("desde", "inicio"))
        if receta.get("linea"):      # edición pensada tramo a tramo
            hablado = any(m["habla"] for m in medios)
            aviso = reel_de_linea(cuenta, medios, receta["linea"], carpeta / "1.mp4", post["gancho"], look, fuerte and modo != "original", golpes)
        else:
            aviso = reel_de_video([cuenta.originales / m["archivo"] for m in medios], carpeta / "1.mp4", post["gancho"], toma, max(total, 5),
                              receta.get("union") or (suyo or {}).get("union") or "corte", look, fuerte and modo != "original", hablado, golpes)
        if cancion and receta.get("vol", "medio") != "solo":
            poner_musica(carpeta / "1.mp4", ritmo.archivo(cuenta, cancion["id"]), empieza, receta.get("vol", "medio"), bool(hablado))
    elif post["formato"] == "reel":
        fotos = [(vertical(editar(m), m["foco_x"], m["foco_y"]), .5, .5) for m in medios]
        toma = (suyo and suyo["toma"] or 2.2) * {"rapido": .65, "lento": 1.5}.get(receta.get("ritmo"), 1)
        reel_de_fotos(fotos, carpeta / "1.mp4", post["gancho"], max(.7, toma),
                      receta.get("union") or (suyo["union"] if suyo and not suyo["una_toma"] else "fundido"), receta.get("movimiento", "acercar"))
    elif post["formato"] == "historia" and medios[0]["tipo"] == "video":
        reel_de_video([cuenta.originales / medios[0]["archivo"]], carpeta / "1.mp4", "", None, 15, meta=None if modo == "original" else meta)
    else:
        for i, m in enumerate(medios, 1):
            propia = (receta.get("pensado") or {}).get("fotos", {}).get(m["sha"])
            img = editar(m) if modo == "original" or not propia or post["formato"] == "historia" else a_mano(abrir(cuenta.originales / m["archivo"]), propia)
            img = img if propia and modo != "original" and post["formato"] != "historia" else vertical(img, m["foco_x"], m["foco_y"]) if post["formato"] == "historia" \
                else recortar(img, m["foco_x"], m["foco_y"], 1080, 1350)
            if letrero := (receta.get("pensado") or {}).get("textos", {}).get(m["sha"]):
                img = texto_en_foto(cuenta, img, letrero[0], letrero[1], i == 1 and len(medios) > 1)
            Image.fromarray(img).save(carpeta / f"{i}.jpg", quality=95, subsampling=0)  # JPEG sin EXIF ni GPS
    return aviso


def liviana(cuenta, ruta):
    """Una copia chica de una foto ya editada, o el primer cuadro de un video, para mirar sin esperar."""
    origen = (cuenta.listos / ruta).resolve()
    if cuenta.listos.resolve() not in origen.parents or origen.suffix not in (".jpg", ".mp4") or not origen.is_file():
        raise KeyError(ruta)
    carpeta = cuenta.dir / "livianas"
    final = carpeta / (str(origen.relative_to(cuenta.listos.resolve())).replace("\\", "-").replace("/", "-") + ".jpg")
    if final.is_file() and final.stat().st_mtime >= origen.stat().st_mtime:
        return final
    carpeta.mkdir(exist_ok=True)
    tmp = carpeta / f"{uuid.uuid4().hex}.tmp.jpg"
    try:
        if origen.suffix == ".mp4":
            subprocess.run([video.exe(), "-y", "-v", "error", "-i", str(origen), "-frames:v", "1", "-vf", "scale=720:-2", "-q:v", "4", str(tmp)],
                           check=True, capture_output=True, timeout=60, creationflags=video.VENTANA)
        else:
            with Image.open(origen) as i:
                i.draft("RGB", (900, 1600))
                i.thumbnail((900, 1600))
                i.convert("RGB").save(tmp, quality=80, icc_profile=i.info.get("icc_profile"))
        try:
            tmp.replace(final)
        except OSError:      # Windows: otro pedido la está leyendo, ya sirve
            if not final.is_file():
                raise
    except (OSError, subprocess.SubprocessError) as e:
        print(f"[{cuenta.id}] vista liviana de {ruta}: {e}")
        raise KeyError(ruta)
    finally:
        tmp.unlink(missing_ok=True)
    _podar(carpeta)
    return final


def _podar(carpeta, tope=800):
    """Deja las últimas. Varias se hacen a la vez: una puede desaparecer mientras se miran."""
    try:
        xs = [(f.stat().st_mtime, f) for f in carpeta.glob("*.jpg") if not f.name.endswith(".tmp.jpg")]
        for _, f in sorted(xs, key=lambda x: x[0])[:-tope]:
            f.unlink(missing_ok=True)
    except OSError:
        pass


def archivos(cuenta, post):
    carpeta = cuenta.listos / str(post["id"]) / str(post["version"])
    if post["render"] != "listo" or not carpeta.is_dir():
        return []
    return [f"{post['id']}/{post['version']}/{f.name}"
            for f in sorted((x for x in carpeta.iterdir() if x.stem.isdigit()), key=lambda f: int(f.stem)) if f.suffix in (".jpg", ".mp4")]
