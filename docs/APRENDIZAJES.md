# Aprendizajes técnicos

Qué falló y qué hacer. Una línea por lección, sin datos personales. Junta las parecidas.

## Entregar archivos al PC
- Un archivo recién escrito puede subir en su versión anterior: esperar unos 30 segundos antes de mandarlo y verificar el texto que llegó.
- La app renombra `propuesta.json` al leerla. Si sigue con ese nombre, todavía no la procesó.
- Revisar la forma de lo que se guarda en `catalogo.json`: una lista mal armada en `tramos` dejó mal un catálogo entero.

## Planes de video
- Una parte ya grabada conserva su voz solo si el `guion` nuevo es idéntico, letra por letra, al `borrador` guardado. Para agregar datos sin perder la voz, usar `rotulo`.
- El guion se corta en dos puntos, comas y puntos: "4:30" sale partido. Escribir la hora con palabras.
- La app corre una toma repetida dentro del mismo video. Mirar el cuadro final, no el segundo que se pidió.
- `descripciones` exige el texto actual exacto. Leerlo justo antes de mandar.
- Un caption que el usuario tocó no se reemplaza, salvo con `"caption_nuevo": true`.
- Reenviar una foto con el mismo archivo y sin `caption_nuevo` conserva el visto bueno.

- Once reels grabados sonaban robóticos: 7 a 14 partes de unas 4 palabras, cada una grabada suelta, y el teleprompter pedía una pausa de 1,5 segundos entre una y otra. La voz se pide en 2 a 5 partes largas, con varias tomas cada una. Aun así sonaba cortada: el teleprompter pasaba de parte con 1,5 segundos de silencio, hacía leer el título y cada parte se nivelaba sola. Desde la 13.2 es una sola toma (`montaje.guardar_corrida`): se limpia entera, se corta justo en un cuadro y las partes seguidas no llevan silencio agregado. Si se toca algo de eso, comparar la voz rearmada con la toma: la diferencia tiene que ser casi cero.
- `loudnorm` de una pasada sube y baja la voz sola y levanta el ruido entre frases. Para voz, medir y aplicar una sola ganancia con límite en los picos (`acabado.nivelar`).
- Un efecto de voz va sobre la pista completa, no parte por parte: si no, se notan los empalmes. Comprobar volumen, largo y desfase contra la versión anterior, y que **cada** video que debía cambiar cambió: un reemplazo de código mal hecho dejó sin cambiar justo el que se estaba mirando.
- `espacio.limpiar` borra toda carpeta de `listos/<id>` que no sea la versión actual: no guardar ahí nada que deba quedar.
- Las historias van con una sola letra: la destacada en cursiva y crema se veía rara al lado de la blanca. `historias._texto` saca los asteriscos. Los reels y posts siguen con las dos.

## Instagram
- Instagram no acepta encuestas, preguntas, enlaces, lugares ni emojis desde una app. `motor/stickers.py` los escribe sobre la historia o los deja para ponerlos a mano (`limpia.*` es la versión sin la pregunta). No proponer nada en pantalla que al publicar se pierda: decir siempre qué va a pasar.
- Las historias aceptan menciones con `user_tags` y sin coordenadas, pero no stickers ni colaboración. `collaborators` sirve solo en posts, carruseles y reels.
- Volver a compartir una historia en la cuenta mencionada es un toque a mano: no hay forma de hacerlo desde la app.
- Un extra que falla (una mención) no puede impedir que salga la publicación: se reintenta sin él y se avisa.

- Un original se puede borrar solo si ninguna propuesta, historia o turno abierto lo nombra en su `receta`: las historias y los clips de un reel no quedan en `post_medios`.

- Repartir primero y asignar días después rompe las reglas: las partes 1 y 2 de una serie caían en días seguidos al separar reels y posts. Elegir la pieza mirando el día exacto y lo que tiene alrededor.

- Las historias que invitan a un post se veían todas iguales porque compartían una sola plantilla: el problema era el diseño, no el texto. Variar `molde`, y nunca cerrar todas con la misma palabra.

