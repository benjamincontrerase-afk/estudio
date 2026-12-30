"""Carpetas: por marca, proyecto o tipo de contenido. Cada una con su material para editar y su propia referencia de estilo.

La carpeta 0 es la general y siempre existe; su estilo es el de toda la cuenta y sirve de respaldo a las demás.
"""
from . import estilo, instagram, muestras

TIPOS = dict(personal="Personal", marca="Marca", instructivo="Instructivo", otro="Otro")


class Ambito:
    """Se comporta como la cuenta, pero guarda su estilo en la carpeta."""
    def __init__(self, cuenta, carpeta):
        self._cuenta, self.carpeta = cuenta, carpeta
        self.dir = cuenta.dir / "carpetas" / str(carpeta)
        self.dir.mkdir(parents=True, exist_ok=True)

    def __getattr__(self, nombre):
        return getattr(self._cuenta, nombre)


def ambito(cuenta, carpeta):
    return Ambito(cuenta, carpeta) if carpeta else cuenta


def estilos(cuenta, carpeta):
    """(cómo edita videos, look de las fotos): los de la carpeta o, si no tiene, los generales."""
    a = ambito(cuenta, carpeta)
    return muestras.leer(a) or muestras.leer(cuenta), estilo.leer(a) or estilo.leer(cuenta)


def general(cuenta):
    return dict(id=0, nombre="General", tipo="otro", nota="", auto=int(instagram.ajustes(cuenta).get("general_auto", True)))


def ver(cuenta, id_):
    if not id_:
        return general(cuenta)
    with cuenta.db() as con:
        r = con.execute("SELECT * FROM carpetas WHERE id=? AND archivada=0", (id_,)).fetchone()
    if not r:
        raise ValueError("Esa carpeta ya no existe")
    return dict(r)


def ids(cuenta):
    with cuenta.db() as con:
        return [0] + [r[0] for r in con.execute("SELECT id FROM carpetas WHERE archivada=0")]


def lista(cuenta):
    with cuenta.db() as con:
        todas = [general(cuenta)] + [
            dict(r) for r in con.execute("SELECT id,nombre,tipo,nota,auto FROM carpetas WHERE archivada=0 ORDER BY id DESC")]
        for c in todas:
            c["libres"] = con.execute("SELECT count(*) FROM medios m WHERE carpeta=? AND estado='disponible'"
                                      " AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=m.id)", (c["id"],)).fetchone()[0]
            c["total"] = con.execute("SELECT count(*) FROM medios WHERE carpeta=? AND estado<>'error'", (c["id"],)).fetchone()[0]
            c["tapas"] = [r[0] for r in con.execute("SELECT sha FROM medios WHERE carpeta=? AND estado NOT IN ('error','borrosa') ORDER BY id DESC LIMIT 1", (c["id"],))]
    for c in todas:
        a = ambito(cuenta, c["id"])
        c["tipo_nombre"] = TIPOS.get(c["tipo"], "")
        c["videos_ref"], c["fotos_ref"] = muestras.resumen(a), dict(n=(estilo.leer(a) or {}).get("n", 0), **muestras.fotos(a))
    return todas


def crear(cuenta, nombre, tipo):
    nombre = nombre.strip()[:50]
    if not nombre:
        raise ValueError("Ponle un nombre a la carpeta")
    with cuenta.db() as con:
        return con.execute("INSERT INTO carpetas(nombre,tipo) VALUES(?,?)", (nombre, tipo if tipo in TIPOS else "otro")).lastrowid


def cambiar(cuenta, id_, d):
    ver(cuenta, id_)
    if not id_:
        if "auto" in d:
            return instagram.guardar_ajustes(cuenta, general_auto=d["auto"] is True)
        raise ValueError("La carpeta General no se cambia")
    with cuenta.db() as con:
        for campo, largo in (("nombre", 50), ("nota", 1500)):
            if campo in d:
                v = str(d[campo]).strip()[:largo]
                if campo == "nombre" and not v:
                    raise ValueError("Ponle un nombre a la carpeta")
                con.execute(f"UPDATE carpetas SET {campo}=? WHERE id=?", (v, id_))
        if d.get("tipo") in TIPOS:
            con.execute("UPDATE carpetas SET tipo=? WHERE id=?", (d["tipo"], id_))
        if "auto" in d:
            con.execute("UPDATE carpetas SET auto=? WHERE id=?", (int(d["auto"] is True), id_))
        if d.get("archivar") is True:      # no borra nada: lo que no se usó vuelve a General
            con.execute("UPDATE medios SET carpeta=0 WHERE carpeta=? AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=medios.id)", (id_,))
            con.execute("UPDATE carpetas SET archivada=1 WHERE id=?", (id_,))
