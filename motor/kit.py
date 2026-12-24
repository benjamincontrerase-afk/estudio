"""Kit para auspiciadores: una hoja lista para imprimir o guardar en PDF. Solo muestra números medidos."""
import json
import time
from html import escape
from statistics import median

from . import aprendizaje

MESES = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()


def _n(x):
    return f"{x:,.0f}".replace(",", ".")


def seguidores(con):
    r = con.execute("SELECT datos,medida FROM metricas WHERE post_id IS NULL ORDER BY rowid DESC LIMIT 1").fetchone()
    return json.loads(r["datos"])["seguidores"] if r else None


def pagina(cuenta):
    a = cuenta.perfil.get("auspicio", {})
    with cuenta.db() as con:
        corte = time.time() - 90 * 86400
        ps = [p for p in aprendizaje.resultados(con) if p["publicado"] > corte]
        seg = seguidores(con)
    cifras = [(_n(seg), "seguidores")] if seg else []
    if len(ps) >= 5:
        cifras.append((_n(median(p["alcance"] for p in ps)), "cuentas alcanzadas por publicación (mediana)"))
        inter = sum(p.get("me_gusta", 0) + p.get("comentarios", 0) + p.get("guardados", 0) + p.get("envios", 0) for p in ps)
        cifras.append((f"{100 * inter / sum(p['alcance'] for p in ps):.1f}%".replace(".", ","), "interacciones por cuenta alcanzada"))
    faltan = [t for t, v in (("contacto", a.get("contacto")), ("presentación", a.get("presentacion")),
                             ("qué ofreces", a.get("ofrece")), ("seguidores", seg), ("5 publicaciones medidas", len(ps) >= 5)) if not v]
    mejores = sorted(ps, key=lambda p: -p["alcance"])[:3]
    hoy = time.localtime()
    e = escape
    return f"""<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Kit de {e(cuenta.perfil['nombre'])}</title><style>
body{{margin:0 auto;max-width:760px;padding:36px 24px;font:16px/1.5 -apple-system,"Segoe UI",Roboto,sans-serif;color:#12201c;background:#fff}}
h1{{font-size:44px;line-height:1.05;letter-spacing:-.03em;margin:0 0 12px}}h2{{font-size:20px;margin:34px 0 10px}}
.entrada{{font-size:19px;max-width:34em}}.cifras{{display:flex;flex-wrap:wrap;gap:28px;margin:30px 0;border-top:3px solid #00707d;padding-top:18px}}
.cifras div{{flex:1;min-width:150px;color:#586964;line-height:1.3}}.cifras b{{display:block;font-size:36px;color:#12201c;letter-spacing:-.02em}}
.fotos{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}}.fotos img{{width:100%;aspect-ratio:4/5;object-fit:cover;border-radius:8px}}.fotos p{{margin:6px 0 0;font-size:14px;color:#586964}}
.falta{{background:#fff1e8;padding:14px 16px;border-radius:10px;margin-bottom:26px}}li{{margin:4px 0}}
@media print{{.falta{{display:none}}body{{padding:0}}}}</style>
{f'<p class="falta"><b>Aún falta:</b> {e(", ".join(faltan))}. Este aviso no se imprime.</p>' if faltan else ''}
<h1>{e(cuenta.perfil['nombre'])}</h1><p class="entrada">{e(a.get('presentacion') or cuenta.perfil.get('tema', ''))}</p>
{'<div class="cifras">' + ''.join(f'<div><b>{x}</b>{t}</div>' for x, t in cifras) + '</div>' if cifras else ''}
{'<h2>Lo que más alcanzó</h2><div class="fotos">' + ''.join(f'<div><img src="../mini/{p["sha"]}.jpg" alt=""><p>{_n(p["alcance"])} cuentas</p></div>' for p in mejores) + '</div>' if mejores else ''}
{'<h2>Qué podemos hacer juntos</h2><ul>' + ''.join(f'<li>{e(x)}</li>' for x in a.get('ofrece', [])) + '</ul>' if a.get('ofrece') else ''}
{f'<h2>Contacto</h2><p>{e(a["contacto"])}</p>' if a.get('contacto') else ''}
<p style="color:#586964;font-size:14px;margin-top:34px">{f'Datos de los últimos 90 días ({len(ps)} publicaciones medidas). ' if len(ps) >= 5 else ''}{MESES[hoy.tm_mon - 1].capitalize()} de {hoy.tm_year}.</p></html>"""
