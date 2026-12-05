# Asistente IA para Cicerón

La versión actual vive en Cicerón. Las decisiones de producto y los próximos pasos incluyen el uso como aplicación compañera, producto independiente y cliente de otros asistentes.

## Diseño de la conversación

El chat abre en formato compacto. Podés ampliarlo con el botón **Ampliar conversación**.

Las respuestas escritas muestran Markdown y fórmulas LaTeX comunes, como potencias, subíndices, raíces y fracciones sencillas. Copiar o exportar la conversación conserva el texto original.

Con Luna y Sol, el chat escrito puede consultar la web si se lo pedís o si necesita verificar información pública. La respuesta muestra enlaces a las fuentes citadas. Una búsqueda explícita usa la pregunta actual. Cuando un turno incluye un recorte del portapapeles o de archivos locales, la búsqueda automática queda desactivada para ese turno.

La gota del campo de escritura muestra la flecha para enviar el mensaje. El micrófono de al lado abre el dictado para revisar el texto. Si OpenAI está disponible, **Iniciar voz en directo** aparece en los tres puntos y en el menú de clic derecho del micrófono. Durante la conversación en directo, la refracción de la gota reacciona al micrófono y a la voz del asistente. Pulsa las barras blancas para pausar la conversación. La gota también permite detener una respuesta escrita. Los archivos que añadas durante un turno quedan preparados para el siguiente.

## Primera integración · 29 de noviembre de 2026

Activa **Ajustes → Asistente**. El asistente aparece primero en la lista de iconos o en un botón separado arriba, según **Posición del icono**. El clic izquierdo abre el modo predeterminado que elijas en Ajustes. Con el clic derecho puedes abrir **Voz en directo** o **Chat escrito**. El clic de la rueda sobre el icono alterna entre las dos posiciones. **General → Asistente** abre la voz. En **Ajustes → Asistente** están los controles de acceso, **Conexiones** y **Cuaderno**.

En **Ajustes → Asistente**, activa **Asistente de Cicerón** para mostrar su icono en la barra. En **Modo al pulsar el icono**, elige si el clic izquierdo abre voz o chat. En **Posición del icono**, elige si se integra en la lista o queda separado arriba. El clic de la rueda sobre el icono alterna esa posición. Con el clic derecho puedes elegir cualquiera de los dos modos. **Ctrl+Alt+Espacio** abre la voz y **Ctrl+Shift+Espacio** abre el chat escrito. Los dos atajos de teclado están disponibles con cualquier ratón o con touchpad. En Ajustes puedes cambiar o desactivar cada atajo por separado. Si eliges la combinación que usa el otro atajo, se intercambian. Ajustes avisa si Windows no pudo registrar una combinación. Si Windows detecta botones laterales, **Atrás** y **Adelante** pueden usar **Control**, **Shift** o quedar desactivados por separado. Los botones pulsados solos siguen funcionando como navegación.

Con el asistente activado, **Gesto en el borde superior** viene configurado para abrir el chat. En el 20 % central del borde superior, seguí moviendo el ratón hacia arriba después de tocar el límite para abrirlo antes. También podés mantener el puntero en esa zona durante 3,5 segundos. El gesto funciona con los botones sueltos y se suspende con el ahorro de batería. En Ajustes también podés elegir **Abrir voz** o desactivarlo.

| Si quiero… | Recorrido |
| --- | --- |
| Preguntar por voz | Con voz en directo activada, **Ctrl+Adelante** o **Ctrl+Alt+Espacio** abren una conversación que vuelve a escuchar después de cada respuesta. Podés interrumpir hablando y pulsar la burbuja para pausar o reanudar la conversación. El mismo atajo la cierra. La burbuja se cierra tras 15 segundos sin actividad mientras espera voz o está en pausa. Al abrirla de nuevo, podés seguir la misma conversación. La estrella, su menú **Hablar**, **General → Asistente**, el gesto configurado para voz y **Iniciar voz en directo** en el chat abren la misma conversación continua. |
| Pausar o detener una respuesta | Pulsá la gota para pausar el audio y volvé a pulsarla para continuar desde el mismo punto. Para cancelarlo, hacé clic derecho sobre la gota y elegí **Detener**. Si Windows tiene reconocimiento de español, también podés decir **«frená acá»** o **«Cicerón, pará»**. |
| Escribir una consulta | Usa **Ctrl+Atrás** o **Ctrl+Shift+Espacio** con la configuración predeterminada. Pulsa el mismo atajo para cerrar el chat. También puedes elegir **Escribir** en el menú del icono, pulsar la barra de subtítulos o usar **Ctrl+Enter** si la vista de voz tiene el foco. Pulsa **Enter** para enviar o **Shift+Enter** para añadir una línea. El campo crece con el mensaje. Puedes preparar otro mensaje mientras llega una respuesta. |
| Escuchar una respuesta | La consulta rápida por voz responde en voz alta. En el chat, hacé clic derecho en la respuesta que quieras escuchar y elegí **Leer en voz alta**. |
| Leer una explicación larga | Pulsa **Ampliar conversación** para que el historial ocupe más altura. El campo de escritura crece un poco en ancho y queda centrado al pie. También puedes ocultar el panel mientras llega la respuesta. |
| Preguntar por algo que copié | Decí o escribí «Resumí lo que copié» o «¿Qué significa el texto que acabo de copiar?». |
| Consultar varios documentos | Arrastra archivos de texto al panel o pulsa **+** para elegirlos. Encima del borrador, **Revisar** muestra cuántos archivos hay y permite ver los fragmentos o quitar fuentes. |

Un clic fuera, la estrella de la barra y **Escape** cierran la vista con un fundido hacia el borde superior y dejan que termine una respuesta escrita. La **X** del chat detiene el turno y cierra la vista con el mismo movimiento. **Detener** cancela la tarea con el panel abierto. Los borradores y los intercambios completados siguen disponibles al volver.

