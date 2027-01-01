"""Los números de tu cuenta de Instagram: alcance, seguidores, audiencia y todo lo que ya publicaste, aunque no saliera de aquí."""
import json
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median

from . import instagram
from .instagram import ErrorIG, _escribir, _leer, _pedir

CADA = 6 * 3600
VENTANAS = (7, 28)
TOTALES = ("reach", "views", "accounts_engaged", "total_interactions", "shares", "saves", "comments", "likes", "profile_links_taps")
NOMBRES = dict(reach="alcance", views="vistas", accounts_engaged="interactuaron", total_interactions="interacciones", shares="envios",
               saves="guardados", comments="comentarios", likes="me_gusta", profile_links_taps="toques")
DE_MEDIO = dict(reach="alcance", views="vistas", shares="envios", saved="guardados", likes="me_gusta", comments="comentarios",
                follows="seguidores", ig_reels_avg_watch_time="tiempo_ms", reels_skip_rate="salto")
FORMATO = dict(reel="Reels", carrusel="Carruseles", foto="Posts de una foto", video="Videos")
MIN = 4         # publicaciones de cada lado antes de comparar


def _archivo(cuenta):
    return cuenta.dir / "kpis.json"


def leer(cuenta):
    return _leer(_archivo(cuenta))


def pedir_ahora(cuenta):
    d = leer(cuenta)
    if time.time() - d.get("fecha", 0) < 600 and not d.get("aviso"):
        raise ValueError("Se actualizó hace menos de 10 minutos. Instagram demora hasta 2 días en cerrar sus números.")
    _escribir(_archivo(cuenta), d | dict(fecha=0, intento=0))


def _total(a, metricas, desde, hasta):
    """{métrica: total}. Si Instagram rechaza una, las demás igual llegan."""
    try:
        datos = _pedir(a, "GET", f"{a['ig_id']}/insights", metric=",".join(metricas), period="day", metric_type="total_value",
                       since=int(desde), until=int(hasta))["data"]
        return {m["name"]: m["total_value"]["value"] for m in datos if "value" in m.get("total_value", {})}
    except ErrorIG as e:
        if len(metricas) == 1 or e.dudoso or e.codigo in (190, 4, 10, 17, 32, 200):
            raise
    r = {}
    for m in metricas:
        try:
            r |= _total(a, [m], desde, hasta)
        except ErrorIG as e:
            if e.dudoso or e.codigo in (190, 4, 10, 17, 32, 200):
                raise
    return r


def _partes(a, metrica, corte, **mas):
    """{valor del corte: número}"""
    d = _pedir(a, "GET", f"{a['ig_id']}/insights", metric=metrica, metric_type="total_value", breakdown=corte, **mas)["data"]
    return {r["dimension_values"][-1]: r["value"] for m in d for b in m.get("total_value", {}).get("breakdowns", []) for r in b.get("results", [])}


def _opcional(f, *x, **k):
    try:
        return f(*x, **k)
    except ErrorIG as e:
        if e.dudoso or e.codigo in (190, 4, 17, 32):
            raise
    except (KeyError, IndexError, TypeError):
        pass
    return {}


def _formato(m):
    if m.get("media_product_type") == "REELS":
        return "reel"
    return {"CAROUSEL_ALBUM": "carrusel", "IMAGE": "foto"}.get(m.get("media_type"), "video")


def _de_medio(a, id_, formato):
    base = "reach,views,likes,comments,saved,shares"
    intentos = [base + (",ig_reels_avg_watch_time,reels_skip_rate" if formato == "reel" else ",follows"), base + (",ig_reels_avg_watch_time" if formato == "reel" else ""), base]
    for m in intentos:
        d = _opcional(_pedir, a, "GET", f"{id_}/insights", metric=m)
        if d.get("data"):
            return {DE_MEDIO[x["name"]]: x["values"][0]["value"] for x in d["data"] if x["name"] in DE_MEDIO and x.get("values")}
    return {}


def _tapa(cuenta, id_, url, destino=None, lado=480):
    destino, sitio = destino or cuenta.dir / "ig" / f"{id_}.jpg", urllib.parse.urlparse(url or "")
    if destino.is_file() or not id_.isalnum() or not (sitio.scheme == "https" or "127.0.0.1" in instagram.CDN) \
            or not any(sitio.hostname == c or (sitio.hostname or "").endswith("." + c) for c in instagram.CDN):
        return
    from io import BytesIO
    from PIL import Image
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            img = Image.open(BytesIO(r.read(15 * 2 ** 20))).convert("RGB")
        img.thumbnail((lado, lado))
        destino.parent.mkdir(exist_ok=True)
        img.save(destino, quality=82)
    except (OSError, ValueError):
        pass


