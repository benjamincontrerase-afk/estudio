"""El buzón: quien usa la app deja ideas y problemas, y el dueño los recibe listos para pasárselos a Claude."""
import json
import re
import threading
import time

from . import avisos, base, guia, version

CLASES = dict(idea="Idea", problema="Algo falla", cambio="Cambiaría algo", gusta="Me gusta")
_cerrojo = threading.Lock()


def _ruta():
    return base.CUENTAS / "_buzon.json"


def leer():
    try:
        return json.loads(_ruta().read_text("utf-8"))
    except (OSError, ValueError):
        return []


def _guardar(xs):
    tmp = _ruta().with_suffix(".tmp")
    tmp.write_text(json.dumps(xs[-300:], ensure_ascii=False), "utf-8")
    tmp.replace(_ruta())
    for c in {x["cuenta"] for x in xs}:      # lo que Claude lee cuando revisa los pedidos de esta cuenta
        d = base.CUENTAS / c / "claude"
        try:
            d.mkdir(exist_ok=True)
            t = d / "pedidos.tmp"
            t.write_text(json.dumps([{k: x[k] for k in ("id", "de", "clase", "texto", "donde", "fecha", "version", "estado")} for x in xs if x["cuenta"] == c and x["estado"] in ("nuevo", "enviado")], ensure_ascii=False, indent=1), "utf-8")
            t.replace(d / "pedidos.json")
        except OSError:
            continue


def no_van(cuenta):
    """Lo que dijeron que no va y por qué, para que Claude no lo repita."""
    d = cuenta.dir / "claude"
    if not d.is_dir():
        return
    with cuenta.db() as con:
        xs = []
        for p in con.execute("SELECT id,formato,gancho,motivo,receta FROM posts WHERE estado='rechazado' AND motivo<>'' ORDER BY id DESC LIMIT 60"):
            r = json.loads(p["receta"] or "{}")
            x = r.get("externa") or r.get("pensado") or {}
            xs.append(dict(propuesta=x.get("nombre", ""), titulo=x.get("titulo") or p["gancho"], formato=p["formato"], motivo=p["motivo"]))
    t = d / "no_van.tmp"
    try:
        t.write_text(json.dumps(xs, ensure_ascii=False, indent=1), "utf-8")
        t.replace(d / "no_van.json")
    except OSError:
        pass


def desde_claude(cuenta):
    """Claude deja claude/estados.json con {id: "listo", "enviado" o {"estado": "listo|pregunta", "hecho": "qué cambió", "pregunta": "..."}}.

    "_nota": {"titulo", "texto"} avisa de algo que hizo sin que hubiera un pedido.
    """
    guia.al_dia(cuenta)
    r = cuenta.dir / "claude" / "estados.json"
    if (nuevo := r.with_name("estados_88.json")).is_file() and not r.exists():      # lo que recién queda hecho con esta versión
        nuevo.replace(r)
    if not r.is_file():
        return
    try:
        d, cuenta_ = json.loads(r.read_text("utf-8")), []
        with _cerrojo:
            xs = leer()
            for x in xs:
                antes = x["estado"]
                v = d.get(x["id"]) if x["cuenta"] == cuenta.id else None
                v = v if isinstance(v, dict) else dict(estado=v)
                pregunta = str(v.get("pregunta") or "").strip()[:500]
                if v.get("estado") == "pregunta" and pregunta:      # espera a la persona: Claude no lo vuelve a mirar hasta que responda
                    x.update(estado="pregunta", pregunta=pregunta)
                elif v.get("estado") in ("enviado", "listo", "pregunta"):
                    x["estado"] = "enviado" if v["estado"] == "pregunta" else v["estado"]
                    x.pop("pregunta", None)
                if x["estado"] != antes and x["estado"] in ("listo", "pregunta"):
                    cuenta_.append((x, str(v.get("hecho") or "").strip()[:400]))
            _guardar(xs)
        for x, hecho in cuenta_:
            m = re.match(r'(?:Propuesta|Historia|Fotos) "(.+?)" \([^)]*\): (.+)', x["texto"], re.S)
            que, pidio = (f" en «{m[1]}»", m[2]) if m else ("", x["texto"])
            pidio = pidio.split("\nClaude preguntó:")[0].strip()
            if x["estado"] == "pregunta":
                avisos.agregar(cuenta, "pregunta", f"Claude necesita un dato{que}", x["pregunta"], "inicio")
            else:
                avisos.agregar(cuenta, "claude", f"Listo el pedido{'' if x['de'] == 'Yo' else ' de ' + x['de']}{que}", hecho or f"Pedido: {pidio[:200]}", "revisar")
        n = d.get("_nota")
        if isinstance(n, dict) and n.get("titulo"):
            avisos.agregar(cuenta, "claude", n["titulo"], n.get("texto", ""), "revisar")
    except (OSError, ValueError, AttributeError):
        if time.time() - r.stat().st_mtime < 120:
            return
    r.unlink(missing_ok=True)