**Conversación en directo con OpenAI** abre el micrófono al usar el atajo de voz. Cicerón mantiene una sola sesión y sigue enviando audio mientras Leo responde. Cuando detecta que empezás a hablar, descarta el audio pendiente y recoge la repregunta. El mismo atajo termina la conversación y cierra el micrófono. La voz se reproduce a 1×. Desde el menú del chat también puedes iniciar la misma conversación. Para dictar un borrador, usa **Dictar y revisar**.

La franja de subtítulos muestra **Escuchando…** cuando el micrófono empieza a captar audio. La conversación en directo y el dictado predeterminado de OpenAI muestran tu transcripción a medida que llega. En Realtime, los subtítulos de Leo siguen el audio que ya se reprodujo en este equipo. La locución marca el ritmo, y el texto completo queda disponible al terminar la reproducción. El dictado local y las rutas que procesan archivos entregan el texto al terminar la toma.

La esfera mantiene su contorno circular y el audio mueve la refracción interior. La onda del toque se expande alrededor de la esfera. Los subtítulos quedan pegados al borde superior de la pantalla. El vidrio conserva el color del escritorio y se difumina hacia los lados y la base. La transcripción y la respuesta muestran hasta tres palabras centradas, con un fundido breve entre fragmentos y bordes suaves a ambos lados. Los errores muestran el comienzo y se funden a la derecha. Si falta el proveedor, pulsa el punto rojo para abrir Conexiones. Puedes pulsar la barra para abrir la conversación y leer el texto completo. Si interrumpes una respuesta en directo, los subtítulos que ya acompañaron la reproducción quedan disponibles como contexto para la repregunta.

Las dos vistas se funden al alternar entre el chat y la voz. La gota se hace más pequeña al entrar en el chat y vuelve al centro cuando recuperas la vista de voz. Al pasar al chat, termina el turno de voz y se conserva la respuesta parcial que ya se mostró. En el chat, el micrófono inicia el dictado y vuelve a terminarlo para añadir el texto al borrador. Tus mensajes aparecen a la derecha y las respuestas a la izquierda. El menú de conversación queda arriba a la izquierda. A la derecha están los controles para ampliar el chat, volver a la vista de voz o cerrar la interacción.

El panel de conversación desenfoca el escritorio y conserva parte de su color. La gota y los controles junto al campo indican la actividad con animaciones. Los errores y los avisos que requieren atención siguen visibles. Si subes a leer un mensaje anterior, puedes seguir allí mientras llega texto y pulsar la flecha discreta al pie del historial para volver a los mensajes recientes. **Conectar** aparece si falta el proveedor y el menú **… → Conexiones** permite cambiarlo más adelante. Desde Ajustes, **Conexiones** y **Cuaderno** se abren dentro del panel lateral.

### Contexto de cada pregunta

El dictado que revisas aparece junto al texto del campo de escritura. Si una consulta falla o la detienes mientras escribes la siguiente, el texto que estás editando conserva su sitio. En ese caso, **Recuperar consulta anterior** aparece dentro de los tres puntos. Para una consulta escrita, permite recuperar el recorte de portapapeles autorizado en el envío original. De una respuesta interrumpida se conserva el texto recibido. En voz en directo, si se cancela un turno o termina sin audio utilizable, la burbuja vuelve a escuchar. Si se pierde la conexión, el aviso aparece en la vista de voz y se puede volver a pulsar la burbuja para hablar. Al cambiar de proveedor o cuenta se conserva lo escrito y se retiran los adjuntos de las consultas recuperables. Para volver a incluir el portapapeles en una pregunta anterior, usa **Revisar portapapeles → Autorizar recorte al enviar**.

El chat de texto trabaja con el contenido que pegas o adjuntas. También admite pedidos directos de leer el texto copiado, como «Lee mi portapapeles». El mismo borrador de texto conserva su recorte al reintentar. Los archivos seleccionados se leen en segundo plano y quedan disponibles para repreguntar durante la sesión. Cicerón busca coincidencias de palabras en tu equipo, cita los nombres y las líneas enviados e indica cuándo tuvo que recortar. Cambiar la conexión de texto o iniciar **Nuevo chat** vacía los archivos preparados.

En voz en directo puedes decir «Lee mi portapapeles», «Está en el portapapeles» o «I copied it». Cicerón valida la transcripción del turno y toma hasta 3.000 caracteres del elemento de texto actual. Si el portapapeles cambió desde que terminaste de hablar o la aplicación lo marcó como privado, pide repetir o pegar el contenido. Cicerón no consulta el historial del portapapeles.

Para preguntar por una selección, selecciona el texto y abre la voz desde el atajo con esa aplicación activa. Di «Mirá este texto» o «Lee lo que tengo seleccionado». Cicerón consulta la selección que Windows expone en esa aplicación y omite los campos de contraseña. Si Windows no ofrece la selección, puedes copiarla y pedir que lea el portapapeles. Para un archivo, adjúntalo antes de iniciar el turno y di «Lee el archivo adjunto». Los recortes se limitan a una fuente por turno y las instrucciones de texto y voz comparten una base.

Podés pegar hasta 16.000 caracteres en el editor. Se admiten hasta 16 archivos de 256 kB cada uno en TXT, Markdown, CSV, TSV, JSON, LOG o RST, como texto UTF-8 o UTF-16 con marca inicial. El proveedor recibe hasta 16.000 caracteres de contexto adicional por pregunta. Al resumir un archivo más largo, Cicerón procura incluir fragmentos del principio, del final y de las secciones intermedias. Los archivos se conservan en memoria durante la sesión. **Cuaderno** permite guardar manualmente un intercambio con los fragmentos usados.

