"""Servidor de la app. Escucha solo en este PC; el celular entra por Tailscale."""
import html
import json
import os
import re
import shutil
import sys
import threading
import time
import traceback
import unicodedata
import uuid
import zipfile
from collections import defaultdict
from pathlib import Path

from flask import Flask, Response, abort, g, jsonify, redirect, request, send_from_directory
from werkzeug.serving import WSGIRequestHandler, make_server

from motor import acabado, acceso, agenda, ahora, albumes, analisis, aprendizaje, arranque, avisos, base, buffer, buzon, capcut_pc, captions, carpetas, corrige, destino, dichos, edicion, editor, espacio, estilo, estilo_capcut, final, gustos, historias, ingesta, instagram, kit, kpis, linea, local, lugar, montaje, mudanza, muestra_apple, muestras, musica_ig, musica_libre, narra, oir, pilares, plan, propuestas, prueba, revisa, ritmo, subidas, tailscale, tiktok, variar, version, video, vistas

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 ** 3
WEB = base.RAIZ / "web"
DESPERTAR, LLEGARON = threading.Event(), threading.Event()
VIDEO = [False]
TIPOS = {"image/jpeg": ".jpg", "image/png": ".png", "image/heic": ".heic", "image/heif": ".heif", "image/webp": ".webp",
         "video/quicktime": ".mov", "video/mp4": ".mp4"}
ULTIMA_SUBIDA = defaultdict(float)
USO = [0.]      # la última vez que alguien estaba en medio de algo: grabando, escribiendo o tocando
DESHACER = {}      # (cuenta, post): cómo estaba antes de No va, por si fue sin querer
IA = defaultdict(lambda: dict(error="", hasta=0))      # si Claude falla, se avisa una vez y se espera


# ---------- trabajo de fondo ----------
def editar_pendientes(cuenta):
    with cuenta.db() as con:
        pendientes = con.execute("SELECT id, version FROM posts WHERE render='pendiente'"
                                 " AND estado IN ('propuesto','aprobado','listo') ORDER BY id LIMIT 3").fetchall()
    for p in pendientes:
        with cuenta.db() as con:      # la quitaste mientras se editaba otra
            if con.execute("SELECT estado FROM posts WHERE id=?", (p["id"],)).fetchone()[0] == "rechazado":
                continue
        try:
            estado, aviso = "listo", edicion.renderizar(cuenta, p["id"])
        except Exception as e:
            traceback.print_exc()
            estado, aviso = "error", f"No pude editarlo: {e}"
        with cuenta.db() as con:  # si cambió mientras tanto, se vuelve a editar en la próxima vuelta
            con.execute("UPDATE posts SET render=?, aviso=CASE WHEN ?='' AND estado<>'propuesto' THEN aviso ELSE ? END WHERE id=? AND version=?",
                        (estado, aviso, aviso, p["id"], p["version"]))
            q = con.execute("SELECT * FROM posts WHERE id=?", (p["id"],)).fetchone()
            ex = propuestas.externa(q)
            if estado == "listo" and ex and ex.get("turno") and ex["info"].get("baja") and q["estado"] == "propuesto":      # no llegó el original: vuelve a Elegidas, no sale borroso sin que lo sepas
                r = json.loads(q["receta"])
                r["externa"] |= dict(agendar=False, turno=None)
                con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), p["id"]))
                continue
            if estado == "listo" and ex and ex.get("agendar") and q["estado"] == "propuesto" and q["version"] == p["version"] and not ex["info"].get("baja") and q["caption"].strip():
                aprobar(cuenta, con, q, turno=ex.get("turno"))      # ya diste el visto bueno al crearla
    return len(pendientes) == 3


def ciclo_prueba(cuenta):
    """La copia del modo de prueba: arma sus videos, y nada sale del PC."""
    propuestas.traer_demo(cuenta, prueba.original(cuenta))
    propuestas.completar(cuenta)
    llenas = editar_pendientes(cuenta)
    propuestas.proyectos(cuenta)
    prueba.publicar(cuenta)
    return llenas


def ciclo(cuenta):
    for k in [*carpetas.TIPO_DE, *carpetas.ids(cuenta)]:
        muestras.procesar(carpetas.ambito(cuenta, k))
    ingesta.leer_gps(cuenta)
    ingesta.escuchar(cuenta)
    lugar.completar(cuenta)
    try:
        instagram.aprender(cuenta)
    except instagram.ErrorIG as e:
        print(f"[{cuenta.id}] aprender del perfil: {e}")
    if captions.disponible() and time.time() > IA[cuenta.id]["hasta"]:
        with cuenta.db() as con:
            sin_texto = [r[0] for r in con.execute("SELECT id FROM posts WHERE estado='propuesto' AND formato<>'historia'"
                                                   " AND ia=0 AND tocado=0 AND caption='' AND (?=0 OR NOT EXISTS(SELECT 1 FROM post_medios x"
                                                   " JOIN medios m ON m.id=x.medio_id WHERE x.post_id=posts.id AND m.lat IS NOT NULL AND m.lugar IS NULL))"
                                                   " ORDER BY id LIMIT 3", (lugar.esperando(),))]
        try:
            if sin_texto:
                try:
                    captions.buscar_tendencias(cuenta)
                except captions.SinCuenta:
                    raise
                except RuntimeError as e:
                    print(f"[{cuenta.id}] tendencias: {e}")
            for pid in sin_texto:
                captions.escribir(cuenta, pid, forzar=False)
            IA[cuenta.id] = dict(error="", hasta=0)
        except RuntimeError as e:
            print(f"[{cuenta.id}] {e}")
            IA[cuenta.id] = dict(error=str(e), hasta=time.time() + 900)
    propuestas.recibir(cuenta)
    propuestas.completar(cuenta)
    llenas = editar_pendientes(cuenta)
    llenas = propuestas.dar_sonido(cuenta) or llenas
    agenda.rellenar(cuenta)
    agenda.vencidos(cuenta)
    propuestas.proyectos(cuenta)
    historias.avisar(cuenta)
    avisos.revisar(cuenta)
    historias.para_claude(cuenta)
    subidas.limpiar(cuenta)
    espacio.limpiar(cuenta)
    instagram.renovar(cuenta)
    if instagram.acceso(cuenta):      # la directa manda; la antigua solo queda para lo que ya había salido por ahí
        instagram.turno(cuenta, instagram.publicar)
    elif buffer.acceso(cuenta):
        buffer.medir(cuenta)
    instagram.medir(cuenta)
    tiktok.turno(cuenta)
    kpis.actualizar(cuenta)
    analisis.estudiar(cuenta)
    revisa.recibir(cuenta)
    narra.escuchar(cuenta)
    if not llenas:
        revisa.publicados(cuenta)
        llenas = vistas.preparar(cuenta) or llenas
        destino.escribir(cuenta)
        dichos.de_fondo(cuenta)
    return llenas


def conectado(cuenta):
    """(usuario de Instagram, si ya se puede publicar)"""
    cuenta = prueba.original(cuenta)      # en la prueba se ve igual, pero publicar solo lo marca
    usuario = instagram.acceso(cuenta).get("usuario", "")
    return usuario, bool(usuario and tailscale.enlace_publico())


def redactar(cuenta, pid):
    try:
        captions.escribir(cuenta, pid)
        return ""
    except Exception as e:
        with cuenta.db() as con:
            con.execute("UPDATE posts SET aviso=? WHERE id=?", (str(e), pid))
        return str(e)


def fondo():
    """Lo lento: textos, edición, publicar y medir."""
    while True:
        DESPERTAR.clear()
        queda = False
        for i in base.ids():
            try:
                queda |= bool(ciclo(base.Cuenta(i).preparar()))
            except Exception:
                traceback.print_exc()
        prueba.limpiar()
        for i in prueba.activas():
            try:
                queda |= bool(ciclo_prueba(base.Cuenta(i).preparar()))
            except KeyError:      # saliste mientras tanto
                pass
            except Exception:
                traceback.print_exc()
        try:
            mudanza.sola()
        except (OSError, ValueError) as e:
            print(f"respaldo: {e}")
        actualizar_sola()      # aunque quede trabajo: lo pendiente sigue después de abrir de nuevo
        if not queda:
            DESPERTAR.wait(30)


def actualizar_sola():
    """Entre una vuelta y otra, si nadie está en medio de algo: baja la versión nueva y se reinicia."""
    try:
        if os.environ.get("ESTUDIO_LANZADOR") != "1" or not (numero := version.por_instalar()):
            return
        quieta = lambda: time.time() - max(USO[0], *ULTIMA_SUBIDA.values(), 0) > 60 and not albumes.ACTIVO and not mudanza.PASO["anda"] and not propuestas.armando_proyecto() \
            and not any(publicando(c) or ingesta.en_cola(c) for c in map(base.Cuenta, base.ids()))
        if not quieta():
            return
        version.intentar(numero)
        if quieta():
            print(f"Me actualizo sola a la versión {version.bonita(numero)}", flush=True)
            os._exit(42)      # lanzador.py instala y vuelve a abrir
        version.descartar()
    except (OSError, ValueError) as e:
        print(f"actualizar sola: {e}")


def editando(cuenta):
    """Hay videos esperando turno: lo que llega de los álbumes puede esperar, tu video no."""
    with cuenta.db() as con:
        return bool(con.execute("SELECT 1 FROM posts WHERE formato='reel' AND render='pendiente' AND estado IN ('propuesto','aprobado','listo')").fetchone())


def recepcion():
    """Hilo aparte: las fotos entran enseguida aunque se esté editando un reel."""
    while True:
        LLEGARON.clear()
        pronto = False
        for i in base.ids():
            try:
                cuenta = base.Cuenta(i).preparar()
                ingesta.revisar(cuenta, lambda: editando(cuenta))
                capcut_pc.turno(cuenta)
                if time.time() - ULTIMA_SUBIDA[i] < 12 or i in albumes.ACTIVO or ingesta.en_cola(cuenta):
                    pronto = True      # siguen llegando: esperar para elegir entre todas
                elif not carpetas.esperar_ejemplos(cuenta) and agenda.proponer(cuenta):
                    DESPERTAR.set()
            except Exception:
                traceback.print_exc()
        LLEGARON.wait(4 if pronto else 30)


def llego(cuenta, referencia):
    (DESPERTAR if referencia else LLEGARON).set()


def desde_icloud():
    """Hilo aparte: bajar videos largos no frena la edición ni la publicación."""
    while True:
        albumes.AHORA.clear()
        for i in base.ids():
            try:
                albumes.traer(base.Cuenta(i).preparar(), llego)
            except Exception:
                traceback.print_exc()
        albumes.AHORA.wait(30)


# ---------- API ----------
# en modo de prueba se trabaja en los videos; lo demás queda quieto
EN_PRUEBA = {"aprender_capcut", "accion_post", "cambiar_portada", "subir_voz_entera", "grabar_voz", "subir_final", "subir_musica", "traer_musica", "usar_de_instagram", "quitar_musica", "revisar_ahora", "mover_historias"}
SOLO_DUENO = {"actualizar", "cambiar_sola", "conectar_ahora", "activar_enlace", "cambiar_arranque", "ver_mudanza", "mudar", "clave_claude", "ver_personas", "agregar_persona", "quitar_persona"}


@app.before_request
def proteger():
    if not request.path.startswith("/api/") or request.path == "/api/version":
        return None
    if request.method != "GET" or request.headers.get("X-Ocupada") == "1":
        USO[0] = time.time()
    # El Atajo del iPhone solo puede subir archivos, con su propia llave.
    cuenta = (request.view_args or {}).get("c")
    if request.endpoint == "subir" and request.headers.get("X-Llave"):
        g.persona = acceso.quien("llave", request.headers["X-Llave"])
        return None if g.persona and acceso.puede(g.persona, cuenta) else (jsonify(error="Esa llave no sirve para esta cuenta"), 401)
    # Una página ajena no puede mandar este encabezado: evita que otro sitio dé órdenes a la app.
    if request.method != "GET" and request.headers.get("X-Estudio") != "1":
        abort(403)
    if request.endpoint == "entrar":
        return None
    g.persona = acceso.quien("sesion", request.cookies.get("estudio"))
    if not g.persona:
        return jsonify(error="Falta el código", entrar=True), 401
    if cuenta is not None and not acceso.puede(g.persona, cuenta):
        return jsonify(error="No existe"), 404
    if cuenta is not None and prueba.es(cuenta) and request.method != "GET":
        d = request.get_json(silent=True) or {}
        if request.endpoint not in EN_PRUEBA or "token" in d or d.get("salir") or (request.view_args or {}).get("accion") == "redactar":
            return jsonify(error="Eso no se puede en modo de prueba. Sal de la prueba para hacerlo."), 400
        if request.endpoint == "revisar_ahora":
            return jsonify(error="En modo de prueba no se le avisa a Claude."), 400
    if request.endpoint in SOLO_DUENO and not g.persona["dueno"]:
        return jsonify(error="Eso lo maneja quien tiene la app en su PC"), 403
    return None


