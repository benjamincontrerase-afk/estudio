"""Álbumes compartidos de iCloud: el PC baja solo lo que agregas en Fotos. Lee el enlace público, como lo haría cualquier visitante.

Apple no documenta estas direcciones y pueden cambiar. Por eso cada falla queda escrita en palabras simples en la app.
"""
import base64
import hashlib
import json
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from . import antes, carpetas, espacio, ingesta, muestras, subidas

CADA = 300
RAIZ = "https://ckdatabasews.icloud.com"
CAMINO = "database/1/com.apple.photos.cloud/production"
CONSULTA = "CPLAssetAndMasterByAssetDateWithoutHiddenOrDeleted"
APPLE = (".icloud-content.com", ".icloud.com", ".cdn-apple.com")
TIPO = {"public.jpeg": ".jpg", "public.png": ".png", "public.heic": ".heic", "public.heif": ".heif", "org.webmproject.webp": ".webp",
        "com.apple.quicktime-movie": ".mov", "public.mpeg-4": ".mp4", "com.apple.m4v-video": ".m4v"}
VIDEO = ("resOriginal", "resVidFull", "resVidHDRMed", "resVidMed", "resVidSmall")
ACTIVO, AHORA = {}, threading.Event()


class ErrorAlbum(ValueError):
    pass


def de_apple(url):
    u = urllib.parse.urlparse(url)
    return u.scheme == "https" and not u.username and any((u.hostname or "").endswith(x) for x in APPLE)


