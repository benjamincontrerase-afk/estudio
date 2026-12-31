"""Recibe una versión nueva, la revisa y la deja lista. lanzador.py la instala y vuelve atrás si no arranca."""
import io
import json
import shutil
import time
import urllib.request
import zipfile

from .base import RAIZ

PERMITIDO = ("app.py", "lanzador.py", "requirements.txt", "version.json", "LEEME.md", "motor/", "web/", "cuentas/_molde/")
NUEVA = RAIZ / "nueva_version"
REPO = "benjamincontrerase-afk/estudio"      # de aquí salen las versiones nuevas
API, DESCARGA = "https://api.github.com", "https://codeload.github.com"
_visto = [0, None]


def _bajar(url, maximo, **encabezados):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "estudio", **encabezados}), timeout=30) as r:
        datos = r.read(maximo + 1)
    if len(datos) > maximo:
        raise ValueError("El archivo es demasiado grande")
    return datos


def disponible(cada=600):
    """Lo que hay en GitHub si es más nuevo que lo instalado, o None. Sin internet no molesta."""
    if time.time() - _visto[0] > cada:
        _visto[0] = time.time()
        try:
            info = json.loads(_bajar(f"{API}/repos/{REPO}/contents/version.json?ref=main", 10 ** 5,
                                     Accept="application/vnd.github.raw+json"))
            if info.get("app") == "estudio":
                _visto[1] = dict(version=int(info["version"]), novedades=str(info.get("novedades", ""))[:300])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
    return _visto[1] if _visto[1] and _visto[1]["version"] > actual() else None


AJUSTE = RAIZ / "actualizar_sola.json"


def _ajuste():
    try:
        d = json.loads(AJUSTE.read_text("utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def sola(activo=None):
    """Si se actualiza sin preguntar. Parte encendido."""
    if activo is not None:
        AJUSTE.write_text(json.dumps(_ajuste() | dict(activo=activo is True)), "utf-8")
    return _ajuste().get("activo", True) is True


def por_instalar():
    """La versión que toca instalar sola, o None. Una que ya falló no se intenta de nuevo: esa espera el botón."""
    if not sola():
        return None
    nueva = disponible(180)
    return nueva["version"] if nueva and nueva["version"] != _ajuste().get("intento") else None


def intentar(numero):
    AJUSTE.write_text(json.dumps(_ajuste() | dict(intento=numero)), "utf-8")
    return descargar()


def descartar():
    """Alguien empezó algo mientras bajaba: se deja para la próxima vuelta."""
    shutil.rmtree(NUEVA, ignore_errors=True)
    AJUSTE.write_text(json.dumps(_ajuste() | dict(intento=0)), "utf-8")


def descargar():
    if not disponible(0):
        raise ValueError("Ya tienes la última versión")
    try:
        datos = _bajar(f"{DESCARGA}/{REPO}/zip/refs/heads/main", 30 * 2 ** 20)
    except OSError:
        raise ValueError("No pude bajar la versión nueva. Revisa el internet del PC.") from None
    return recibir(io.BytesIO(datos))


def bonita(n):
    """97 se lee 9.7. Por dentro sigue siendo un entero, para saber cuál es más nueva."""
    return f"{n // 10}.{n % 10}"


def actual():
    return json.loads((RAIZ / "version.json").read_text("utf-8"))["version"]


def recibir(archivo):
    """Solo toma el código de la app: tus fotos, textos, claves y ajustes nunca se tocan."""
    try:
        z = zipfile.ZipFile(archivo)
        raiz = z.namelist()[0].split("/")[0] + "/"      # "estudio/" en el zip, "estudio-main/" en GitHub
        info = json.loads(z.read(raiz + "version.json"))
        if info.get("app") != "estudio":
            raise KeyError
        numero = int(info["version"])
    except (zipfile.BadZipFile, KeyError, ValueError, TypeError, IndexError):
        raise ValueError("Ese archivo no es una versión de Estudio. Elige el estudio.zip que te mandó Claude.") from None
    if numero < actual():
        raise ValueError(f"Esa es la versión {bonita(numero)} y ya tienes la {bonita(actual())}")
    if sum(i.file_size for i in z.infolist()) > 50 * 2 ** 20:
        raise ValueError("El archivo es demasiado grande")
    shutil.rmtree(NUEVA, ignore_errors=True)
    for i in z.infolist():
        nombre = i.filename.removeprefix(raiz)
        if i.is_dir() or ".." in nombre or "\\" in nombre or ":" in nombre \
                or not any(nombre == p or (p.endswith("/") and nombre.startswith(p)) for p in PERMITIDO):
            continue
        datos = z.read(i)
        if nombre.endswith(".py"):
            try:
                compile(datos, nombre, "exec")
            except (SyntaxError, ValueError):
                shutil.rmtree(NUEVA, ignore_errors=True)
                raise ValueError(f"La versión viene dañada ({nombre})") from None
        destino = NUEVA / nombre
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(datos)
    (NUEVA / "completa").touch()
    return numero