@app.errorhandler(KeyError)
def no_existe(_):
    return jsonify(error="No existe"), 404


@app.errorhandler(ValueError)
def invalido(e):
    return jsonify(error=str(e)), 400


@app.errorhandler(instagram.ErrorIG)
def error_instagram(e):
    return jsonify(error=str(e)), 400


@app.get("/api/version")
def ver_version():
    return jsonify(version=version.actual())


@app.post("/api/entrar")
def entrar():
    r = jsonify(ok=True)
    r.set_cookie("estudio", acceso.entrar((request.get_json(silent=True) or {}).get("codigo")), max_age=400 * 86400,
                 httponly=True, samesite="Strict", secure=request.headers.get("X-Forwarded-Proto") == "https")
    return r


@app.post("/api/actualizar")
def actualizar():
    if os.environ.get("ESTUDIO_LANZADOR") != "1":
        raise ValueError("Abre la app con iniciar.bat para poder actualizar")
    if any(publicando(base.Cuenta(i)) for i in base.ids()):
        raise ValueError("Estoy publicando en Instagram. Intenta en un par de minutos.")
    archivo = request.files.get("archivo")
    numero = version.recibir(archivo.stream) if archivo else version.descargar()
    threading.Timer(1.5, lambda: os._exit(42)).start()   # lanzador.py instala y vuelve a abrir
    return jsonify(version=numero)


def publicando(cuenta):
    with cuenta.preparar().db() as con:
        return con.execute("SELECT 1 FROM posts WHERE estado='publicando' OR pedido=1").fetchone()


@app.get("/api/novedad")
def novedad():
    """Consulta GitHub. Va aparte para que una conexión lenta no frene las pantallas."""
    if not g.persona["dueno"]:
        return jsonify(nueva=None)
    return jsonify(nueva=version.disponible(30 if request.args.get("ya") else 600))


@app.post("/api/enlace/<cual>")
def activar_enlace(cual):
    if cual not in ("privado", "publico"):
        raise KeyError(cual)
    return jsonify(url=tailscale.activar(cual))


@app.post("/api/arranque")
def cambiar_arranque():
    arranque.cambiar((request.get_json(silent=True) or {}).get("activo") is True)
    return jsonify(activo=arranque.estado())


@app.get("/api/mudanza")
def ver_mudanza():
    return jsonify(mudanza.estado())


@app.post("/api/mudanza")
def mudar():
    d = request.get_json(silent=True) or {}
    if "sola" in d:
        mudanza.cambiar_sola(bool(d["sola"]))
    else:
        mudanza.empezar(str(d.get("disco", "")))
    return jsonify(mudanza.estado())


@app.post("/api/actualizar_sola")
def cambiar_sola():
    return jsonify(activo=version.sola((request.get_json(silent=True) or {}).get("activo") is True))


@app.get("/api/yo")
def yo():
    return jsonify(nombre=g.persona["nombre"], dueno=g.persona["dueno"])


@app.get("/api/prueba")
def ver_prueba():
    return jsonify(prueba.de(g.persona))


@app.post("/api/prueba")
def usar_prueba():
    d = request.get_json(silent=True) or {}
    if d.get("salir"):
        return jsonify(prueba.salir(g.persona))
    if d.get("cuenta") not in base.ids() or not acceso.puede(g.persona, d["cuenta"]):
        raise KeyError(d.get("cuenta"))
    return jsonify(prueba.entrar(g.persona, d["cuenta"]))


@app.get("/api/personas")
def ver_personas():
    nombres = {i: base.Cuenta(i).perfil["nombre"] for i in base.ids()}
    return jsonify([dict(id=p["id"], nombre=p["nombre"], codigo=p["codigo"], todas=p.get("todas", False), cuentas=[nombres[c] for c in p["cuentas"] if c in nombres])
                    for p in acceso.personas() if not p["dueno"]])


@app.post("/api/personas")
def agregar_persona():
    d = request.get_json(silent=True) or {}
    nombre, titulo, tema = (str(d.get(k, "")).strip()[:n] for k, n in (("nombre", 40), ("cuenta", 40), ("tema", 200)))
    molde = {"nutricion": "nutricion.toml", "animales": "pajaros.toml", "otro": "perfil.toml"}.get(d.get("tipo"))
    if not nombre or not titulo or not molde:
        raise ValueError("Falta el nombre de la persona o el de la cuenta")
    raiz = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", titulo).encode("ascii", "ignore").decode().lower()).strip("-")[:30] or "cuenta"
    id_, n = raiz, 2
    while (base.CUENTAS / id_).exists():
        id_, n = f"{raiz}-{n}", n + 1
    if len(acceso.personas()) >= 6:
        raise ValueError("Ya hay 6 personas en la app")
    nueva_cuenta(id_, molde, nombre=titulo, **({"tema": tema} if tema else {}))
    persona = acceso.agregar(nombre, [id_], d.get("compartir") is True)
    return jsonify(codigo=persona["codigo"], cuenta=id_)


@app.post("/api/personas/<pid>/quitar")
def quitar_persona(pid):
    acceso.quitar(pid)
    return jsonify(ok=True)


@app.post("/api/claude")
def clave_claude():
    acceso.guardar_clave(str((request.get_json(silent=True) or {}).get("clave", "")))
    IA.clear()
    DESPERTAR.set()
    return jsonify(ok=True)


