"""Los dos enlaces de la app, ambos por Tailscale:
- privado (serve): la app completa, solo para tus dispositivos.
- público (funnel): un servidor aparte que solo entrega un archivo mientras Instagram lo recoge.
"""
import json
import os
import re
import shutil
import subprocess
import time

PUERTO = int(os.environ.get("PUERTO", 8790))
PUERTO_PUBLICO = PUERTO + 1
_cache = [0, {}]


def _exe():
    return shutil.which("tailscale") or next(
        (r for r in (r"C:\Program Files\Tailscale\tailscale.exe", "/Applications/Tailscale.app/Contents/MacOS/Tailscale")
         if os.path.isfile(r)), None)


def _correr(*args, espera=15):
    exe = _exe()
    if not exe:
        return 1, "No encuentro Tailscale en este PC"
    try:
        r = subprocess.run([exe, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=espera,
                           stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode, r.stdout.decode(errors="replace")
    except subprocess.TimeoutExpired as e:      # se queda esperando cuando falta un permiso en Tailscale
        return 1, (e.stdout or b"").decode(errors="replace")


def estado():
    """{'privado': url o '', 'publico': url o '', 'instalado': bool}"""
    if time.time() - _cache[0] < 20:
        return _cache[1]
    d = dict(instalado=bool(_exe()), privado="", publico="", usados=[])
    if d["instalado"]:
        try:
            s = json.loads(_correr("serve", "status", "--json")[1] or "{}")
        except ValueError:
            s = {}
        publicos = s.get("AllowFunnel") or {}
        for sitio, w in (s.get("Web") or {}).items():
            destino = ((w.get("Handlers") or {}).get("/") or {}).get("Proxy", "")
            host, _, puerto = sitio.rpartition(":")
            d["usados"].append(puerto)
            url = f"https://{host}" + ("" if puerto == "443" else f":{puerto}")
            if destino.endswith(f":{PUERTO}") and not publicos.get(sitio):
                d["privado"] = url
            if destino.endswith(f":{PUERTO_PUBLICO}") and publicos.get(sitio):
                d["publico"] = url
        d["usados"] += [p for p in (s.get("TCP") or {}) if p not in d["usados"]]
    _cache[:] = [time.time(), d]
    return d


def enlace_publico():
    return estado()["publico"]


def activar(cual):
    """Enciende uno de los dos enlaces en un puerto libre, sin tocar los de otras apps."""
    _cache[0] = 0
    e = estado()
    if not e["instalado"]:
        raise ValueError("No encuentro Tailscale en este PC")
    if e[cual]:
        return e[cual]
    libres = [p for p in (("8443", "443", "10000") if cual == "privado" else ("10000", "443", "8443")) if p not in e["usados"]]
    if not libres:
        raise ValueError("Los tres puertos de Tailscale ya están ocupados por otras apps")
    orden, destino = ("serve", PUERTO) if cual == "privado" else ("funnel", PUERTO_PUBLICO)
    _, salida = _correr(orden, "--bg", f"--https={libres[0]}", f"http://127.0.0.1:{destino}", espera=25)
    _cache[0] = 0
    url = estado()[cual]
    if not url:
        permiso = re.search(r"https://login\.tailscale\.com/\S+", salida)
        if permiso:
            raise ValueError(f"Tailscale pide tu permiso una vez. Ábrelo, acéptalo y vuelve a tocar Activar: {permiso[0]}")
        raise ValueError("Tailscale no lo activó: " + (salida.strip()[-200:] or "sin respuesta"))
    return url
