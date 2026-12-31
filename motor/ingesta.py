"""Lee la carpeta de entrada, evita repetidos y mide la calidad. Nunca borra ni cambia nada en la entrada."""
import hashlib
import io
import os
import re
import shutil
import time
from datetime import datetime

import cv2
import numpy as np
from PIL import Image

from . import color, lugar, subidas, video, voz

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

FOTOS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
VIDEOS = {".mp4", ".mov", ".m4v"}
RAFAGA = 10 * 60      # segundos: dentro de este lapso somos más estrictos con las parecidas
SALIDA = 3 * 3600     # más de 3 h sin fotos = otra salida
MIN_NITIDEZ = 25.0


def en_cola(cuenta):
    return sum(1 for r in cuenta.entrada.glob("subida-*") if r.suffix != ".parcial") if cuenta.entrada.is_dir() else 0


def revisar(cuenta, pausa=lambda: False):
    """Procesa lo nuevo. Devuelve cuántos archivos entraron. Con pausa() deja el resto para después."""
    if not cuenta.entrada.is_dir():
        return 0
    nuevos = 0
    for ruta in sorted(cuenta.entrada.rglob("*")):
        ext = ruta.suffix.lower()
        if ext not in FOTOS | VIDEOS or not ruta.is_file():
            continue
        if pausa():
            break
        st = ruta.stat()
        propia = ruta.name.startswith("subida-") and ruta.parent == cuenta.entrada
        if not propia and time.time() - st.st_mtime < 8:
            continue  # puede que aún se esté copiando
        with cuenta.db() as con:
            v = con.execute("SELECT tam, mtime FROM vistos WHERE ruta=?", (str(ruta),)).fetchone()
        if v and v["tam"] == st.st_size and v["mtime"] == st.st_mtime:
            continue
        destino = re.match(r"subida-(\w+)-c(\d+)-", ruta.name) if propia else None
        clave = destino[1] if destino else ""
        from . import carpetas      # aquí para no cruzar las importaciones
        if clave:
            subidas.marcar(cuenta, clave, "revisando")
        estado, sha = _agregar(cuenta, ruta, ext, int(destino[2]) if destino else 0, subidas.nombre_de(cuenta, clave),
                               carpetas.pide_visto(cuenta))
        nuevos += estado != "repetida"
        if clave:
            subidas.marcar(cuenta, clave, estado, sha)
        with cuenta.db() as con:
            con.execute("INSERT OR REPLACE INTO vistos VALUES(?,?,?)", (str(ruta), st.st_size, st.st_mtime))
        if propia:
            ruta.unlink(missing_ok=True)   # copia temporal nuestra: el original ya quedó en originales/
    if nuevos:
        _agrupar_salidas(cuenta)
    return nuevos