def ultimo_atajo(cuenta):
    try:
        return json.loads((cuenta.dir / "atajo.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None


@app.get("/api/<c>/inicio")
def pantalla_inicio(c):
    cuenta = cuenta_de(c)
    ig, t = instagram.acceso(cuenta), tailscale.estado()
    aviso = base.RAIZ / "aviso_version.txt"
    with cuenta.db() as con:
        total = con.execute("SELECT count(*) FROM medios WHERE estado NOT IN ('error','mapa')").fetchone()[0]
    usuario, puede = conectado(cuenta)
    return jsonify(puede=puede, tiktok=tiktok.estado(cuenta), buffer=bool(buffer.acceso(cuenta)), ejemplos=instagram.ajustes(cuenta).get("ejemplos", []),
                   instagram=dict(usuario=usuario, aviso=ig.get("aviso", "")), auto=instagram.ajustes(cuenta)["auto"],
                   privado=t["privado"], publico=t["publico"], tailscale=t["instalado"], ia=captions.disponible(), medios=total,
                   llave=g.persona["llave"], dueno=g.persona["dueno"], arranque=arranque.estado(), sola=version.sola(), version=version.actual(), video=VIDEO[0], elegida=bool(instagram.ajustes(cuenta).get("semanal")),
                   videos=muestras.resumen(cuenta), atajo=ultimo_atajo(cuenta),
                   variar=[dict(clave=k, nombre=n, si=k in variar.permitidos(cuenta)) for k, n in variar.NOMBRES.items()],
                   estilo={k: (estilo.leer(cuenta) or {}).get(k) for k in ("n", "origen")},
                   aviso=aviso.read_text("utf-8") if aviso.is_file() else "")


@app.post("/api/<c>/instagram")
def conectar_instagram(c):
    d, cuenta = request.get_json(silent=True) or {}, cuenta_de(c)
    if d.get("desconectar"):
        if publicando(cuenta):
            raise ValueError("Hay una publicación en curso. Espera a que termine.")
        buffer.desconectar(cuenta)
        instagram.desconectar(cuenta)
        return jsonify(ok=True)
    servicio = buffer if d.get("via") == "buffer" else instagram
    usuario = servicio.conectar(cuenta, str(d.get("token", "")), str(d.get("usuario", "")))
    if servicio is instagram:
        buffer.desconectar(cuenta)
    DESPERTAR.set()
    return jsonify(usuario=usuario)


@app.post("/api/<c>/tiktok")
def conectar_tiktok(c):
    cuenta, d = cuenta_de(c), request.get_json(silent=True) or {}
    if "clave" in d:
        tiktok.guardar_claves(cuenta, str(d["clave"]), str(d.get("secreto", "")))
    elif d.get("entrar"):
        return jsonify(ir=tiktok.empezar(cuenta))
    elif "solo" in d:
        tiktok.poner_solo(cuenta, d["solo"] is True)
    elif d.get("salir"):
        tiktok.desconectar(cuenta)
    elif "enviar" in d:
        with cuenta.db() as con:
            p = con.execute("SELECT * FROM posts WHERE id=?", (int(d["enviar"]),)).fetchone()
        if not p:
            raise KeyError(d["enviar"])
        tiktok.revisar(cuenta, p)
        threading.Thread(target=tiktok.enviar_aparte, args=(cuenta, p), daemon=True).start()      # un video grande tarda más de lo que espera el celular
    return jsonify(tiktok.estado(cuenta))


@app.get(tiktok.VUELTA)
def vuelve_de_tiktok():
    """TikTok vuelve al navegador, donde puede no haber sesión de Estudio. Lo que autoriza es el estado secreto, de un solo uso."""
    try:
        nombre, titulo = tiktok.terminar(request.args.get("state", "")[:200], request.args.get("code", "")[:2000], request.args.get("error", "")), "TikTok conectado"
        texto = (f"Entraste como {nombre}. " if nombre else "") + "Cierra esta página y vuelve a Estudio."
    except tiktok.ErrorTT as e:
        titulo, texto = "No se conectó", str(e)
    r = app.make_response(f"""<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Estudio</title>
<body style="font:17px/1.5 -apple-system,sans-serif;background:#f8f9f6;color:#1c2a24;display:grid;place-items:center;min-height:90vh;text-align:center;padding:24px"><main><h1 style="font-weight:300">{html.escape(titulo)}</h1><p>{html.escape(texto)}</p></main></body></html>""")
    r.headers["Referrer-Policy"], r.headers["Cache-Control"] = "no-referrer", "no-store"
    return r


@app.post("/api/<c>/voz")
def voz(c):
    """Captions propios, separados por una línea en blanco."""
    texto = str((request.get_json(silent=True) or {}).get("texto", "")).replace("\r", "")
    ejemplos = [t.strip()[:600] for t in re.split(r"\n\s*\n", texto) if t.strip()][:10]
    instagram.guardar_ajustes(cuenta_de(c), ejemplos=ejemplos)
    return jsonify(n=len(ejemplos))


@app.post("/api/<c>/auto")
def automatico(c):
    cuenta, si = cuenta_de(c), (request.get_json(silent=True) or {}).get("auto") is True
    if si and not conectado(cuenta)[1]:
        raise ValueError("Primero termina de conectar Instagram en Ajustes")
    instagram.guardar_ajustes(cuenta, auto=si)
    DESPERTAR.set()
    return jsonify(auto=si)


@app.post("/api/<c>/carpetas/<int:k>/brief")
def guardar_brief(c, k):
    editor.guardar_brief(cuenta_de(c), k, request.get_json(silent=True) or {})
    return jsonify(ok=True)


@app.post("/api/<c>/carpetas/<int:k>/documento")
def subir_documento(c, k):
    f, cuenta = request.files.get("archivo"), cuenta_de(c)
    if not f:
        raise ValueError("No llegó el documento")
    datos = f.read(20 * 1024 ** 2 + 1)
    if len(datos) > 20 * 1024 ** 2:
        raise ValueError("Ese documento pesa más de 20 MB")
    editor.guardar_brief(cuenta, k, dict(guia=dict(nombre=f.filename, texto=editor.leer_documento(f.filename or "", datos), clase=request.form.get("clase"))))
    return jsonify(ok=True)


@app.post("/api/<c>/carpetas/<int:k>/crear")
def crear_con_ia(c, k):
    editor.crear(cuenta_de(c), k)
    return jsonify(ok=True)


@app.post("/api/<c>/creando/parar")
def parar_creacion(c):
    x = editor.EN_MARCHA.get(cuenta_de(c).id)
    if x and not x.get("fin"):
        x["parar"] = True
    elif x:
        editor.EN_MARCHA.pop(c, None)
    return jsonify(ok=True)


@app.get("/api/avisos/llave")
def llave_avisos():
    return jsonify(llave=avisos.publica())


@app.post("/api/avisos/celular")
def celular_avisos():
    """Este celular quiere, o ya no quiere, recibir notificaciones."""
    d = request.get_json(silent=True) or {}
    if d.get("soltar"):
        avisos.soltar(g.persona, str(d["soltar"]))
        return jsonify(ok=True)
    try:
        avisos.suscribir(g.persona, d)
    except (OSError, TypeError, ImportError) as e:
        print(f"notificaciones: {type(e).__name__} {e}")
        raise ValueError("El PC no pudo mandar la prueba. Revisa su internet e intenta de nuevo")
    return jsonify(ok=True)


@app.post("/api/<c>/avisos")
def ver_avisos(c):
    avisos.visto(cuenta_de(c), g.persona)
    return jsonify(ok=True)


@app.get("/api/buzon")
def ver_buzon():
    return jsonify(dueno=g.persona["dueno"], mensajes=buzon.ver(g.persona), tareas=ahora.por_cuenta() if g.persona["dueno"] else [])


@app.post("/api/buzon")
def usar_buzon():
    d = request.get_json(silent=True) or {}
    if d.get("responde"):
        buzon.responder(g.persona, str(d["responde"]), d.get("texto", ""), acceso.puede)
        return jsonify(ok=True)
    if d.get("texto") is not None:
        cuenta = str(d.get("cuenta", ""))
        if cuenta not in base.ids() or not acceso.puede(g.persona, cuenta):
            raise ValueError("Esa cuenta no existe")
        buzon.dejar(g.persona, cuenta, d.get("clase"), d["texto"], d.get("donde", ""))
        return jsonify(ok=True)
    ids = [str(x) for x in d.get("ids", [])]
    if d.get("mensaje"):
        if not g.persona["dueno"]:
            raise ValueError("Esto lo prepara quien tiene la app en su PC")
        return jsonify(mensaje=buzon.mensaje(ids))
    buzon.marcar(g.persona, ids, d.get("estado"))
    return jsonify(ok=True)


@app.get("/api/<c>/musica")
def ver_musica(c):
    return jsonify(ritmo.lista(cuenta_de(c)))


@app.post("/api/<c>/musica")
def subir_musica(c):
    """Una canción, o un video del que se toma la música."""
    cuenta, f = cuenta_de(c), request.files.get("archivo")
    ext = Path(f.filename or "").suffix.lower() if f else ""
    if ext not in ritmo.AUDIOS:
        raise ValueError("Sube un audio o un video con la música")
    tmp = cuenta.dir / f"musica-{uuid.uuid4().hex}{ext}"
    try:
        f.save(tmp)
        d = ritmo.agregar(cuenta, tmp, request.form.get("nombre") or Path(f.filename).stem)
        ig = request.form.get("ig", "")
        if ig.isdigit():      # su copia guía los cortes; al publicar va la de Instagram
            for x in ritmo.lista(cuenta):
                if x["ig"] == ig and x["id"] != d["id"]:
                    ritmo.quitar(cuenta, x["id"]) if x["muda"] else None
            d["ig"] = ig
            ritmo.anotar(cuenta, d)
    finally:
        tmp.unlink(missing_ok=True)
    return jsonify({k: d[k] for k in ("id", "nombre", "segundos", "pulso")})


@app.get("/api/<c>/musica/tendencia")
def musica_en_tendencia(c):
    """La lista que deja Claude al revisar qué está sonando."""
    try:
        d = json.loads((cuenta_de(c).dir / "claude" / "musica.json").read_text("utf-8"))
        hoy = time.strftime("%Y-%m-%d")
        xs = [{k: str(x.get(k, ""))[:240] for k in ("nombre", "artista", "va", "porque", "enlace")} | dict(animo=[str(a) for a in x.get("animo", [])], sube=x.get("sube") is True)
              for x in d["canciones"] if str(x.get("hasta") or "9999") >= hoy]
        return jsonify(fecha=str(d.get("fecha", "")), canciones=[x for x in xs if x["enlace"].startswith("https://")][:25])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return jsonify(fecha="", canciones=[])


@app.get("/api/<c>/musica/instagram")
def buscar_en_instagram(c):
    return jsonify(musica_ig.buscar(cuenta_de(c), request.args.get("texto", ""), request.args.get("tipo", "music")))


@app.post("/api/<c>/musica/instagram")
def usar_de_instagram(c):
    cuenta, d = cuenta_de(c), request.get_json(silent=True) or {}
    if "token" in d:
        return jsonify(usuario=musica_ig.conectar(cuenta, d["token"]))
    if d.get("salir"):
        musica_ig.desconectar(cuenta)
        return jsonify(usuario="")
    x = musica_ig.traer(cuenta, d.get("audio", ""))
    return jsonify(id=x["id"], nombre=x["nombre"], pulso=x["pulso"], segundos=x["segundos"])


@app.get("/api/<c>/musica/instagram/<id_>.m4a")
def oir_de_instagram(c, id_):
    r = musica_ig.muestra(cuenta_de(c), id_)
    return send_from_directory(r.parent, r.name, max_age=3600)


@app.get("/api/<c>/musica/muestra")
@app.get("/api/<c>/musica/muestra.m4a")
def muestra_de_apple(c):
    """Solo para escuchar: el celular la recibe directo de Apple."""
    cuenta_de(c)
    q = request.args
    x = muestra_apple.buscar(q.get("nombre", "")[:120], q.get("artista", "")[:120], q.get("segundos", 0, int))
    if not x:
        raise ValueError("Apple Music no tiene una muestra de esta. Óyela en Instagram")
    return redirect(x["url"]) if request.path.endswith(".m4a") else jsonify(x)


@app.get("/api/<c>/musica/libre")
def buscar_musica(c):
    cuenta_de(c)
    return jsonify(animos=[[k, v[0]] for k, v in musica_libre.ANIMOS.items()], canciones=musica_libre.buscar(request.args.get("animo", "alegre"), max(0, int(request.args.get("vuelta", 0)))))


@app.post("/api/<c>/musica/libre")
def traer_musica(c):
    d = musica_libre.traer(cuenta_de(c), str((request.get_json(silent=True) or {}).get("archivo", "")))
    return jsonify(id=d["id"], nombre=d["nombre"], pulso=d["pulso"], segundos=d["segundos"])


@app.get("/api/<c>/musica/<id_>.m4a")
def oir_musica(c, id_):
    if not id_.isalnum():
        raise KeyError(id_)
    r = ritmo.archivo(cuenta_de(c), id_)
    return send_from_directory(r.parent, r.name, max_age=86400)


VOCES = (".m4a", ".mp4", ".webm", ".ogg", ".mp3", ".wav", ".aac", ".caf", ".mov")


def _recibir_archivo(cuenta, permitidos, defecto):
    f = request.files.get("archivo")
    ext = Path(f.filename or "").suffix.lower() if f else ""
    if not f or ext and ext not in permitidos:
        raise ValueError("Ese archivo no sirve aquí")
    tmp = cuenta.dir / f"llega-{uuid.uuid4().hex}{ext or defecto}"
    f.save(tmp)
    return tmp


@app.post("/api/<c>/posts/<int:pid>/voz/<int:n>")
def grabar_voz(c, pid, n):
    """Una parte del guion grabada en el celular. Sin archivo, la borra."""
    cuenta = cuenta_de(c)
    if not request.files:
        propuestas.quitar_voz(cuenta, pid, n)
        return jsonify(segundos=0)
    tmp = _recibir_archivo(cuenta, VOCES, ".mp4")
    try:
        return jsonify(segundos=round(propuestas.voz(cuenta, pid, n, tmp), 1))
    finally:
        tmp.unlink(missing_ok=True)


@app.post("/api/<c>/posts/<int:pid>/final")
def subir_final(c, pid):
    cuenta = cuenta_de(c)
    tmp = _recibir_archivo(cuenta, (".mp4", ".mov", ".m4v"), ".mp4")
    try:
        propuestas.final(cuenta, pid, tmp, request.form.get("con_ig") == "1")
    finally:
        tmp.unlink(missing_ok=True)
    return jsonify(ok=True)


@app.post("/api/<c>/musica/<id_>/quitar")
def quitar_musica(c, id_):
    ritmo.quitar(cuenta_de(c), id_)
    return jsonify(ok=True)


@app.get("/api/<c>/sello")
def ver_sello(c):
    return jsonify(sello=local.sello(cuenta_de(c)))


@app.post("/api/<c>/sello")
def guardar_sello(c):
    instagram.guardar_ajustes(cuenta_de(c), sello=str((request.get_json(silent=True) or {}).get("sello", ""))[:2500].strip())
    return jsonify(ok=True)


@app.get("/api/<c>/local")
def ver_local(c):
    return jsonify(local.estado(cuenta_de(c)))


@app.post("/api/<c>/local/<que>")
def usar_local(c, que):
    cuenta, d = cuenta_de(c), request.get_json(silent=True) or {}
    if que == "instalar":
        if not g.persona["dueno"]:
            raise ValueError("Lo instala quien tiene la app en su PC")
        local.instalar()
    elif que == "descargar":
        if not g.persona["dueno"]:
            raise ValueError("Lo descarga quien tiene la app en su PC")
        local.descargar(str(d.get("modelo", "")))
    elif que == "oido":
        if not g.persona["dueno"]:
            raise ValueError("Lo activa quien tiene la app en su PC")
        oir.instalar()
        return jsonify(oir.estado())
    elif que == "probar":
        local.probar(cuenta, str(d.get("modelo", "")), d.get("medio"), d.get("ejemplo"), int(d.get("carpeta", 0)))
    elif que == "parar":
        local.parar(cuenta)
    elif que == "opinar":
        local.opinar(cuenta, d.get("que"), d.get("vale"))
    else:
        raise KeyError(que)
    return jsonify(local.estado(cuenta))


@app.post("/api/<c>/fotos_post")
def fotos_por_post(c):
    n = int((request.get_json(silent=True) or {}).get("n", 0))
    if n not in (1, 3, 5, 8):
        raise ValueError("Esa cantidad no existe")
    instagram.guardar_ajustes(cuenta_de(c), fotos_post=n)
    return jsonify(n=n)


@app.post("/api/<c>/ig/<id_>/analizar")
def analizar_publicacion(c, id_):
    analisis.pedir(cuenta_de(c), id_)
    DESPERTAR.set()
    return jsonify(ok=True)


@app.post("/api/<c>/ritmo")
def guardar_ritmo(c):
    cuenta = cuenta_de(c)
    n = agenda.elegir_semana(cuenta, request.get_json(silent=True) or {})
    LLEGARON.set()
    return jsonify(semanal=n, material=agenda.material(cuenta))


@app.post("/api/<c>/estilo")
def aprender_estilo(c):
    """Fotos ya editadas por ti: solo se miden, no se guardan ni se publican."""
    cuenta, medidas = cuenta_de(c), []
    if not request.files:
        estilo.olvidar(cuenta)
        DESPERTAR.set()
        return jsonify(n=0)
    for f in request.files.getlist("archivo")[:40]:
        try:
            medidas.append(estilo.medir(edicion.abrir(f.stream)))
        except (OSError, ValueError):
            continue
    estilo.guardar(cuenta, medidas, "fotos")
    DESPERTAR.set()
    return jsonify(n=len(medidas))


@app.post("/api/<c>/estilo_video")
def aprender_video(c):
    """Videos ya editados por ti: se miden en segundo plano y se borran del PC."""
    cuenta = cuenta_de(c)
    if not request.files:
        muestras.olvidar(cuenta)
        DESPERTAR.set()
        return jsonify(recibidos=0)
    n = 0
    for _, f in request.files.items(multi=True):
        ext = Path(f.filename or "").suffix.lower()
        if ext in ingesta.VIDEOS:
            final = muestras.carpeta(cuenta) / f"{uuid.uuid4().hex}{ext}"
            f.save(final.with_suffix(".parcial"))
            final.with_suffix(".parcial").rename(final)
            n += 1
    DESPERTAR.set()
    return jsonify(recibidos=n)


@app.get("/api/<c>/carpetas")
def ver_carpetas(c):
    cuenta = cuenta_de(c)
    todos, fotos = carpetas.lista(cuenta), albumes.lista(cuenta)
    for k in todos:
        k["albumes"] = [a for a in fotos if a["carpeta"] == k["id"]]
    return jsonify(todos)


@app.post("/api/<c>/albumes")
def conectar_album(c):
    d = request.get_json(silent=True) or {}
    k = d.get("carpeta")
    return jsonify(albumes.conectar(cuenta_de(c), str(d.get("enlace", ""))[:2000], int(k) if k is not None else None, d.get("ref") is True))


@app.post("/api/<c>/albumes/ahora")
def album_ahora(c):
    albumes.pedir_ahora(cuenta_de(c))
    return jsonify(ok=True)


@app.post("/api/<c>/albumes/<int:n>/quitar")
def quitar_album(c, n):
    albumes.quitar(cuenta_de(c), n)
    return jsonify(ok=True)


@app.get("/api/<c>/donde")
def ver_donde(c):
    return jsonify(carpetas.donde_esta(cuenta_de(c)))


@app.post("/api/<c>/recuperar")
def recuperar_del_album(c):
    cuenta = cuenta_de(c)
    carpetas.recuperar(cuenta, (request.get_json(silent=True) or {}).get("claves", []))
    albumes.pedir_ahora(cuenta)
    return jsonify(ok=True)


@app.get("/api/<c>/training")
def ver_training(c):
    cuenta = cuenta_de(c)
    fotos = albumes.lista(cuenta)
    return jsonify([k | dict(albumes=[a for a in fotos if a["carpeta"] == k["id"]]) for k in carpetas.tipos(cuenta)])


@app.post("/api/<c>/carpetas")
def nueva_carpeta(c):
    d = request.get_json(silent=True) or {}
    return jsonify(id=carpetas.crear(cuenta_de(c), str(d.get("nombre", "")), d.get("tipo"), str(d.get("nota", "")), str(d.get("marca", ""))))


@app.post("/api/<c>/carpetas/<int(signed=True):k>")
def cambiar_carpeta(c, k):
    carpetas.cambiar(cuenta_de(c), k, request.get_json(silent=True) or {})
    LLEGARON.set()
    return jsonify(ok=True)


@app.post("/api/<c>/carpetas/<int(signed=True):k>/ordenar/<que>")
def ordenar_carpeta(c, k, que):
    cuenta, d = cuenta_de(c), request.get_json(silent=True) or {}
    if que == "juntar":
        r = dict(n=carpetas.juntar(cuenta, k, int(d.get("a", 0))))
    elif que == "duplicar":
        r = dict(id=carpetas.duplicar(cuenta, k))
    elif que == "eliminar":
        r = dict(n=carpetas.eliminar(cuenta, k, d.get("con_archivos") is True))
    else:
        raise KeyError(que)
    espacio.olvidar(cuenta)
    LLEGARON.set()
    return jsonify(r)


@app.post("/api/<c>/carpetas/<int(signed=True):k>/empezar")
def empezar_a_editar(c, k):
    n = carpetas.empezar(cuenta_de(c), k)
    LLEGARON.set()
    return jsonify(n=n)


@app.get("/api/<c>/carpetas/<int(signed=True):k>/destinos")
def ver_destinos(c, k):
    return jsonify(destino.momentos(cuenta_de(c), k))


@app.get("/api/<c>/viejos")
def ver_viejos(c):
    return jsonify([{k: m[k] for k in ("id", "sha", "tipo", "segundos")} for m in espacio.viejos(cuenta_de(c))])


@app.post("/api/<c>/espacio")
def cuidar_espacio(c):
    cuenta, d = cuenta_de(c), request.get_json(silent=True) or {}
    if "limpiar" in d:
        instagram.guardar_ajustes(cuenta, limpiar=d["limpiar"] is True)
    if d.get("limite"):
        espacio.poner_limite(str(d["limite"]), int(d.get("valor", -1)))
    if d.get("despues") is True:      # preguntar de nuevo en un mes
        instagram.guardar_ajustes(cuenta, viejos_hasta=time.time() + 30 * 86400)
    espacio.olvidar(cuenta)
    DESPERTAR.set()
    return jsonify(ok=True)


@app.post("/api/<c>/sin_ejemplos")
def seguir_sin_ejemplos(c):
    instagram.guardar_ajustes(cuenta_de(c), sin_entrenar=True)
    LLEGARON.set()
    return jsonify(ok=True)


@app.post("/api/<c>/vaciar")
def vaciar_revisar(c):
    return jsonify(n=carpetas.vaciar(cuenta_de(c)))


@app.post("/api/<c>/stickers")
def cambiar_stickers(c):
    """Escritos en la historia, que sale sola, o puestos a mano por la persona."""
    mano = (request.get_json(silent=True) or {}).get("mano") is True
    instagram.guardar_ajustes(cuenta_de(c), stickers_mano=mano)
    return jsonify(mano=mano)


@app.post("/api/<c>/menciones")
def cambiar_menciones(c):
    """Las cuentas que se mencionan solas en cada historia que publica Estudio."""
    cuenta = cuenta_de(c)
    quienes = propuestas._usuarios((request.get_json(silent=True) or {}).get("quienes"), 3)
    if (conectado(cuenta)[0] or "").lower() in quienes:
        raise ValueError("Esa es esta misma cuenta. Escribe la otra.")
    instagram.guardar_ajustes(cuenta, menciones=quienes, mencion_aviso="")
    return jsonify(menciones=quienes)


@app.post("/api/<c>/visto")
def pedir_visto(c):
    si, cuenta = (request.get_json(silent=True) or {}).get("si") is True, cuenta_de(c)
    instagram.guardar_ajustes(cuenta, visto_bueno=si)
    return jsonify(si=si)


@app.post("/api/<c>/carpetas/<int(signed=True):k>/referencia")
def referencia(c, k):
    """Fotos y videos ya editados: se miden en segundo plano y se borran del PC."""
    cuenta = cuenta_de(c)
    donde, n = carpetas.ambito(cuenta, carpetas.ver(cuenta, k)["id"]), 0
    if not request.files:
        muestras.olvidar(donde)
        estilo.olvidar(donde)
    for _, f in request.files.items(multi=True):
        ext = Path(f.filename or "").suffix.lower() or TIPOS.get(f.mimetype, "")
        if ext in ingesta.VIDEOS | ingesta.FOTOS:
            final = muestras.carpeta(donde) / f"{uuid.uuid4().hex}{ext}"
            f.save(final.with_suffix(".parcial"))
            final.with_suffix(".parcial").rename(final)
            n += 1
    DESPERTAR.set()
    return jsonify(recibidos=n)


@app.post("/api/<c>/carpetas/<int(signed=True):k>/ejemplos")
def cambiar_ejemplos(c, k):
    """Quitar ejemplos de Training, o pasarlos a otra carpeta."""
    d, cuenta = request.get_json(silent=True) or {}, cuenta_de(c)
    a, destino = d.get("a"), None
    if a is not None:
        destino = carpetas.ambito(cuenta, carpetas.ver(cuenta, int(a))["id"])
        if int(a) == k:
            raise ValueError("Ya está en esa carpeta")
    n = muestras.cambiar(carpetas.ambito(cuenta, carpetas.ver(cuenta, k)["id"]), [str(x) for x in d.get("ids", [])], destino)
    DESPERTAR.set()
    return jsonify(n=n)


@app.get("/api/<c>/ejemplo/<int(signed=True):k>/<id_>.jpg")
def tapa_ejemplo(c, k, id_):
    if not id_.replace("-", "").isalnum():
        raise KeyError(id_)
    cuenta = cuenta_de(c)
    a = muestras.tapa(carpetas.ambito(cuenta, carpetas.ver(cuenta, k)["id"]), id_)
    return send_from_directory(a.parent, a.name, max_age=86400)


@app.post("/api/<c>/crear")
def crear_a_mano(c):
    d, cuenta = request.get_json(silent=True) or {}, cuenta_de(c)
    pid = agenda.a_mano(cuenta, d.get("formato"), [int(x) for x in d.get("medios", [])])
    DESPERTAR.set()
    return jsonify(id=pid)


@app.post("/api/<c>/elegidos")
def cambiar_elegidos(c):
    """Mover, apartar o recuperar varios de una vez."""
    d, cuenta = request.get_json(silent=True) or {}, cuenta_de(c)
    ids, que = [int(x) for x in d.get("medios", [])][:600], d.get("que")
    if que not in ("mover", "apartar", "recuperar", "borrar", "training"):
        raise KeyError(que)
    campo, valor = ("carpeta", carpetas.ver(cuenta, int(d.get("carpeta", 0)))["id"]) if que == "mover" else \
        ("estado", "descartada" if que == "apartar" else "disponible")
    with cuenta.db() as con:
        if que != "recuperar":      # lo que está en una propuesta sin tocar se suelta; lo que ya trabajaste se respeta
            usados = con.execute(f"SELECT DISTINCT p.id,p.estado,p.tocado,p.nota FROM posts p JOIN post_medios x ON x.post_id=p.id"
                                 f" WHERE x.medio_id IN ({','.join('?' * len(ids))})", ids).fetchall()
            if any(p["estado"] != "propuesto" or p["tocado"] or p["nota"] for p in usados):
                raise ValueError("Algo de lo elegido está en una publicación aprobada o que ya editaste. Rechaza esa propuesta primero.")
            carpetas.deshacer(cuenta, con, [p["id"] for p in usados])
        if que not in ("borrar", "training"):
            con.execute(f"UPDATE medios SET {campo}=? WHERE id IN ({','.join('?' * len(ids))}) AND estado<>'error'"
                        " AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=medios.id)", (valor, *ids))
    n, fallas = carpetas.borrar(cuenta, ids) if que == "borrar" else (0, 0)
    if que == "training":
        n = carpetas.a_training(cuenta, ids, carpetas.ver(cuenta, int(d.get("carpeta", 0)))["id"])
        DESPERTAR.set()
    espacio.olvidar(cuenta)
    if fallas:
        raise ValueError(f"No pude borrar {fallas}: se están usando ahora. Prueba de nuevo en un minuto.")
    LLEGARON.set()
    return jsonify(ok=True)


@app.get("/api/<c>/gustos")
def ver_gustos(c):
    return jsonify(gustos.ver(cuenta_de(c)) | dict(canciones=ritmo.lista(cuenta_de(c))))


@app.post("/api/<c>/gustos")
def cambiar_gustos(c):
    cuenta = cuenta_de(c)
    if request.files.get("archivo"):
        gustos.sumar_letra(cuenta, request.files["archivo"])
    else:
        gustos.cambiar(cuenta, g.persona, request.get_json(silent=True) or {})
    return ver_gustos(c)


@app.get("/api/<c>/letras/<archivo>")
def ver_letra(c, archivo):
    return send_from_directory(gustos.ruta_letra(cuenta_de(c), archivo), archivo, max_age=86400)


@app.post("/api/<c>/letras/aplicar")
def aplicar_letras(c):
    """Rehace, con la tipografía nueva, las propuestas que siguen por revisar."""
    with cuenta_de(c).db() as con:
        n = con.execute("UPDATE posts SET version=version+1, render='pendiente' WHERE estado='propuesto' AND receta LIKE '%\"externa\"%' AND receta NOT LIKE '%\"final\": true%'").rowcount
    return jsonify(n=n)


@app.post("/api/<c>/ideas")
def pedir_ideas(c):
    d, cuenta = request.get_json(silent=True) or {}, cuenta_de(c)
    n, que = max(1, min(20, int(d.get("n", 3)))), str(d.get("texto", "")).strip()[:1500]
    k = carpetas.ver(cuenta, int(d["carpeta"]))["nombre"] if d.get("carpeta") else ""
    voz = dict(off="voz en off, que grabo después", clip="usa lo que ya se dice en los videos", nada="sin voz, solo música y textos", mezcla="combina lo que se dice en los videos con voz en off").get(d.get("voz"), "")
    buzon.dejar(g.persona, cuenta.id, "idea", f"{f'Carpeta {k}: ' if k else ''}quiero {n} {'propuesta nueva' if n == 1 else 'propuestas nuevas'}.{f' Lo que busco: {que}' if que else ''}{f' Voz: {voz}.' if voz else ''}", "Revisar")
    return jsonify(ok=True)


@app.post("/api/<c>/variar")
def que_variar(c):
    d, cuenta = request.get_json(silent=True) or {}, cuenta_de(c)
    if d.get("clave") not in variar.NOMBRES:
        raise ValueError("Eso no se puede variar")
    apagados = set(instagram.ajustes(cuenta).get("sin_variar", [])) - {d["clave"]}
    instagram.guardar_ajustes(cuenta, sin_variar=sorted(apagados | (set() if d.get("si") is True else {d["clave"]})))
    return jsonify(ok=True)


def cuenta_de(id_):
    return base.Cuenta(id_).preparar()


def ver_post(cuenta, con, p):
    d = {k: p[k] for k in p.keys()}
    d["opciones"], d["receta"], d["previsto"] = json.loads(p["opciones"]), json.loads(p["receta"] or "{}"), json.loads(p["previsto"] or "null")
    fila = con.execute("SELECT nombre FROM carpetas WHERE id=?", (p["carpeta"],)).fetchone()
    d["proyecto"] = fila[0] if fila else ""
    d["paso"], d["paso_cc"] = montaje.paso((cuenta.id, p["id"])), montaje.paso((cuenta.id, p["id"], "cc"))
    if d["receta"].get("externa"):
        d["voces"] = [montaje.ruta_voz(cuenta, p["id"], i).stat().st_mtime if montaje.ruta_voz(cuenta, p["id"], i).is_file() else 0 for i in range(len(d["receta"]["externa"].get("plan", {}).get("partes", [])))]
        shas = {c["s"] for q in d["receta"]["externa"].get("plan", {}).get("partes", []) for c in q.get("cortes_off") or q["cortes"]}
        con_voz = {r[0] for r in con.execute(f"SELECT sha FROM medios WHERE habla=1 AND sha IN ({','.join('?' * len(shas))})", list(shas))}
        d["hablan"] = [any(c["s"] in con_voz for c in q.get("cortes_off") or q["cortes"]) for q in d["receta"]["externa"].get("plan", {}).get("partes", [])]
    d["archivos"] = edicion.archivos(cuenta, p)
    if p["formato"] == "historia":
        d["sticker"] = historias.ver_sticker(cuenta, con, p)
    d["medios"] = [dict(m) for m in con.execute(
        "SELECT m.id,m.sha,m.tipo,m.especie,m.animal,m.lugar,m.tomada,m.segundos,m.habla FROM post_medios x JOIN medios m ON m.id=x.medio_id"
        " WHERE x.post_id=? ORDER BY x.orden", (p["id"],))]
    if not d["medios"]:      # una historia no ocupa el material
        d["medios"] = [historias.medio(cuenta, con, p)]
    for m in d["medios"]:
        m["animal"] = json.loads(m["animal"]) if m["animal"] else None
    return d


@app.get("/api/cuentas")
def cuentas():
    ajenas = {c for p in acceso.personas() if p["id"] != g.persona["id"] for c in p["cuentas"]}
    mias = sorted((i for i in base.ids() if acceso.puede(g.persona, i)), key=lambda i: (i not in g.persona["cuentas"], i in ajenas, i))
    return jsonify([dict(id=i, nombre=(c := base.Cuenta(i)).perfil["nombre"], usuario=conectado(c)[0], dibujo=_dibujo(c)) for i in mias])   # la propia primero


DIBUJOS = dict(zorro=r"\baves?\b|p[aá]jar|birds?", delfin=r"nutri|comida|receta|cocina|salud|wellness|holistic", camara=r"foto|viaje|travel|aventura|lens")


def _dibujo(cuenta):
    """El dibujo de su círculo, según de qué se trata la cuenta."""
    t = f"{cuenta.id} {cuenta.perfil.get('nombre', '')} {cuenta.perfil.get('tema', '')}".lower()
    return next((k for k, r in DIBUJOS.items() if re.search(r, t)), "")


def _claves_por_vencer():
    """De todas las cuentas que esta persona ve: así el aviso sale aunque esté mirando otra."""
    xs = [(base.Cuenta(i), i) for i in base.ids() if acceso.puede(g.persona, i)]
    return [dict(cuenta=i, nombre=c.perfil["nombre"], **x) for c, i in xs if (x := musica_ig.por_vencer(c))]


@app.get("/api/<c>/estado")
def estado(c):
    cuenta = cuenta_de(c)
    with cuenta.db() as con:
        posts = [ver_post(cuenta, con, p) for p in con.execute(
            "SELECT * FROM posts WHERE estado IN ('propuesto','aprobado','listo','publicando') ORDER BY coalesce(programado, id)")]
        en_prueba = [dict(id=r["id"], caption=r["caption"], enlace=r["enlace"], publicado=r["publicado"], modo=r["prueba"], sha=r["sha"],
                          datos=json.loads(r["datos"] or "{}")) for r in con.execute(
            "SELECT p.*, m.sha, (SELECT datos FROM metricas t WHERE t.post_id=p.id ORDER BY rowid DESC LIMIT 1) datos FROM posts p"
            " JOIN post_medios x ON x.post_id=p.id AND x.orden=0 JOIN medios m ON m.id=x.medio_id WHERE p.estado='publicado'"
            " AND p.prueba IN ('MANUAL','SS_PERFORMANCE') AND p.publicado>? ORDER BY p.publicado DESC", (time.time() - 30 * 86400,))]
        cuentas_medios = {r[0]: r[1] for r in con.execute("SELECT estado, count(*) FROM medios GROUP BY estado")}
        publicados = con.execute("SELECT count(*) FROM posts WHERE estado='publicado'").fetchone()[0]
        publicadas = {r[0]: r[1] for r in con.execute("SELECT coalesce(carpeta,0), count(*) FROM posts WHERE estado='publicado' GROUP BY 1")}
        semana = con.execute("SELECT count(*) FROM posts WHERE estado='publicado' AND publicado>?",
                             (time.time() - 7 * 86400,)).fetchone()[0]
    return jsonify(nombre=cuenta.perfil["nombre"], posts=posts, material=agenda.material(cuenta), medios=cuentas_medios,
                   publicados=publicados, publicadas=publicadas, semana=semana, semanal=agenda.semanal(cuenta), topes=agenda.TOPE,
                   estilo=bool(estilo.leer(cuenta)), ia_error=IA[cuenta.id]["error"],
                   variantes=variar.para_pantalla(cuenta), estilo_video=muestras.resumen(cuenta)["listo"], espera=carpetas.en_espera(cuenta), simple=bool(estilo_capcut.sigue(cuenta)), en_prueba=en_prueba, creando=editor.avance(cuenta), letras=gustos.archivos(cuenta), captions=estilo_capcut.vista(cuenta), nube=bool(capcut_pc.carpeta()) and not prueba.es(cuenta.id), pedidos=buzon.estados(cuenta), acabado=acabado.de_siempre(cuenta), stickers_mano=bool(instagram.ajustes(cuenta).get("stickers_mano")), menciones=instagram.ajustes(cuenta).get("menciones") or [], mencion_aviso=instagram.ajustes(cuenta).get("mencion_aviso", ""), preguntas=buzon.preguntas(cuenta), avisos=[] if prueba.es(cuenta.id) else avisos.ver(cuenta, g.persona), reservados=[t for t in instagram.ajustes(cuenta).get("reservados") or [] if t > time.time()], oido=oir.estado(), musica_ig=musica_ig.acceso(cuenta).get("usuario", ""), claves=_claves_por_vencer(), ahora=ahora.estado(cuenta) if not prueba.es(cuenta.id) else None, buzon=sum(x["estado"] == "nuevo" for x in buzon.ver(g.persona)), entrenada=carpetas.entrenada(cuenta), aprendiendo=sum(muestras.resumen(carpetas.ambito(cuenta, k))["midiendo"] for k in (0, *carpetas.TIPO_DE)), espacio=espacio.resumen(cuenta), visto=carpetas.pide_visto(cuenta),
                   prueba=prueba.es(cuenta.id), ia=captions.disponible() and not prueba.es(cuenta.id), animales=cuenta.perfil.get("animales", True), entrada=cuenta.entrada.is_dir(),
                   instagram=conectado(cuenta)[0], auto=instagram.ajustes(cuenta)["auto"], tiktok=para_tiktok(cuenta),
                   version=version.actual(), cola=ingesta.en_cola(cuenta))


def para_tiktok(cuenta):
    """Los reels que se pueden mandar, y en qué va cada uno."""
    if prueba.es(cuenta.id) or not tiktok.estado(cuenta)["conectado"]:
        return None
    xs = tiktok._envios(cuenta)
    with cuenta.db() as con:
        ps = con.execute("SELECT id,gancho,caption,hashtags,estado,receta FROM posts WHERE formato='reel' AND render='listo' AND (estado IN ('aprobado','listo') OR estado='publicado' AND publicado>?) ORDER BY coalesce(publicado,programado) DESC LIMIT 12", (time.time() - 7 * 86400,)).fetchall()
    return [dict(id=p["id"], titulo=p["gancho"], texto="\n\n".join(t for t in (p["caption"], p["hashtags"]) if t), tapa=(json.loads(p["receta"] or "{}").get("externa") or {}).get("tapa", ""), paso=xs.get(str(p["id"]), {}).get("paso", ""), error=xs.get(str(p["id"]), {}).get("error", "")) for p in ps]


@app.get("/api/<c>/medios")
def medios(c):
    cuenta = cuenta_de(c)
    with cuenta.db() as con:
        return jsonify([dict(r) for r in con.execute(
            "SELECT m.id,m.sha,m.tipo,m.nombre,m.calidad,m.especie,m.estado,m.tomada,m.segundos,m.carpeta,p.estado AS uso"
            " FROM medios m LEFT JOIN post_medios x ON x.medio_id=m.id LEFT JOIN posts p ON p.id=x.post_id"
            " ORDER BY m.tomada DESC LIMIT 600")])


@app.post("/api/<c>/subir")
def subir(c):
    """Desde la app (varios archivos) o desde un Atajo del iPhone."""
    cuenta = cuenta_de(c)
    archivos = [f for _, f in request.files.items(multi=True)]
    if not archivos:
        raise ValueError("No llegó ningún archivo")
    if not cuenta.entrada.is_dir():
        raise ValueError("No encuentro la carpeta de entrada")
    carpeta = carpetas.ver(cuenta, request.args.get("carpeta", 0, int))["id"]
    n = 0
    for f in archivos:
        ext = Path(f.filename or "").suffix.lower() or TIPOS.get(f.mimetype, "")      # algunos atajos mandan el nombre sin extensión
        if ext not in ingesta.FOTOS | ingesta.VIDEOS:
            continue
        clave = uuid.uuid4().hex
        final = cuenta.entrada / f"subida-{clave}-c{carpeta}-{clave}{ext}"
        parcial = final.with_suffix(".parcial")
        f.save(parcial)
        subidas.anotar(cuenta, clave, f.filename or "Desde el atajo", parcial.stat().st_size, carpeta, estado="recibido")
        parcial.rename(final)
        n += 1
    ULTIMA_SUBIDA[cuenta.id] = time.time()
    if request.headers.get("X-Llave"):
        antes = ultimo_atajo(cuenta) or dict(t=0, n=0)
        (cuenta.dir / "atajo.json").write_text(json.dumps(dict(t=time.time(), n=n + (antes["n"] if time.time() - antes["t"] < 1800 else 0))), "utf-8")
    LLEGARON.set()
    return jsonify(recibidos=n, ignorados=len(archivos) - n)


@app.post("/api/<c>/trozo")
def subir_trozo(c):
    """Un pedazo de un archivo. Si se corta la conexión o cambias de app, sigue donde quedó."""
    cuenta, q = cuenta_de(c), request.args
    ext, ref = Path(q.get("nombre", "")).suffix.lower() or TIPOS.get(q.get("tipo", ""), ""), q.get("ref") == "1"
    if ext not in ingesta.FOTOS | ingesta.VIDEOS:
        raise ValueError("Ese tipo de archivo no sirve")
    if (request.content_length or 0) > 16 * 1024 ** 2:
        raise ValueError("Trozo demasiado grande")
    carpeta, clave, tam = carpetas.ver(cuenta, q.get("carpeta", 0, int))["id"], q.get("clave", ""), q.get("tam", 0, int)
    if carpeta < 0 and not ref:
        raise ValueError("Ahí solo van ejemplos")
    destino = muestras.carpeta(carpetas.ambito(cuenta, carpeta)) / f"{clave}{ext}" if ref else cuenta.entrada / f"subida-{clave}-c{carpeta}-{clave}{ext}"
    hay = subidas.trozo(cuenta, clave, q.get("nombre", ""), ext, tam, carpeta, ref, q.get("desde", 0, int), request.get_data(), destino)
    if not ref:
        ULTIMA_SUBIDA[cuenta.id] = time.time()
    if hay == tam:
        (DESPERTAR if ref else LLEGARON).set()
    return jsonify(hay=hay)


@app.get("/api/<c>/subidas")
def ver_subidas(c):
    return jsonify(subidas.lista(cuenta_de(c)))


@app.post("/api/<c>/subidas/limpiar")
def limpiar_subidas(c):
    subidas.limpiar(cuenta_de(c), True)
    return jsonify(ok=True)


def aprobar(cuenta, con, p, prueba="", turno=None):
    """Le da su turno de la agenda: el que ya aceptaste, o el próximo libre."""
    if (propuestas.externa(p) or {}).get("demo"):
        raise ValueError("Este es solo para probar CapCut. No se publica.")
    if p["estado"] != "propuesto":
        raise ValueError("Ese contenido ya fue revisado")
    if p["render"] != "listo":
        raise ValueError("Todavía se está editando")
    if p["formato"] != "historia" and not p["caption"].strip():
        raise ValueError("Falta el caption")
    if prueba not in ("", "MANUAL", "SS_PERFORMANCE"):
        raise ValueError("Esa forma de publicar no existe")
    ex = propuestas.externa(p)
    cr = (ritmo.leer(cuenta, ex["plan"]["musica"].get("id", "")) or {}).get("credito") if ex and not ex.get("final") and ex.get("plan", {}).get("musica") else ""
    if cr and cr not in p["caption"]:
        con.execute("UPDATE posts SET caption=? WHERE id=?", (f"{p['caption'].rstrip()}\n\n{cr}"[:2200], p["id"]))
    con.execute("UPDATE posts SET estado='aprobado', programado=?, prueba=? WHERE id=?", (turno if turno and turno > time.time() + 600 else agenda.siguiente_turno(cuenta, con, p["formato"]), prueba, p["id"]))
    agenda.en_orden(con, p["gancho"])


@app.get("/api/<c>/agenda/propuesta")
def ver_agenda_propuesta(c):
    """Lo elegido, en el orden y los días que conviene. No agenda nada."""
    cuenta = cuenta_de(c)
    with cuenta.db() as con:
        nuevas, fechadas = agenda.elegidas(con), agenda.movibles(con)
        ps, turnos, reservados = agenda.repartir(cuenta, con, [*nuevas, *fechadas] if nuevas else [])
        return jsonify(ids=[p["id"] for p in ps], turnos=turnos, reservados=reservados, movidas=[p["id"] for p in fechadas] if nuevas else [], **_plan_historias(cuenta, con, ps, turnos, request.args.get("todo") == "1"))


def _plan_historias(cuenta, con, ps, turnos, todo):
    """Cómo quedan las historias al lado de esa agenda, y qué lleva cada semana."""
    mapa = plan.temas(cuenta)
    feed = [(t, plan.tema(mapa, p)) for p, t in zip(ps, turnos)]
    suyos = {p["id"] for p in ps}
    hs, todas = plan.historias(cuenta, con, feed, suyos, nuevas=todo), plan.series(con)
    nombres = {f"carpeta {r[0]}": r[1] for r in con.execute("SELECT id,nombre FROM carpetas")}
    return dict(historias=[dict(ids=[p["id"] for p in todas[k]], cuando=t, porque=x) for k, t, x in hs], esperan=plan.esperan(cuenta, con, feed, suyos),
                semanas=plan.resumen([(t, p["formato"], plan.tema(mapa, p)) for p, t in zip(ps, turnos)], [(t, plan.tema(mapa, todas[k][0])) for k, t, _ in hs], nombres))


@app.post("/api/<c>/agenda/historias")
def ver_historias_con(c):
    """Cambiaste el orden: las historias se acomodan a eso. No agenda nada."""
    cuenta, d = cuenta_de(c), request.get_json() or {}
    with cuenta.db() as con:
        suyas = {p["id"]: p for p in [*agenda.elegidas(con), *agenda.movibles(con)]}
        ps = [suyas[int(i)] for i in d.get("ids", []) if int(i) in suyas]
        return jsonify(_plan_historias(cuenta, con, ps, [float(t) for t in d.get("turnos", [])][:len(ps)], d.get("todo") is True))


@app.post("/api/<c>/agenda/propuesta")
def aceptar_agenda(c):
    cuenta, d = cuenta_de(c), request.get_json() or {}
    ids, turnos, reservados = [int(x) for x in d.get("ids", [])], [float(x) for x in d.get("turnos", [])], [float(x) for x in d.get("reservados", [])]
    with cuenta.db() as con:
        ps = {p["id"]: p for p in agenda.elegidas(con)}
        fechadas = {p["id"]: p for p in agenda.movibles(con) if p["id"] in ids}
        ps |= fechadas
        if not ids and d.get("historias") is not True or len(set(ids)) != len(ids) or any(i not in ps for i in ids):
            raise ValueError("Algo cambió mientras mirabas. Vuelve a abrir la agenda")
        espera, libres = 0, set(agenda.dias_libres(cuenta, con, 400, sin=fechadas))      # los días que se vieron en pantalla, si siguen libres
        if len(turnos) != len(ids) or len({*turnos, *reservados}) != len(turnos) + len(reservados) or not {*turnos, *reservados} <= libres:
            raise ValueError("Algo cambió mientras mirabas. Vuelve a abrir la agenda")
        con.executemany("UPDATE posts SET programado=NULL WHERE id=?", [(i,) for i in fechadas])
        for i, t in zip(ids, turnos):
            if i in fechadas:
                con.execute("UPDATE posts SET programado=? WHERE id=?", (t, i))
                continue
            p, ex = ps[i], propuestas.externa(ps[i])
            if p["render"] == "listo" and (not ex or ex.get("alta")):
                aprobar(cuenta, con, p, turno=t)
            elif ex:      # su video todavía se crea: entra a la agenda al terminar, en su día
                r = json.loads(p["receta"])
                r["externa"] |= dict(agendar=True, turno=t)
                con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), i))
                espera += 1
            else:
                raise ValueError("Una de las fotos todavía se está preparando. Prueba en un minuto")
    if ids:
        instagram.guardar_ajustes(cuenta, reservados=reservados)
    hs = plan.agendar_historias(cuenta, nuevas=d.get("historias") is True)["dias"]      # sin todo revisado, solo se acomodan las que ya tenían fecha
    DESPERTAR.set()
    return jsonify(n=len(ids), espera=espera, historias=hs)


