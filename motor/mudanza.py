"""Una copia completa de Estudio en un disco externo: sirve de respaldo y para pasarse a otro PC.

Lleva el código, las dos cuentas, los originales y los accesos. Si se repite sobre la misma copia, solo lleva lo nuevo.
Lo ya publicado queda como salió, en la carpeta Publicado. Sus originales salen del disco cuando salen del PC. Nada más se borra, y nunca fuera de Respaldo Estudio.
"""
import json
import os
import re
import shutil
import sqlite3
import string
import threading
import time
import traceback
from contextlib import closing
from pathlib import Path

from . import base

CARPETA = "Respaldo Estudio"
FUERA = {".venv", "livianas", "nueva_version", "respaldo", "__pycache__", ".git", ".instalado", "registro.txt", "registro_anterior.txt", "aviso_version.txt", "mudanza.json"}
GB = 1024 ** 3
PASO = dict(anda=False, va=0, de=0, que="", error="", listo=None)
_CERROJO = threading.Lock()
_INTENTO = [0.0]
LEEME = r"""Copia de Estudio, hecha el {fecha}

PARA PASARLA A UN PC NUEVO
1. Conecta este disco al PC nuevo.
2. Abre "PASAR A ESTE PC.bat". Si falta Python, lo instala y te pide abrir el archivo otra vez.
3. Cuando abra, entra en http://127.0.0.1:8790 con tu código de siempre.
4. En Ajustes: activa "Abrir sola" y "En tu celular". El enlace del celular cambia con el PC.
5. Revisa que esté todo y recién ahí deja de usar la app en el PC viejo. No dejes las dos abiertas.
6. Instala Claude, conecta la carpeta "estudio" y dile: "cambié de PC, lee la carpeta mudanza".
   Está en estudio\cuentas\pajaros\claude\mudanza y trae la skill y las tareas diarias.

La publicación automática llega apagada, para que los dos PC no publiquen lo mismo.

En "Publicado" está lo que ya subiste, tal como salió, con su texto y su enlace.

CUIDADO: aquí van los accesos a Instagram y todas sus fotos y videos. Guarda este disco como guardarías tus llaves.
"""
PASAR = r"""@echo off
setlocal
title Pasar Estudio a este PC
set "ORIGEN=%~dp0Estudio"
set "DESTINO=%USERPROFILE%\estudio"
if not exist "%ORIGEN%\iniciar.bat" goto falta
if exist "%DESTINO%\app.py" goto yaesta
where py >nul 2>nul
if errorlevel 1 goto python
echo Copiando Estudio a "%DESTINO%". Puede tardar bastante.
robocopy "%ORIGEN%" "%DESTINO%" /E /R:2 /W:2 /NP /NDL /NFL
if errorlevel 8 goto error
cd /d "%DESTINO%"
call iniciar.bat
exit /b 0
:python
echo Falta Python. Lo instalo ahora.
winget install -e --id Python.Python.3.13 --accept-source-agreements --accept-package-agreements
echo.
echo Cuando termine, cierra esta ventana y abre este archivo otra vez.
pause
exit /b 1
:yaesta
echo Ya hay una carpeta "%DESTINO%" en este PC. No toque nada.
echo Si quieres reemplazarla, cambiale el nombre primero y abre este archivo otra vez.
pause
exit /b 1
:falta
echo No encuentro la carpeta Estudio al lado de este archivo. La copia esta incompleta.
pause
exit /b 1
:error
echo La copia no termino bien. Revisa el espacio del disco y abre este archivo otra vez.
if not exist "%DESTINO%\.venv" ren "%DESTINO%" estudio_incompleto
pause
exit /b 1
"""


def _notas():
    return base.RAIZ / "mudanza.json"


