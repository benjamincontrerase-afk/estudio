"""Carpetas: por marca, proyecto o tipo de contenido. Cada una con su material para editar y su propia referencia de estilo.

La carpeta 0 es la general y siempre existe; su estilo es el de toda la cuenta y sirve de respaldo a las demás.
"""
import json
import os
import shutil

from . import estilo, estilo_capcut, instagram, muestras, subidas

# las claves internas son las de la versión 20: así lo ya clasificado queda en su lugar al cambiar los nombres
TIPOS = dict(contenido="Experiencia / Aventura", educativo="Educativo", lifestyle="Sketch / Comedia", marcas="Marcas")
DE_TIPO = dict(contenido=-1, educativo=-2, lifestyle=-3, marcas=-4)      # los ejemplos de cada tipo viven en una carpeta aparte
TIPO_DE = {v: k for k, v in DE_TIPO.items()}


class Ambito:
    """Se comporta como la cuenta, pero guarda su estilo en la carpeta."""
    def __init__(self, cuenta, carpeta):
        self._cuenta, self.carpeta = cuenta, carpeta
        self.dir = cuenta.dir / ("tipos" if carpeta < 0 else "carpetas") / TIPO_DE.get(carpeta, str(carpeta))
        self.dir.mkdir(parents=True, exist_ok=True)

    def __getattr__(self, nombre):
        return getattr(self._cuenta, nombre)


def ambito(cuenta, carpeta):
    return Ambito(cuenta, carpeta) if carpeta else cuenta


def estilos(cuenta, carpeta):
    """(cómo edita videos, look de las fotos): los de la carpeta, si no los de su tipo y si no los generales."""
    donde = [carpeta]
    if carpeta > 0:
        with cuenta.db() as con:
            r = con.execute("SELECT tipo FROM carpetas WHERE id=?", (carpeta,)).fetchone()
        if r and r[0] in DE_TIPO:
            donde.append(DE_TIPO[r[0]])
    donde = [ambito(cuenta, k) for k in donde + [0] * (carpeta != 0)]
    return next((x for x in map(muestras.leer, donde) if x), None), next((x for x in map(estilo.leer, donde) if x), None)


def general(cuenta):
    return dict(id=0, nombre="General", tipo="", nota="", marca="", brief="", auto=int(instagram.ajustes(cuenta).get("general_auto", True)))


def ver(cuenta, id_):
    if not id_:
        return general(cuenta)
    if id_ in TIPO_DE:
        return dict(id=id_, nombre=TIPOS[TIPO_DE[id_]], tipo=TIPO_DE[id_], nota="", marca="", brief="", auto=0)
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
            dict(r) for r in con.execute("SELECT id,nombre,tipo,nota,marca,brief,auto FROM carpetas WHERE archivada=0 ORDER BY id DESC")]
        for c in todas:
            c["libres"] = con.execute("SELECT count(*) FROM medios m WHERE carpeta=? AND estado='disponible'"
                                      " AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=m.id)", (c["id"],)).fetchone()[0]
            c["total"] = con.execute("SELECT count(*) FROM medios WHERE carpeta=? AND estado<>'error'", (c["id"],)).fetchone()[0]
            c["tapas"] = [r[0] for r in con.execute("SELECT sha FROM medios WHERE carpeta=? AND estado NOT IN ('error','borrosa') ORDER BY id DESC LIMIT 1", (c["id"],))]
    for c in todas:
        a = ambito(cuenta, c["id"])
        c["tipo_nombre"], c["brief"] = TIPOS.get(c["tipo"], ""), json.loads(c["brief"] or "{}")
        for g in c["brief"].get("guias", []):      # a la pantalla va el comienzo, no el documento entero
            g["largo"], g["texto"] = len(g["texto"]), g["texto"][:160]
        c["ejemplos"] = muestras.ejemplos(a)
        c["videos_ref"], c["fotos_ref"] = muestras.resumen(a), dict(n=(estilo.leer(a) or {}).get("n", 0), **muestras.fotos(a))
    return todas


def tipos(cuenta):
    """Training: los ejemplos de cada tipo de video."""
    return [dict(id=k, tipo=t, nombre=TIPOS[t], ejemplos=muestras.ejemplos(ambito(cuenta, k)), videos_ref=muestras.resumen(ambito(cuenta, k)),
                 fotos_ref=dict(n=(estilo.leer(ambito(cuenta, k)) or {}).get("n", 0))) for t, k in DE_TIPO.items()]


def crear(cuenta, nombre, tipo, nota="", marca=""):
    nombre = nombre.strip()[:50]
    if not nombre:
        raise ValueError("Ponle un nombre a la carpeta")
    with cuenta.db() as con:
        return con.execute("INSERT INTO carpetas(nombre,tipo,nota,marca) VALUES(?,?,?,?)",
                           (nombre, tipo if tipo in TIPOS else "", nota.strip()[:1500], marca.strip()[:60])).lastrowid