def estados(cuenta):
    """{id: estado} de los pedidos de esta cuenta, y las ideas que siguen pendientes."""
    return {x["id"]: x["estado"] for x in leer() if x["cuenta"] == cuenta.id}


def preguntas(cuenta):
    """Lo que Claude necesita saber para seguir con un pedido."""
    return [{k: x[k] for k in ("id", "de", "texto", "pregunta")} for x in leer() if x["cuenta"] == cuenta.id and x["estado"] == "pregunta"]


def responder(persona, id_, texto, puede):
    """La respuesta se suma al pedido, que vuelve a la lista de Claude."""
    texto = str(texto).strip()[:1000]
    if not texto:
        raise ValueError("Escribe tu respuesta")
    with _cerrojo:
        xs = leer()
        x = next((x for x in xs if x["id"] == id_ and x["estado"] == "pregunta" and puede(persona, x["cuenta"])), None)
        if not x:
            raise ValueError("Esa pregunta ya se respondió")
        x["texto"] = f"{x['texto']}\nClaude preguntó: {x.pop('pregunta')}\n{persona['nombre']} respondió: {texto}"[:6000]
        x["estado"] = "nuevo"
        _guardar(xs)


def dejar(persona, cuenta, clase, texto, donde=""):
    texto = str(texto).strip()[:2000]
    if len(texto) < 3:
        raise ValueError("Escribe tu mensaje")
    if str(cuenta).startswith("_prueba-"):      # en modo de prueba no le llega a nadie
        return "prueba"
    with _cerrojo:
        xs = leer()
        xs.append(dict(id=str(int(time.time() * 1000)), de=persona["nombre"], persona=persona["id"], cuenta=cuenta, clase=clase if clase in CLASES else "idea", texto=texto,
                       donde=str(donde)[:60], fecha=time.time(), version=version.actual(), estado="nuevo"))
        _guardar(xs)
        return xs[-1]["id"]


def ver(persona):
    """El dueño ve todo; los demás, lo suyo."""
    return [dict(x, clase_nombre=CLASES[x["clase"]], mio=x["persona"] == persona["id"]) for x in reversed(leer()) if persona["dueno"] or x["persona"] == persona["id"]]


def marcar(persona, ids, estado):
    if estado not in ("nuevo", "enviado", "listo", "borrar"):
        raise ValueError("Ese estado no existe")
    with _cerrojo:
        xs = leer()
        suyo = lambda x: x["id"] in ids and (persona["dueno"] or x["persona"] == persona["id"])
        if estado == "borrar":
            xs = [x for x in xs if not suyo(x)]
        elif persona["dueno"]:
            for x in xs:
                if suyo(x):
                    x["estado"] = estado
        _guardar(xs)


def mensaje(ids):
    """El texto para pegarle a Claude y que haga la siguiente versión."""
    xs = [x for x in leer() if x["id"] in ids]
    if not xs:
        raise ValueError("Elige al menos un mensaje")
    fecha = lambda x: time.strftime("%d/%m", time.localtime(x["fecha"]))
    filas = [f"{n}. [{CLASES[x['clase']]}] {x['de']}, {fecha(x)}, versión {x['version']}, cuenta {x['cuenta']}{', en ' + x['donde'] if x['donde'] else ''}:\n\"{x['texto']}\"" for n, x in enumerate(xs, 1)]
    return (f"Estos son mensajes del buzón de Estudio. La app está en la versión {version.actual()}. Úsalos para preparar la siguiente versión.\n\n" + "\n\n".join(filas)
            + "\n\nPara cada uno: dime qué entendiste, qué cambiarías y si algo choca con lo que ya pedimos. Primero lo que falla, después lo demás. "
              "Si algo no está claro, pregúntame antes de construirlo. Cuando esté, publica la versión y dame una respuesta corta para mandarle a quien escribió.")
