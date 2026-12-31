"""Cuentas (perfiles), rutas y base de datos. Todo lo propio de una cuenta vive en cuentas/<id>/."""
import re
import sqlite3
import threading
import tomllib
from contextlib import contextmanager
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CUENTAS = RAIZ / "cuentas"
CERROJO = threading.RLock()  # un solo escritor a la vez: hilo de fondo o app

ESQUEMA = """
CREATE TABLE IF NOT EXISTS vistos(ruta TEXT PRIMARY KEY, tam INTEGER, mtime REAL);
CREATE TABLE IF NOT EXISTS medios(
  id INTEGER PRIMARY KEY, sha TEXT UNIQUE NOT NULL, tipo TEXT NOT NULL, archivo TEXT NOT NULL,
  nombre TEXT, tomada REAL, ancho INTEGER, alto INTEGER, huella TEXT, calidad REAL,
  foco_x REAL DEFAULT .5, foco_y REAL DEFAULT .5, salida INTEGER, especie TEXT DEFAULT '',
  estado TEXT NOT NULL,           -- disponible | parecida | borrosa | descartada | error
  parecida_a INTEGER, rechazos INTEGER DEFAULT 0, creada REAL DEFAULT (unixepoch()));
CREATE TABLE IF NOT EXISTS posts(
  id INTEGER PRIMARY KEY, formato TEXT NOT NULL, estado TEXT NOT NULL,
  -- propuesto -> aprobado -> listo -> publicando -> publicado   (o rechazado)
  gancho TEXT DEFAULT '', caption TEXT DEFAULT '', opciones TEXT DEFAULT '[]', hashtags TEXT DEFAULT '',
  alt TEXT DEFAULT '', angulo TEXT DEFAULT '', especie_ia TEXT DEFAULT '', render TEXT DEFAULT 'pendiente', aviso TEXT DEFAULT '',
  programado REAL, publicado REAL, version INTEGER DEFAULT 0, creado REAL DEFAULT (unixepoch()));
CREATE TABLE IF NOT EXISTS post_medios(
  post_id INTEGER NOT NULL REFERENCES posts(id), medio_id INTEGER NOT NULL UNIQUE REFERENCES medios(id),
  orden INTEGER NOT NULL);        -- UNIQUE: una foto nunca puede estar en dos publicaciones
CREATE UNIQUE INDEX IF NOT EXISTS turno ON posts(programado) WHERE estado IN ('aprobado','listo');
CREATE TABLE IF NOT EXISTS ya_publicadas(huella TEXT PRIMARY KEY);   -- lo que ya estaba en tu Instagram
CREATE TABLE IF NOT EXISTS carpetas(
  id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, tipo TEXT DEFAULT 'otro', nota TEXT DEFAULT '',
  auto INTEGER DEFAULT 1, archivada INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS albumes(
  id INTEGER PRIMARY KEY, enlace TEXT UNIQUE, carpeta INTEGER DEFAULT 0, referencia INTEGER DEFAULT 0, titulo TEXT,
  total INTEGER DEFAULT 0, revisado REAL DEFAULT 0, aviso TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS subidas(
  clave TEXT PRIMARY KEY, nombre TEXT, tam INTEGER, carpeta INTEGER DEFAULT 0, referencia INTEGER DEFAULT 0,
  estado TEXT, sha TEXT DEFAULT '', creada REAL, movida REAL);
CREATE TABLE IF NOT EXISTS mirado(sha TEXT, modelo TEXT, datos TEXT, PRIMARY KEY(sha, modelo));
CREATE TABLE IF NOT EXISTS metricas(post_id INTEGER, medida REAL, datos TEXT);  -- post_id NULL = seguidores
"""

COLUMNAS = dict(angulo="TEXT DEFAULT ''", ig_id="TEXT DEFAULT ''", enlace="TEXT DEFAULT ''", contenedor="TEXT DEFAULT ''",
                intentos="INTEGER DEFAULT 0", reintentar="REAL DEFAULT 0", pedido="INTEGER DEFAULT 0",
                ia="INTEGER DEFAULT 0", tocado="INTEGER DEFAULT 0", edicion="TEXT DEFAULT ''", receta="TEXT DEFAULT ''", nota="TEXT DEFAULT ''", carpeta="INTEGER DEFAULT 0",
                previsto="TEXT DEFAULT ''", motivo="TEXT DEFAULT ''", prueba="TEXT DEFAULT ''")      # reel de prueba: MANUAL | SS_PERFORMANCE | compartido

DE_ALBUMES = dict(sin_archivo="INTEGER DEFAULT 0", cambio="REAL DEFAULT 0", detalle="TEXT DEFAULT ''")
DE_CARPETAS = dict(marca="TEXT DEFAULT ''", brief="TEXT DEFAULT ''")
DE_SUBIDAS = dict(hay="INTEGER DEFAULT 0", origen="INTEGER")
DE_MEDIOS = dict(lat="REAL", lon="REAL", lugar="TEXT", gps="INTEGER DEFAULT 0", animal="TEXT DEFAULT ''", segundos="REAL", habla="INTEGER", carpeta="INTEGER DEFAULT 0", retenido="INTEGER DEFAULT 0", sin_original="INTEGER DEFAULT 0")


class Cuenta:
    def __init__(self, id_):
        if not re.fullmatch(r"[a-z0-9_-]{1,40}", id_) or not (CUENTAS / id_ / "perfil.toml").is_file():
            raise KeyError(id_)
        self.id = id_
        self.dir = CUENTAS / id_
        with open(self.dir / "perfil.toml", "rb") as f:
            self.perfil = tomllib.load(f)
        entrada = self.perfil.get("carpeta_entrada", "").strip()
        self.entrada = Path(entrada) if entrada else self.dir / "entrada"
        self.originales = self.dir / "originales"
        self.minis = self.dir / "minis"
        self.listos = self.dir / "listos"
        for d in (self.originales, self.minis, self.listos):
            d.mkdir(parents=True, exist_ok=True)
        if not entrada:
            self.entrada.mkdir(exist_ok=True)

    @contextmanager
    def db(self):
        with CERROJO:
            con = sqlite3.connect(self.dir / "estudio.db", timeout=30)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys=ON")
            try:
                with con:
                    yield con
            finally:
                con.close()

    def preparar(self):
        with self.db() as con:
            con.executescript(ESQUEMA)
            for tabla, columnas in (("posts", COLUMNAS), ("medios", DE_MEDIOS), ("subidas", DE_SUBIDAS), ("albumes", DE_ALBUMES), ("carpetas", DE_CARPETAS)):      # pone al día bases anteriores
                hay = {r["name"] for r in con.execute(f"PRAGMA table_info({tabla})")}
                for columna, tipo in columnas.items():
                    if columna not in hay:
                        con.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {tipo}")
            con.execute("UPDATE carpetas SET marca=nombre, tipo='contenido' WHERE tipo='marca'")      # tipos de antes de la 20
            con.execute("UPDATE carpetas SET tipo=CASE tipo WHEN 'instructivo' THEN 'educativo' WHEN 'personal' THEN 'contenido' ELSE '' END"
                        " WHERE tipo IN ('instructivo','personal','otro')")
        return self


def ids():
    return sorted(p.parent.name for p in CUENTAS.glob("*/perfil.toml") if not p.parent.name.startswith("_"))