def cambiar(cuenta, id_, d):
    ver(cuenta, id_)
    if not id_:
        if "auto" in d:
            return instagram.guardar_ajustes(cuenta, general_auto=d["auto"] is True)
        raise ValueError("La carpeta General no se cambia")
    if id_ < 0:
        raise ValueError("Los tipos de video no se cambian")
    with cuenta.db() as con:
        for campo, largo in (("nombre", 50), ("nota", 1500), ("marca", 60)):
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


# ---------- tu visto bueno antes de editar ----------
def pide_visto(cuenta):
    return bool(instagram.ajustes(cuenta).get("visto_bueno", True))


def en_espera(cuenta):
    """Carpetas con material nuevo que espera tu "ya está todo"."""
    with cuenta.db() as con:
        quietas = {r[0] for r in con.execute("SELECT id FROM carpetas WHERE archivada=0 AND auto=0")} | ({0} if not general(cuenta)["auto"] else set())
        n = {c: x for c, r, x in con.execute("SELECT carpeta, max(retenido), count(*) FROM medios m WHERE estado='disponible'"
                                             " AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=m.id) GROUP BY carpeta").fetchall() if r or c in quietas}
        camino = dict(con.execute("SELECT carpeta, count(*) FROM subidas WHERE referencia=0 AND (estado IN ('recibido','revisando')"
                                  " OR (estado='subiendo' AND (clave LIKE 'i%' OR movida>strftime('%s','now')-120))) GROUP BY carpeta").fetchall())
        nombres = {0: "General"} | dict(con.execute("SELECT id,nombre FROM carpetas").fetchall())
        fotos = {}
        for a in con.execute("SELECT carpeta,total,sin_archivo,revisado FROM albumes WHERE referencia=0"):
            x = fotos.setdefault(a["carpeta"], dict(total=0, sin_archivo=0, revisado=1))
            x["total"] += a["total"] + a["sin_archivo"]
            x["sin_archivo"] += a["sin_archivo"]
            x["revisado"] = min(x["revisado"], int(a["revisado"] > 0))
        rearma = dict(con.execute("SELECT carpeta, count(*) FROM posts WHERE estado='propuesto' AND tocado=0 AND nota='' GROUP BY carpeta").fetchall())
    return [dict(carpeta=k, nombre=nombres.get(k, ""), listos=n.get(k, 0), en_camino=camino.get(k, 0), album=fotos.get(k), rearma=rearma.get(k, 0))
            for k in sorted(set(n) | {k for k in camino if pide_visto(cuenta)})]


def deshacer(cuenta, con, posts):
    """Quita propuestas sin contarlas como rechazo: el material vuelve a estar libre. El número no se reutiliza."""
    for p in posts:
        con.execute("DELETE FROM post_medios WHERE post_id=?", (p,))
        con.execute("UPDATE posts SET estado='rechazado', programado=NULL WHERE id=?", (p,))
        shutil.rmtree(cuenta.listos / str(p), ignore_errors=True)      # solo el resultado editado; el original se queda


def empezar(cuenta, id_):
    """Suelta lo que esperaba y rearma, con todo, las propuestas que nadie tocó."""
    with cuenta.db() as con:
        deshacer(cuenta, con, [r[0] for r in con.execute(
            "SELECT id FROM posts WHERE carpeta=? AND estado='propuesto' AND tocado=0 AND nota=''", (id_,))])
        n = con.execute("UPDATE medios SET retenido=0 WHERE carpeta=? AND retenido=1", (id_,)).rowcount
    cambiar(cuenta, id_, dict(auto=True))
    return n


def vaciar(cuenta):
    """Borra todo lo por revisar y no edita nada más hasta que digas "ya está todo"."""
    with cuenta.db() as con:
        ps = [r[0] for r in con.execute("SELECT id FROM posts WHERE estado='propuesto'")]
        deshacer(cuenta, con, ps)
        con.execute("UPDATE medios SET retenido=1 WHERE estado='disponible'"
                    " AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=medios.id)")
    return len(ps)


def borrar(cuenta, ids):
    """Borra del PC el original y su miniatura. Solo lo que no está en ninguna publicación. Devuelve (borrados, los que no se pudo)."""
    listos, fallas = 0, 0
    with cuenta.db() as con:
        for m in con.execute(f"SELECT id,sha,archivo FROM medios m WHERE id IN ({','.join('?' * len(ids))})"
                             " AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=m.id)", ids).fetchall():
            try:
                (cuenta.originales / m["archivo"]).unlink(missing_ok=True)
            except OSError:      # Windows no deja borrar algo que se está usando
                fallas += 1
                continue
            (cuenta.minis / f"{m['sha']}.jpg").unlink(missing_ok=True)
            con.execute("DELETE FROM medios WHERE id=?", (m["id"],))
            con.execute("DELETE FROM subidas WHERE sha=? AND clave NOT LIKE 'i%'", (m["sha"],))      # lo del álbum queda anotado: no vuelve a bajar
            listos += 1
    return listos, fallas