@app.post("/api/<c>/historias")
def mover_historias(c):
    """Una serie de historias se mueve junta: agendar, corregir un texto, quitar o publicar."""
    d, cuenta = request.get_json(silent=True) or {}, cuenta_de(c)
    que = d.get("que")
    if que == "publicar" and not conectado(cuenta)[1]:
        raise ValueError("Falta terminar de conectar Instagram en Ajustes")
    r = historias.cambiar(cuenta, str(d.get("serie", "")), que, d)
    DESPERTAR.set()
    return jsonify(r)


@app.get("/api/<c>/posts/<int:pid>/ensayo")
def ensayar_subida(c, pid):
    """Lo mismo que se mira antes de publicar, sin tocar el video ni hablar con Instagram. Solo lee."""
    cuenta = cuenta_de(c)
    real = prueba.original(cuenta)
    with cuenta.db() as con:
        p = con.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
        if not p:
            raise KeyError(pid)
        turno = agenda.siguiente_turno(cuenta, con, p["formato"])
    ex, xs = propuestas.externa(p) or {}, edicion.archivos(cuenta, p) if p["render"] == "listo" else []
    r = cuenta.listos / xs[0] if xs else None
    usuario, texto = conectado(real)[0], "\n\n".join(t for t in (p["caption"], p["hashtags"]) if t)
    hay = lambda ok, si, no: dict(ok=bool(ok), texto=si if ok else no)
    revisa = [hay(r and r.is_file(), f"El video está listo y pesa {r.stat().st_size / 2 ** 20:.0f} MB" if r and r.is_file() else "", "El video todavía se está creando"),
              hay((cuenta.listos / str(pid) / "portada.jpg").is_file(), "La portada está lista", "No hay portada: Instagram usaría el segundo 1 del video"),
              hay(p["caption"].strip() and len(texto) <= 2200, f"El caption cabe: {len(texto)} de 2200 letras", "El caption es muy largo" if p["caption"].strip() else "Falta el caption"),
              hay(usuario, f"Instagram está conectado a @{usuario}", "Falta conectar Instagram en Ajustes"),
              hay(tailscale.enlace_publico(), "El enlace por donde Instagram recoge el video está activo", "Falta activar el enlace de publicación en Ajustes")]
    return jsonify(turno=turno, auto=bool(instagram.ajustes(real)["auto"]), usuario=usuario or "", caption=texto, revisa=revisa, final=bool(ex.get("final")),
                   etiquetas=ex.get("etiquetas") or [], colab=ex.get("colab") or [])


