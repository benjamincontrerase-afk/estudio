"""El botón "Revisar ahora": lleva a la tarea programada de Claude que resuelve los pedidos. Allá se toca "Ejecutar ahora"."""
from . import buzon

LISTA = "https://claude.ai/code/routines"
TAREAS = dict(pajaros="trig_01UPwPtDgFMDdajKKSF4RHkM", paulaholistic="trig_01BYEabnYTAEcfWXDcqPig52")      # solo abren con la cuenta de Claude de su dueño


def _pendientes(cuenta):
    return [x for x in buzon.leer() if x["cuenta"] == cuenta.id and x["estado"] == "nuevo" and x["clase"] in ("cambio", "idea")]


def estado(cuenta):
    if not (cuenta.dir / "claude" / "catalogo.json").is_file():      # Claude no trabaja con esta cuenta
        return None
    t = TAREAS.get(cuenta.id)
    return dict(pendientes=len(_pendientes(cuenta)), enlace=f"https://claude.ai/scheduled-task/{t}" if t else LISTA)