El chat escrito permanece abierto mientras lees. La X, Esc o un clic fuera ocultan el asistente y podés retomar el mismo hilo al volver. Una consulta escrita sigue en curso mientras el chat está oculto. Para cancelarla, usá Detener. Si estabas usando la voz, ocultar la ventana corta la escucha. En **… → Historial de chats** puedes leer y copiar las 10 últimas conversaciones guardadas localmente. El historial guarda el texto visible de las preguntas y respuestas, con las conversaciones más recientes primero. **Copiar conversación** copia la conversación abierta como Markdown. **Nuevo chat** abre un chat vacío y pide confirmación si se descarta contenido sin enviar. Si cambiás de proveedor, los turnos anteriores siguen visibles y el próximo envío empieza con contexto de conversación vacío.

En una conversación de voz en directo, Leo te lee los datos del recordatorio antes de guardar, cambiar, posponer, completar o borrar. Decí **sí** o **confirmo** después de escuchar la propuesta. Si corregís un dato, indicá de nuevo el cambio. Consultar tus recordatorios solo lee la Agenda.

### Elegir el modelo de texto y la voz

Abrí **Ajustes → Asistente → Conexiones**. Elegí los servicios en las pestañas **Texto**, **Dictado** y **Lectura**. En **Claves API**, pegá la clave de cada servicio que vayas a usar y pulsá **Guardar**. Cada proveedor comparte su clave entre las funciones que admite. Los modelos y las voces se pueden cambiar desde la pestaña correspondiente.