# ---------- primero, tus ejemplos ----------
def entrenada(cuenta):
    """Hay al menos un ejemplo aprendido, en la cuenta o en alguna carpeta, o decidiste seguir sin ejemplos."""
    if instagram.ajustes(cuenta).get("sin_entrenar") or estilo_capcut.sigue(cuenta):      # sigue el estilo de otra cuenta
        return True
    return any(d["lista"] or d["fotos"] for d in (muestras._leer(ambito(cuenta, k)) for k in [*TIPO_DE, *ids(cuenta)]))


def esperar_ejemplos(cuenta):
    """True si aún no toca proponer. La primera vez limpia lo que propuso sin haber aprendido de ti."""
    if entrenada(cuenta):
        return False
    if not instagram.ajustes(cuenta).get("limpio_sin_entrenar"):
        instagram.guardar_ajustes(cuenta, limpio_sin_entrenar=True)
        print(f"[{cuenta.id}] sin ejemplos: quité {vaciar(cuenta)} propuestas")
    return True


def a_training(cuenta, ids, k):
    """Pasa material ya cargado a los ejemplos: sale de lo que se edita y se estudia como un video terminado."""
    destino = muestras.carpeta(ambito(cuenta, k))
    with cuenta.db() as con:
        filas = con.execute(f"SELECT id,sha,archivo,nombre,carpeta FROM medios m WHERE id IN ({','.join('?' * len(ids))}) AND estado<>'error'"
                            " AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=m.id)", ids).fetchall()
    van = []
    for m in filas:
        origen = cuenta.originales / m["archivo"]
        if not origen.is_file():
            continue
        clave = "t" + m["sha"][:31]
        parcial = destino / f"{clave}.parcial"
        shutil.copy2(origen, parcial)
        os.utime(parcial)
        subidas.anotar(cuenta, clave, m["nombre"] or "Video", origen.stat().st_size, k, True, "recibido")
        with cuenta.db() as con:
            con.execute("UPDATE subidas SET origen=? WHERE clave=?", (m["carpeta"], clave))
        parcial.replace(destino / f"{clave}{origen.suffix}")      # recién aquí lo ve quien aprende
        van.append(m["id"])
    borrar(cuenta, van)
    return len(van)


# ---------- ordenar carpetas ----------
def juntar(cuenta, id_, a):
    """Todo lo de una carpeta pasa a otra: material, propuestas, historial, álbumes y ejemplos. La que queda vacía desaparece."""
    ver(cuenta, id_)
    ver(cuenta, a)
    if id_ == a or id_ < 0 or a < 0:
        raise ValueError("Elige otra carpeta")
    ejemplos = [m["id"] for m in muestras.ejemplos(ambito(cuenta, id_))] if id_ else []
    if ejemplos:      # los ejemplos propios de la carpeta quedan en Training, por repartir
        muestras.cambiar(ambito(cuenta, id_), ejemplos, ambito(cuenta, 0))
    with cuenta.db() as con:
        n = con.execute("SELECT count(*) FROM medios WHERE carpeta=? AND estado<>'error'", (id_,)).fetchone()[0]
        for tabla in ("medios", "posts", "subidas", "albumes"):
            solo = " AND referencia=0" if not id_ and tabla in ("subidas", "albumes") else ""
            con.execute(f"UPDATE {tabla} SET carpeta=? WHERE carpeta=?{solo}", (a, id_))
        if id_:
            con.execute("UPDATE carpetas SET archivada=1 WHERE id=?", (id_,))
    return n


def duplicar(cuenta, id_):
    """Una carpeta nueva con el mismo tipo, marca y lo que buscas. Sin los archivos, para no publicar dos veces lo mismo."""
    k = ver(cuenta, id_)
    if id_ <= 0:
        raise ValueError("Esa carpeta no se duplica")
    n = crear(cuenta, f"{k['nombre'][:43]} copia", k["tipo"], k["nota"], k["marca"])
    with cuenta.db() as con:
        con.execute("UPDATE carpetas SET brief=? WHERE id=?", (k["brief"], n))
    return n


def eliminar(cuenta, id_, con_archivos):
    """Devuelve cuántos archivos borró. Lo aprobado o publicado nunca se borra: pasa a General."""
    ver(cuenta, id_)
    if id_ <= 0:
        raise ValueError("Esa carpeta no se elimina")
    n = 0
    if con_archivos:
        with cuenta.db() as con:
            deshacer(cuenta, con, [r[0] for r in con.execute("SELECT id FROM posts WHERE carpeta=? AND estado='propuesto'", (id_,))])
            con.execute("DELETE FROM albumes WHERE carpeta=? AND referencia=0", (id_,))
            ids_ = [r[0] for r in con.execute("SELECT id FROM medios WHERE carpeta=?", (id_,))]
        for i in range(0, len(ids_), 400):
            n += borrar(cuenta, ids_[i:i + 400])[0]
    juntar(cuenta, id_, 0)
    return n