- Un botón de «Agendar las historias» al final del mazo se tocó sin querer y puso fecha a un mes entero, sin forma de volver atrás. Lo que cambia muchas cosas de una vez se hace desde un solo lugar, mostrando antes el resultado, y necesita su botón para deshacer.
- El plan de historias no miraba lo que faltaba por salir: 21 de 26 iban antes que el reel o post de su tema. `plan.abre` lo decide; si el reel no tiene fecha, la historia espera.

## Notificaciones
- En iPhone solo llegan si Estudio se abre desde el ícono de la pantalla de inicio y la persona las activa con un toque. El cifrado se probó contra el ejemplo oficial (RFC 8291); falta confirmar la llegada a un iPhone real.
- Solo se aceptan suscripciones de Apple, Google, Mozilla y Microsoft: la app no debe escribirle a cualquier dirección.
- `PUERTO` usa también el siguiente para lo público: al probar dos copias, separar los puertos por más de uno.

## Interfaz
- Hoy fue sumando tarjetas hasta medir más de tres pantallas: avisos ya vistos arriba de la tarea principal, «Qué pasó» dos veces y la semana al final. Antes de agregar algo ahí, ver si cabe en una fila que ya existe o en otra pestaña, y mirar la captura completa.
- `web/index.html` tiene muchas clases cortas: buscar si el nombre existe antes de crear otra (`.mazo` chocó y rompió una pantalla).
- `.contador button` y otras reglas generales deforman botones nuevos. Siempre mirar una captura.
- En el celular todo pasa por una conexión lenta. Nunca mostrar fotos o videos en tamaño completo sin algo liviano antes: usar `/liviana/<archivo>` y cargar el video encima. Un cuadro vacío se ve como algo roto.
- Probar lo que se pide de a varios con 20 pedidos a la vez y la carpeta vacía: `/liviana` fallaba solo la primera vez, porque un archivo temporal de otro pedido desaparecía mientras se listaba.
- Probar las pantallas del celular también con red lenta y con el PC sin responder.
- Video cortado o enorme en "Elegir deslizando" en un iPhone: primero los ajustes del teléfono. Se resolvió con Safari > Zoom de página al 100 % (también "Otros sitios web"), Zoom de pantalla en Estándar, Tamaño en Normal y cerrar la app por completo; no se supo cuál de esos fue. Desde el ícono no hay barra de Safari: el zoom se cambia en los ajustes del iPhone. Si el usuario dice que es un ajuste, partir por ahí. En la rama `claude/mazo-letra-grande` hay un arreglo sin probar en iPhone.
- Dejar abierta la pantalla de la app puede demorar la actualización.

- Una regla general como `#mazo svg` achicó el círculo que se dibuja sobre el video solo dentro del mazo. Probar lo que va encima del video en las tres partes donde sale: ficha, pantalla completa y mazo.
- Lo que señala algo en un video se guarda con el segundo del clip original, no con el del video armado: al grabar la voz cambian todos los tiempos.

## Estados
- Al rehacer algo, mirar siempre la última versión: la reemplazada aparecía como rechazada.
- Lo que el usuario se salta no debe seguir contando como pendiente.

## Cambio de PC
- Las bases de datos se copian con la función de respaldo de SQLite, no como archivo suelto.
- La copia guarda lo publicado en `Publicado` y suelta solo los originales que el PC ya soltó (`sin_original=1`). Se pone al día sola una vez al día, pero la primera la pide el dueño desde Ajustes.
- Actualizar la app no debe cortar una copia: `actualizar_sola` espera a que termine.
- El navegador de Claude puede estar con la sesión de otra persona. Mirar `/api/yo` antes de asumir que una función de dueño falla.
- La copia parte con la publicación automática apagada, para que dos PCs no publiquen lo mismo.
- `PASAR A ESTE PC.bat` no se ha probado en un Windows nuevo. Al usarlo la primera vez, acompañar y anotar aquí qué pasó.
