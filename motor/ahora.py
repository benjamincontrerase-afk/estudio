"""El botón "Revisar ahora": lleva a la tarea programada de Claude que resuelve los pedidos. Allá se toca "Ejecutar ahora"."""
from . import base, buzon

LISTA = "https://claude.ai/code/routines"
TAREAS = dict(pajaros="trig_01UPwPtDgFMDdajKKSF4RHkM", paulaholistic="trig_01BYEabnYTAEcfWXDcqPig52")      # solo abren con la cuenta de Claude de su dueño


def _pendientes(cuenta):
    return [x for x in buzon.leer() if x["cuenta"] == cuenta.id and x["estado"] in ("nuevo", "enviado") and x["clase"] in ("cambio", "idea")]


def por_cuenta():
    """Para el buzón del dueño: qué cuentas tienen pedidos sin hacer y el enlace de cada tarea."""
    sal = []
    for i in base.ids():
        c = base.Cuenta(i)
        e = estado(c)
        if e and e["pendientes"]:
            sal.append(dict(e, cuenta=i, nombre=c.perfil["nombre"]))
    return sal


def estado(cuenta):
    if not (cuenta.dir / "claude" / "catalogo.json").is_file():      # Claude no trabaja con esta cuenta
        return None
    t = TAREAS.get(cuenta.id)
    return dict(pendientes=len(_pendientes(cuenta)), enlace=f"https://claude.ai/scheduled-task/{t}" if t else LISTA)