def rechazos(con, carpeta=None, n=8):
    """Los últimos "no va" con su motivo: primero los de esta carpeta."""
    return [f"{r[0]}: {r[1]}" for r in con.execute(
        "SELECT formato, motivo FROM posts WHERE estado='rechazado' AND motivo<>'' ORDER BY carpeta IS ? DESC, id DESC LIMIT ?", (carpeta, n))]


def donde_esta(cuenta):
    """Lo que ya no se ve en su carpeta: pasó a Training, o vino de un álbum y no está en el PC."""
    en, salen, hechos = {}, [], set()
    for k in [0, *TIPO_DE, *ids(cuenta)[1:]]:
        a = ambito(cuenta, k)
        for e in muestras.ejemplos(a):
            en[e["id"]] = (k, e)
        for r in muestras.carpeta(a).iterdir():      # todavía se está estudiando
            if r.suffix != ".parcial":
                en.setdefault(r.stem, (k, dict(id=r.stem, tipo="video", nombre="", segundos=None, tapa=False)))
    with cuenta.db() as con:
        shas = {r[0] for r in con.execute("SELECT sha FROM medios")}
        filas = [dict(r) for r in con.execute("SELECT clave,nombre,carpeta,referencia,estado,sha,origen FROM subidas WHERE clave LIKE 'i%' OR origen IS NOT NULL")]
        vivos = {r[0] for r in con.execute("SELECT carpeta FROM albumes")}
        archivadas = {r[0] for r in con.execute("SELECT id FROM carpetas WHERE archivada=1")}
        # antes de la versión 26, un ejemplo ilegible se borraba: al menos queda dicho cuál era
        perdidos = [dict(r) for r in con.execute("SELECT clave,nombre FROM subidas WHERE referencia=1 AND estado='error' AND origen IS NULL AND clave NOT LIKE 'i%'")]
    va = lambda k, e, casa: dict(carpeta=casa, donde=TIPOS[TIPO_DE[k]] if k in TIPO_DE else "Por repartir", k=k, id=e["id"], tapa=e["tapa"], tipo=e["tipo"],
                                 segundos=e.get("segundos"), nombre=e.get("nombre", ""), falta=False)
    casa_de = {}
    for f in filas:
        if f["origen"] is not None:
            casa_de[f["clave"]] = f["origen"]
        elif f["sha"]:
            casa_de.setdefault("t" + f["sha"][:31], f["carpeta"])
    for id_, (k, e) in en.items():
        if id_.startswith("t"):
            casa = casa_de.get(id_, 0)
            salen.append(va(k, e, 0 if casa in archivadas else casa))
            hechos.add(id_)
    for f in filas:
        if not f["clave"].startswith("i") or f["estado"] in ("subiendo", "recibido", "revisando", "igual") or f["clave"] in en or f["sha"] in shas or f["sha"] and "t" + f["sha"][:31] in en:
            continue
        salen.append(dict(carpeta=0 if f["carpeta"] in archivadas else max(0, f["carpeta"]),
                          donde={"pedido": "Buscándolo en el álbum", "no_esta": "Ya no está en el álbum"}.get(f["estado"], "No está en el PC"), id=f["clave"], tapa=False, tipo="video", segundos=None,
                          nombre=f["nombre"] or "", falta=True, se_puede=bool(vivos) and f["estado"] != "pedido"))
    del_album = {"t" + f["sha"][:31] for f in filas if f["sha"]}
    for f in perdidos:
        if f["clave"] not in en and f["clave"] not in del_album and not (f["clave"].startswith("t") and any(s.startswith(f["clave"][1:]) for s in shas)):
            salen.append(dict(carpeta=0, donde="Súbelo de nuevo", id=f["clave"], tapa=False, tipo="video", segundos=None, nombre=f["nombre"] or "", falta=True, se_puede=False))
    return salen


def recuperar(cuenta, claves):
    """Los pide otra vez al álbum. Siguen a la vista hasta que lleguen."""
    with cuenta.db() as con:
        if not con.execute("SELECT 1 FROM albumes").fetchone():
            raise ValueError("Ese álbum ya no está conectado. Conéctalo de nuevo y vuelven a bajar.")
        con.executemany("UPDATE subidas SET estado='pedido', hay=0 WHERE clave=? AND clave LIKE 'i%' AND estado NOT IN ('subiendo','recibido','revisando')", [(str(x),) for x in claves])