class _SoloApple(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not de_apple(newurl):
            raise ErrorAlbum("Apple mandó a una dirección desconocida")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_abrir = urllib.request.build_opener(_SoloApple).open


def _post(url, cuerpo):
    """(código, respuesta). Nunca se muestra la dirección: lleva la llave del álbum."""
    if not de_apple(url):
        raise ErrorAlbum("Apple respondió con una dirección desconocida")
    p = urllib.request.Request(url, json.dumps(cuerpo).encode(), {"Content-Type": "text/plain", "Accept": "application/json",
                                                                   "Origin": "https://www.icloud.com", "User-Agent": "Mozilla/5.0"}, method="POST")
    try:
        with _abrir(p, timeout=40) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.load(e)
        except ValueError:
            return e.code, {}
    except (OSError, ValueError) as e:
        if isinstance(e, ErrorAlbum):
            raise
        raise ErrorAlbum("No pude hablar con iCloud. Revisa el internet del PC.") from None


def leer_enlace(texto):
    """(clase, llave) de un enlace pegado, aunque venga con texto alrededor."""
    m = re.search(r"photos\.icloud\.com/(?:[a-z-]+/)?shared/album/([\w-]{6,90})", texto, re.I)
    if m:
        return "nuevo", m[1]
    m = re.search(r"icloud\.com/(?:[a-z-]+/)?sharedalbum/(?:[a-z-]+/)?#([\w-]{6,90})", texto, re.I)
    if m:
        return "antiguo", m[1]
    if "icloud.com" in texto:
        raise ErrorAlbum("Ese enlace es de iCloud, pero no de un álbum compartido. Abre el álbum y usa Copiar enlace del álbum.")
    raise ErrorAlbum("Pega el enlace del álbum compartido. Empieza con https://photos.icloud.com/shared/album/")


# ---------- álbumes de iOS 26/27 en adelante ----------
def _nuevo(llave):
    q = {"remapEnums": "true", "sharing_url_key": llave}
    codigo, r = _post(f"{RAIZ}/{CAMINO}/public/records/resolve?{urllib.parse.urlencode(q)}", {"shortGUIDs": [{"value": llave}]})
    r = (r.get("results") or [{}])[0]
    if codigo == 404 or r.get("serverErrorCode") in ("NOT_FOUND", "BAD_REQUEST"):
        raise ErrorAlbum("No encuentro ese álbum. Revisa el enlace y que el álbum siga compartido.")
    a = r.get("anonymousPublicAccess") or {}
    if r.get("requireAppleLogin") or not a.get("token") or not a.get("databasePartition"):
        if codigo != 200 or not r:
            raise ErrorAlbum(f"iCloud respondió algo inesperado ({codigo}). Intento de nuevo en unos minutos.")
        raise ErrorAlbum("El álbum pide permiso para entrar. En Fotos, abre el álbum, toca el ícono de personas y deja el acceso en Cualquiera con el enlace.")
    titulo = ((r.get("share") or {}).get("fields") or {}).get("cloudkit.title", {}).get("value") or ""
    base = f"{a['databasePartition'].rstrip('/').removesuffix(':443')}/{CAMINO}/shared"
    q = urllib.parse.urlencode(q | {"publicAccessAuthToken": a["token"]})
    registros, marca = [], None
    for _ in range(150):
        cuerpo = dict(query=dict(recordType=CONSULTA, filterBy=[dict(fieldName="direction", comparator="EQUALS", fieldValue=dict(value="ASCENDING", type="STRING"))]),
                      zoneID=r["zoneID"], resultsLimit=200) | ({"continuationMarker": marca} if marca else {})
        codigo, d = _post(f"{base}/records/query?{q}", cuerpo)
        if codigo != 200:
            break
        registros += d.get("records", [])
        marca = d.get("continuationMarker")
        if not marca:
            return titulo, *_elementos(registros)
    registros, marca = [], None      # el otro camino, por si Apple cierra la consulta
    for _ in range(150):
        codigo, d = _post(f"{base}/changes/zone?{q}", dict(zones=[dict(zoneID=r["zoneID"], resultsLimit=200) | ({"syncToken": marca} if marca else {})]))
        z = (d.get("zones") or [{}])[0]
        if codigo != 200 or z.get("serverErrorCode"):
            raise ErrorAlbum(f"iCloud no me dejó ver el contenido del álbum ({z.get('serverErrorCode') or codigo}).")
        registros += z.get("records", [])
        marca = z.get("syncToken")
        if not z.get("moreComing") or not marca:
            break
    return titulo, *_elementos(registros)


def _elementos(registros):
    maestros = {r["recordName"]: r["fields"] for r in registros if r.get("recordType") == "CPLMaster" and r.get("fields")}
    v = lambda f, k: (f.get(k) or {}).get("value")
    salen, vistos, sin = [], set(), []      # sin: están en el álbum, pero el iPhone aún no termina de subirlos
    for r in registros:
        a = r.get("fields") or {}
        nombre = (v(a, "masterRef") or {}).get("recordName")
        m = maestros.get(nombre)
        if r.get("recordType") != "CPLAsset" or nombre in vistos or v(a, "isHidden") == 1 or v(a, "isDeleted") == 1:
            continue
        vistos.add(nombre)
        if not m:
            sin.append("sin detalle")
            continue
        tipo = v(m, "itemType") or v(m, "resOriginalFileType") or ""
        video = "movie" in tipo or "video" in tipo or "mpeg" in tipo
        # Original para los videos. En las fotos, primero la editada; el JPEG completo antes que HEIC.
        opciones = [(m, p) for p in VIDEO] if video else [(a, "resJPEGFull"), (m, "resOriginal") if tipo == "public.jpeg" else (m, "resJPEGFull"),
                                                          (m, "resJPEGFull"), (m, "resOriginal"), (m, "resJPEGMed")]
        if video and v(a, "resVidFullRes"):
            opciones.insert(0, (a, "resVidFull"))      # recortado o editado en Fotos
        for f, p in opciones:
            res = v(f, p + "Res") or {}
            if not res.get("downloadURL"):
                continue
            clase = v(f, p + "FileType") or (tipo if p == "resOriginal" else "public.mpeg-4" if video else "public.jpeg")
            ext = TIPO.get(clase, ".mov" if video else "")
            if not ext:
                continue
            try:
                original = base64.b64decode(v(m, "filenameEnc") or "").decode()
            except (ValueError, TypeError):
                original = ""
            original = (original.rsplit(".", 1)[0] or ("Video" if video else "Foto")) + ext
            mini = next((x["downloadURL"] for g, y in ((a, "resJPEGThumbRes"), (m, "resJPEGThumbRes"), (a, "resJPEGMedRes"), (m, "resJPEGMedRes")) if (x := v(g, y)) and isinstance(x, dict) and x.get("downloadURL")), "")
            fecha, dura = v(a, "assetDate"), v(a, "duration") or v(m, "duration")
            salen.append(dict(video=video, fecha=fecha / 1000 if isinstance(fecha, (int, float)) else None, dura=dura if isinstance(dura, (int, float)) else None, rafaga=str(v(a, "burstId") or ""), favorita=v(a, "isFavorite") == 1,
                              mini=mini.replace("${f}", "mini.jpg"), id=nombre, original=p == "resOriginal" or f is a, nombre=original, ext=ext, tam=int(res.get("size") or 0),
                              url=res["downloadURL"].replace("${f}", urllib.parse.quote(original))))
            break
        else:
            sin.append(tipo or "desconocido")
    return salen, sin


# ---------- álbumes antiguos (sitio web público) ----------
def _antiguo(llave):
    anfitrion = "p23-sharedstreams.icloud.com"
    for _ in range(4):
        codigo, d = _post(f"https://{anfitrion}/{llave}/sharedstreams/webstream", {"streamCtag": None})
        otro = str(d.get("X-Apple-MMe-Host", "")).lower()
        if not otro:
            break
        if not re.fullmatch(r"p\d{1,3}-sharedstreams\.icloud\.com", otro):
            raise ErrorAlbum("iCloud respondió algo inesperado")
        anfitrion = otro
    if codigo != 200 or "photos" not in d:
        raise ErrorAlbum("No encuentro ese álbum. Revisa que Sitio web público esté activado.")
    titulo, fotos, urls = d.get("streamName", ""), d["photos"], {}
    for i in range(0, len(fotos), 25):
        codigo, u = _post(f"https://{anfitrion}/{llave}/sharedstreams/webasseturls", {"photoGuids": [f["photoGuid"] for f in fotos[i:i + 25]]})
        urls |= {k: f"https://{x['url_location']}{x['url_path']}" for k, x in u.get("items", {}).items()}
    salen = []
    for f in fotos:
        video = f.get("mediaAssetType") == "video"
        ds = [x for k, x in f.get("derivatives", {}).items() if x.get("checksum") in urls and "poster" not in k.lower()]
        if ds:
            x = max(ds, key=lambda x: (int(x.get("width") or 0) * int(x.get("height") or 0), int(x.get("fileSize") or 0)))
            ext = ".mp4" if video else ".jpg"
            salen.append(dict(id=f["photoGuid"], nombre=("Video" if video else "Foto") + ext, ext=ext, tam=int(x.get("fileSize") or 0), url=urls[x["checksum"]]))
    return titulo, salen, ["sin archivo"] * (len(fotos) - len(salen))


def leer(texto):
    clase, llave = leer_enlace(texto)
    return (_nuevo if clase == "nuevo" else _antiguo)(llave)


# ---------- conectar y traer ----------
def conectar(cuenta, enlace, carpeta, referencia):
    clase, llave = leer_enlace(enlace)
    limpio = f"https://photos.icloud.com/shared/album/{llave}" if clase == "nuevo" else f"https://www.icloud.com/sharedalbum/#{llave}"
    titulo, cosas, sin = leer(limpio)
    with cuenta.db() as con:
        if con.execute("SELECT 1 FROM albumes WHERE enlace=?", (limpio,)).fetchone():
            raise ErrorAlbum("Ese álbum ya está conectado")
    if carpeta is None:
        carpeta = carpetas.crear(cuenta, titulo or "Álbum del iPhone", "")
    else:
        carpetas.ver(cuenta, carpeta)
    with cuenta.db() as con:
        con.execute("INSERT INTO albumes(enlace,carpeta,referencia,titulo,total,sin_archivo,cambio) VALUES(?,?,?,?,?,?,?)",
                    (limpio, carpeta, int(referencia), (titulo or "Álbum del iPhone")[:60], len(cosas), len(sin), time.time()))
    AHORA.set()
    return dict(titulo=titulo, total=len(cosas) + len(sin), carpeta=carpeta)


def lista(cuenta):
    with cuenta.db() as con:
        return [dict(r) | dict(trayendo=ACTIVO.get(cuenta.id) == r["id"]) for r in con.execute(
            "SELECT id,carpeta,referencia,titulo,total,sin_archivo,revisado,aviso,(SELECT count(*) FROM subidas s WHERE s.carpeta=albumes.carpeta AND s.estado='igual') AS iguales FROM albumes ORDER BY id")]


def quitar(cuenta, id_):
    with cuenta.db() as con:
        con.execute("DELETE FROM albumes WHERE id=?", (id_,))


def pedir_ahora(cuenta):
    with cuenta.db() as con:
        con.execute("UPDATE albumes SET revisado=0")
    AHORA.set()


def _clave(cosa):
    return "i" + hashlib.sha256(cosa["id"].encode()).hexdigest()[:26]


def traer(cuenta, al_llegar):
    """Una pasada por los álbumes que toca revisar."""
    with cuenta.db() as con:
        todos = con.execute("SELECT * FROM albumes WHERE revisado<CASE WHEN sin_archivo>0 OR cambio>? OR carpeta IN (SELECT carpeta FROM medios WHERE retenido=1)"
                            " THEN ? ELSE ? END ORDER BY id", (time.time() - 1800, time.time() - 40, time.time() - CADA)).fetchall()
        vivas = {0, *carpetas.TIPO_DE} | {r[0] for r in con.execute("SELECT id FROM carpetas WHERE archivada=0")}
    hay_en, leidos = set(), 0
    for a in todos:
        ACTIVO[cuenta.id], aviso, total, sin, cambio = a["id"], "", a["total"], a["sin_archivo"], a["cambio"]
        k = a["carpeta"] if a["carpeta"] in vivas else 0
        try:
            _, cosas, faltantes = leer(a["enlace"])
            if (len(cosas), len(faltantes)) != (total, sin):
                cambio = time.time()
            total, sin = len(cosas), len(faltantes)
            if faltantes:
                print(f"[{cuenta.id}] álbum: {sin} sin archivo todavía: {dict(Counter(faltantes))}")
            with cuenta.db() as con:
                ya = {r["clave"]: r["estado"] for r in con.execute("SELECT clave,estado FROM subidas WHERE clave LIKE 'i%'")}
            iguales = {} if a["referencia"] else antes.elegir(cuenta, cosas, ya, _clave, _abrir, de_apple)
            for c in cosas:      # lo repetido se queda en iCloud
                q = _clave(c)
                if q in iguales and ya.get(q) in (None, "subiendo"):
                    if q not in ya:
                        subidas.anotar(cuenta, q, c["nombre"], c["tam"], k, 0, "igual")
                    else:
                        subidas.marcar(cuenta, q, "igual")
                    (subidas._llegando(cuenta) / f"{q}.parcial").unlink(missing_ok=True)
                    ya[q] = "igual"
            if any(e == "igual" for e in ya.values()):
                print(f"[{cuenta.id}] álbum: {sum(e == 'igual' for e in ya.values())} iguales se quedan en iCloud")
            faltan = [c | dict(clave=_clave(c)) for c in cosas if ya.get(_clave(c), "subiendo") in ("subiendo", "pedido")]
            for c in faltan:
                if c["clave"] not in ya:
                    subidas.anotar(cuenta, c["clave"], c["nombre"], c["tam"], k, a["referencia"], "subiendo")
                elif ya[c["clave"]] == "pedido":
                    subidas.marcar(cuenta, c["clave"], "subiendo")
            hay_en |= {_clave(c) for c in cosas}
            leidos += not faltantes      # si el iPhone aún sube algo, no se da nada por perdido
            if faltan:
                print(f"[{cuenta.id}] álbum: {len(faltan)} por traer de {total}")
            with ThreadPoolExecutor(3) as grupo:
                fallas = [f for f in grupo.map(lambda c: _bajar(cuenta, c, k, a["referencia"], al_llegar), faltan) if f]
            if fallas:
                aviso = f"{len(fallas)} no se pudieron bajar ({fallas[0]}). Lo intento de nuevo solo."
        except ErrorAlbum as e:
            aviso = str(e)
        except Exception as e:
            aviso = f"Algo falló al leer el álbum ({type(e).__name__}). Lo intento de nuevo solo."
        finally:
            ACTIVO.pop(cuenta.id, None)
        if aviso:
            print(f"[{cuenta.id}] álbum: {aviso}")
        with cuenta.db() as con:
            con.execute("UPDATE albumes SET revisado=?, aviso=?, total=?, sin_archivo=?, cambio=? WHERE id=?", (time.time() - (CADA - 45 if "no se pudieron bajar" in aviso else 0), aviso, total, sin, cambio, a["id"]))
    with cuenta.db() as con:      # lo que pediste y no está en ninguno de tus álbumes: se dice, no se esconde
        if todos and leidos == con.execute("SELECT count(*) FROM albumes").fetchone()[0]:
            for r in con.execute("SELECT clave FROM subidas WHERE estado='pedido'").fetchall():
                if r["clave"] not in hay_en:
                    con.execute("UPDATE subidas SET estado='no_esta' WHERE clave=?", (r["clave"],))


def _bajar(cuenta, c, carpeta, referencia, al_llegar):
    """Baja un archivo; si se cortó antes, sigue desde donde iba. Devuelve el problema o ''."""
    parcial = subidas._llegando(cuenta) / f"{c['clave']}.parcial"
    try:
        if not de_apple(c["url"]):
            return "dirección desconocida"
        lleno = espacio.impide(cuenta, c["tam"])
        if lleno:
            return lleno
        hay = parcial.stat().st_size if parcial.is_file() else 0
        if not (c["tam"] and hay == c["tam"]):
            p = urllib.request.Request(c["url"], headers={"User-Agent": "Mozilla/5.0"} | ({"Range": f"bytes={hay}-"} if hay else {}))
            with _abrir(p, timeout=60) as r, open(parcial, "ab" if hay and r.status == 206 else "wb") as f:
                hay, marca = f.tell(), 0
                while trozo := r.read(1 << 20):
                    f.write(trozo)
                    hay += len(trozo)
                    if time.time() - marca > 1.5:
                        marca = time.time()
                        subidas.avance(cuenta, c["clave"], hay, c["tam"])
                if r.length:      # se cortó antes de terminar
                    return "se cortó la conexión"
        if c["tam"] and hay != c["tam"]:
            parcial.unlink(missing_ok=True)
            return "llegó incompleto"
        destino = muestras.carpeta(carpetas.ambito(cuenta, carpeta)) / f"{c['clave']}{c['ext']}" if referencia \
            else cuenta.entrada / f"subida-{c['clave']}-c{carpeta}-{c['clave']}{c['ext']}"
        subidas.marcar(cuenta, c["clave"], "recibido")
        parcial.replace(destino)
        al_llegar(cuenta, referencia)
        return ""
    except urllib.error.HTTPError as e:
        if e.code == 416:
            parcial.unlink(missing_ok=True)
        return f"iCloud respondió {e.code}"
    except ErrorAlbum as e:
        return str(e)
    except OSError as e:
        return f"error {type(e).__name__}"


def originales(cuenta, shas, avisa=lambda *a: None, limite=1800):
    """Cambia las copias chicas de esos clips por el original del álbum. Devuelve los nombres que siguen en baja."""
    from . import montaje      # aquí para no cruzar las importaciones
    with cuenta.db() as con:
        ms = [dict(r) for r in con.execute(f"SELECT id,sha,archivo,nombre,segundos FROM medios WHERE sha IN ({','.join('?' * len(shas))})", list(shas))]
        claves = {r["sha"]: r["clave"] for r in con.execute("SELECT sha,clave FROM subidas WHERE clave LIKE 'i%'")}
        enlaces = [r[0] for r in con.execute("SELECT enlace FROM albumes")]
    chicos = {claves.get(m["sha"], ""): m for m in ms if min(montaje.medidas(cuenta.originales / m["archivo"])) < 1000}
    sin = [m["nombre"] for k, m in chicos.items() if not k]
    chicos.pop("", None)
    if not chicos:
        return sin
    fin, hay = time.time() + limite, {}
    for e in enlaces:
        try:
            hay |= {_clave(c): c for c in leer(e)[1] if c.get("original")}
        except Exception as x:
            print(f"[{cuenta.id}] originales: {type(x).__name__} {x}")
    listos = 0
    for k, m in chicos.items():
        c, viejo = hay.get(k), cuenta.originales / m["archivo"]
        if not c or c["tam"] and c["tam"] < viejo.stat().st_size * 1.2 or time.time() > fin or espacio.impide(cuenta, c["tam"], 3):
            sin.append(m["nombre"])
            continue
        avisa(f"Trayendo el original {listos + 1} de {len(chicos)} desde iCloud", listos, len(chicos))
        parcial = subidas._llegando(cuenta) / f"o{k}.parcial"
        try:
            if not de_apple(c["url"]):
                raise ErrorAlbum("dirección desconocida")
            with _abrir(urllib.request.Request(c["url"], headers={"User-Agent": "Mozilla/5.0"}), timeout=60) as r, open(parcial, "wb") as f:
                shutil.copyfileobj(r, f, 1 << 20)
            nuevo = parcial.with_suffix(c["ext"])
            parcial.replace(nuevo)
            w, h = montaje.medidas(nuevo)
            if min(w, h) < 1000 or abs(montaje._segundos(nuevo) - (m["segundos"] or 0)) > .5:      # no es el mismo clip, o tampoco es grande
                nuevo.unlink(missing_ok=True)
                sin.append(m["nombre"])
                continue
            destino = cuenta.originales / f"{m['sha']}-o{c['ext']}"
            nuevo.replace(destino)
            with cuenta.db() as con:
                con.execute("UPDATE medios SET archivo=?, ancho=?, alto=? WHERE id=?", (destino.name, w, h, m["id"]))
            viejo.unlink(missing_ok=True)
            listos += 1
        except (OSError, ErrorAlbum) as x:
            print(f"[{cuenta.id}] original de {m['nombre']}: {type(x).__name__}")
            parcial.unlink(missing_ok=True)
            sin.append(m["nombre"])
    return sin
