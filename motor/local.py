"""IA gratis en este PC, con Ollama: mira cuadros, escucha la voz y propone cortes. Nada sale del PC."""
import atexit
import base64
import io
import json
import os
import platform
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave

import numpy as np

from . import analisis, base, carpetas, instagram, muestras, video, voz

URL = "http://127.0.0.1:11434"
PROPIA = "http://127.0.0.1:11435"      # el Ollama que abre Estudio, sin tarjeta gráfica
MODELOS = {"gemma4:e2b": dict(nombre="Gemma 4 E2B", hace="Ve y escucha", oye=True, gb=8, ram=7.5),
           "qwen3-vl:2b-instruct": dict(nombre="Qwen3-VL 2B", hace="Solo ve. Para equipos con poca memoria", oye=False, gb=2, ram=3.5),
           "qwen3-vl:4b-instruct": dict(nombre="Qwen3-VL 4B", hace="Solo ve, con más detalle", oye=False, gb=4, ram=7)}
LIMITE = 300      # segundos por video: si no alcanza, se corta y avisa
CUADROS, FRASES = 6, 14        # tope de la prueba, para que no tome horas
_sin_proxy = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # es este mismo PC: nunca por un proxy
_enciende, _mio = threading.Lock(), []
_equipo, BAJANDO, PROBANDO, INSTALANDO = {}, {}, {}, {}


class SinModelo(RuntimeError):
    pass


class SeCayo(SinModelo):
    pass


def _marca():
    return base.CUENTAS / "_sin_tarjeta.txt"


def _responde(url):
    try:
        _sin_proxy.open(url + "/api/version", timeout=2).read()
        return True
    except OSError:
        return False


def _sin_tarjeta():
    """Abre otro Ollama que usa solo el procesador, con los mismos modelos. Hay tarjetas NVIDIA antiguas con las que se cae siempre."""
    with _enciende:
        if _responde(PROPIA):
            return PROPIA
        exe = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe")
        exe = exe if os.path.isfile(exe) else shutil.which("ollama")
        if not exe:
            raise SinModelo("No encuentro Ollama en el PC. Instálalo de nuevo.")
        entorno = os.environ | dict(CUDA_VISIBLE_DEVICES="-1", OLLAMA_VULKAN="0", GGML_VK_VISIBLE_DEVICES="-1", OLLAMA_NOPRUNE="1",
                                    OLLAMA_HOST=PROPIA.removeprefix("http://"))
        p = subprocess.Popen([exe, "serve"], env=entorno, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=video.VENTANA)
        _mio.append(p)
        for _ in range(60):
            if _responde(PROPIA):
                return PROPIA
            if p.poll() is not None:
                break
            time.sleep(1)
        raise SinModelo("No pude abrir Ollama sin la tarjeta gráfica. Reinicia el PC y prueba de nuevo.")


@atexit.register
def _cerrar():
    for p in _mio:
        if p.poll() is None:
            p.terminate()


def _pensar(ruta, cuerpo, espera, tipo="application/json"):
    """Lo que hace trabajar al modelo. Si la tarjeta gráfica lo bota, sigue con el procesador y lo recuerda."""
    if _marca().is_file():
        return _http(ruta, cuerpo, espera, tipo, _sin_tarjeta())
    try:
        return _http(ruta, cuerpo, espera, tipo)
    except SeCayo as e:
        print(f"Ollama se cayó ({e}). Sigo solo con el procesador.")
        r = _http(ruta, cuerpo, espera, tipo, _sin_tarjeta())
        _marca().write_text("Con la tarjeta gráfica el modelo se cae. Borra este archivo para probarla de nuevo.", "utf-8")
        return r


def _http(ruta, cuerpo=None, espera=5, tipo="application/json", url=URL):
    datos = cuerpo if isinstance(cuerpo, bytes) else json.dumps(cuerpo).encode() if cuerpo is not None else None
    try:
        return _sin_proxy.open(urllib.request.Request(url + ruta, datos, {"content-type": tipo}), timeout=espera)
    except urllib.error.HTTPError as e:
        try:
            detalle = json.load(e).get("error", "")
        except ValueError:
            detalle = ""
        detalle = detalle.get("message", "") if isinstance(detalle, dict) else str(detalle)
        if "terminated" in detalle or "CUDA" in detalle:
            raise SeCayo("El modelo se cayó en este PC. Reinicia Ollama y prueba de nuevo.") from None
        if "memory" in detalle.lower():
            raise SinModelo("A este PC no le alcanza la memoria para ese modelo. Cierra otros programas o prueba el más chico.") from None
        raise SinModelo(f"El modelo respondió con un error: {detalle[:160] or e.code}") from None
    except OSError as e:
        raise SinModelo("El modelo tardó demasiado" if isinstance(e, TimeoutError) or "timed out" in str(e) else "Ollama no está abierto en el PC") from None


