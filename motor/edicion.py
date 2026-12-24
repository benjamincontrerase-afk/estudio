"""Edición: revelado suave y honesto (luz, color, nitidez, recorte). No inventa ni borra nada de la foto."""
import subprocess

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import color, estilo, video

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


def reel_de_fotos(fotos, destino, gancho, segundos=2.2):
    """fotos: lista de (imagen, foco_x, foco_y). Acercamiento lento hacia el ave y fundido corto."""
    n, cruce = int(segundos * FPS), 9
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
        z = 1.0 + .07 * (k / (n + cruce))
        m = np.float32([[z, 0, (1 - z) * fx * 1080], [0, z, (1 - z) * fy * 1920]])
        return cv2.warpAffine(img, m, (1080, 1920), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    try:
        for t in range(total):
            i, k = divmod(t, n)
            f = cuadro(i, k)
            if i and k < cruce:
                f = cv2.addWeighted(f, k / cruce, cuadro(i - 1, n + k), 1 - k / cruce, 0)
            if capa and t < n:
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


def reel_de_video(origen, destino, gancho, maximo=15):
    """Primeros segundos del video en 9:16. Elegir el mejor tramo es parte de la fase de reels."""
    filtro = "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1[v]"
    entradas = ["-i", str(origen), "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    capa = destino.with_suffix(".png")
    if gancho:
        _texto(gancho).save(capa)
        entradas += ["-i", str(capa)]
        filtro += ";[v][2:v]overlay=enable='lt(t,2.5)'[v2]"
    con_audio = video.info(origen)["audio"]
    try:
        _ffmpeg([*entradas, "-filter_complex", filtro, "-map", "[v2]" if gancho else "[v]",
                 "-map", "0:a:0" if con_audio else "1:a", "-t", str(maximo), "-shortest", *SALIDA_VIDEO, str(destino)])
    finally:
        capa.unlink(missing_ok=True)


def renderizar(cuenta, post_id):
    """Crea los archivos finales de un post en listos/<post>/<version>/ y devuelve sus nombres."""
    with cuenta.db() as con:
        post = con.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()
        medios = con.execute("SELECT m.* FROM post_medios x JOIN medios m ON m.id=x.medio_id WHERE x.post_id=?"
                             " ORDER BY x.orden", (post_id,)).fetchall()
    carpeta = cuenta.listos / str(post_id) / str(post["version"])
    carpeta.mkdir(parents=True, exist_ok=True)
    ajustes, meta = cuenta.perfil.get("edicion", {}), estilo.leer(cuenta)
    modo = post["edicion"] or ("perfil" if meta else "suave")

    def editar(m):
        img = abrir(cuenta.originales / m["archivo"])
        if modo == "original":
            return img
        if modo == "perfil" and meta:
            img = estilo.aplicar(img, meta)
            return revelar(img, dict(contraste=0, color=1, nitidez=ajustes.get("nitidez", .45)), luz=False)
        return revelar(img, ajustes)

    if post["formato"] == "reel" and medios[0]["tipo"] == "video":
        reel_de_video(cuenta.originales / medios[0]["archivo"], carpeta / "1.mp4", post["gancho"])
    elif post["formato"] == "reel":
        fotos = [(vertical(editar(m), m["foco_x"], m["foco_y"]), .5, .5) for m in medios]
        reel_de_fotos(fotos, carpeta / "1.mp4", post["gancho"])
    else:
        for i, m in enumerate(medios, 1):
            img = editar(m)
            img = vertical(img, m["foco_x"], m["foco_y"]) if post["formato"] == "historia" \
                else recortar(img, m["foco_x"], m["foco_y"], 1080, 1350)
            Image.fromarray(img).save(carpeta / f"{i}.jpg", quality=93, subsampling=0)  # JPEG sin EXIF ni GPS


def archivos(cuenta, post):
    carpeta = cuenta.listos / str(post["id"]) / str(post["version"])
    if post["render"] != "listo" or not carpeta.is_dir():
        return []
    return [f"{post['id']}/{post['version']}/{f.name}"
            for f in sorted(carpeta.iterdir(), key=lambda f: int(f.stem)) if f.suffix in (".jpg", ".mp4")]