def ultima():
    try:
        return json.loads(_notas().read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _anotar(**x):
    _notas().write_text(json.dumps(ultima() | x), "utf-8")


def discos():
    """Los discos donde cabe guardar la copia, sin contar el mismo donde vive la app."""
    if os.name != "nt":
        return []
    import ctypes
    sal, suyo = [], base.RAIZ.drive.upper()
    for letra in string.ascii_uppercase:
        raiz = f"{letra}:\\"
        if ctypes.windll.kernel32.GetDriveTypeW(raiz) not in (2, 3) or f"{letra}:" == suyo:      # externo o interno; nada de red ni CD
            continue
        try:
            sal.append(dict(id=raiz, libre=shutil.disk_usage(raiz).free, hay=(Path(raiz) / CARPETA / "Estudio" / "app.py").is_file()))
        except OSError:
            continue
    return sal


def _lista(raiz):
    """[(archivo, ruta relativa, tamaño, mtime)] de todo lo que se lleva."""
    sal = []
    for d, carpetas, archivos in os.walk(raiz):
        rel = Path(d).relative_to(raiz)
        carpetas[:] = [c for c in carpetas if c not in FUERA and not (rel == Path("cuentas") and c.startswith(("_prueba-", "_armando-")))]
        for a in archivos:
            if a in FUERA or a.endswith((".tmp", ".db-wal", ".db-shm", ".db-journal")):
                continue
            try:
                x = os.stat(Path(d) / a)
            except OSError:
                continue
            sal.append((Path(d) / a, rel / a, x.st_size, x.st_mtime))
    return sal


def _igual(d, tam, mtime):
    try:
        x = d.stat()
    except OSError:
        return False
    return x.st_size == tam and abs(x.st_mtime - mtime) < 2.1      # un pendrive guarda la hora de a 2 segundos


def _base(origen, destino):
    """La base se copia entera y consistente aunque la app esté escribiendo."""
    tmp = destino.with_name(destino.name + ".copiando")
    tmp.unlink(missing_ok=True)
    with closing(sqlite3.connect(origen, timeout=30)) as a, closing(sqlite3.connect(tmp)) as b:
        a.backup(b)
        if b.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise OSError(f"la base {origen.name} no se copió bien")
    os.replace(tmp, destino)


def copiar(raiz, destino):
    """Devuelve cuántos archivos hay en la copia y cuántos se llevaron ahora."""
    lista, casa, nuevos = _lista(raiz), destino / "Estudio", 0
    falta = [x for x in lista if x[0].suffix == ".db" or not _igual(casa / x[1], x[2], x[3])]
    PASO.update(de=sum(x[2] for x in falta), va=0)
    destino.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(destino).free < PASO["de"] + GB // 2:
        raise ValueError(f"No cabe: faltan {max(1, round((PASO['de'] + GB // 2 - shutil.disk_usage(destino).free) / GB))} GB en ese disco")
    for o, rel, tam, _ in falta:
        d = casa / rel
        PASO["que"] = rel.parts[1] if rel.parts[0] == "cuentas" and len(rel.parts) > 2 else "La app"
        d.parent.mkdir(parents=True, exist_ok=True)
        try:
            if o.suffix == ".db":
                _base(o, d)
            else:
                tmp = d.with_name(d.name + ".copiando")
                shutil.copy2(o, tmp)
                os.replace(tmp, d)
        except FileNotFoundError:
            if o.exists():
                raise
            continue      # la app lo borró mientras tanto: ya no hacía falta
        nuevos += 1
        PASO["va"] += tam
    for a in (casa / "cuentas").glob("*/ajustes.json"):      # los dos PC no pueden publicar lo mismo
        try:
            a.write_text(json.dumps(json.loads(a.read_text("utf-8")) | {"auto": False}), "utf-8")
        except ValueError:
            continue
    malos = [str(rel) for o, rel, tam, _ in lista if o.suffix != ".db" and rel.name != "ajustes.json" and o.is_file() and o.stat().st_size == tam and not ((casa / rel).is_file() and (casa / rel).stat().st_size == tam)]
    if malos:
        raise OSError(f"{len(malos)} archivos no quedaron iguales, como {malos[0]}")
    PASO["que"] = "Guardando lo publicado"
    _soltar(raiz, casa, _publicado(raiz, destino))
    (destino / "PASAR A ESTE PC.bat").write_bytes(PASAR.replace("\n", "\r\n").encode("ascii"))
    (destino / "LEEME PRIMERO.txt").write_text(LEEME.format(fecha=time.strftime("%d/%m/%Y a las %H:%M")), "utf-8-sig")
    return len(lista), nuevos


def _publicado(raiz, destino):
    """Publicado/<cuenta>/<fecha título>/: lo que se subió, con su texto y su enlace. Devuelve, por cuenta, lo que ya puede salir de la copia."""
    sueltos = {}
    for bd in sorted((raiz / "cuentas").glob("*/estudio.db")):
        cuenta = bd.parent
        if cuenta.name.startswith("_"):
            continue
        with closing(sqlite3.connect(f"{bd.resolve().as_uri()}?mode=ro", uri=True, timeout=30)) as con:
            con.row_factory = sqlite3.Row
            ps = con.execute("SELECT id,formato,version,gancho,caption,hashtags,publicado,enlace,receta FROM posts WHERE estado='publicado' AND publicado IS NOT NULL").fetchall()
            fuera = {r[0] for r in con.execute("SELECT archivo FROM medios WHERE sin_original=1")}
            no_van = {str(r[0]) for r in con.execute("SELECT id FROM posts WHERE estado='rechazado'")}
        for p in ps:
            r = json.loads(p["receta"] or "{}")
            x = r.get("externa") or r.get("pensado") or {}
            n = (x.get("historia") or {}).get("n")
            titulo = re.sub(r"[^\w .,-]", "", str(x.get("titulo") or p["gancho"] or p["formato"])).strip(" .")[:60]
            casa = destino / "Publicado" / cuenta.name / f"{time.strftime('%Y-%m-%d', time.localtime(p['publicado']))} {p['formato']} {titulo}{f' {n}' if n else ''} ({p['id']})"
            suyos = [f for f in (cuenta / "listos" / str(p["id"]) / str(p["version"])).glob("*") if f.stem.isdigit() and f.suffix in (".jpg", ".mp4")]
            if not suyos or (casa / "texto.txt").is_file():
                continue
            casa.mkdir(parents=True, exist_ok=True)
            for f in suyos:
                tmp = casa / f"{f.name}.copiando"
                shutil.copy2(f, tmp)
                os.replace(tmp, casa / f.name)
            (casa / "texto.txt").write_text("\n\n".join(t for t in (p["caption"], p["hashtags"], p["enlace"]) if t) or "Sin texto", "utf-8-sig")      # al final: dice que está completo
        sueltos[cuenta.name] = fuera, no_van
    return sueltos


def _soltar(raiz, casa, sueltos):
    """Saca de la copia lo que el PC ya soltó: originales publicados y ediciones reemplazadas. Solo si en el PC tampoco están."""
    for cuenta, (fuera, no_van) in sueltos.items():
        aqui, alla = raiz / "cuentas" / cuenta, casa / "cuentas" / cuenta
        for a in fuera:
            if a and Path(a).name == a and not (aqui / "originales" / a).exists():
                (alla / "originales" / a).unlink(missing_ok=True)
        for d in (alla / "listos").glob("*"):
            pc = aqui / "listos" / d.name
            if not d.is_dir() or not d.name.isdigit():
                continue
            if d.name in no_van and not pc.exists():
                shutil.rmtree(d, ignore_errors=True)
            elif pc.is_dir():
                for v in d.iterdir():
                    if v.is_dir() and v.name.isdigit() and not (pc / v.name).exists() and any(q.is_dir() and q.name.isdigit() and int(q.name) > int(v.name) for q in pc.iterdir()):
                        shutil.rmtree(v, ignore_errors=True)
            if pc.is_dir() and not (pc / "capcut.zip").exists():
                (d / "capcut.zip").unlink(missing_ok=True)


def _trabaja(disco):
    try:
        total, nuevos = copiar(base.RAIZ, Path(disco) / CARPETA)
        x = dict(fecha=time.time(), disco=disco, archivos=total, nuevos=nuevos)
        _anotar(**x, a_medias=False)
        PASO.update(listo=x)
    except Exception as e:
        traceback.print_exc()
        muy_grande = isinstance(e, OSError) and getattr(e, "winerror", 0) == 223
        PASO.update(error="Ese disco no acepta archivos de más de 4 GB. Formatéalo como exFAT, que borra lo que tenga, o usa otro." if muy_grande
                    else str(e) if isinstance(e, ValueError) else "La copia se cortó. Revisa que el disco siga conectado y toca de nuevo: sigue donde quedó.")
    finally:
        PASO.update(anda=False, que="")


def empezar(disco):
    if disco not in {d["id"] for d in discos()}:
        raise ValueError("Ese disco ya no está conectado")
    with _CERROJO:
        if PASO["anda"]:
            raise ValueError("Ya estoy copiando")
        PASO.update(anda=True, va=0, de=0, que="Mirando qué falta", error="", listo=None)
    _INTENTO[0] = time.time()
    _anotar(a_medias=True)
    threading.Thread(target=_trabaja, args=(disco,), daemon=True).start()


def cambiar_sola(si):
    _anotar(sola=si)


def sola():
    """Una vez al día, si está conectado un disco que ya tiene la copia. La primera siempre la pide el dueño."""
    u = ultima()
    if PASO["anda"] or not u.get("sola", True) or not (u.get("a_medias") or time.time() - u.get("fecha", time.time()) > 86400) or time.time() - _INTENTO[0] < 1800:
        return
    _INTENTO[0] = time.time()
    hay = [d["id"] for d in discos() if d["hay"]]
    if hay:
        empezar(u["disco"] if u.get("disco") in hay else hay[0])


def estado():
    return dict(discos=discos(), ultima=ultima(), **PASO)