def _agregar(cuenta, ruta, ext, carpeta=0, nombre="", retener=False):
    with open(ruta, "rb") as f:
        sha = hashlib.file_digest(f, "sha256").hexdigest()
    with cuenta.db() as con:
        ya = con.execute("SELECT id,estado FROM medios WHERE sha=?", (sha,)).fetchone()
        if ya and ya["estado"] != "error":
            if carpeta:      # la volviste a subir en otra carpeta: si está libre, se muda
                con.execute("UPDATE medios SET carpeta=? WHERE id=? AND NOT EXISTS(SELECT 1 FROM post_medios WHERE medio_id=medios.id)", (carpeta, ya["id"]))
            return "repetida", sha  # mismo archivo, aunque venga con otro nombre
        if ya:
            con.execute("DELETE FROM medios WHERE id=?", (ya["id"],))   # antes no se pudo leer: otra oportunidad
    destino = cuenta.originales / f"{sha}{ext}"
    if not destino.exists():
        try:
            os.link(ruta, destino)   # mismo disco: no ocupa espacio extra
        except OSError:
            shutil.copy2(ruta, destino)
    tipo = "foto" if ext in FOTOS else "video"
    try:
        d = _medir_foto(cuenta, destino, sha) if tipo == "foto" else _medir_video(cuenta, destino, sha)
    except Exception as e:  # archivo dañado o formato sin soporte: queda visible como error
        print(f"[{cuenta.id}] no pude leer {ruta.name}: {e}")
        d = dict(tomada=ruta.stat().st_mtime, ancho=0, alto=0, huella="", calidad=0, fx=.5, fy=.5, estado="error")
    with cuenta.db() as con:
        parecida = _buscar_parecida(con, d) if tipo == "foto" and d["huella"] else None
        estado, ref = d["estado"], None
        if tipo == "foto" and estado == "disponible" and any(
                (int(d["huella"], 16) ^ int(r[0], 16)).bit_count() <= 20 for r in con.execute("SELECT huella FROM ya_publicadas")):
            estado = "en_instagram"
        gana_nueva = False
        if parecida and estado == "disponible":
            ocupada = con.execute("SELECT 1 FROM post_medios WHERE medio_id=?", (parecida["id"],)).fetchone()
            if parecida["estado"] == "disponible" and not ocupada and d["calidad"] > parecida["calidad"]:
                gana_nueva = True
            else:
                estado, ref = "parecida", parecida["id"]
        cur = con.execute(
            "INSERT INTO medios(sha,tipo,archivo,nombre,tomada,ancho,alto,huella,calidad,foco_x,foco_y,estado,parecida_a,carpeta,retenido,segundos,habla,gps,lat,lon)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)",
            (sha, tipo, destino.name, nombre or ruta.name, d["tomada"], d["ancho"], d["alto"], d["huella"], d["calidad"],
             d["fx"], d["fy"], estado, ref, carpeta, int(retener), d.get("segundos"), d.get("habla"), *(d.get("zona") or (None, None))))
        if gana_nueva:
            con.execute("UPDATE medios SET estado='parecida', parecida_a=? WHERE id=?", (cur.lastrowid, parecida["id"]))
    return estado, sha


def _buscar_parecida(con, d):
    """Compara contra todo lo ya conocido, incluso lo publicado y lo descartado."""
    h = int(d["huella"], 16)
    mejor, dist_mejor = None, 999
    for r in con.execute("SELECT id,huella,tomada,calidad,estado FROM medios"
                         " WHERE tipo='foto' AND huella<>'' AND estado IN ('disponible','descartada')"):
        dist = (h ^ int(r["huella"], 16)).bit_count()
        limite = 44 if abs(r["tomada"] - d["tomada"]) < RAFAGA else 20   # de 256 bits
        if dist <= limite and dist < dist_mejor:
            mejor, dist_mejor = r, dist
    return mejor


def _fecha(img, ruta):
    try:
        ex = img.getexif()
        txt = ex.get_ifd(0x8769).get(36867) or ex.get(306)
        return datetime.strptime(str(txt)[:19], "%Y:%m:%d %H:%M:%S").timestamp()
    except Exception:
        return ruta.stat().st_mtime


def _medir_foto(cuenta, ruta, sha):
    with Image.open(ruta) as cruda:
        tomada, zona = _fecha(cruda, ruta), lugar.de_foto(cruda)
        img = color.normal(cruda)
    ancho, alto = img.size
    return _medir_imagen(cuenta, img, sha) | dict(tomada=tomada, ancho=ancho, alto=alto, zona=zona)


def huella(gris):
    mini = cv2.resize(cv2.GaussianBlur(gris, (0, 0), 6), (17, 16), interpolation=cv2.INTER_AREA)
    bits = "".join("1" if b else "0" for b in (mini[:, 1:] > mini[:, :-1]).ravel())
    return f"{int(bits, 2):064x}"


