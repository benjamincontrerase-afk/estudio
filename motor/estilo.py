"""Aprende cómo se ven tus fotos ya publicadas y acerca las nuevas a ese look.

Mide luz, contraste, intensidad del color y el tinte de las zonas neutras. No copia los colores del fondo:
una foto con mucho cielo no debe volver azul a un ave en el bosque.
"""
import json
import time

import cv2
import numpy as np

PUNTOS = (2, 25, 50, 75, 98)
FUERZA = .65          # cuánto se acerca al estilo; el resto respeta la foto
MINIMO = 1


def medir(rgb):
    h, w = rgb.shape[:2]
    e = 400 / max(h, w)
    lab = cv2.cvtColor(cv2.resize(rgb, None, fx=e, fy=e, interpolation=cv2.INTER_AREA) if e < 1 else rgb,
                       cv2.COLOR_RGB2LAB).reshape(-1, 3).astype(np.float32)
    luz, a, b = lab[:, 0], lab[:, 1] - 128, lab[:, 2] - 128
    croma = np.hypot(a, b)
    tinte = []
    for desde, hasta in ((0, 85), (85, 170), (170, 256)):
        z = (luz >= desde) & (luz < hasta) & (croma < 14)
        tinte.append([float(a[z].mean()), float(b[z].mean())] if z.mean() > .02 else None)
    return dict(luz=[float(x) for x in np.percentile(luz, PUNTOS)], croma=float(croma.mean()), tinte=tinte)


def combinar(medidas):
    tinte = []
    for i in range(3):
        z = [m["tinte"][i] for m in medidas if m["tinte"][i]]
        tinte.append([float(x) for x in np.median(z, axis=0)] if len(z) >= 3 else None)
    return dict(luz=[float(x) for x in np.median([m["luz"] for m in medidas], axis=0)],
                croma=float(np.median([m["croma"] for m in medidas])), tinte=tinte)


def aplicar(rgb, meta, fuerza=FUERZA, m=None):
    m = m or medir(rgb)
    # Luz: curva suave que pasa por los mismos puntos, sin saltos ni inversiones.
    de = np.array([0, *m["luz"], 255], np.float32)
    cambio = np.clip((np.array(meta["luz"]) - np.array(m["luz"])) * fuerza, -30, 30)
    a = np.array([0, *(np.array(m["luz"]) + cambio), 255], np.float32)
    de = np.maximum.accumulate(de + np.arange(7) * 1e-3)
    a = np.clip(np.maximum.accumulate(a), 0, 255)
    curva = np.interp(np.arange(256), de, a)
    curva = np.convolve(np.pad(curva, 12, mode="reflect", reflect_type="odd"), np.ones(25) / 25, "valid")
    curva = np.clip(np.maximum.accumulate(curva), 0, 255).astype(np.uint8)
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
    luz, ca, cb = cv2.split(lab)
    s = float(np.clip(meta["croma"] / max(m["croma"], 4), .75, 1.35)) ** fuerza
    sat = np.clip((np.arange(256) - 128) * s + 128, 0, 255).astype(np.uint8)
    canales = []
    for i, c in enumerate((ca, cb)):
        paso = [float(np.clip((meta["tinte"][z][i] - m["tinte"][z][i]) * fuerza, -5, 5))
                if meta["tinte"][z] and m["tinte"][z] else 0. for z in range(3)]
        d = np.interp(np.arange(256), (42, 128, 213), paso)
        c = cv2.LUT(c, sat)
        c = cv2.add(c, cv2.LUT(luz, np.maximum(d, 0).round().astype(np.uint8)))
        canales.append(cv2.subtract(c, cv2.LUT(luz, np.maximum(-d, 0).round().astype(np.uint8))))
    return cv2.cvtColor(cv2.merge([cv2.LUT(luz, curva), *canales]), cv2.COLOR_LAB2RGB)


def leer(cuenta):
    try:
        return json.loads((cuenta.dir / "estilo.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None


def guardar(cuenta, medidas, origen):
    if len(medidas) < MINIMO:
        raise ValueError(f"Hacen falta al menos {MINIMO} fotos para reconocer tu estilo")
    d = combinar(medidas) | dict(n=len(medidas), origen=origen, fecha=time.time())
    tmp = cuenta.dir / "estilo.tmp"
    tmp.write_text(json.dumps(d), "utf-8")
    tmp.replace(cuenta.dir / "estilo.json")
    rehacer(cuenta)


def olvidar(cuenta):
    (cuenta.dir / "estilo.json").unlink(missing_ok=True)
    rehacer(cuenta)


def rehacer(cuenta):
    """Lo que aún no apruebas se vuelve a editar con el estilo actual."""
    with cuenta.db() as con:
        con.execute("UPDATE posts SET version=version+1, render='pendiente' WHERE estado='propuesto' AND edicion=''"
                    " AND (?1=0 OR carpeta=?1 OR carpeta IN (SELECT id FROM carpetas WHERE tipo=?2))",
                    (getattr(cuenta, "carpeta", 0), cuenta.dir.name if getattr(cuenta, "carpeta", 0) < 0 else "-"))