def actualizar(cuenta):
    """La cuenta cada 6 horas; las publicaciones de a pocas por vuelta, para no frenar la edición ni agotar el cupo de Meta."""
    a, d, ahora = instagram.acceso(cuenta), leer(cuenta), time.time()
    if not a:
        return
    if d.get("ig_id") != a["ig_id"]:
        d = dict(ig_id=a["ig_id"], medios={})
    try:
        if ahora - d.get("fecha", 0) > CADA and ahora - d.get("intento", 0) > 1800:
            d["intento"] = ahora
            _escribir(_archivo(cuenta), d)
            _cuenta(cuenta, a, d)
            d["fecha"], d["aviso"] = ahora, ""
            _escribir(_archivo(cuenta), d)
        viejos = [m for m in d["medios"].values() if ahora - m.get("medido", 0) > (DIA if ahora - m["publicado"] < 21 * DIA else 30 * DIA)]
        for m in sorted(viejos, key=lambda m: -m["publicado"])[:8]:
            m |= _de_medio(a, m["id"], m["formato"]) | dict(medido=ahora)
        if viejos:
            _escribir(_archivo(cuenta), d)
    except ErrorIG as e:
        print(f"[{cuenta.id}] kpis: {e}")
        d["aviso"] = "Al acceso le falta el permiso de estadísticas (instagram_manage_insights). Genera un token nuevo con ese permiso y conéctalo de nuevo." \
            if e.codigo in (10, 200) else str(e)
        _escribir(_archivo(cuenta), d)


DIA = 86400


def _cuenta(cuenta, a, d):
    hoy = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    t = lambda n: (hoy - timedelta(days=n)).timestamp()
    perfil = _pedir(a, "GET", a["ig_id"], fields="followers_count,media_count")
    d["seguidores"] = perfil.get("followers_count")
    d["ventanas"] = {}
    for n in VENTANAS:
        nuevo = _opcional(_partes, a, "follows_and_unfollows", "follow_type", period="day", since=int(t(n)), until=int(t(0)))
        d["ventanas"][str(n)] = dict(
            ahora={NOMBRES[k]: v for k, v in _total(a, TOTALES, t(n), t(0)).items()},
            antes={NOMBRES[k]: v for k, v in _total(a, TOTALES, t(2 * n), t(n)).items()},
            alcance_de=_opcional(_partes, a, "reach", "follow_type", period="day", since=int(t(n)), until=int(t(0))),
            llegaron=nuevo.get("FOLLOWER"), se_fueron=nuevo.get("NON_FOLLOWER"))
    serie = _opcional(_pedir, a, "GET", f"{a['ig_id']}/insights", metric="reach", period="day", metric_type="time_series", since=int(t(28)), until=int(t(0)))
    d["diario"] = [[v["end_time"][:10], v["value"]] for m in serie.get("data", []) for v in m.get("values", [])]
    publico = {}
    for corte in ("age", "gender", "country", "city"):
        for marco in ({"timeframe": "last_30_days"}, {"timeframe": "this_month"}, {}):
            r = _opcional(_partes, a, "follower_demographics", corte, period="lifetime", **marco)
            if r:
                publico[corte] = sorted(r.items(), key=lambda x: -x[1])[:45]
                break
    d["publico"] = publico
    vistos = set()
    for m in _pedir(a, "GET", f"{a['ig_id']}/media", limit=50, fields="id,caption,media_type,media_product_type,timestamp,permalink,"
                    "thumbnail_url,media_url,like_count,comments_count").get("data", []):
        id_, cuando = str(m["id"]), datetime.fromisoformat(m["timestamp"]).timestamp() if m.get("timestamp") else None
        if not cuando:
            continue
        vistos.add(id_)
        antes = d["medios"].get(id_, {})
        d["medios"][id_] = dict(me_gusta=m.get("like_count", 0), comentarios=m.get("comments_count", 0)) | antes | dict(
            id=id_, formato=_formato(m), caption=(m.get("caption") or "")[:300], publicado=cuando, enlace=m.get("permalink", ""))
        _tapa(cuenta, id_, m.get("thumbnail_url") or (m.get("media_url") if m.get("media_type") != "VIDEO" else ""))
    d["medios"] = {k: v for k, v in d["medios"].items() if k in vistos or v["publicado"] > time.time() - 120 * DIA}