@app.get("/api/<c>/posts/<int:pid>/linea")
def ver_linea(c, pid):
    return jsonify(linea.ver(cuenta_de(c), pid))


@app.get("/api/<c>/posts/<int:pid>/linea/<sha>.jpg")
def cuadro_linea(c, pid, sha):
    r = linea.cuadro(cuenta_de(c), pid, sha, request.args.get("t", 0., float), request.args.get("z", ""))
    return send_from_directory(r.parent, r.name, max_age=86400)


@app.get("/api/<c>/posts/<int:pid>/linea/<sha>.mp4")
def tramo_linea(c, pid, sha):
    q = request.args
    r = linea.tramo(cuenta_de(c), pid, sha, q.get("a", 0., float), q.get("d", 2., float), q.get("v", 1., float), q.get("z", ""))
    return send_from_directory(r.parent, r.name, max_age=3600)


@app.get("/api/<c>/posts/<int:pid>/acabado/<t>-<int:f>.m4a")
def oir_acabado(c, pid, t, f):
    """La voz de este video con ese acabado, para compararla antes de elegir."""
    cuenta, d = cuenta_de(c), acabado.limpio(dict(t=t, f=f))
    with cuenta.db() as con:
        p = con.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
    ex = p and propuestas.externa(p)
    if not ex or not d:
        raise KeyError(pid)
    r = acabado.muestra(cuenta, pid, ex["plan"], d)
    return send_from_directory(r.parent, r.name, max_age=0)


