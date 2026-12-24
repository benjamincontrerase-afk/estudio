"""Captions con Claude. Sin clave la app funciona igual y tú escribes el texto."""
import base64
import json
import urllib.error
import urllib.request

from . import acceso, aprendizaje

INSTRUCCIONES = """Eres community manager de la cuenta de Instagram descrita abajo. Mira las imágenes y escribe el texto.

Reglas:
- Usa la voz del perfil y aprende de los ejemplos sin copiarlos.
- La primera línea tiene que dar una razón para detenerse. Nada de frases genéricas.
- Busca que alguien quiera mandárselo a un amigo: una sorpresa, una pregunta o algo que se reconozca.
- Escribe con el enfoque que indica la ficha. Si trae resultados anteriores, aprende qué tienen en común los que
  rindieron mejor y evita lo de los peores, pero no repitas sus ideas, estructura ni frases.
- No inventes datos, lugares, fechas ni anécdotas. Describe solo lo que se ve o lo que dice la ficha.
- Especie: si la ficha trae especie confirmada, úsala. Si no, NO nombres la especie en ningún texto;
  pon tu mejor suposición solo en "especie_sugerida", o "" si no estás seguro.
- Máximo 5 hashtags, específicos.

Responde solo con un objeto JSON, sin nada más:
{"gancho": "texto corto para la pantalla, máx. 7 palabras",
 "captions": ["opción 1", "opción 2", "opción 3"],
 "hashtags": "#uno #dos", "alt": "descripción para personas ciegas", "especie_sugerida": ""}"""


def disponible():
    return bool(acceso.clave_claude())


def escribir(cuenta, post_id):
    """Pide el texto y lo guarda. Lanza RuntimeError con un mensaje legible si falla."""
    p = cuenta.perfil
    with cuenta.db() as con:
        post = con.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()
        medios = con.execute("SELECT m.* FROM post_medios x JOIN medios m ON m.id=x.medio_id WHERE x.post_id=?"
                             " ORDER BY x.orden", (post_id,)).fetchall()
        recientes = [r[0] for r in con.execute(
            "SELECT caption FROM posts WHERE caption<>'' AND id<>? AND estado<>'rechazado' ORDER BY id DESC LIMIT 12", (post_id,))]
        rendimiento = aprendizaje.para_redactar(con)
    especies = sorted({m["especie"] for m in medios if m["especie"]})
    ficha = dict(perfil=dict(tema=p.get("tema"), voz=p.get("voz"), idioma=p.get("idioma"), reglas=p.get("reglas", []),
                             ejemplos=p.get("ejemplos", [])),
                 formato=post["formato"], enfoque=aprendizaje.ANGULOS.get(post["angulo"], ""),
                 resultados_anteriores=rendimiento, especie_confirmada=especies, no_repitas_estas_ideas=recientes)
    contenido = [dict(type="image", source=dict(type="base64", media_type="image/jpeg", data=base64.b64encode(
        (cuenta.minis / f"{m['sha']}.jpg").read_bytes()).decode())) for m in medios[:6]]
    contenido.append(dict(type="text", text="Ficha:\n" + json.dumps(ficha, ensure_ascii=False)))
    cuerpo = dict(model=p.get("modelo", "claude-sonnet-5-6"), max_tokens=6000, system=INSTRUCCIONES,
                  messages=[dict(role="user", content=contenido)])
    pedido = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", json.dumps(cuerpo).encode(),
        {"content-type": "application/json", "anthropic-version": "2023-06-01", "x-api-key": acceso.clave_claude()})
    try:
        with urllib.request.urlopen(pedido, timeout=120) as r:
            resp = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Claude respondió {e.code}: {e.read().decode(errors='replace')[:200]}") from e
    except OSError as e:
        raise RuntimeError(f"No pude conectar con Claude: {e}") from e
    guardar(cuenta, post_id, "".join(b.get("text", "") for b in resp["content"] if b["type"] == "text"))


def guardar(cuenta, post_id, texto):
    try:
        d = json.loads(texto[texto.index("{"):texto.rindex("}") + 1])
        opciones = [str(c).strip() for c in d["captions"] if str(c).strip()][:3]
        caption = opciones[0]
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise RuntimeError("Claude no devolvió el formato esperado") from e
    etiquetas = " ".join([t for t in str(d.get("hashtags", "")).split() if t.startswith("#")][:5])
    with cuenta.db() as con:
        con.execute("UPDATE posts SET gancho=?, caption=?, opciones=?, hashtags=?, alt=?, especie_ia=?, aviso='',"
                    " render=CASE WHEN formato='reel' THEN 'pendiente' ELSE render END,"
                    " version=version+(formato='reel') WHERE id=? AND estado='propuesto'",
                    (str(d.get("gancho", ""))[:80], caption, json.dumps(opciones, ensure_ascii=False), etiquetas,
                     str(d.get("alt", "")), str(d.get("especie_sugerida", "")), post_id))