def _medir_imagen(cuenta, img, sha):
    chica = img.copy()
    chica.thumbnail((1024, 1024))
    chica.save(cuenta.minis / f"{sha}.jpg", quality=84)   # sin EXIF: no guarda la ubicación
    gris = cv2.cvtColor(np.asarray(chica), cv2.COLOR_RGB2GRAY)

    # Lo enfocado suele ser el ave: buscamos la zona con más detalle fino.
    detalle = cv2.Laplacian(cv2.GaussianBlur(gris, (3, 3), 0), cv2.CV_32F)
    mapa = cv2.boxFilter(detalle * detalle, -1, (96, 96))
    nitidez = float(mapa.max())
    pesos = np.where(mapa > nitidez * .45, mapa, 0)
    ys, xs = np.mgrid[0:gris.shape[0], 0:gris.shape[1]]
    total = float(pesos.sum()) or 1.0
    fx = float((pesos * xs).sum() / total / gris.shape[1])
    fy = float((pesos * ys).sum() / total / gris.shape[0])

    quemado = float(((gris > 250) | (gris < 5)).mean())
    calidad = min(100.0, 22 * np.log10(1 + nitidez)) * (1 - min(quemado, .6)) * min(1.0, max(img.size) / 1600)
    return dict(huella=huella(gris), calidad=round(float(calidad), 1), fx=fx, fy=fy,
                estado="disponible" if nitidez >= MIN_NITIDEZ else "borrosa")


def _medir_video(cuenta, ruta, sha):
    v = video.info(ruta)
    if v["segundos"] < 1:
        raise ValueError("el video dura menos de 1 segundo")
    cuadros = [Image.open(io.BytesIO(x)).convert("RGB") for x in video.fotos(ruta, 5, 1024)]
    if not cuadros:
        raise ValueError("video ilegible")
    img = max(cuadros, key=lambda c: cv2.Laplacian(cv2.cvtColor(np.asarray(c), cv2.COLOR_RGB2GRAY), cv2.CV_64F).var())
    d = _medir_imagen(cuenta, img, sha)
    tomada = v["creado"] or ruta.stat().st_mtime
    return d | dict(estado="disponible", tomada=tomada, ancho=img.width, alto=img.height, zona=lugar.de_texto(v["gps"]),
                    segundos=v["segundos"], habla=int(v["audio"] and voz.hay_habla(voz.sonido(ruta, 180))))


def escuchar(cuenta):
    """Videos que entraron con versiones anteriores: se mide una vez si alguien habla."""
    with cuenta.db() as con:
        faltan = con.execute("SELECT id,archivo FROM medios WHERE tipo='video' AND estado<>'error' AND segundos IS NULL LIMIT 5").fetchall()
    for m in faltan:
        try:
            ruta = cuenta.originales / m["archivo"]
            v = video.info(ruta)
            d = v["segundos"], int(v["audio"] and voz.hay_habla(voz.sonido(ruta, 180)))
        except Exception:
            d = 0, 0
        with cuenta.db() as con:
            con.execute("UPDATE medios SET segundos=?, habla=? WHERE id=?", (*d, m["id"]))


def _agrupar_salidas(cuenta):
    with cuenta.db() as con:
        n, antes = 0, None
        for r in con.execute("SELECT id,tomada FROM medios ORDER BY tomada").fetchall():
            if antes is None or r["tomada"] - antes > SALIDA:
                n += 1
            antes = r["tomada"]
            con.execute("UPDATE medios SET salida=? WHERE id=?", (n, r["id"]))


def leer_gps(cuenta):
    """Fotos que entraron con versiones anteriores: se les busca el lugar una sola vez."""
    with cuenta.db() as con:
        faltan = con.execute("SELECT id,tipo,archivo FROM medios WHERE gps=0 AND estado<>'error' LIMIT 40").fetchall()
    for m in faltan:
        ruta, zona = cuenta.originales / m["archivo"], None
        try:
            if m["tipo"] == "video":
                zona = lugar.de_texto(video.info(ruta)["gps"])
            else:
                with Image.open(ruta) as i:
                    zona = lugar.de_foto(i)
        except (OSError, ValueError, RuntimeError):
            pass
        with cuenta.db() as con:
            con.execute("UPDATE medios SET gps=1, lat=?, lon=? WHERE id=?", (*(zona or (None, None)), m["id"]))
