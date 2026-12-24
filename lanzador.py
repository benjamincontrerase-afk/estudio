"""Mantiene la app andando: instala lo que falta, aplica versiones nuevas y vuelve atrás si una no arranca."""
import hashlib
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
NUEVA, RESPALDO, MARCA = RAIZ / "nueva_version", RAIZ / "respaldo", RAIZ / ".instalado"
CODIGO = ("app.py", "lanzador.py", "requirements.txt", "version.json", "LEEME.md", "motor", "web", "cuentas/_molde")
REINICIAR = 42


def consola_sin_pausa():
    """En Windows, un clic dentro de la ventana negra congela el programa. Esto lo desactiva."""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes
    k = ctypes.windll.kernel32
    k.GetStdHandle.restype = wintypes.HANDLE
    entrada, modo = wintypes.HANDLE(k.GetStdHandle(-10)), wintypes.DWORD()
    if k.GetConsoleMode(entrada, ctypes.byref(modo)):
        k.SetConsoleMode(entrada, (modo.value & ~0x0040) | 0x0080)   # sin edición rápida


def instalar():
    huella = hashlib.sha256((RAIZ / "requirements.txt").read_bytes()).hexdigest()
    if MARCA.is_file() and MARCA.read_text() == huella:
        return True
    print("Instalando lo que falta. La primera vez puede tardar varios minutos...", flush=True)
    if subprocess.call([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-r", str(RAIZ / "requirements.txt")]):
        return False
    MARCA.write_text(huella)
    return True


def insistir(accion):
    """OneDrive y el antivirus retienen archivos unos segundos: se reintenta antes de rendirse."""
    for i in range(12):
        try:
            return accion()
        except OSError:
            if i == 11:
                raise
            time.sleep(min(.25 * 2 ** i, 3))


def copiar(origen, destino):
    """Escribe archivo por archivo encima de lo que haya; no depende de poder borrar carpetas."""
    for nombre in CODIGO:
        o = origen / nombre
        archivos = [f for f in o.rglob("*") if f.is_file() and "__pycache__" not in f.parts] if o.is_dir() else [o] if o.is_file() else []
        for f in archivos:
            d = destino / f.relative_to(origen)
            insistir(lambda: d.parent.mkdir(parents=True, exist_ok=True))
            insistir(lambda: d.write_bytes(f.read_bytes()))
        if o.is_dir():      # sobrantes de la versión anterior: si no se dejan borrar, no estorban
            nuevos = {f.relative_to(origen) for f in archivos}
            for v in (destino / nombre).rglob("*"):
                if v.is_file() and "__pycache__" not in v.parts and v.relative_to(destino) not in nuevos:
                    try:
                        v.unlink()
                    except OSError:
                        pass


def responde(proceso, segundos=60):
    url = f"http://127.0.0.1:{os.environ.get('PUERTO', 8790)}/api/version"
    fin = time.time() + segundos
    while time.time() < fin and proceso.poll() is None:
        try:
            urllib.request.urlopen(url, timeout=3).read()
            return True
        except OSError:
            time.sleep(.5)
    return False


def ya_abierta():
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{os.environ.get('PUERTO', 8790)}/api/version", timeout=3) as r:
            return b"version" in r.read(200)
    except OSError:
        return False


def main():
    consola_sin_pausa()
    if ya_abierta():
        print("Estudio ya está abierta en otra ventana. Puedes cerrar esta.", flush=True)
        return
    caidas = []
    if "onedrive" in str(RAIZ).lower():
        print("AVISO: esta carpeta está en OneDrive, que bloquea archivos y copia tus claves a la nube.\n"
              "Conviene mover la app a tu carpeta de usuario.", flush=True)
    while True:
        estrena = (NUEVA / "completa").is_file()
        if estrena:
            print("Instalando la versión nueva...", flush=True)
            try:
                copiar(RAIZ, RESPALDO)
                copiar(NUEVA, RAIZ)
            except OSError as e:
                print(f"No pude escribir la versión nueva ({e}). Vuelvo a la anterior.", flush=True)
                copiar(RESPALDO, RAIZ)
                (RAIZ / "aviso_version.txt").write_text("No pude escribir la actualización. Intenta de nuevo.", "utf-8")
                estrena = False
        (NUEVA / "completa").unlink(missing_ok=True)
        shutil.rmtree(NUEVA, ignore_errors=True)
        listo = instalar()
        p = subprocess.Popen([sys.executable, str(RAIZ / "app.py")], cwd=RAIZ, env=os.environ | {"ESTUDIO_LANZADOR": "1"}) if listo else None
        try:
            if estrena and not (p and responde(p)):
                print("La versión nueva no arrancó. Vuelvo a la anterior.", flush=True)
                if p and p.poll() is None:
                    p.kill()
                    p.wait()
                copiar(RESPALDO, RAIZ)
                (RAIZ / "aviso_version.txt").write_text("La última actualización no arrancó y volví a la versión anterior.", "utf-8")
                continue
            if not p:
                sys.exit("No pude instalar los componentes. Revisa el internet y vuelve a abrir la app.")
            if estrena:
                (RAIZ / "aviso_version.txt").unlink(missing_ok=True)
            codigo = p.wait()
        except KeyboardInterrupt:
            p.terminate()
            return
        if codigo != REINICIAR:
            caidas = [t for t in caidas if time.time() - t < 600] + [time.time()]
            if len(caidas) > 3:
                sys.exit(f"La app se cayó varias veces seguidas (código {codigo}). Mira registro.txt.")
            print("La app se detuvo. La vuelvo a abrir...", flush=True)
            time.sleep(3)


if __name__ == "__main__":
    main()