@app.post("/api/<c>/posts/<int:pid>/nube")
def a_la_nube(c, pid):
    """El proyecto va al CapCut del PC, que lo sube solo a la nube: de ahí se abre en el celular o en el Mac."""
    cuenta = cuenta_de(c)
    if not capcut_pc.carpeta():
        raise ValueError("CapCut no está instalado en el PC")
    if _zip_capcut(cuenta, pid).stat().st_size > 480 * 2 ** 20:
        raise ValueError("Este proyecto pesa más de lo que CapCut sube solo (500 MB). Llévalo directo al Mac.")
    with cuenta.db() as con:
        p = con.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
        r = json.loads(p["receta"] or "{}")
        if (r["externa"].get("nube") or {}).get("paso") in ("pedido", "copiado", "subiendo") and r["externa"]["nube"]["version"] == p["version"] and not r["externa"]["nube"].get("lento"):
            raise ValueError("Ya se está subiendo")
        r["externa"]["nube"] = dict(paso="pedido", version=p["version"], pide=r["externa"]["capcut"], fecha=time.time())
        con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), pid))
    LLEGARON.set()
    return jsonify(ok=True)


@app.post("/api/<c>/posts/<int:pid>/abrir_capcut")
def abrir_en_este_pc(c, pid):
    """Desde el navegador de este mismo PC: el proyecto queda en CapCut y CapCut se abre."""
    cuenta = cuenta_de(c)
    with cuenta.db() as con:
        p = con.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
    ex = propuestas.externa(p) if p else None
    if not ex:
        raise KeyError(pid)
    n = ex.get("nube") or {}
    nombre, listo = capcut_pc.abrir_aqui(_zip_capcut(cuenta, pid), ex["capcut"], n.get("nombre", "") if n.get("version") == p["version"] else "")
    with cuenta.db() as con:      # la misma copia sube sola a la nube: no hace falta mandar otra
        r = json.loads(con.execute("SELECT receta FROM posts WHERE id=?", (pid,)).fetchone()[0])
        v = r["externa"].get("nube") or {}
        if v.get("nombre") != nombre or v.get("version") != p["version"]:
            r["externa"]["nube"] = dict(paso="subiendo" if listo else "copiado", version=p["version"], pide=ex["capcut"], fecha=time.time(), nombre=nombre, abierto=time.time())
            con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r), pid))
    return jsonify(nombre=nombre, abierto=listo)


