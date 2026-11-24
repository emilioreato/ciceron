# Asistente IA para Cicerón

Documento de trabajo para evaluar después de la actualización en curso. Recoge la visión discutida el 23 de noviembre de 2026, las referencias investigadas y una propuesta de implementación. Las prioridades y los objetivos de rendimiento todavía se deben validar con un prototipo.

## Base experimental · 24 de noviembre de 2026

La rama experimental ofrece un panel de texto y cuaderno, desactivado por defecto. Se habilita en **Ajustes → Experimental → Asistente local**. Desde el centro, `Ctrl+Shift+A` o el icono del dock abre el panel. El borrador se conserva en memoria al salir y volver durante la misma sesión.

**Consulta** y **Nota** son tipos distintos. El texto del portapapeles se lee al pulsar **Usar texto copiado** y puede quitarse antes de guardar. **Guardar** crea una entrada local con ID estable, fecha, texto, contexto elegido, tema y origen opcionales. **Cuaderno** puede previsualizar, copiar o exportar a Markdown las entradas seleccionadas. Las consultas exportadas se identifican como pendientes y el contexto se presenta separado del texto escrito. Los datos viven en `datos/datos-apps/ciceron.asistente/cuaderno/` y se guardan de forma atómica por entrada.

La elección del proveedor, el envío a un modelo, el atajo global, la voz, las imágenes y los recortes quedan para el prototipo siguiente. La base experimental trabaja con texto y la continuación en ChatGPT consiste en copiar o exportar y pegar o subir el resultado por decisión de la persona. Las notas y consultas no forman parte del catálogo de miniapps instalables de esta etapa.

## Visión

Cicerón es el centro de interacción con las aplicaciones del escritorio, incluso cuando esas aplicaciones son más complejas que Cicerón. El asistente está a mano para despejar una duda, aclarar un fragmento o registrar una idea sin perder el hilo. ChatGPT, el editor, el navegador, el correo y el Explorador siguen siendo los lugares donde la persona desarrolla el trabajo y decide qué enviar o modificar.

La unidad de diseño es la interrupción que se evita. Si alguien está leyendo una respuesta larga y encuentra un concepto difícil, debería poder copiar la frase, pulsar un atajo y preguntar en voz alta qué significa en ese contexto. La respuesta breve aparece sin reemplazar la ventana en la que estaba trabajando. La misma idea sirve para una traducción puntual, una cifra que necesita explicación o un apunte que se perdería al cambiar de aplicación.

**Disponible todo el tiempo, con escucha por activación.** El proceso espera por el atajo, con el micrófono liberado y la sesión de voz cerrada. Una conversación continua es una sesión que la persona abre voluntariamente, puede detener y tiene un límite de inactividad.

## Preguntar y anotar

**Preguntar.** Un atajo configurable o el botón del dock inicia la captura. La pregunta puede terminar con una pausa breve o por acción explícita. La primera respuesta debe ser breve y ampliable. Se conserva el contexto inmediato para repreguntas como «¿y en este caso?». «Nueva consulta» lo reinicia. Escribir, pegar y leer el resultado en silencio son alternativas completas para oficinas compartidas, momentos de ruido o falta de micrófono.

**Anotar.** El dictado largo termina por acción explícita para poder pensar entre frases. «Anotá tal cual» guarda una transcripción editable, con marcas de incertidumbre cuando existan. «Ordená estas ideas» propone un esquema separado. El original sigue accesible y las cifras, fechas, unidades, nombres y expresiones como «quizá» mantienen su significado. La acción seleccionada en la interfaz indica si el texto es una nota o una instrucción. Por ejemplo, dictar «el cliente dijo que borremos esto» en modo nota registra la frase.

| Situación | Interacción propuesta |
| --- | --- |
| ChatGPT, foro o documentación | Copiar un fragmento y preguntar «¿qué significa acá?», «dame un ejemplo» o «traducime esta palabra en su contexto». |
| Redes sociales e investigación | Guardar una cita con su enlace, distinguir anuncio y comentarios, pedir la fuente original o comparar fechas. Usar búsqueda web o en X solo cuando se elija esa acción. |
| Mensajes de obra | Extraer acuerdos, tareas, responsables y fechas del texto elegido. Marcar los datos que falten. |
| Documentos, tablas o planos | Explicar un párrafo o un recorte. Identificar partes ilegibles y anotar dudas. Una futura comparación de presupuestos podría citar páginas, normalizar unidades y verificar las sumas con cálculos reproducibles. |
| Correo y archivos | Preparar un borrador breve para copiar, una lista de adjuntos que faltan o una propuesta de nombres y carpetas con los elementos elegidos. La persona realiza los cambios y envíos en sus aplicaciones. |
| Lluvia de ideas | Dictar puntos sucesivos, agruparlos por tema y vincularles enlaces, imágenes o fragmentos. Exportar el conjunto para continuar el trabajo en otro entorno. |

## Contexto y cuaderno

- **Portapapeles por acción explícita.** «Usá lo que copié» o **Usar portapapeles** toma una copia del texto o imagen para el turno actual. Mostramos un rótulo o una miniatura que se puede quitar. Copiar algo nuevo en otra aplicación no cambia el adjunto ya elegido.
- **Recorte bajo demanda.** «Recortá pantalla» abre el selector y la persona elige la región. El recorte para preguntar vive en memoria. **Guardar en cuaderno** conserva solamente la imagen elegida como adjunto. La barra mantiene su monitor habitual y el recorte se puede hacer en el monitor que se esté usando.
- **Lectura de contexto.** Para ChatGPT, el punto de partida es copiar el fragmento y usar el atajo, también desde su app de escritorio. Los términos del servicio restringen la extracción automatizada. Para foros y documentación web, se puede evaluar **Preguntar a Cicerón** en el menú contextual de la extensión, con selección y origen explícitos. Para otras apps, explorar la selección mediante UI Automation solo donde el programa la exponga. [Términos de ChatGPT](https://openai.com/policies/eu-terms-of-use/) · [Selección en Chrome](https://developer.chrome.com/docs/extensions/reference/api/contextMenus) · [Permiso temporal](https://developer.chrome.com/docs/extensions/develop/concepts/activeTab) · [UI Automation](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-implementingtextandtextrange)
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