# ---------- lo que se muestra ----------
def _grupos(ms, clave):
    g = defaultdict(list)
    for m in ms:
        g[clave(m)].append(m)
    return g


def _coma(x):
    return f"{x:.1f}".replace(".", ",").replace(",0", "")


def franja(m):
    h = time.localtime(m["publicado"]).tm_hour
    return "en la mañana" if 5 <= h < 12 else "en la tarde" if 12 <= h < 19 else "en la noche"


def frases(d, ms):
    """Solo lo que los datos sostienen; con pocas publicaciones no se dice nada."""
    f = []
    v = d.get("ventanas", {}).get("28", {})
    de = v.get("alcance_de", {})
    total = de.get("FOLLOWER", 0) + de.get("NON_FOLLOWER", 0)
    if total >= 100:
        f.append(f"De cada 10 personas que te vieron en 28 días, {round(10 * de.get('NON_FOLLOWER', 0) / total)} no te seguían.")
    formas = {k: x for k, x in _grupos(ms, lambda m: m["formato"]).items() if len(x) >= MIN}
    if len(formas) > 1:
        o = sorted(formas, key=lambda k: -median(m["alcance"] for m in formas[k]))
        a, b = (median(m["alcance"] for m in formas[k]) for k in (o[0], o[-1]))
        if b and a / b >= 1.3:
            f.append(f"Tus {FORMATO[o[0]].lower()} alcanzan {_coma(a / b)} veces lo de tus {FORMATO[o[-1]].lower()} ({len(formas[o[0]])} y {len(formas[o[-1]])} publicaciones).")
    norma = {k: median(m["alcance"] for m in x) or 1 for k, x in _grupos(ms, lambda m: m["formato"]).items()}
    horas = {k: median(m["alcance"] / norma[m["formato"]] for m in x) for k, x in _grupos(ms, franja).items() if len(x) >= MIN}
    if len(horas) > 1:
        a, b = max(horas, key=horas.get), min(horas, key=horas.get)
        if horas[b] and horas[a] / horas[b] >= 1.25:
            f.append(f"Lo que publicaste {a} alcanzó más que lo que publicaste {b}.")
    env = [m for m in ms if m.get("envios")]
    if len(ms) >= 2 * MIN and env:
        x = max(env, key=lambda m: m["envios"] / m["alcance"])
        if x["envios"] >= 5 and x["caption"]:
            f.append(f"Lo que más se envió para su alcance: “{x['caption'].splitlines()[0][:70]}”.")
    r = [m["tiempo_ms"] / 1000 for m in ms if m.get("tiempo_ms")]
    if len(r) >= MIN:
        f.append(f"En un reel típico tuyo se quedan {_coma(median(r))} segundos.")
    return f


def resumen(cuenta):
    a, d = instagram.acceso(cuenta), leer(cuenta)
    todos = sorted(d.get("medios", {}).values(), key=lambda m: -m["publicado"])
    ms = [m for m in todos if m.get("alcance")]
    from . import analisis      # aquí para no cruzar las importaciones
    vistos = [m | dict(analisis=analisis.de(m, ms), ia_pedida=m["id"] in analisis.PEDIDOS.get(cuenta.id, ())) for m in todos[:60]]
    from . import previsto
    pares, acierto = previsto.comparar(cuenta, vistos)
    for m in vistos:
        m["previsto"] = pares.get(m["id"])
    formas = [dict(nombre=FORMATO[k], n=len(x), alcance=round(median(m["alcance"] for m in x)),
                   interes=round(100 * sum(m.get(c, 0) for m in x for c in ("me_gusta", "comentarios", "guardados", "envios")) / sum(m["alcance"] for m in x), 1))
              for k, x in _grupos(ms, lambda m: m["formato"]).items()]
    return dict(conectado=bool(a), usuario=a.get("usuario", ""), fecha=d.get("fecha", 0), aviso=d.get("aviso", ""), seguidores=d.get("seguidores"),
                ventanas=d.get("ventanas", {}), diario=d.get("diario", []), publico=d.get("publico", {}), frases=frases(d, ms), consejos=analisis.consejos(vistos), patrones=analisis.patrones([m for m in ms if m["formato"] == "reel"]), acierto=acierto, sin_mirar=sum(m["formato"] in ("reel", "video") and "video" not in m for m in todos),
                formatos=sorted(formas, key=lambda x: -x["alcance"]), midiendo=sum(not m.get("medido") for m in todos),
                medios=[m | dict(tapa=(cuenta.dir / "ig" / f"{m['id']}.jpg").is_file()) for m in vistos])
