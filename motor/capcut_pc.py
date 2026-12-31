"""Deja el proyecto en el CapCut de este PC. Con la sincronización de CapCut activada, de ahí sube solo a la nube y aparece en el celular.

El paquete viene con las rutas del Mac: aquí se cambian por las de Windows. Un proyecto que ya existe nunca se pisa.
"""
import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

from . import video


def _base():
    return Path(os.environ.get("LOCALAPPDATA") or "-") / "CapCut"


def carpeta():
    """Donde este CapCut guarda sus proyectos, o None si no está instalado."""
    c = _base() / "User Data" / "Projects" / "com.lveditor.draft"
    return c if c.is_dir() else None


def version():
    vs = [tuple(map(int, d.name.split("."))) for d in (_base() / "Apps").glob("*.*.*") if re.fullmatch(r"[\d.]+", d.name)]
    return ".".join(map(str, max(vs)[:3])) if vs else ""


def _cambia(o, pares):
    if isinstance(o, str):
        for a, b in pares:
            o = o.replace(a, b)
        return o
    if isinstance(o, list):
        return [_cambia(x, pares) for x in o]
    return {k: _cambia(x, pares) for k, x in o.items()} if isinstance(o, dict) else o


def convertir(paquete, destino, en_pc, datos_pc, ver=""):
    """Abre el zip en destino. en_pc: la ruta que tendrá en el PC; datos_pc: la carpeta User Data. Ambas con /"""
    nombre = en_pc.rsplit("/", 1)[1]
    with zipfile.ZipFile(paquete) as z:
        raiz = z.namelist()[0].split("/")[0]
        meta = json.loads(z.read(f"{raiz}/draft_meta_info.json"))
        pares = [(meta["draft_fold_path"], en_pc)]
        for i in z.infolist():
            rel = i.filename[len(raiz) + 1:]
            if not rel or ".." in rel.split("/"):
                continue
            r = destino / rel.replace("draft_info.json", "draft_content.json")
            if i.is_dir():
                r.mkdir(parents=True, exist_ok=True)
                continue
            r.parent.mkdir(parents=True, exist_ok=True)
            if rel.endswith(("draft_info.json", "draft_meta_info.json")):
                t = z.read(i).decode("utf-8")
                letras = {(m[0], datos_pc + "/Cache/") for m in re.finditer(r'/Users/[^"\\]*?/User Data/Cache/', t)}      # las bajadas en el otro equipo
                d = _cambia(json.loads(t), [*pares, *letras])
                if rel.endswith("draft_info.json"):
                    for k in ("platform", "last_modified_platform"):
                        d[k] = d[k] | dict(os="windows", os_version="10.0", device_id="", hard_disk_id="", mac_address="", **({"app_version": ver} if ver else {}))
                else:
                    d.update(draft_name=nombre, draft_root_path=en_pc.rsplit("/", 1)[0].replace("/", "\\"))
                r.write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")), "utf-8")
            elif rel == "draft_settings":
                r.write_text(z.read(i).decode("utf-8").replace("cloud_last_modify_platform=mac\n", ""), "utf-8")
            else:
                with z.open(i) as a, open(r, "wb") as b:
                    shutil.copyfileobj(a, b)


def llevar(paquete, nombre):
    """Devuelve el nombre con que quedó."""
    casa = carpeta()
    if not casa:
        raise ValueError("CapCut no está instalado en el PC")
    n, final = 1, nombre
    while (casa / final).exists():
        n += 1
        final = f"{nombre} {n}"
    armando = casa.parent / f"estudio-armando-{os.getpid()}"
    shutil.rmtree(armando, ignore_errors=True)
    try:
        convertir(paquete, armando, (casa / final).as_posix(), (_base() / "User Data").as_posix(), version())
        armando.replace(casa / final)      # aparece completo de una vez
    finally:
        shutil.rmtree(armando, ignore_errors=True)
    return final


# ---------- envío a la nube ----------
def _corriendo():
    """Si hay una ventana de CapCut. Lo que deje funcionando por detrás no cuenta."""
    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq CapCut.exe", "/FI", "WINDOWTITLE eq CapCut", "/NH"], capture_output=True, timeout=30, creationflags=video.VENTANA)
    return b"capcut.exe" in r.stdout.lower()


def _editando(casa):
    """CapCut deja este archivo mientras un proyecto está abierto."""
    return any(casa.glob("*/.locked"))


