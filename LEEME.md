# Estudio: tu editor y community manager

El celular deja fotos en una carpeta, la app arma publicaciones, tú apruebas y se acomodan en tus horarios.

## Actualizar a mano

1. Cierra la ventana negra de la app.
2. Clic derecho en `estudio.zip` > Propiedades > **Desbloquear** > Aceptar.
3. Descomprímelo en el mismo lugar que la vez anterior y acepta reemplazar los archivos. Tus fotos se mantienen.
4. Abre `iniciar.bat`.

Solo hace falta si la app no abre. Normalmente las versiones nuevas aparecen solas y basta con tocar **Actualizar**. La versión se ve arriba, bajo el título.

Si algo falla, los detalles quedan en `registro.txt`.

## Instalar desde cero

Abre `cmd` y pega esta línea. Instala en tu carpeta de usuario, fuera de OneDrive:

```
cd /d "%USERPROFILE%" && curl -L -o estudio.zip https://github.com/benjamincontrerase-afk/estudio/archive/refs/heads/main.zip && tar -xf estudio.zip && ren estudio-main estudio && cd estudio && iniciar.bat
```

Necesita Python (`winget install Python.Python.3.13`). El programa de video para los reels viene incluido.
No la pongas en el Escritorio ni en Documentos si los sincroniza OneDrive.

## Respaldo y cambio de PC

1. Conecta un disco externo y abre **Ajustes > Respaldo y cambio de PC > Copiar aquí**. Repetirlo solo lleva lo nuevo.
2. En el PC nuevo abre `PASAR A ESTE PC.bat`, dentro de `Respaldo Estudio`.
3. Entra con el código de siempre y activa otra vez **Abrir sola** y **En tu celular**. El enlace del celular cambia.
4. Cierra la app del PC viejo. La publicación automática parte apagada en el nuevo.

Usa un disco en formato NTFS o exFAT: FAT32 no acepta videos de más de 4 GB. El disco lleva tus accesos, así que guárdalo bien.

## Conectar todo

1. En el PC abre `http://127.0.0.1:8790` y escribe el código que aparece en la ventana negra.
2. En **Ajustes > En tu celular** toca **Activar** y abre ese enlace en Safari, con Tailscale activo.
3. Sigue los demás pasos de Ajustes: Instagram, Publicación, Tu álbum y, si quieres, Textos con Claude.

La ventana de `iniciar.bat` tiene que quedar abierta y el PC sin suspenderse.
En **Ajustes > Abrir sola** puedes hacer que se abra al iniciar sesión en Windows.


Instagram se conecta directo con Meta: los pasos están en **Ajustes > Instagram**.

## Tus accesos

- La app nunca pide tu contraseña de Instagram. Usa un token que puedes revocar en Instagram.
- `buffer.json`, `instagram.json`, `clave.txt`, `codigo.txt`, `sesion.txt` y `llave_subida.txt` quedan solo en este PC. No los compartas.
- El enlace de publicación es público, pero solo entrega el archivo que se está publicando, mientras se publica.

## Ajustar tu cuenta

Todo está en `cuentas\pajaros\perfil.toml`: voz, ejemplos, horarios, fotos por publicación, edición y datos del kit.

## Cómo evita repetir

- El mismo archivo no entra dos veces, aunque cambie de nombre.
- Las ráfagas y copias parecidas se apartan y queda la mejor. Se recuperan en Fotos > Apartadas.
- Una foto solo puede estar en una publicación.
- No repite tema ni enfoque en propuestas seguidas mientras tenga alternativas.

## Cómo aprende

- Compara cada publicación con otras del mismo formato: alcance, y envíos, guardados, comentarios y me gusta por alcance.
- Favorece temas y enfoques que rinden. 1 de cada 4 propuestas sigue probando.
- No saca conclusiones de nada con menos de 4 publicaciones medidas.
- Para aprender por especie, confirma la especie al revisar.

## Estructura

| Archivo | Qué hace |
|---|---|
| `app.py` | Servidor y trabajo de fondo |
| `motor/ingesta.py` | Lee la carpeta, filtra repetidas y borrosas |
| `motor/agenda.py` | Arma propuestas y reparte horarios |
| `motor/edicion.py` | Carruseles, historias y reels |
| `motor/captions.py` | Textos con Claude |
| `motor/aprendizaje.py` | Qué funciona, variedad y exploración |
| `motor/instagram.py` | Conectar, publicar y medir |
| `motor/tailscale.py` | Enlace privado y enlace de publicación |
| `motor/version.py`, `lanzador.py` | Actualizar y volver atrás si falla |
| `motor/kit.py` | Hoja para auspiciadores |
| `cuentas/<nombre>/` | Todo lo propio de cada cuenta |

## Otra cuenta

```
.venv\Scripts\python app.py nueva-cuenta nombre
```
Edita su `perfil.toml`. Todavía no hay usuarios separados: quien entra a la app ve todas las cuentas.

## Publicación automática

- Apagada hasta que la actives. Deja al menos 1 hora entre publicaciones.
- Si el PC estuvo apagado más de 12 horas, lo atrasado espera a que tú decidas.
- Los reels salen con el sonido del video o en silencio. Para música de Instagram, usa Compartir a mano.

## Claude como editor

Con tu clave, Claude ordena las fotos de cada propuesta, escribe tres captions con tu voz, identifica el animal y
busca tendencias una vez por semana. El nombre del animal solo se usa cuando tú lo confirmas.

## Lugar

Sale del GPS de la foto, redondeado a cerca de 1 km. La zona se consulta en OpenStreetMap (© sus colaboradores)
y se guarda para no repetir. Las fotos publicadas nunca llevan la ubicación adentro.

## Mi edición

Mide luz, contraste, intensidad y tinte de tus fotos ya publicadas y acerca las nuevas a ese look, sin igualarlas del todo.

## Pendiente

1. Elegir el mejor tramo de los videos (hoy usa los primeros 15 segundos).
2. Editar horarios y voz desde el celular.
3. Seguimiento de marcas y publicaciones pagadas.
4. Usuarios separados por cuenta.