def equipo():
    """Procesador, memoria y tarjeta gráfica. Se lee una vez: no cambia mientras la app está abierta."""
    if _equipo:
        return _equipo
    d = dict(cpu=platform.processor() or platform.machine(), nucleos=os.cpu_count(), ram=0, gpu=[])
    try:
        if os.name == "nt":
            orden = ("$c=Get-CimInstance Win32_Processor|Select -First 1;$m=Get-CimInstance Win32_ComputerSystem;"
                     "@{cpu=$c.Name;ram=$m.TotalPhysicalMemory;gpu=@(Get-CimInstance Win32_VideoController|%{$_.Name})}|ConvertTo-Json -Compress")
            r = json.loads(subprocess.run(["powershell", "-NoProfile", "-Command", orden], capture_output=True, text=True, timeout=40,
                                          creationflags=video.VENTANA).stdout)
            d |= dict(cpu=" ".join(str(r["cpu"]).split()), ram=round(int(r["ram"]) / 1024 ** 3, 1), gpu=[str(g) for g in r.get("gpu") or [] if g])
        else:
            d["ram"] = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3, 1)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
        print(f"no pude leer el equipo: {type(e).__name__}")
    _equipo.update(d)
    return _equipo


def recomendado():
    ram = equipo()["ram"]
    return "gemma4:e2b" if not ram or ram >= 7.5 else "qwen3-vl:2b-instruct"


def estado(cuenta):
    try:
        with _http("/api/tags", espera=2) as r:
            tiene, abierto = [m["name"] for m in json.load(r).get("models", [])], True
    except (SinModelo, ValueError, KeyError):
        tiene, abierto = [], False
    e = equipo()
    return dict(equipo=e, abierto=abierto, recomendado=recomendado(), bajando=dict(BAJANDO), instalando=dict(INSTALANDO), sin_tarjeta=_marca().is_file(), auto=bool(shutil.which("winget")), probando=PROBANDO.get(cuenta.id), prueba=leer(cuenta),
                modelos=[dict(id=k, nombre=m["nombre"], hace=m["hace"], gb=m["gb"], listo=k in tiene, justo=bool(e["ram"]) and e["ram"] < m["ram"])
                         for k, m in MODELOS.items()])


def _abierto():
    try:
        _http("/api/version", espera=2).close()
        return True
    except SinModelo:
        return False


def instalar():
    """Un solo toque: instala Ollama con el instalador de Windows, lo abre y descarga el modelo recomendado."""
    if INSTALANDO and not INSTALANDO.get("error") or BAJANDO and not BAJANDO.get("error"):
        raise ValueError("Ya se está instalando")
    if not _abierto() and not shutil.which("winget"):
        raise ValueError("Este PC no trae el instalador automático. Descarga Ollama a mano con el enlace.")
    INSTALANDO.clear()
    INSTALANDO.update(paso="Instalando Ollama")
    threading.Thread(target=_instalar, daemon=True).start()


def _instalar():
    try:
        if not _abierto():
            r = subprocess.run(["winget", "install", "--id", "Ollama.Ollama", "-e", "--source", "winget", "--silent", "--disable-interactivity",
                                "--accept-source-agreements", "--accept-package-agreements"], capture_output=True, timeout=3600, creationflags=video.VENTANA)
            INSTALANDO["paso"] = "Abriendo Ollama"
            app = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama app.exe")
            for i in range(40):
                if _abierto():
                    break
                if i == 5 and os.path.isfile(app):
                    subprocess.Popen([app], creationflags=video.VENTANA)
                time.sleep(3)
            else:
                print(f"winget terminó con {r.returncode}")
                raise SinModelo("Ollama no quedó abierto. En el PC, descárgalo con el enlace e instálalo a mano.")
        INSTALANDO.clear()
        with _http("/api/tags") as r:
            tiene = [m["name"] for m in json.load(r).get("models", [])]
        if not any(m in tiene for m in MODELOS):
            descargar(recomendado())
    except (SinModelo, ValueError) as e:
        INSTALANDO.update(error=str(e))
    except (OSError, subprocess.SubprocessError) as e:
        print(f"instalar Ollama: {type(e).__name__}")
        INSTALANDO.update(error="No se pudo instalar solo. En el PC, descárgalo con el enlace.")


