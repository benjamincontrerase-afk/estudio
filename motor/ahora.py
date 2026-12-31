"""El botón "Revisar ahora": inicia la tarea programada de Claude que resuelve los pedidos. La clave solo sirve para iniciar esa tarea."""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

from . import base, buzon

URL = "https://api.anthropic.com/v1/claude_code/routines/{}/fire"
ESPERA = 15 * 60      # lo que suele durar una revisión: mientras, no se inicia otra igual
_uno = threading.Lock()


def _ruta():
    return base.RAIZ / "claude_ahora.json"


def _leer():
    try:
        return json.loads(_ruta().read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _guardar(d):
    tmp = _ruta().with_suffix(".tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(d, f)
    tmp.replace(_ruta())


def conectar(direccion, clave):
    if not direccion and not clave:
        _ruta().unlink(missing_ok=True)
        return
    t = re.search(r"\btrig_[A-Za-z0-9]{10,60}\b", f"{direccion} {clave}")
    k = re.search(r"sk-ant-oat01-[\w-]{10,400}", f"{clave} {direccion}")
    if not t:
        raise ValueError("Falta la dirección. En Claude se llama Fire URL y trae trig_ en medio.")
    if not k:
        raise ValueError("Esa clave no es de la tarea. Empieza con sk-ant-oat01-")
    _guardar(dict(tarea=t[0], clave=k[0]))


def _pendientes(cuenta):
    return [x for x in buzon.leer() if x["cuenta"] == cuenta.id and x["estado"] == "nuevo" and x["clase"] in ("cambio", "idea")]


def estado(cuenta):
    if not (cuenta.dir / "claude" / "catalogo.json").is_file():      # Claude no trabaja con esta cuenta
        return None
    d, xs = _leer(), _pendientes(cuenta)
    va = time.time() - d.get("ultima", 0) < ESPERA
    return dict(listo=bool(d.get("clave")), pendientes=len(xs), desde=d["ultima"] if va else 0, nuevos=sum(x["fecha"] > d.get("ultima", 0) for x in xs))


def revisar(cuenta):
    with _uno:
        d, e = _leer(), estado(cuenta)
        if not d.get("clave"):
            raise ValueError("Primero conecta Claude en Ajustes")
        if not e or not e["pendientes"]:
            raise ValueError("No hay pedidos por revisar")
        if e["desde"]:
            raise ValueError("Claude ya está revisando. Espera unos minutos")
        pedido = urllib.request.Request(URL.format(d["tarea"]), b"{}", {"Authorization": f"Bearer {d['clave']}", "anthropic-version": "2023-06-01",
                                        "anthropic-beta": "experimental-cc-routine-2026-04-01", "Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(pedido, timeout=40):
                pass
        except urllib.error.HTTPError as x:
            print(f"revisar ahora: Claude respondió {x.code}")
            raise ValueError({401: "La clave ya no sirve. Genera otra en Claude y pégala en Ajustes.", 403: "Tu cuenta de Claude no permite iniciar tareas desde otra app.", 404: "Esa tarea ya no existe en Claude.",
                              400: "La tarea está en pausa en Claude. Actívala allá.", 429: "Se llegó al límite de revisiones por ahora. Prueba más tarde."}.get(x.code, "Claude no respondió bien. Prueba en unos minutos.")) from None
        except OSError as x:
            print(f"revisar ahora: {type(x).__name__}")
            raise ValueError("No pude hablar con Claude. Espera unos minutos antes de probar de nuevo.") from None
        _guardar(d | dict(ultima=time.time()))