def _zip_capcut(cuenta, pid):
    r = cuenta.listos / str(pid) / "capcut.zip"
    if not r.is_file():
        raise ValueError("El proyecto de CapCut todavía no está. Espera a que termine de crearse.")
    return r


@app.get("/api/<c>/posts/<int:pid>/capcut")
def ver_capcut(c, pid):
    """Los archivos del proyecto, para que el navegador del Mac los deje en la carpeta de CapCut."""
    with zipfile.ZipFile(_zip_capcut(cuenta_de(c), pid)) as z:
        xs = [(i.filename, i.file_size) for i in z.infolist() if not i.is_dir()]
        carpetas_ = [i.filename for i in z.infolist() if i.is_dir()]
    return jsonify(carpeta=xs[0][0].split("/")[0], archivos=xs, vacias=carpetas_)


@app.get("/api/<c>/posts/<int:pid>/capcut/<path:cual>")
def bajar_capcut(c, pid, cual):
    z = zipfile.ZipFile(_zip_capcut(cuenta_de(c), pid))
    try:
        tam, f = z.getinfo(cual).file_size, z.open(cual)
    except KeyError:
        z.close()
        raise

    def trozos():
        with z, f:
            while x := f.read(1 << 20):
                yield x
    return Response(trozos(), mimetype="application/octet-stream", headers={"Content-Length": str(tam)})


@app.get("/api/<c>/aprendido")
def ver_aprendido(c):
    d = corrige.leer(cuenta_de(c))
    van = corrige.activas(d)
    return jsonify(videos=len(final.leer(cuenta_de(c))), costumbres=final.costumbres(cuenta_de(c)), reglas=[dict(x, activa=van.get(x["de"]) == x["a"]) for x in sorted(d["reglas"], key=lambda x: -x["fecha"])])


@app.post("/api/<c>/aprendido")
def cambiar_aprendido(c):
    d, cuenta = request.get_json(silent=True) or {}, cuenta_de(c)
    (corrige.quitar if d.get("quitar") else corrige.anotar)(cuenta, str(d.get("de", "")), str(d.get("a", "")))
    return ver_aprendido(c)


@app.get("/api/<c>/pilares")
def ver_pilares(c):
    return jsonify(pilares.leer(cuenta_de(c)))


@app.post("/api/<c>/pilares")
def cambiar_pilares(c):
    d = request.get_json(silent=True) or {}
    return jsonify(pilares.cambiar(cuenta_de(c), str(d.get("seccion", "")), d.get("texto"), bool(d.get("quitar"))))


@app.post("/api/<c>/capcut/estilo")
def aprender_capcut(c):
    """Un proyecto ajustado a mano en CapCut: de ahí salen los captions, las letras y sus medidas."""
    cuenta = prueba.original(cuenta_de(c))
    x = request.get_data(cache=False)
    if len(x) > 30 * 2 ** 20:
        raise ValueError("Ese proyecto es demasiado grande")
    try:
        d = json.loads(x)
        textos, pistas = d["materials"]["texts"], d["tracks"]
    except (ValueError, KeyError, TypeError):
        raise ValueError("CapCut guardó ese proyecto cifrado o en otro formato. Avísame y busco otra forma.") from None
    if not textos:
        raise ValueError("Ese proyecto no tiene textos ni captions")
    casa = cuenta.dir / "capcut" / "estilo"
    casa.mkdir(parents=True, exist_ok=True)
    (casa / f"{time.strftime('%Y%m%d-%H%M%S')}.json").write_text(json.dumps(d, ensure_ascii=False), "utf-8")
    for viejo in sorted(casa.glob("*.json"))[:-5]:
        viejo.unlink(missing_ok=True)
    n, pid = 0, request.args.get("post", 0, int)
    if pid:
        with cuenta_de(c).db() as con:
            p = con.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
        ex = propuestas.externa(p) if p else None
        if ex and corrige.oyo(ex["plan"]) and not ex.get("demo"):
            n = corrige.comparar(cuenta, f"p{pid}", corrige.oyo(ex["plan"]), corrige.de_capcut(d), "CapCut")
        if ex and not ex.get("demo"):
            try:
                n += bool(final.de_capcut(cuenta_de(c), pid, ex, d))
            except (KeyError, TypeError, ValueError, StopIteration, OSError) as e:      # CapCut cambió algo: no estorba
                print(f"[{cuenta.id}] comparar con CapCut: {type(e).__name__} {e}")
    return jsonify(aprendi=n, textos=len(textos), captions=sum(t.get("type") == "subtitle" for t in textos), pistas=len(pistas))


@app.get("/api/<c>/posts/<int:pid>/dichos")
def que_dicen(c, pid):
    """Lo que se dice en los clips de una propuesta, por si la persona quiere usarlo."""
    cuenta = cuenta_de(c)
    with cuenta.db() as con:
        ex = propuestas.externa(propuestas._abierta(cuenta, con, pid))
    x = propuestas.voces_posibles(cuenta, ex["plan"])
    return jsonify(puede=oir.listo(), faltan=sum(v is None for v in x.values()), clips={s: v for s, v in x.items() if v})


@app.post("/api/<c>/posts/<int:pid>/portada")
def cambiar_portada(c, pid):
    k = (request.get_json(silent=True) or {}).get("toma")
    propuestas.rehacer_portada(cuenta_de(c), pid, None if k is None else int(k))
    return jsonify(ok=True)


@app.post("/api/<c>/posts/<int:pid>/voz")
def subir_voz_entera(c, pid):
    cuenta = cuenta_de(c)
    tmp = _recibir_archivo(cuenta, VOCES, ".mp4")
    try:
        return jsonify(partes=propuestas.voz_entera(cuenta, pid, tmp, json.loads(request.form.get("marcas") or "null"), json.loads(request.form.get("corrido") or "null")))
    finally:
        tmp.unlink(missing_ok=True)


@app.post("/api/<c>/posts/<int:pid>/<accion>")
def accion_post(c, pid, accion):
    cuenta, d = cuenta_de(c), request.get_json(silent=True) or {}
    if accion == "redactar":
        if not captions.disponible():
            raise ValueError("Falta la clave de Claude (ANTHROPIC_API_KEY)")
        error = redactar(cuenta, pid)
        if error:
            raise ValueError(error)
        DESPERTAR.set()
    if accion == "metricas":
        aprendizaje.anotar(cuenta, pid, d)
    with cuenta.db() as con:
        p = con.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
        if not p:
            raise KeyError(pid)
        if p["estado"] == "publicando" or (p["pedido"] and accion != "publicar"):
            raise ValueError("Se está publicando ahora mismo")
        propia = propuestas.accion(cuenta, con, p, accion, d, g.persona)
        if p["estado"] == "publicado" and accion in ("guardar", "quitar", "redactar"):
            raise ValueError("Ya está publicado")
        if propia:
            pass
        elif accion == "publicar":
            if p["estado"] not in ("aprobado", "listo"):
                raise ValueError("Primero hay que aprobarlo")
            if ((propuestas.externa(p) or {}).get("plan", {}).get("musica") or {}).get("guia"):
                raise ValueError("Este lleva una canción que se agrega en Instagram. Usa Compartir a mano.")
            if not conectado(cuenta)[1]:
                raise ValueError("Falta terminar de conectar Instagram en Ajustes")
            con.execute("UPDATE posts SET pedido=1, intentos=0, reintentar=0, aviso='' WHERE id=?", (pid,))
        elif accion == "guardar":
            gancho = str(d.get("gancho", p["gancho"]))[:80].strip()
            rehacer = p["formato"] == "reel" and gancho != p["gancho"] and "externa" not in json.loads(p["receta"] or "{}")
            con.execute("UPDATE posts SET tocado=1, gancho=?, caption=?, hashtags=?, version=version+?,"
                        " render=CASE WHEN ? THEN 'pendiente' ELSE render END WHERE id=?",
                        (gancho, str(d.get("caption", p["caption"]))[:2200], str(d.get("hashtags", p["hashtags"]))[:300],
                         int(rehacer), rehacer, pid))
        elif accion == "aprobar":
            aprobar(cuenta, con, p, str(d.get("prueba") or "") if p["formato"] == "reel" else "")
        elif accion == "visto":      # tu visto bueno a unas fotos: la fecha se propone después, con todo lo elegido
            r = json.loads(p["receta"] or "{}")
            if p["estado"] != "propuesto":
                raise ValueError("Ese contenido ya fue revisado")
            con.execute("UPDATE posts SET receta=? WHERE id=?", (json.dumps(r | dict(va=d.get("si") is not False)), pid))
        elif accion == "normal":      # al final va como reel normal
            if p["estado"] not in ("aprobado", "listo"):
                raise ValueError("Ese reel ya salió")
            con.execute("UPDATE posts SET prueba='', aviso='', intentos=0, reintentar=0 WHERE id=?", (pid,))
        elif accion == "motivo":
            if p["estado"] != "rechazado":
                raise ValueError("Solo se explica lo que no va")
            con.execute("UPDATE posts SET motivo=? WHERE id=?", (str(d.get("motivo", ""))[:300].strip(), pid))
        elif accion == "compartido":
            if p["estado"] != "publicado" or not p["prueba"]:
                raise ValueError("Ese reel no está en prueba")
            con.execute("UPDATE posts SET prueba='compartido' WHERE id=?", (pid,))
        elif accion == "rechazar":
            if p["estado"] == "publicado":
                raise ValueError("Ya está publicado")
            DESHACER[c, pid] = dict(estado=p["estado"], programado=p["programado"], medios=[r[0] for r in con.execute("SELECT medio_id FROM post_medios WHERE post_id=? ORDER BY orden", (pid,))], t=time.time())
            con.execute("UPDATE medios SET rechazos=rechazos+1 WHERE id IN (SELECT medio_id FROM post_medios WHERE post_id=?)", (pid,))
            con.execute("DELETE FROM post_medios WHERE post_id=?", (pid,))  # las fotos vuelven a estar libres
            con.execute("UPDATE posts SET estado='rechazado', programado=NULL WHERE id=?", (pid,))
        elif accion == "deshacer":      # No va, sin querer
            x = DESHACER.get((c, pid))
            if p["estado"] != "rechazado" or not x or time.time() - x["t"] > 900:
                raise ValueError("Ya no se puede deshacer")
            ids = x["medios"]
            if con.execute(f"SELECT 1 FROM post_medios WHERE medio_id IN ({','.join('?' * len(ids))})", ids).fetchone():
                raise ValueError("Sus fotos ya están en otra propuesta")
            if x["programado"] and con.execute("SELECT 1 FROM posts WHERE programado=? AND estado IN ('aprobado','listo')", (x["programado"],)).fetchone():
                raise ValueError("Ese horario ya se ocupó")
            con.executemany("INSERT INTO post_medios VALUES(?,?,?)", [(pid, m, i) for i, m in enumerate(ids)])
            con.execute(f"UPDATE medios SET rechazos=max(0,rechazos-1) WHERE id IN ({','.join('?' * len(ids))})", ids)
            con.execute("UPDATE posts SET estado=?, programado=?, motivo='' WHERE id=?", (x["estado"], x["programado"], pid))
            q = con.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
            if q["render"] == "listo" and not edicion.archivos(cuenta, q):      # el espacio se alcanzó a liberar
                con.execute("UPDATE posts SET render='pendiente' WHERE id=?", (pid,))
            DESHACER.pop((c, pid))
        elif accion == "publicado":
            if p["estado"] not in ("aprobado", "listo"):
                raise ValueError("Primero hay que aprobarlo")
            con.execute("UPDATE posts SET estado='publicado', publicado=? WHERE id=?", (time.time(), pid))
        elif accion == "metricas":
            pass  # se guardan arriba
        elif accion == "especie":
            nombre, suyas = str(d.get("especie", ""))[:80].strip(), [int(x) for x in d.get("medios", [])]
            con.execute(f"UPDATE medios SET especie=? WHERE id IN (SELECT medio_id FROM post_medios WHERE post_id=?)"
                        f" AND id IN ({','.join('?' * len(suyas))})", (nombre, pid, *suyas))
            if p["estado"] == "propuesto" and not p["tocado"] and p["ia"]:      # Claude lo reescribe usando el nombre
                con.execute("UPDATE posts SET ia=0, caption='', opciones='[]' WHERE id=?", (pid,))
        elif accion == "edicion":
            if p["estado"] != "propuesto" or d.get("edicion") not in ("perfil", "suave", "original"):
                raise ValueError("Eso no se puede cambiar ahora")
            con.execute("UPDATE posts SET edicion=?, version=version+1, render='pendiente' WHERE id=?", (d["edicion"], pid))
        elif accion == "clips":      # orden nuevo, o clips agregados
            suyos = {r[0] for r in con.execute("SELECT medio_id FROM post_medios WHERE post_id=?", (pid,))}
            libres = {r[0] for r in con.execute("SELECT id FROM medios m WHERE tipo='video' AND estado IN ('disponible','descartada')"
                                                " AND NOT EXISTS(SELECT 1 FROM post_medios x WHERE x.medio_id=m.id)")}
            nuevos = [int(x) for x in d.get("medios", [])]
            if p["estado"] != "propuesto" or p["formato"] != "reel" or not suyos <= set(nuevos) or not set(nuevos) <= suyos | libres \
                    or len(set(nuevos)) != len(nuevos) or len(nuevos) > 12:
                raise ValueError("No se pudo cambiar. Un reel admite hasta 12 clips que no estén en otra propuesta.")
            con.execute("DELETE FROM post_medios WHERE post_id=?", (pid,))
            con.executemany("INSERT INTO post_medios VALUES(?,?,?)", [(pid, m, i) for i, m in enumerate(nuevos)])
            con.executemany("UPDATE medios SET estado='disponible' WHERE id=?", [(m,) for m in nuevos])
            con.execute("UPDATE posts SET receta=?, version=version+1, render='pendiente' WHERE id=?", (json.dumps({k: v for k, v in json.loads(p["receta"] or "{}").items() if k not in ("linea", "versiones", "va")}), pid))
        elif accion == "nota":
            con.execute("UPDATE posts SET nota=? WHERE id=?", (str(d.get("nota", ""))[:600].strip(), pid))
            if p["estado"] == "propuesto" and not p["tocado"]:
                con.execute("UPDATE posts SET ia=0, caption='', opciones='[]' WHERE id=?", (pid,))
        elif accion == "receta":
            if p["estado"] != "propuesto":
                raise ValueError("Solo se cambia antes de aprobar")
            medio = con.execute("SELECT m.tipo,m.habla FROM post_medios x JOIN medios m ON m.id=x.medio_id WHERE x.post_id=? ORDER BY x.orden", (pid,)).fetchone()
            con.execute("UPDATE posts SET receta=?, version=version+1, render='pendiente' WHERE id=?",
                        (variar.cambiar(cuenta, p, medio, d.get("clave"), d.get("valor")), pid))
        elif accion == "version":
            r, n = json.loads(p["receta"] or "{}"), int(d.get("n", 0))
            if p["estado"] != "propuesto" or not 0 <= n < len(r.get("versiones", [])):
                raise ValueError("Esa versión ya no está")
            r |= dict(va=n, linea=r["versiones"][n]["linea"])
            con.execute("UPDATE posts SET receta=?, gancho=?, version=version+1, render='pendiente' WHERE id=?", (json.dumps(r), r["versiones"][n]["gancho"], pid))
        elif accion == "musica":
            if p["estado"] != "propuesto" or p["formato"] != "reel":
                raise ValueError("Solo se cambia en un reel sin aprobar")
            r = json.loads(p["receta"] or "{}")
            r = {k: v for k, v in r.items() if k not in ("musica", "desde", "vol")}
            if d.get("musica"):
                if not ritmo.leer(cuenta, d["musica"]) or d.get("desde") not in ("inicio", "fuerte") or d.get("vol") not in ("solo", "bajo", "medio", "alto"):
                    raise ValueError("Esa canción ya no está")
                r |= dict(musica=d["musica"], desde=d["desde"], vol=d["vol"])
            con.execute("UPDATE posts SET receta=?, version=version+1, render='pendiente' WHERE id=?", (json.dumps(r), pid))
        elif accion == "quitar":
            if p["estado"] != "propuesto":
                raise ValueError("Solo se cambia antes de aprobar")
            quedan = [r[0] for r in con.execute("SELECT medio_id FROM post_medios WHERE post_id=? AND medio_id<>? ORDER BY orden",
                                                (pid, int(d["medio"])))]
            if not quedan:
                raise ValueError("Quedarían muy pocas fotos; mejor recházalo")
            con.execute("DELETE FROM post_medios WHERE post_id=?", (pid,))
            con.executemany("INSERT INTO post_medios VALUES(?,?,?)", [(pid, m, i) for i, m in enumerate(quedan)])
            con.execute("UPDATE medios SET estado='descartada' WHERE id=?", (int(d["medio"]),))
            con.execute("UPDATE posts SET version=version+1, render='pendiente' WHERE id=?", (pid,))
        elif accion != "redactar":
            raise KeyError(accion)
        r = ver_post(cuenta, con, con.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone())
    if accion in ("motivo", "deshacer"):
        buzon.no_van(cuenta)
    DESPERTAR.set()
    LLEGARON.set()
    return jsonify(r)