def descargar(modelo):
    if modelo not in MODELOS:
        raise ValueError("Ese modelo no está en la lista")
    if BAJANDO and not BAJANDO.get("error"):
        raise ValueError("Ya se está descargando uno")
    if shutil.disk_usage(base.CUENTAS).free < (MODELOS[modelo]["gb"] + 5) * 1024 ** 3:
        raise ValueError(f"Hacen falta unos {MODELOS[modelo]['gb'] + 5} GB libres en el PC")
    BAJANDO.clear()
    BAJANDO.update(modelo=modelo, hecho=0, total=0)
    threading.Thread(target=_descargar, args=(modelo,), daemon=True).start()


def _descargar(modelo):
    try:
        partes = {}
        with _http("/api/pull", dict(model=modelo, stream=True), 600) as r:
            for linea in r:
                x = json.loads(linea)
                if x.get("error"):
                    raise SinModelo(f"No se pudo descargar: {str(x['error'])[:160]}")
                if x.get("digest") and x.get("total"):
                    partes[x["digest"]] = (x.get("completed", 0), x["total"])
                    BAJANDO.update(hecho=sum(p[0] for p in partes.values()), total=sum(p[1] for p in partes.values()))
        BAJANDO.clear()
    except (SinModelo, OSError, ValueError) as e:
        BAJANDO["error"] = str(e) if isinstance(e, SinModelo) else "Se cortó la descarga. Toca Descargar y sigue donde iba."


# ---------- hablar con el modelo ----------
def _pedir(modelo, texto, imagenes=(), forma=None, contexto=4096):
    cuerpo = dict(model=modelo, stream=False, think=False, keep_alive="10m", options=dict(temperature=.1, num_ctx=contexto),
                  messages=[dict(role="user", content=texto) | (dict(images=[base64.b64encode(i).decode() for i in imagenes]) if imagenes else {})])
    if forma:
        cuerpo["format"] = forma
    with _pensar("/api/chat", cuerpo, 1200) as r:
        t = json.load(r)["message"]["content"]
    if not forma:
        return t.strip()
    try:
        return json.loads(t)
    except ValueError:
        raise SinModelo("El modelo no respondió en el formato pedido") from None