def _lanza(visible=False):
    s = subprocess.STARTUPINFO()
    s.dwFlags, s.wShowWindow = subprocess.STARTF_USESHOWWINDOW, 1 if visible else 7      # 7: minimizado, sin quitarle la pantalla a nadie
    subprocess.Popen([str(_base() / "Apps" / "CapCut.exe")], startupinfo=s, creationflags=subprocess.DETACHED_PROCESS, close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def abrir_aqui(paquete, nombre, ya=""):
    """Para quien está sentado en este PC: deja el proyecto primero en la lista y trae CapCut al frente. (nombre, si se pudo abrir)"""
    casa = carpeta()
    if not casa:
        raise ValueError("CapCut no está instalado en el PC")
    if ya and (casa / ya).is_dir():
        _lanza(True)
        return ya, True
    nombre = llevar(paquete, nombre)
    _ultima[0] = time.time()
    return nombre, _abrir(True)


def _abrir(visible=False):
    """CapCut solo ve los proyectos nuevos al partir. Nunca se cierra a la fuerza ni con un proyecto abierto. True si quedó abierto con lo nuevo."""
    if _editando(carpeta()):
        return False
    if _corriendo():
        subprocess.run(["taskkill", "/IM", "CapCut.exe"], capture_output=True, timeout=30, creationflags=video.VENTANA)      # le pide cerrarse, como al tocar la X
        for _ in range(12):
            time.sleep(1)
            if not _corriendo():
                break
        else:
            return False
        time.sleep(3)
    _lanza(visible)
    return True


def subido(nombre):
    """Cuándo terminó de subir a la nube, según CapCut. 0 si todavía no."""
    try:
        d = json.loads((carpeta() / nombre / "draft_meta_info.json").read_text("utf-8"))
        return int(d.get("tm_draft_cloud_completed") or 0) / 1000 if int(d.get("tm_draft_cloud_entry_id") or -1) > 0 else 0
    except (OSError, ValueError, TypeError):
        return 0


def _anota(cuenta, pid, version_, **k):
    with cuenta.db() as con:
        p = con.execute("SELECT receta FROM posts WHERE id=?", (pid,)).fetchone()
        r = json.loads(p["receta"])
        n = r["externa"].get("nube") or {}
        if n.get("version") != version_:      # lo pidieron de nuevo mientras tanto
            return
        n.update(k)
        r["externa"]["nube"] = n
        con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), pid))


def turno(cuenta):
    """Una vuelta: copia lo pedido, abre CapCut si se puede y mira qué terminó de subir."""
    if not carpeta():
        return
    with cuenta.db() as con:
        ps = [(p["id"], n) for p in con.execute("SELECT id,receta FROM posts WHERE estado='propuesto' AND receta LIKE '%\"nube\"%'") if (n := (json.loads(p["receta"]).get("externa") or {}).get("nube"))]
    abrir = False
    for pid, n in ps:
        try:
            if n["paso"] == "pedido":
                n["nombre"] = llevar(cuenta.listos / str(pid) / "capcut.zip", n["pide"])
                n["paso"] = "copiado"
                _anota(cuenta, pid, n["version"], paso="copiado", nombre=n["nombre"])
            if n["paso"] == "copiado":
                abrir = True
            elif n["paso"] == "subiendo":
                if t := subido(n["nombre"]):
                    _anota(cuenta, pid, n["version"], paso="listo", cuando=t)
                elif time.time() - n.get("abierto", 0) > 1200 and not n.get("lento"):
                    _anota(cuenta, pid, n["version"], lento=True)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
            print(f"[{cuenta.id}] nube {pid}: {type(e).__name__} {e}")
            _anota(cuenta, pid, n["version"], paso="error", porque=str(e)[:200])
    if abrir and time.time() - _ultima[0] > 90:
        # una subida en curso no se corta por otra: se espera, hasta 20 minutos
        if any(n["paso"] == "subiendo" and not n.get("lento") and not subido(n["nombre"]) for _, n in ps):
            return
        _ultima[0] = time.time()
        ok = _abrir()
        for pid, n in ps:
            if n["paso"] == "copiado":
                _anota(cuenta, pid, n["version"], **(dict(paso="subiendo", abierto=time.time(), ocupado=False) if ok else dict(ocupado=True)))


_ultima = [0.]