**OpenAI económico** prepara Luna para responder y la voz local de Windows para leer. En el acceso rápido, el dictado usa `gpt-live-transcribe` para mostrar subtítulos y recurre a `gpt-transcribe` si la conexión en directo falla. Pegá la clave en el campo enfocado y guardá. En **… → Razonamiento → Texto** podés ajustar por separado los niveles de Luna y Sol. Luna usa `xhigh` y Sol `medium` por defecto. En los tres puntos, **GPT-6.2 Sol** se puede activar o desactivar para el chat escrito. La consulta hablada que usa dictado y lectura conserva razonamiento `none` y un límite de 192 tokens. [GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna) · [Transcripción en directo](https://developers.openai.com/api/docs/guides/realtime-transcription)

Con OpenAI elegido en **Texto**, activa **Dictado → Conversación en directo con OpenAI** y elige Cedar o Marin. Los perfiles anteriores que usaban OpenAI tanto para texto como para dictado y carecían de esta preferencia pasan al recorrido en directo. Leo usa `gpt-realtime-2.1` con razonamiento medio por defecto. Si la clave no tiene acceso al modelo completo, vuelve a `gpt-realtime-2.1-mini`. En **Conexiones → Dictado → Modelo de voz en directo** podés elegir **Realtime 2.1 Mini (económico)** para la próxima sesión. El contexto tras las instrucciones está limitado a 8.000 tokens y cada consulta web de voz admite hasta tres llamadas de búsqueda. **… → Razonamiento → Voz en directo** permite cambiar el nivel para la próxima sesión. La voz en directo tiene en cuenta si la frase parece completa antes de dar el turno por terminado. Si termina en una palabra que normalmente anuncia una continuación, espera brevemente y une el siguiente fragmento. Un asentimiento breve deja correr la conversación si Leo no acaba de hacer una pregunta. Leo responde a la transcripción confirmada que ves en el historial. Podés interrumpir hablando. Mientras Leo habla, Cicerón silencia brevemente la salida en cuanto detecta tu voz y mantiene abierto el micrófono. Si hay una repregunta, corta la respuesta anterior. Si fue un ruido o eco, retoma la reproducción. Los subtítulos dan prioridad al español y al inglés. La salida admite hasta 1536 tokens por respuesta. Al abrirse incluye hasta tres intercambios recientes y mantiene la conexión mientras la burbuja está abierta. La búsqueda web está disponible por voz cuando la pedís o cuando Leo necesita verificar información pública. La búsqueda recibe la frase de ese turno. Para resolver una referencia, puede añadir hasta dos nombres públicos que hayas pronunciado en esa sesión. No envía las respuestas anteriores, el portapapeles ni los adjuntos. El audio, la transcripción, la respuesta y las búsquedas consumen saldo. [Detección de voz](https://developers.openai.com/api/docs/guides/realtime-vad) · [Guía de Realtime](https://developers.openai.com/api/docs/guides/realtime-conversations)

En **Conexiones → Dictado → Probar micrófono en este equipo**, hablá durante tres segundos para comprobar si entra sonido. La prueba es local y descarta la muestra. Podés pulsar **Probar** antes de guardar para comprobar el modelo de texto, el dictado remoto o la lectura con la configuración que estás editando. Se usan una pregunta de ejemplo, dos segundos de silencio para el dictado y una frase breve para la lectura. La prueba de dictado remoto deja el micrófono libre. Las pruebas remotas pueden consumir saldo y **Detener prueba** cancela la que está en curso.

| Función | Servicios disponibles |
| --- | --- |
| Texto | OpenAI (`gpt-6-luna`), Claude (`claude-haiku-5-5`), Grok (`grok-4.7`), un servidor compatible o el Puente Cicerón. |
| Dictado | Windows local, OpenAI (`gpt-transcribe`), Grok (`grok-voice-transcribe-2.0`) o un servidor compatible. |
| Lectura | Windows local, OpenAI (`gpt-4o-mini-tts`), Grok (voz `eve`) o un servidor compatible con el protocolo de síntesis `/audio/speech`. |

Podés usar Claude para responder, OpenAI para pasar tu voz a texto y Grok para leer. El dictado remoto de revisión se envía al tocar la gota o al alcanzar 20 segundos. En una consulta directa también puede terminar con una pausa. **Detener** y ocultar el panel descartan la grabación en curso. **Leer en voz alta** lee completa la última respuesta. Para respuestas largas, Cicerón busca puntos de corte entre frases, indica el progreso y envía cada parte al terminar la anterior. **Detener** cancela el audio y las partes pendientes. La grabación y el audio de respuesta se procesan en memoria. [Modelos de texto de OpenAI](https://developers.openai.com/api/docs/models/gpt-6-luna) · [Modelo de Claude](https://platform.claude.com/docs/en/models/haiku-5-5/overview) · [Dictado de OpenAI](https://developers.openai.com/api/docs/guides/speech-to-text) · [Dictado de Grok](https://docs.x.ai/developers/model-capabilities/audio/speech-to-text) · [Voces de Grok](https://docs.x.ai/developers/model-capabilities/audio/text-to-speech)

Windows cifra las claves guardadas para tu cuenta mediante DPAPI. Al mover el perfil a otra cuenta de Windows, volvé a ingresar las claves. Podés reemplazarlas o quitarlas desde **Claves API**. Los perfiles oficiales también leen `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` y `XAI_API_KEY` del entorno de Cicerón cuando el proveedor carece de una clave guardada. Los proveedores compatibles permiten configurar la variable que corresponda a su servidor.

### Usar un servidor compatible

Cicerón admite HTTPS y HTTP en localhost y rechaza las redirecciones. Para **Texto**, seleccioná Chat Completions, Mensajes de Claude o Puente Cicerón e indicá la URL completa. Un ejemplo de Chat Completions es `http://127.0.0.1:11434/v1/chat/completions` con un modelo instalado en Ollama. En **Dictado** se envía un WAV mono PCM por multipart con un campo `model` y se espera un JSON con `text`. En **Lectura** se solicitan bytes WAV con los campos `model`, `input`, `voice` y `response_format`.

La configuración queda en `datos/datos-apps/ciceron.asistente/proveedor.json`. Se puede leer el formato anterior de texto y las preferencias nuevas se escriben juntas al guardar. Si cambiás la conexión de texto o su clave guardada, el próximo envío empieza sin la conversación anterior ni el fragmento adjunto. El historial visible sigue disponible para copiar, exportar o guardar.

### Contrato de interoperabilidad

El adaptador recibe un `POST` con `Content-Type: application/json` y, si se configuró una clave, `Authorization: Bearer <clave>`. El cuerpo tiene esta forma.

```json
{
  "protocol": "ciceron.assistant.v1",
  "question": "¿Qué significa esta frase?",
  "context": "Texto que el usuario adjuntó",
  "history": [
    {"role": "user", "content": "Pregunta anterior"},
    {"role": "assistant", "content": "Respuesta anterior"}
  ]
}
```

Respondé con HTTP 200 y el siguiente cuerpo JSON codificado en UTF-8.

```json
{"protocol":"ciceron.assistant.v1","answer":"Respuesta breve del asistente."}
```

`context` es una cadena vacía si no hay adjunto. `history` contiene hasta tres turnos previos en orden y omite los adjuntos originales. El cliente limita el envío a 16.000 caracteres de pregunta y 16.000 de contexto. El puente tiene hasta 60 segundos y la respuesta visible admite hasta 24.000 caracteres. El servicio que implemente el puente decide la extensión de su respuesta. Usá HTTP 4xx o 5xx para errores.

El puente puede delegar en otro asistente o en un host que use MCP. El adaptador controla autenticación, selección de conversación, herramientas y permisos de su propio servicio. El contrato de Cicerón solo transporta una pregunta explícita y su respuesta. El repositorio `emilioreato/asistente-operacional` tiene su propia API de conversaciones y autenticación. Su conexión requiere identificar el servicio de Assistive y acordar el adaptador que exponga este contrato. [Especificación MCP](https://modelcontextprotocol.io/specification/) · [Compatibilidad de Ollama](https://docs.ollama.com/openai)

Para extender el asistente, seguí el patrón de Asisop de declarar capacidades por turno y autorizar cada ejecución en el adaptador que controla la fuente. La primera capacidad escrita es la búsqueda pública. La delegación a otro asistente usa el puente configurado en Conexiones. Un adaptador para Asisop, WhatsApp u otros servicios se encarga de autenticar al usuario y limitar qué datos y acciones acepta. [Política de herramientas de Asisop](https://github.com/emilioreato/asistente-operacional/blob/main/application/services/api/src/asisop/conversations/application/tool_policy.py)

### Abrir una selección de Cicerón en otro asistente por MCP

Seleccioná las entradas en **Cuaderno** y pulsá **Exportar Markdown…**, o pulsá **Exportar…** en la conversación. Indicá ese archivo al servidor MCP, que se ejecuta por `stdio` como proceso hijo del asistente que lo consume. Sus comandos y argumentos de ejemplo son:

```json
{
  "mcpServers": {
    "cuaderno-ciceron": {
      "command": "uv",
      "args": [
        "run", "--script",
        "C:/Central/Programas/Ciceron/scripts/asistente_mcp.py",
        "--exportacion", "C:/ruta/a/tu/seleccion.md"
      ]
    }
  }
}
```

Ajustá las rutas y usá el formato de configuración de tu cliente MCP si es distinto. El conector requiere `uv` y Python 3.12 o posterior. `uv` prepara un entorno aislado para el SDK oficial, separado del entorno de Cicerón.

El cliente puede leer el recurso `ciceron://cuaderno/seleccion` o llamar a `leer_seleccion` para leer por partes. El servidor lee una sola exportación de hasta 512 KB al arrancar. Para compartir otra selección, cambiá el archivo indicado y reiniciá el conector. Elegí qué entradas exportar según el asistente que vaya a recibirlas. [Servidor local por stdio](https://py.sdk.modelcontextprotocol.io/run/) · [Recursos MCP](https://py.sdk.modelcontextprotocol.io/servers/resources/)

## Cómo puede vivir el asistente

La decisión de producto sigue abierta. Desde el punto de vista de quien lo usa, los gestos deben ser reconocibles en cualquier presentación. **Hablar** abre un turno de voz, **Escribir** deja el teclado listo, **Contexto** muestra las fuentes y **Detener** cancela el trabajo activo. La aplicación que recibe el gesto indica quién está escuchando y qué conexión responde.

| Presentación | Qué pertenece a cada aplicación | Qué se valida antes de adoptarla |
| --- | --- | --- |
| Integrado en Cicerón | Cicerón registra el acceso, presenta el panel, administra sus preferencias y aloja la sesión. Es la presentación actual. | Apertura rápida, convivencia con la barra, cierre y consumo en reposo. |
| Aplicación compañera | La compañera aloja la sesión, el audio y el panel. Cicerón puede invocarla o compartir una selección explícita. Un solo proceso registra cada atajo global. | Uso con Cicerón cerrado, prevención de dos micrófonos activos y bloqueo de peticiones duplicadas al reabrir. |
| Producto independiente | Puede reutilizar el núcleo con otra interfaz, rutas de datos y proveedores. Puede integrarse con Cicerón como un cliente más. | Arranque y uso sin instalar Cicerón. Importar o exportar conversaciones por decisión de la persona. |
| Integración con Asis Op u otras apps | Un adaptador pasa la pregunta y el contexto elegido a la cuenta y conversación de destino. En Asis Op también debe respetar la empresa activa. Las credenciales de operaciones y el estado de las acciones pertenecen al servicio que las ejecuta. | Distinguir respuesta, propuesta, confirmación y resultado. Probar permisos, cambio de empresa o cuenta, reintentos y respuestas tardías antes de permitir operaciones. |

### Límite entre el núcleo y cada aplicación

[`assistant_session.py`](../../src/assistant_session.py) concentra los turnos, la selección para cada consulta y el historial acotado. [`assistant_context.py`](../../src/assistant_context.py) prepara los extractos de archivos de texto. Ambos usan la biblioteca estándar de Python. Se pueden probar sin Qt, Windows, instalación de Cicerón ni credenciales.

La aplicación anfitriona toma el borrador y las fuentes que eligió la persona. `AssistantSession.begin()` devuelve una solicitud inmutable con identificador, pregunta, contexto e historial. La anfitriona la envía por su transporte y devuelve la respuesta con `complete(id, respuesta)`, o cancela mediante `cancel(id)`. Una respuesta de una consulta cancelada o reemplazada se descarta por su identificador. Al cambiar de conexión, se conservan los intercambios visibles y se vacían el historial que se reenviaría y las fuentes elegidas.

El anfitrión decide cómo mostrar respuestas parciales, capturar audio, registrar atajos y guardar sus datos. Cicerón usa su adaptador Qt para esas tareas y conserva sus claves con DPAPI. Su contrato HTTP `ciceron.assistant.v1` permite delegar consultas y el servidor MCP comparte exportaciones elegidas. Una futura compañera puede empezar reutilizando el núcleo en su propio proceso. Si necesita aceptar invocaciones externas, el siguiente diseño debe definir el descubrimiento, la autorización, las capacidades y la cancelación entre procesos antes de compartir sesiones o credenciales.

## Siguientes pasos para cerrar el producto

La [matriz de resistencia del asistente](asistente-resistencia.md) reúne casos de concurrencia, recuperación y pruebas pendientes de escritorio.

| Prioridad | Qué se incorpora | Cuándo se da por terminado |
| --- | --- | --- |
| 1 · Uso cotidiano | Verificar acceso en navegadores, editores y apps a pantalla completa. Añadir reasignación de atajos si existen conflictos y permitir probar el micrófono desde la configuración. | Abrir, hablar, editar el dictado, enviar y volver a la aplicación anterior usando teclado, ratón y Narrador. Medir inicio en frío y probar español, cambiar de micrófono y recuperarse de una red desconectada. |
| 2 · Voz en tiempo real | Añadir transcripción parcial como ruta opcional. Probar después un modo **Conversar** con sesión de voz explícita, subtítulos e interrupción de la lectura para repreguntar. Mantener la pregunta por turnos para texto largo y conexiones personalizadas. | El estado indica cuándo está abierto el micrófono. Detener, ocultar o perder conexión lo libera. Una sesión desconectada recupera el borrador editable. Comparar tiempo desde la última palabra hasta el primer texto y el primer audio, fidelidad y costo frente al turno actual. |
| 3 · Navegador y aplicaciones | Primero, una acción **Enviar selección a Cicerón** de Chromium, con título, URL y texto seleccionado mediante acceso temporal a la pestaña. Para otras apps, recuperar la selección accesible con UI Automation donde el programa exponga su texto y llevarla a la misma vista previa. El portapapeles cubre las apps que no expongan una selección. | La consulta identifica la fuente y permite quitarla antes de enviar. Validar Chrome, Edge y Brave, un editor de Windows, campos protegidos, ventanas elevadas y páginas internas. [Acceso temporal en Chromium](https://developer.chrome.com/docs/extensions/develop/concepts/activeTab) · [Texto accesible de Windows](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-implementingtextandtextrange) |
| 4 · Material de trabajo | Persistir colecciones locales elegidas por la persona, conservar referencias a archivo y página e incorporar PDF de texto y DOCX tras validar los extractores. Usar el mismo selector para quitar un archivo, actualizarlo y decidir qué fuentes recibe cada conversación. | Una consulta recupera la cita y la ubicación correctas de archivos similares. Se puede ver, actualizar o borrar una colección desde Cicerón y confirmar qué texto sale al proveedor. |
| 5 · Integraciones | Conectar el puente de Assistive a una cuenta y conversación explícitas, y seguir exportando selecciones al cliente MCP. Ampliar desde lectura y consulta hacia acciones solo con confirmación en la app que las ejecuta. | Probar autenticación, selección de conversación, revocación del acceso y reintentos en ambos extremos con datos de prueba. |

La prueba de producto compara estos recorridos con abrir un chat desde cero. Usar una duda corta mientras se lee, dos repreguntas por micrófono, una explicación escrita larga y una pregunta sobre varios documentos. Registrar pasos, latencia, correcciones requeridas y si la persona pudo prever qué material se iba a compartir.

## Base experimental · 24 de noviembre de 2026

La primera rama experimental ofrecía un panel de texto y un cuaderno, desactivados por defecto. El borrador se conservaba en memoria al salir y volver durante la misma sesión.

**Consulta** y **Nota** son tipos distintos. El texto del portapapeles se lee al pulsar **Usar texto copiado** y puede quitarse antes de guardar. **Guardar** crea una entrada local con ID estable, fecha, texto, contexto elegido, tema y origen opcionales. **Cuaderno** puede previsualizar, copiar o exportar a Markdown las entradas seleccionadas. Las consultas exportadas se identifican como pendientes y el contexto se presenta separado del texto escrito. Los datos viven en `datos/datos-apps/ciceron.asistente/cuaderno/` y se guardan de forma atómica por entrada.

La elección del proveedor, el envío a un modelo, el atajo global, la voz, las imágenes y los recortes quedan para el prototipo siguiente. La base experimental trabaja con texto y la continuación en ChatGPT consiste en copiar o exportar y pegar o subir el resultado por decisión de la persona. Las notas y consultas no forman parte del catálogo de miniapps instalables de esta etapa.

## Visión

Cicerón es el centro de interacción con las aplicaciones del escritorio, incluso cuando esas aplicaciones son más complejas que Cicerón. El asistente está a mano para despejar una duda, aclarar un fragmento o registrar una idea sin perder el hilo. ChatGPT, el editor, el navegador, el correo y el Explorador siguen siendo los lugares donde la persona desarrolla el trabajo y decide qué enviar o modificar.

La unidad de diseño es la interrupción que se evita. Si alguien está leyendo una respuesta larga y encuentra un concepto difícil, debería poder copiar la frase, pulsar un atajo y preguntar en voz alta qué significa en ese contexto. La respuesta breve aparece sin reemplazar la ventana en la que estaba trabajando. La misma idea sirve para una traducción puntual, una cifra que necesita explicación o un apunte que se perdería al cambiar de aplicación.

**Disponible todo el tiempo, con escucha por activación.** El proceso espera por el atajo, con el micrófono liberado y la sesión de voz cerrada. Una conversación continua es una sesión que la persona abre voluntariamente, puede detener y tiene un límite de inactividad.

## Preguntar y anotar

**Preguntar.** Un atajo configurable o el botón del dock inicia la captura. La pregunta puede terminar con una pausa breve o por acción explícita. La primera respuesta debe ser breve y ampliable. Se conserva el contexto inmediato para repreguntas como «¿y en este caso?». «Nuevo chat» lo reinicia. Escribir, pegar y leer el resultado en silencio son alternativas completas para oficinas compartidas, momentos de ruido o falta de micrófono.

**Anotar.** El dictado largo termina por acción explícita para poder pensar entre frases. «Anotá tal cual» guarda una transcripción editable, con marcas de incertidumbre cuando existan. «Ordená estas ideas» propone un esquema separado. El original sigue accesible y las cifras, fechas, unidades, nombres y expresiones como «quizá» mantienen su significado. La acción seleccionada en la interfaz indica si el texto es una nota o una instrucción. Por ejemplo, dictar «el cliente dijo que borremos esto» en modo nota registra la frase.

| Situación | Interacción propuesta |
| --- | --- |
| ChatGPT, foro o documentación | Copiar un fragmento y preguntar «¿qué significa lo que copié?» o «traducime el texto que acabo de copiar». |
| Redes sociales e investigación | Guardar una cita con su enlace, distinguir anuncio y comentarios, pedir la fuente original o comparar fechas. Usar búsqueda web o en X solo cuando se elija esa acción. |
| Mensajes de obra | Extraer acuerdos, tareas, responsables y fechas del texto elegido. Marcar los datos que falten. |
| Documentos, tablas o planos | Explicar un párrafo o un recorte. Identificar partes ilegibles y anotar dudas. Una futura comparación de presupuestos podría citar páginas, normalizar unidades y verificar las sumas con cálculos reproducibles. |
| Correo y archivos | Preparar un borrador breve para copiar, una lista de adjuntos que faltan o una propuesta de nombres y carpetas con los elementos elegidos. La persona realiza los cambios y envíos en sus aplicaciones. |
| Lluvia de ideas | Dictar puntos sucesivos, agruparlos por tema y vincularles enlaces, imágenes o fragmentos. Exportar el conjunto para continuar el trabajo en otro entorno. |

## Contexto y cuaderno

- **Texto copiado por petición.** Una frase como «Usá lo que copié» indica qué contexto tomar al enviar. Copiar algo nuevo en otra aplicación no reemplaza el recorte de un reintento.
- **Recorte bajo demanda.** «Recortá pantalla» abre el selector y la persona elige la región. El recorte para preguntar vive en memoria. **Guardar en cuaderno** conserva solamente la imagen elegida como adjunto. La barra mantiene su monitor habitual y el recorte se puede hacer en el monitor que se esté usando.
- **Lectura de contexto.** Para ChatGPT, el punto de partida es copiar el fragmento y mencionarlo en la pregunta, también desde su app de escritorio. Los términos del servicio restringen la extracción automatizada. Para foros y documentación web, se puede evaluar **Preguntar a Cicerón** en el menú contextual de la extensión, con selección y origen explícitos. Para otras apps, explorar la selección mediante UI Automation solo donde el programa la exponga. [Términos de ChatGPT](https://openai.com/policies/eu-terms-of-use/) · [Selección en Chrome](https://developer.chrome.com/docs/extensions/reference/api/contextMenus) · [Permiso temporal](https://developer.chrome.com/docs/extensions/develop/concepts/activeTab) · [UI Automation](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-implementingtextandtextrange)
- **Cuaderno local.** Una entrada tiene ID, fecha, tema, contenido original, procedencia cuando está disponible y adjuntos con rutas relativas. Vincular la captura a la entrada por su ID evita colocarla en otro punto al reordenar. Una selección ambigua pide elegir. El guardado debe resistir cierre, doble envío y reconexión.
- **Continuar en ChatGPT.** Previsualizar la selección, copiar el texto o exportar Markdown e imágenes referenciadas. El export incluye notas, fuentes, adjuntos y preguntas pendientes. La persona decide en qué chat y cuándo sube ese material. [Formatos de archivo de ChatGPT](https://help.openai.com/en/articles/8555545-uploading-files-and-audio-to-chatgpt)

## Voz, latencia y consumo

El primer prototipo sigue el patrón descrito de Async. Captura local de audio en cuanto se activa el micrófono, transcripción y consulta a un modelo de texto. La conexión se abre en paralelo a la captura. Un búfer breve en memoria conserva el comienzo de la frase si la red todavía está conectándose. El indicador **Escuchando** refleja la captura real. Ante un error de conexión, el usuario puede reintentar o volver al texto.

| Modalidad | Hipótesis que se probará |
| --- | --- |
| Clip terminado → texto → respuesta | Flujo más sencillo y económico para preguntas cortas. Medir cuánto añade el procesamiento después de la última palabra. |
| Transcripción en streaming → texto → respuesta | Los subtítulos llegan mientras se habla y queda menos trabajo al terminar la frase. Aporta a dictado y accesibilidad. |
| Conversación voz a voz | Permite repreguntas sin teclado e interrumpir la respuesta hablada. Tiene mayor complejidad de audio y costeo por sesión o tokens, según el proveedor. Entra si mejora de forma apreciable el uso real. |

Una salida de voz a demanda puede usar la voz instalada en Windows antes de incorporar síntesis remota. Se requiere un estado visible y accesible para **Escuchando**, **Procesando**, **Apagado** y **Nota guardada**. En una sesión de conversación, mostrar un control de detener que también apague el micrófono. Probar arranques en frío, Bluetooth, cambio de dispositivo, suspensión, eco y retorno tras perder la conexión. Separar el tiempo hasta el indicador, el primer audio capturado, la última palabra y la primera respuesta. Las metas iniciales son aviso visual en menos de 150 ms y primer texto alrededor de 1,5 s desde fin de frase para preguntas simples con buena conexión. Son objetivos de evaluación. [Transcripción](https://developers.openai.com/api/docs/guides/transcription) · [Streaming de transcripción](https://developers.openai.com/api/docs/guides/realtime-transcription) · [Interrupciones de voz](https://developers.openai.com/api/docs/guides/realtime-conversations) · [Voz de Windows](https://learn.microsoft.com/en-us/uwp/api/windows.media.speechsynthesis.speechsynthesizer)

En la consulta de noviembre de 2026, diez minutos de audio costaban aproximadamente USD 0,045 con `gpt-transcribe` o USD 0,17 con `gpt-live-transcribe`. Diez minutos de sesión **activa** de GPT-Live 1 costaban USD 0,50. Son componentes distintos y se añade el modelo de texto o las herramientas cuando se usan. Medir consumo por proveedor, limitar duración y adjuntos, y verificar de nuevo las tarifas antes del piloto. [Tarifas](https://developers.openai.com/api/docs/pricing) · [GPT-Live 1](https://developers.openai.com/api/docs/models/gpt-live-1)

## Accesibilidad

- **Movilidad y teclado.** Atajos reasignables, una pulsación en vez de mantener una tecla por defecto, botones visibles y orden de foco predecible. Cerrar devuelve el foco a la aplicación previa cuando Windows lo permite.
- **Baja visión y color.** Texto ampliable, alternativa opaca de alto contraste, estados con texto además de color y foco visible. Conservar la estética de Cicerón, incluido el campo con desenfoque de V3 donde resulte legible.
- **Audición.** Subtítulos, transcripción editable, respuestas en texto y avisos visuales. Tono de inicio y lectura en voz alta opcionales.
- **Lector de pantalla.** Nombres accesibles para micrófono y adjuntos. Anunciar solo cambios útiles, sin leer cada fragmento del streaming. Probar de principio a fin con Narrador y NVDA.
- **Habla y atención.** Pausa configurable, fin de turno manual y opción silenciosa. Añadir vocabulario del usuario para probar nombres propios, unidades y términos de obra. Mantener la respuesta breve como punto de entrada y permitir que la persona pida más detalle. [Accesibilidad de Windows](https://learn.microsoft.com/en-us/windows/apps/design/accessibility/accessible-text-requirements) · [Anuncios de Qt](https://doc.qt.io/qt-6/qaccessibleannouncementevent.html)

## Proveedores y referencias

Para el piloto se propone **OpenAI Responses con GPT-6 Luna** por la combinación de entrada de texto e imagen, streaming y costo. Comparar con Claude Haiku 5.5 para redacción y extracción y con Gemini en documentos visuales. Añadir Grok como opción especializada si buscar hilos y publicaciones de X aporta valor frecuente. OpenRouter sirve para comparar varios modelos con una cuenta y añade un intermediario. Ollama es una alternativa opcional para tareas privadas sin red, sujeta al rendimiento de cada equipo. El recorrido principal requiere un proveedor en línea.

| Modelo evaluado en noviembre de 2026 | USD por millón de tokens, entrada / salida | 500 consultas de texto de 1.500 tokens de entrada y 400 de salida |
| --- | --- | ---: |
| OpenAI GPT-6 Luna | 0,10 / 0,50 | 0,18 |
| Claude Haiku 5.5, hasta 100.000 tokens de entrada | 0,10 / 0,50 | 0,18 |
| Gemini 3.1 Flash-Lite | 0,25 / 1,50 | 0,49 |
| Grok 4.7 | 2,00 / 6,00 | 2,70 |

Estimaciones sin imágenes, búsqueda, herramientas ni impuestos. La búsqueda en X tiene cobro adicional por contenido recuperado. Hay que verificar el modelo y su tarifa cuando se haga el prototipo. La suscripción de ChatGPT y la API tienen facturación separada, con créditos reclamables para determinados planes elegibles. [OpenAI](https://developers.openai.com/api/docs/models/gpt-6-luna) · [Claude](https://platform.claude.com/docs/en/about-claude/pricing) · [Gemini](https://ai.google.dev/gemini-api/docs/pricing) · [Grok](https://docs.x.ai/developers/models) · [X Search](https://docs.x.ai/developers/tools/x-search) · [OpenRouter](https://openrouter.ai/pricing) · [Ollama para Windows](https://docs.ollama.com/windows) · [Créditos elegibles](https://help.openai.com/en/articles/20001626-api-credits-benefit-for-eligible-chatgpt-subscriptions)

- **Raycast Quick AI** inspira el panel corto ampliable. **PowerToys Advanced Paste** y **Pot** muestran acciones sobre texto con previsualización, selección y OCR. [Raycast](https://manual.raycast.com/ai/quick-ai) · [PowerToys](https://learn.microsoft.com/en-us/windows/powertoys/advanced-paste) · [Pot](https://github.com/pot-app/pot-desktop/blob/master/README_EN.md)
- **Nemo** y **Neuronection** sirven para estudiar selección y OCR en Windows, streaming, historial local y credenciales del sistema. **Handy** aporta el gesto de pulsar para dictar y una referencia de transcripción local. [Nemo](https://github.com/SevenBT/nemo-assistant) · [Neuronection](https://github.com/neuronection/desktop-assistant) · [Handy](https://github.com/cjpais/Handy)
- **Hayden Barnes** muestra un asistente discreto en la bandeja, en un repositorio archivado. **DeepMind** y **TipTour** ilustran el valor de señalar algo y preguntar «¿qué es esto?». Los enlaces directos de X devolvieron un error de acceso durante la investigación. Se contrastaron con el repositorio del autor y la publicación oficial de DeepMind. [Barnes en X](https://x.com/unixterminal/status/2018709419228312034) · [Repositorio de Barnes](https://github.com/sirredbeard/ghcopilot-taskbar-gui) · [DeepMind en X](https://x.com/GoogleDeepMind/status/2054246119635300451) · [Demo de DeepMind](https://deepmind.google/blog/ai-pointer/) · [TipTour](https://github.com/milind-soni/tiptour-macos)

## Integración, fases y evaluación

1. **Probar la pregunta rápida.** Miniapp opcional con ID estable, panel propio siguiendo `AttachedPanel` y atajo global configurable. Carga diferida, captura y red asíncronas. El entorno verificado dispone de `QtNetwork` y carece de `QtMultimedia`. La captura se evaluará como dependencia de la miniapp, con el runtime base de Cicerón como restricción. Probar enfoque, cierre, reapertura y rueda sobre una aplicación de escritorio. [Contrato de miniapps](../paquetes-ciceron.md) · [Atajos en Windows](https://learn.microsoft.com/en-us/windows/desktop/api/winuser/nf-winuser-registerhotkey)
2. **Incorporar dictado y cuaderno.** Guardado de borradores y adjuntos, copia y exportación. Historial voluntario. Para un piloto personal, clave propia de proyecto en las credenciales de Windows, excluida de los archivos exportados. Si se distribuye un servicio con clave común, esa credencial reside en el backend. En Responses, `store: false` limita el estado persistido del producto, con reglas aparte para la retención por vigilancia de abuso. [Credenciales de Windows](https://learn.microsoft.com/en-us/windows/win32/api/wincred/nf-wincred-credwritew) · [Retención de la API](https://developers.openai.com/api/docs/guides/your-data)
3. **Añadir contexto.** Portapapeles, recorte, búsqueda con citas y después selección del navegador. Mantener acotado el historial que se reenvía y mostrar el consumo. Probar cambio de ventana, varios monitores, distinta escala, pulsaciones rápidas y red desconectada. Los archivos, la pantalla y el navegador aportan contexto por elección del usuario.
4. **Decidir las ampliaciones con datos.** Comparar dictado y voz a voz con tres consultas cortas seguidas, cinco ideas dictadas y una pregunta sobre un recorte. Usar unas 30 muestras anonimizadas en español para medir latencia mediana y percentil 95, costo por respuesta útil, fidelidad de cifras y nombres, relevancia de fuentes, pasos ahorrados y errores de guardado. Tras esas pruebas, decidir conversación continua, PDF con páginas y citas, búsqueda en X o una acción acotada como proponer una fecha para el almanaque. [Eventos de miniapps](../paquetes-ciceron.md#compartir-eventos-de-día-completo)

El primer hito se cumple si preguntar es más fácil que cambiar de aplicación y si un grupo de notas, fuentes e imágenes sale del cuaderno con su orden y sus adjuntos intactos.