def _wav(x):
    s = io.BytesIO()
    with wave.open(s, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(voz.HZ)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    return s.getvalue()


def _transcribir(modelo, x):
    b = uuid.uuid4().hex
    campo = lambda n, v: f'--{b}\r\nContent-Disposition: form-data; name="{n}"\r\n\r\n{v}\r\n'.encode()
    cuerpo = campo("model", modelo) + campo("language", "es") + f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode() \
        + _wav(x) + f"\r\n--{b}--\r\n".encode()
    with _pensar("/v1/audio/transcriptions", cuerpo, 1200, f"multipart/form-data; boundary={b}") as r:
        return str(json.load(r).get("text", "")).strip()


SELLO = """Habla como con una amiga, con humor y espontaneidad.
Ritmo rápido. Cortes, palabras y efectos van sincronizados con la música.
Imagen linda y cuidada.
Nunca: transiciones llamativas, mucho texto en pantalla ni filtros marcados."""


def sello(cuenta):
    """Las reglas de la persona. Mandan sobre lo que se aprende midiendo."""
    s = instagram.ajustes(cuenta).get("sello")
    return s if s is not None else "" if cuenta.perfil.get("animales", True) else SELLO


_txt = dict(type="string")
VER = dict(type="object", required=["se_ve", "plano", "texto"], properties=dict(se_ve=_txt, texto=_txt, plano=dict(type="string", enum=["cerca", "medio", "abierto"])))
PIDE_VER = """Mira este cuadro de un video. Responde en español.
se_ve: qué se ve y qué está pasando, en una frase corta. Solo lo que se ve, sin suponer.
plano: cerca, medio o abierto.
texto: las palabras escritas en la imagen, o vacío."""
_parte = lambda **k: dict(type="object", required=[*k], properties=k)
_seg = dict(type="number")
DECIDIR = _parte(trata_de=_txt, aperturas=dict(type="array", items=_parte(segundo=_seg, motivo=_txt)), graciosos=dict(type="array", items=_parte(segundo=_seg, motivo=_txt)),
                 tramos=dict(type="array", items=_parte(desde=_seg, hasta=_seg, motivo=_txt, funcion=dict(
                     type="string", enum=["apertura", "idea", "prueba", "momento", "reaccion", "remate", "cierre"]))), avisos=_txt, falta=_txt)
GUIA = dict(contenido="Experiencia o aventura: abre con la imagen más fuerte, deja respirar los paisajes, acelera los traslados.",
            educativo="Educativo: abre con el problema o el resultado, una idea por tramo, nunca quites una condición o cantidad de un consejo de salud.",
            marcas="Colaboración con una marca: el producto aparece dentro de la historia, no como aviso. Cumple lo que pidió la marca sin perder la voz de ella. No inventes beneficios.",
            lifestyle="Sketch o comedia: abre dentro de la situación, conserva la pausa antes del remate y termina apenas cae.")
PIDE_DECIDIR = """Eres el editor de una creadora de contenido. Le ahorras horas sin que el video deje de sentirse suyo. Ella elige la apertura, la música y
los momentos graciosos: tú buscas y ofreces opciones. Este es el contenido de un video de {dura} segundos, con el segundo de cada cosa.

SU SELLO (manda sobre lo demás)
{sello}

TIPO DE VIDEO
{guia}

{no_van}LO QUE SE VE
{ve}

LO QUE SE DICE
{dice}

REGLAS
- Usa solo este material. No inventes nada que no esté arriba.
- Nunca cortes una frase por la mitad ni cambies el sentido de lo que dijo. Si es un consejo de salud, conserva cantidades, condiciones y los "depende".
- La pausa antes de un chiste se conserva.
- Si una parte se quita y no se pierde nada, sobra: errores, repeticiones, relleno.
- Cada decisión lleva un motivo concreto de este video, no una frase genérica.

RESPONDE EN ESPAÑOL
trata_de: de qué trata, en una frase.
aperturas: 3 comienzos distintos entre sí, con su segundo. Por ejemplo el resultado final, una pregunta, algo divertido o en medio de la acción.
graciosos: momentos que podrían dar risa, o vacío.
tramos: entre 2 y 6 partes para conservar, en el orden en que se verían.
avisos: lo que ella debe revisar porque podría cambiar el sentido, o vacío.
falta: qué toma convendría grabar, o vacío.
Todos los segundos están entre 0 y {dura}."""


def _ruta(cuenta):
    return cuenta.dir / "prueba_local.json"


def leer(cuenta):
    try:
        return json.loads(_ruta(cuenta).read_text("utf-8"))
    except (OSError, ValueError):
        return None


def guardar(cuenta, d):
    tmp = _ruta(cuenta).with_suffix(".tmp")
    tmp.write_text(json.dumps(d), "utf-8")
    tmp.replace(_ruta(cuenta))


def probar(cuenta, modelo, medio=None, ejemplo=None, carpeta=0):
    if modelo not in MODELOS:
        raise ValueError("Ese modelo no está en la lista")
    if any(not p.get("fin") for p in PROBANDO.values()):
        raise ValueError("Ya hay una prueba en marcha")
    if medio:
        with cuenta.db() as con:
            m = con.execute("SELECT archivo,nombre,carpeta FROM medios WHERE id=? AND tipo='video' AND sin_original=0", (medio,)).fetchone()
        if not m:
            raise ValueError("Ese video ya no está en el PC")
        ruta, nombre, tipo = cuenta.originales / m["archivo"], m["nombre"], carpetas.ver(cuenta, m["carpeta"])["tipo"]
    else:
        a = carpetas.ambito(cuenta, carpetas.ver(cuenta, carpeta)["id"])
        e = next((x for x in muestras.ejemplos(a) if x["id"] == ejemplo and x["copia"]), None)
        if not e:
            raise ValueError("Ese ejemplo no tiene copia guardada. Quítalo y súbelo de nuevo.")
        ruta, nombre, tipo = muestras.tapa(a, e["id"]).with_suffix(".mp4"), e["nombre"], carpetas.TIPO_DE.get(carpeta, "")
    if not ruta.is_file():
        raise ValueError("Ese video ya no está en el PC")
    PROBANDO[cuenta.id] = dict(paso="Abriendo el video", va=0, de=1, parar=False)
    threading.Thread(target=_probar, args=(cuenta, modelo, ruta, nombre, tipo), daemon=True).start()


def parar(cuenta):
    if cuenta.id in PROBANDO:
        PROBANDO[cuenta.id]["parar"] = True


def _probar(cuenta, modelo, ruta, nombre, tipo):
    p, inicio = PROBANDO[cuenta.id], time.time()
    d = dict(modelo=MODELOS[modelo]["nombre"], nombre=nombre, fecha=inicio, ve=[], dice=[], decide=None, error="", oye=MODELOS[modelo]["oye"], opina={})

    def paso(t, va, de):
        if p["parar"]:
            raise SinModelo("Detuviste la prueba")
        if time.time() - inicio > LIMITE:
            raise SinModelo("Pasó de 5 minutos y lo corté. Este video es mucho para el PC.")
        p.update(paso=t, va=va, de=de)
        guardar(cuenta, d)
    try:
        i = video.info(ruta)
        dura = round(i["segundos"], 1)
        d["dura"] = dura
        cuadros = analisis._cuadros(ruta, dura)[:CUADROS]
        t0 = time.time()
        for n, (t, img) in enumerate(cuadros):
            paso("Mirando", n, len(cuadros))
            r = _pedir(modelo, PIDE_VER, [img], VER, 3072)
            d["ve"].append(dict(t=round(t, 1), se_ve=str(r.get("se_ve", ""))[:300], plano=str(r.get("plano", "")), texto=str(r.get("texto", ""))[:120],
                                img=base64.b64encode(_chica(img)).decode()))
        d["seg_ver"] = round((time.time() - t0) / max(1, len(cuadros)), 1)
        if d["oye"] and i["audio"]:
            x = voz.sonido(ruta, 180)
            if voz.hay_habla(x):
                trozos = [(a, min(b, a + 28)) for a, b in voz.frases(x)][:FRASES]
                t0 = time.time()
                for n, (a, b) in enumerate(trozos):
                    paso("Escuchando", n, len(trozos))
                    texto = _transcribir(modelo, x[int(a * voz.HZ):int(b * voz.HZ)])
                    if texto:
                        d["dice"].append(dict(desde=round(a, 1), hasta=round(b, 1), texto=texto[:600]))
                d["seg_oir"] = round((time.time() - t0) / max(1, sum(b - a for a, b in trozos)), 2)      # por segundo de voz
        paso("Decidiendo los cortes", 0, 1)
        with cuenta.db() as con:
            no_van = carpetas.rechazos(con)
        no_van = "LO QUE ELLA RECHAZÓ ANTES (no lo repitas)\n" + "\n".join(no_van) + "\n\n" if no_van else ""
        t0 = time.time()
        r = _pedir(modelo, PIDE_DECIDIR.format(dura=dura, sello=sello(cuenta) or "(todavía sin definir)", guia=GUIA.get(tipo, "Sin definir"), no_van=no_van, ve="\n".join(f"{v['t']}: {v['se_ve']}" for v in d["ve"]),
                                               dice="\n".join(f"{v['desde']} a {v['hasta']}: {v['texto']}" for v in d["dice"]) or "(no se oye voz)"), forma=DECIDIR, contexto=8192)
        tramos, malos = [], 0
        for x in r.get("tramos") or []:
            a, b = float(x["desde"]), float(x["hasta"])
            if 0 <= a < b <= dura + .6 and b - a >= .4:
                tramos.append(dict(desde=round(a, 1), hasta=round(min(b, dura), 1), funcion=str(x.get("funcion", "")), motivo=str(x.get("motivo", ""))[:240]))
            else:
                malos += 1
        puntos = lambda k, n: [dict(t=round(float(x["segundo"]), 1), motivo=str(x.get("motivo", ""))[:240]) for x in r.get(k) or [] if 0 <= float(x["segundo"]) <= dura][:n]
        d["decide"] = dict(trata_de=str(r.get("trata_de", ""))[:300], aperturas=puntos("aperturas", 3), graciosos=puntos("graciosos", 5), avisos=str(r.get("avisos", ""))[:300],
                           falta=str(r.get("falta", ""))[:300], tramos=tramos[:8], malos=malos)
        d["seg_decidir"] = round(time.time() - t0)
    except SinModelo as e:
        d["error"] = str(e)
    except Exception as e:
        print(f"[{cuenta.id}] prueba local: {type(e).__name__} {e}")
        d["error"] = "Algo falló con ese video. Prueba con otro."
    d["total"] = round(time.time() - inicio)
    guardar(cuenta, d)
    PROBANDO.pop(cuenta.id, None)


def _chica(img):
    from PIL import Image
    i = Image.open(io.BytesIO(img))
    i.thumbnail((180, 180))
    s = io.BytesIO()
    i.save(s, "JPEG", quality=70)
    return s.getvalue()


def opinar(cuenta, que, vale):
    d = leer(cuenta)
    if not d or que not in ("ve", "dice", "decide") or vale not in ("bien", "masomenos", "mal"):
        raise ValueError("No hay prueba que evaluar")
    d["opina"][que] = vale
    guardar(cuenta, d)