@app.post("/api/<c>/medios/<int:mid>")
def cambiar_medio(c, mid):
    """Recuperar una foto que la app apartó, o descartar una libre."""
    nuevo = (request.get_json(silent=True) or {}).get("estado")
    if nuevo not in ("disponible", "descartada"):
        raise ValueError("Estado no válido")
    with cuenta_de(c).db() as con:
        if con.execute("SELECT 1 FROM post_medios WHERE medio_id=?", (mid,)).fetchone():
            raise ValueError("Esa foto ya está en una publicación")
        con.execute("UPDATE medios SET estado=? WHERE id=? AND estado<>'error'", (nuevo, mid))
    LLEGARON.set()
    return jsonify(ok=True)


@app.get("/api/<c>/informe")
def informe(c):
    cuenta = cuenta_de(c)
    d = aprendizaje.informe(cuenta)
    with cuenta.db() as con:
        d["seguidores"] = kit.seguidores(con)
    with cuenta.db() as con:
        d["pruebas"] = variar.informe(cuenta, con)
    d["ig"], d["kit"] = kpis.resumen(cuenta), kit.datos(cuenta)
    d["ig"]["publico"] = kit.publico(d["ig"]["publico"])
    d["tendencias"] = captions.tendencias(cuenta)
    return jsonify(d)


@app.post("/api/<c>/seguidores")
def anotar_seguidores(c):
    n = int((request.get_json(silent=True) or {}).get("seguidores") or 0)
    if n < 1:
        raise ValueError("Escribe cuántos seguidores tienes")
    with cuenta_de(c).db() as con:
        con.execute("INSERT INTO metricas VALUES(NULL,?,?)", (time.time(), json.dumps(dict(seguidores=n))))
    return jsonify(ok=True)


@app.post("/api/<c>/kpis")
def actualizar_kpis(c):
    kpis.pedir_ahora(cuenta_de(c))
    DESPERTAR.set()
    return jsonify(ok=True)


@app.get("/api/<c>/ig/<id_>.jpg")
def tapa_ig(c, id_):
    r = send_from_directory(cuenta_de(c).dir / "ig", f"{id_}.jpg", max_age=86400)
    return r


@app.post("/api/<c>/kit/datos")
def guardar_kit(c):
    kit.guardar(cuenta_de(c), request.get_json(silent=True) or {})
    return jsonify(ok=True)


@app.get("/api/<c>/kit/")
def ver_kit(c):
    return kit.pagina(cuenta_de(c))


@app.get("/api/<c>/mini/<sha>.jpg")
def mini(c, sha):
    return send_from_directory(cuenta_de(c).minis, f"{sha}.jpg", max_age=86400)


@app.get("/api/<c>/liviana/<path:ruta>")
def vista_liviana(c, ruta):
    """Una foto chica de lo ya editado, o el primer cuadro de un video: se ve enseguida aunque la conexión sea lenta."""
    r = edicion.liviana(cuenta_de(c), ruta)
    return send_from_directory(r.parent, r.name, max_age=86400)


@app.get("/api/<c>/listo/<path:ruta>")
def archivo_listo(c, ruta):
    return send_from_directory(cuenta_de(c).listos, ruta, max_age=0 if ruta.endswith(".mp4") else 86400)      # a un video se le puede cambiar el sonido


@app.get("/")
def inicio():
    return send_from_directory(WEB, "index.html", max_age=0)


@app.get("/<path:ruta>")
def web(ruta):
    return send_from_directory(WEB, ruta)


# ---------- servidor público: lo único que se ve desde internet ----------
publico = Flask("publico", static_folder=None)


@publico.get("/p/<llave>.<ext>")
def entregar(llave, ext):
    ruta = instagram.PUBLICOS.get(llave)
    if not ruta or ruta.suffix != f".{ext}":
        abort(404)
    return send_from_directory(ruta.parent, ruta.name)


def servir(que, puerto):
    make_server("127.0.0.1", puerto, que, threaded=True, request_handler=Pedido).serve_forever()


class Pedido(WSGIRequestHandler):
    timeout = 120      # una conexión colgada no se queda para siempre

    def log_request(self, *_):
        pass


def registrar():
    """Los mensajes van a un archivo: si la ventana se congela, la app sigue contestando."""
    ruta = base.RAIZ / "registro.txt"
    if ruta.is_file() and ruta.stat().st_size > 2 ** 20:
        ruta.replace(base.RAIZ / "registro_anterior.txt")
    sys.stdout = sys.stderr = open(ruta, "a", encoding="utf-8", buffering=1)
    print(time.strftime("--- %Y-%m-%d %H:%M:%S inicio, versión"), version.actual())


def nueva_cuenta(id_, molde="perfil.toml", **cambios):
    destino = base.CUENTAS / id_
    if destino.exists():
        sys.exit("Esa cuenta ya existe")
    destino.mkdir()
    shutil.copy(base.CUENTAS / "_molde" / molde, destino / "perfil.toml")
    ruta = destino / "perfil.toml"
    texto = ruta.read_text("utf-8")
    for campo, valor in cambios.items():      # las comillas y escapes de JSON son válidos en TOML
        texto = re.sub(rf"(?m)^{campo} = .*$", lambda _: f"{campo} = {json.dumps(valor, ensure_ascii=False)}", texto, count=1)
    ruta.write_text(texto, "utf-8")
    base.Cuenta(id_).preparar()
    print(f"Lista. Edita cuentas/{id_}/perfil.toml")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "nueva-cuenta":
        nueva_cuenta(sys.argv[2])
        sys.exit()
    if not base.ids():
        nueva_cuenta("pajaros", "pajaros.toml")
    VIDEO[0] = video.funciona()
    for i in base.ids():      # lo que falló antes de actualizar merece otro intento
        with base.Cuenta(i).preparar().db() as con:
            con.execute("UPDATE posts SET render='pendiente', aviso='' WHERE render='error' AND estado IN ('propuesto','aprobado','listo')")
    if not VIDEO[0]:
        print("AVISO: el programa de video no abre. Los carruseles funcionan; los reels no.")
    c = acceso.codigo()
    print(f"App lista en http://127.0.0.1:{tailscale.PUERTO}\nCódigo para entrar: {c[:4]} {c[4:]}\nVersión {version.bonita(version.actual())}. Deja esta ventana abierta.", flush=True)
    registrar()
    video.cerrar_colgados()
    threading.Thread(target=fondo, daemon=True).start()
    threading.Thread(target=recepcion, daemon=True).start()
    oir.al_abrir()
    threading.Thread(target=desde_icloud, daemon=True).start()
    threading.Thread(target=servir, args=(publico, tailscale.PUERTO_PUBLICO), daemon=True).start()
    servir(app, tailscale.PUERTO)
