"""Las reglas que cada versión agrega a claude/GUIA.md. Así las dos cuentas quedan iguales sin que nadie las copie a mano."""
import re

INICIO, FIN = "<!-- reglas de Estudio: se actualizan solas -->", "<!-- fin reglas de Estudio -->"
REGLAS = """## Reglas que mandan sobre lo de arriba

### Estados de un pedido
En `claude/estados.json`, para cada pedido:
- `"listo"`: solo si hiciste **todo** lo que pide. Repásalo frase por frase antes de marcarlo.
- `{"estado":"pregunta","pregunta":"¿…?"}`: te falta un dato que solo la persona sabe. Estudio se la muestra y, cuando responde, el pedido vuelve con su respuesta al final. Una pregunta corta y concreta. Haz igual todo lo demás del pedido.
- `"enviado"`: es sobre la app misma, no sobre un video.
Antes de preguntar dónde sale algo, búscalo en los `tramos` del catálogo.

### Catálogo por tramos
Cada video del catálogo lleva además `"tramos":[[desde,hasta,"qué se ve"]]`, en segundos. Di quién sale, qué hace y qué objetos hay, aunque sean chicos: por eso se busca después. Un clip de más de 24 segundos viene en varias filas con el mismo número. Si no reconoces a la persona, descríbela, no adivines. Los videos exportados pueden traer pedazos de otro clip: si dos muestran lo mismo, dilo en `que`.

### Al corregir una propuesta
- La voz grabada sigue a su parte aunque cambie de lugar, siempre que el `guion` sea igual letra por letra.
- El `titulo` y el `caption` nuevos reemplazan a los anteriores. Si la persona escribió su propio caption, se respeta; para cambiarlo porque lo pidió, agrega `"caption_nuevo":true`.
- En `falta` va solo lo que sigue faltando. Saca lo que ya respondieron."""


def al_dia(cuenta):
    r = cuenta.dir / "claude" / "GUIA.md"
    try:
        t = r.read_text("utf-8")
        nuevo = re.sub(rf"\n*{re.escape(INICIO)}.*?{re.escape(FIN)}\n*", "", t, flags=re.S).rstrip() + f"\n\n{INICIO}\n{REGLAS}\n{FIN}\n"
        if nuevo != t:
            tmp = r.with_suffix(".tmp")
            tmp.write_text(nuevo, "utf-8")
            tmp.replace(r)
    except OSError:      # esta cuenta no trabaja con Claude, o el archivo está ocupado
        pass
