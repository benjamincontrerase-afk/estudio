"""Kit para auspiciadores: una hoja lista para imprimir o guardar en PDF. Solo muestra números medidos."""
import json
import time
from html import escape
from statistics import median

from . import aprendizaje, instagram, kpis

MESES = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()


def _n(x):
    return f"{x:,.0f}".replace(",", ".")


def seguidores(con):
    r = con.execute("SELECT datos,medida FROM metricas WHERE post_id IS NULL ORDER BY rowid DESC LIMIT 1").fetchone()
    return json.loads(r["datos"])["seguidores"] if r else None


def datos(cuenta):
    """Lo que escribes para las marcas. Se edita desde el celular; el perfil.toml queda de respaldo."""
    a, s = cuenta.perfil.get("auspicio", {}), instagram.ajustes(cuenta).get("kit", {})
    ofrece = a.get("ofrece", [])
    return dict(presentacion=s.get("presentacion", a.get("presentacion", "")), contacto=s.get("contacto", a.get("contacto", "")),
                ofrece=s.get("ofrece", "\n".join(ofrece) if isinstance(ofrece, list) else str(ofrece)))


def guardar(cuenta, d):
    instagram.guardar_ajustes(cuenta, kit=datos(cuenta) | {k: str(d[k]).strip()[:n] for k, n in (("presentacion", 600), ("contacto", 200), ("ofrece", 800)) if k in d})


def _barras(filas):
    mayor = max((v for _, v in filas), default=1) or 1
    return "".join(f'<div class="barra"><span>{escape(str(n))}</span><i><b style="width:{100 * v / mayor:.0f}%"></b></i><em>{v:.0f}%</em></div>' for n, v in filas)


EDADES, GENEROS = "13-17 18-24 25-34 35-44 45-54 55-64 65+".split(), dict(F="Mujeres", M="Hombres", U="Sin especificar")
PAISES = dict(CL="Chile", PA="Panamá", AR="Argentina", PE="Perú", CO="Colombia", MX="México", ES="España", US="Estados Unidos", BR="Brasil", EC="Ecuador",
              UY="Uruguay", BO="Bolivia", PY="Paraguay", VE="Venezuela", CR="Costa Rica", GT="Guatemala", DO="República Dominicana", DE="Alemania",
              FR="Francia", IT="Italia", GB="Reino Unido", CA="Canadá", AU="Australia", PT="Portugal", SV="El Salvador", HN="Honduras", NI="Nicaragua", ID="Indonesia")


def publico(p):
    """{corte: [(nombre, porcentaje)]}, listo para mostrar."""
    r = {}
    for corte, filas in p.items():
        total = sum(v for _, v in filas) or 1
        x = [(PAISES.get(k, k) if corte == "country" else GENEROS.get(k, k) if corte == "gender" else k.split(",")[0] if corte == "city" else k, 100 * v / total)
             for k, v in filas]
        r[corte] = sorted(x, key=lambda f: EDADES.index(f[0]) if f[0] in EDADES else 9) if corte == "age" else x[:5]
    return r


