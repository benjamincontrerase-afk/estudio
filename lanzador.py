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


def copiar(origen, destino):
    for nombre in CODIGO:
        o, d = origen / nombre, destino / nombre
        if o.is_dir():
            shutil.rmtree(d, ignore_errors=True)
            shutil.copytree(o, d, ignore=shutil.ignore_patterns("__pycache__"))
        elif o.is_file():
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(o, d)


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


def main():
    consola_sin_pausa()
    while True:
        estrena = (NUEVA / "completa").is_file()
        if estrena:
            print("Instalando la versión nueva...", flush=True)
            shutil.rmtree(RESPALDO, ignore_errors=True)
            copiar(RAIZ, RESPALDO)
            copiar(NUEVA, RAIZ)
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
            sys.exit(f"La app se detuvo (código {codigo}).")


if __name__ == "__main__":
    main()