def pagina(cuenta):
    a, k = datos(cuenta), kpis.resumen(cuenta)
    corte = time.time() - 90 * 86400
    ps = [m for m in k["medios"] if m.get("alcance") and m["publicado"] > corte]
    origen = "ig"
    with cuenta.db() as con:
        seg = k["seguidores"] or seguidores(con)
        if len(ps) < 5:      # sin historial de Instagram: lo medido por la app
            propios = [p | dict(caption=p["caption"]) for p in aprendizaje.resultados(con) if p["publicado"] > corte]
            if len(propios) > len(ps):
                ps, origen = propios, "app"
    v = k["ventanas"].get("28", {}).get("ahora", {})
    cifras = [(_n(seg), "seguidores")] if seg else []
    if v.get("alcance"):
        cifras.append((_n(v["alcance"]), "cuentas alcanzadas en 28 días"))
    if v.get("vistas"):
        cifras.append((_n(v["vistas"]), "visualizaciones en 28 días"))
    if len(ps) >= 5:
        cifras.append((_n(median(p["alcance"] for p in ps)), "alcance típico por publicación"))
        inter = sum(p.get(c, 0) for p in ps for c in ("me_gusta", "comentarios", "guardados", "envios"))
        cifras.append((f"{100 * inter / sum(p['alcance'] for p in ps):.1f}%".replace(".", ","), "interacciones por cuenta alcanzada"))
    faltan = [t for t, x in (("contacto", a["contacto"]), ("presentación", a["presentacion"]), ("qué ofreces", a["ofrece"]),
                             ("5 publicaciones medidas", len(ps) >= 5)) if not x]
    mejores = sorted([p for p in ps if origen == "app" or p["tapa"]], key=lambda p: -p["alcance"])[:3]
    foto = lambda p: f"../ig/{p['id']}.jpg" if origen == "ig" else f"../mini/{p['sha']}.jpg"
    pub, hoy, e = publico(k["publico"]), time.localtime(), escape
    nombre = "@" + k["usuario"] if k["usuario"] else cuenta.perfil["nombre"]
    ofertas = [x.strip(" -•") for x in a["ofrece"].splitlines() if x.strip(" -•")]
    bloque = lambda t, c: f"<div><h3>{t}</h3>{_barras(pub[c])}</div>" if pub.get(c) else ""
    audiencia = bloque("Edad", "age") + bloque("Género", "gender") + bloque("País", "country") + bloque("Ciudad", "city")
    return f"""<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Kit de {e(nombre)}</title><style>
body{{margin:0 auto;max-width:780px;padding:44px 24px;font:16px/1.5 -apple-system,"Segoe UI",Roboto,sans-serif;color:#1c2a24;background:#fff;-webkit-print-color-adjust:exact;print-color-adjust:exact}}
h1{{font-size:52px;font-weight:300;line-height:1.05;letter-spacing:-.04em;margin:0 0 14px;overflow-wrap:anywhere}}h2{{font-size:24px;font-weight:400;letter-spacing:-.02em;margin:44px 0 16px}}h3{{font-size:15px;font-weight:500;color:#5f6b64;margin:0 0 8px}}
.entrada{{font-size:20px;max-width:32em;margin:0}}.cifras{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:26px;margin:38px 0 0}}
.cifras div{{color:#5f6b64;line-height:1.3}}.cifras b{{display:block;font-size:42px;font-weight:200;color:#1c2a24;letter-spacing:-.045em}}
.fotos{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}}.fotos img{{width:100%;aspect-ratio:4/5;object-fit:cover;border-radius:16px}}.fotos p{{margin:8px 0 0;font-size:14px;color:#5f6b64}}
.publico{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:28px 36px}}.barra{{display:grid;grid-template-columns:108px 1fr 42px;gap:10px;align-items:center;font-size:14px;margin:7px 0}}.barra i{{height:8px;background:#ebeee8;border-radius:4px;overflow:hidden}}.barra b{{display:block;height:100%;background:#2c5e4c;border-radius:0 4px 4px 0}}.barra em{{font-style:normal;text-align:right}}
.falta{{background:#fdf3da;padding:14px 18px;border-radius:16px;margin-bottom:30px}}li{{margin:6px 0}}section{{break-inside:avoid}}
@media print{{.falta{{display:none}}body{{padding:0}}}}</style>
{f'<p class="falta"><b>Aún falta:</b> {e(", ".join(faltan))}. Se completa en KPIs, Kit para marcas. Este aviso no se imprime.</p>' if faltan else ''}
<h1>{e(nombre)}</h1><p class="entrada">{e(a['presentacion'] or cuenta.perfil.get('tema', ''))}</p>
{'<div class="cifras">' + ''.join(f'<div><b>{x}</b>{t}</div>' for x, t in cifras) + '</div>' if cifras else ''}
{f'<section><h2>Quiénes me siguen</h2><div class="publico">{audiencia}</div></section>' if audiencia else ''}
{'<section><h2>Lo que más alcanzó</h2><div class="fotos">' + ''.join(f'<div><img src="{foto(p)}" alt=""><p>{_n(p["alcance"])} cuentas</p></div>' for p in mejores) + '</div></section>' if mejores else ''}
{'<section><h2>Qué podemos hacer juntos</h2><ul>' + ''.join(f'<li>{e(x)}</li>' for x in ofertas) + '</ul></section>' if ofertas else ''}
{f'<section><h2>Contacto</h2><p>{e(a["contacto"])}</p></section>' if a['contacto'] else ''}
<p style="color:#5f6b64;font-size:14px;margin-top:44px">{f'Cifras de Instagram. Publicaciones de los últimos 90 días ({len(ps)} medidas). ' if len(ps) >= 5 else ''}{MESES[hoy.tm_mon - 1].capitalize()} de {hoy.tm_year}.</p></html>"""
